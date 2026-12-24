"""Saved versions of Confluence-style pages: the original viewer's /api/versions, and the agent commands."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from artifact_manager.catalog import Catalog
from artifact_manager.comments.storage import Comments
from artifact_manager.server import make_server

DOC = 'confluence-doc--retries'


class VersionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        folder = self.root / 'templates' / 'confluence-doc'
        folder.mkdir(parents=True)
        self.page = folder / 'retries.html'
        self.write('First draft')
        (folder / 'template.json').write_text(json.dumps({'pages': [
            {'id': 'retries', 'title': 'Retries', 'file': 'retries.html'}]}), encoding='utf-8')
        self.start()

    def start(self):
        self.server = make_server(0, Catalog(self.root / 'templates'), Comments(self.root / 'review.sqlite3'))
        self.server.RequestHandlerClass.log_message = lambda *args: None
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.port = str(self.server.server_port)

    def write(self, text):
        sample = (ROOT / 'artifact_manager/templates/confluence-doc/sample.html').read_text(encoding='utf-8')
        self.page.write_text(sample.replace('formatting and review controls', text), encoding='utf-8')

    def get(self, path):
        with urlopen(f'http://127.0.0.1:{self.port}{path}', timeout=5) as response:
            return response.read().decode('utf-8')

    def versions(self, doc=DOC):
        return json.loads(self.get('/api/versions?doc=' + doc))

    def post(self, path, data, **headers):
        request = Request(f'http://127.0.0.1:{self.port}{path}', data=json.dumps(data).encode(), method='POST',
                          headers={'Content-Type': 'application/json', **headers})
        with urlopen(request, timeout=5) as response:
            return response.status, json.load(response)

    def refused(self, path, data, status, **headers):
        with self.subTest(data=data), self.assertRaises(HTTPError) as result:
            self.post(path, data, **headers)
        self.assertEqual(result.exception.code, status)

    def test_each_snapshot_keeps_the_page_as_it_was(self):
        self.assertEqual(self.versions(), {'doc': DOC, 'file': None, 'versions': []})
        status, saved = self.post('/api/versions', {'doc': DOC, 'note': 'Initial version'})
        self.assertEqual(status, 201)
        self.assertEqual(saved['file'], 'pages/confluence-doc/retries.html')  # history's "Back to page"
        self.write('Second draft')
        # The original comment.py also sends the page's file name.
        self.post('/api/versions', {'doc': DOC, 'file': 'retries.html', 'note': 'Reword the introduction'})
        self.write('Unsaved draft')
        self.assertEqual([(v['v'], v['note']) for v in self.versions()['versions']],
                         [(1, 'Initial version'), (2, 'Reword the introduction')])
        first, second = self.get(f'/versions/{DOC}/v1.html'), self.get(f'/versions/{DOC}/v2.html')
        self.assertIn('First draft', first)
        self.assertIn('Second draft', second)
        self.assertNotIn('Unsaved draft', first + second)
        self.assertIn('Unsaved draft', self.get('/pages/confluence-doc/retries.html'))
        # They are in the workspace, so a restarted server still has them.
        self.start()
        self.assertEqual(len(self.versions()['versions']), 2)
        self.assertEqual(self.get(f'/versions/{DOC}/v1.html'), first)
        # Each page has its own; the sample keeps its bundled ones.
        self.assertEqual([v['note'] for v in self.versions('sample')['versions']],
                         ['Initial sample', 'Update the introduction'])

    def test_published_version(self):
        for note in ('One', 'Two'):
            self.post('/api/versions', {'doc': DOC, 'note': note})
        self.assertNotIn('published', self.versions())
        for number in (1, 2):
            _, saved = self.post('/api/versions/published', {'doc': DOC, 'v': number})
            self.assertEqual((saved['published'], self.versions()['published']), (number, number))
        for number in (0, 3, 10**30, True, '1', None):
            self.refused('/api/versions/published', {'doc': DOC, 'v': number}, 400)
        self.assertEqual(self.versions()['published'], 2)

    def test_simultaneous_saves_each_report_their_own_version(self):
        def save(note):
            return note, self.post('/api/versions', {'doc': DOC, 'note': note})[1]['versions'][-1]

        with ThreadPoolExecutor(8) as pool:
            saved = list(pool.map(save, [f'Save {i}' for i in range(24)]))
        self.assertEqual([note for note, version in saved], [version['note'] for note, version in saved])
        self.assertEqual(sorted(version['v'] for _, version in saved), list(range(1, 25)))

    def test_refused_requests_save_nothing(self):
        self.refused('/api/versions', {'doc': DOC, 'note': ' '}, 400)
        self.refused('/api/versions', {'doc': DOC, 'note': 'x' * 301}, 400)
        self.refused('/api/versions', {'doc': DOC, 'file': 'other.html', 'note': 'Wrong file'}, 400)
        self.refused('/api/versions', {'doc': 'no-such-page', 'note': 'Lost'}, 404)
        self.refused('/api/versions', {'note': 'No page'}, 404)
        self.refused('/api/versions', {'doc': 'sample', 'note': 'Bundled history'}, 400)
        self.refused('/api/versions', {'doc': 'pr-review--self', 'note': 'Not a Confluence page'}, 400)
        self.refused('/api/versions', {'doc': DOC, 'note': 'Elsewhere'}, 403, Origin='https://elsewhere.example')
        self.page.write_bytes(self.page.read_bytes().replace(b'First', b'Caf\xe9'))  # cp1252: could never be shown
        self.refused('/api/versions', {'doc': DOC, 'note': 'Not UTF-8'}, 400)
        self.assertEqual(self.versions()['versions'], [])
        for path in (f'/versions/{DOC}/v1.html', '/versions/sample/v3.html', '/versions/no-such-page/v1.html',
                     '/api/versions?doc=no-such-page', '/api/versions'):
            with self.subTest(path=path), self.assertRaises(HTTPError) as result:
                self.get(path)
            self.assertEqual(result.exception.code, 404)

    def test_commands(self):
        def cli(*args):
            return subprocess.run([sys.executable, '-m', 'artifact_manager', 'comment', '--port', self.port, *args],
                                  capture_output=True, encoding='utf-8', timeout=30, env={**os.environ, 'PYTHONPATH': str(ROOT)})

        self.assertEqual(cli('snapshot', DOC, 'Initial version').stdout.strip(), 'saved v1')
        self.assertEqual(cli('snapshot', DOC, 'retries.html', 'As the original script').stdout.strip(), 'saved v2')
        self.assertEqual([v['note'] for v in self.versions()['versions']], ['Initial version', 'As the original script'])
        self.assertEqual(cli('published', DOC, '1').stdout.strip(), 'published = v1')
        missing = cli('published', DOC, '9')
        self.assertEqual((missing.returncode, missing.stdout), (1, ''))
        self.assertIn('error 400', missing.stderr)


if __name__ == '__main__':
    unittest.main()
