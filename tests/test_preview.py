import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from artifact_manager.catalog import Catalog
from artifact_manager.server import make_server
from artifact_manager.comments.storage import Comments


class PreviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.catalog = Catalog(self.root / 'templates')
        self.store = Comments(self.root / 'review.sqlite3')
        self.server = make_server(0, self.catalog, self.store)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = 'http://127.0.0.1:' + str(self.server.server_port)

    def request(self, path, method='GET', data=None, **headers):
        body = None if data is None else json.dumps(data).encode()
        headers = {'Content-Type': 'application/json', **headers}
        with urlopen(Request(self.url + path, data=body, method=method, headers=headers), timeout=3) as response:
            return response.status, response.headers, response.read()

    def test_catalog_contains_only_synthetic_samples(self):
        _, _, body = self.request('/api/catalog')
        templates = {t['id']: t for t in json.loads(body)['templates']}
        self.assertEqual(set(templates), {'confluence-doc', 'pr-review', 'artifact-template-1', 'github-diff'})
        self.assertEqual([p['id'] for p in templates['pr-review']['pages']], ['self', 'teammate'])
        self.assertEqual(templates['pr-review']['comments'], 'items')
        # One PR review template: Issue + Fix on your own PR, review comments on someone else's.
        _, _, own = self.request('/pages/pr-review/self.html')
        _, _, other = self.request('/pages/pr-review/teammate.html')
        self.assertIn(b'"own": true', own)
        self.assertIn(b'"own": false', other)
        for page in (own, other):
            self.assertIn(b'data-doc="pr-review--', page)
            self.assertNotIn(b'id="selbar"', page)  # no bulk selection bar
            self.assertIn(b'data-copy="item"', page)
        # Redirects to the original page at its own URL, with the comments-only panel.
        _, headers, document = self.request('/content/artifact-template-1/sample')
        self.assertIn("frame-ancestors 'none'", headers['Content-Security-Policy'])
        self.assertIn(b'<body data-doc="artifact-template-1--sample" data-group="Samples" data-comments-only', document)
        self.assertIn(b'Work Breakdown', document)
        with self.assertRaises(HTTPError) as result:
            self.request('/content/confluence-doc/interactive-artifacts-design')
        self.assertEqual(result.exception.code, 404)

    def test_custom_pack_is_detected_without_app_changes(self):
        pack = self.root / 'templates' / 'test-notes'
        pack.mkdir(parents=True)
        (pack / 'template.json').write_text(json.dumps({'name': 'Test notes', 'version': 1, 'pages': [{'id': 'demo', 'title': 'Note', 'file': 'demo.html'}]}), encoding='utf-8')
        (pack / 'demo.html').write_text('<h1>Custom template content</h1>', encoding='utf-8')
        self.assertIn(b'Test notes', self.request('/api/catalog')[2])
        _, headers, content = self.request('/content/test-notes/demo')
        self.assertIn(b'Custom template content', content)
        self.assertNotIn('allow-scripts', headers['Content-Security-Policy'])
        # Defaults: the overlay page list, and the comments panel commenting on selected text.
        self.assertIn(b'data-doc="test-notes--demo" data-group="Test notes" data-comments-only>', content)
        self.assertNotIn(b'data-item-comments', content)
        self.assertIn(b'<div id="content">\n<h1>Custom template content</h1>', content)
        self.assertIn(b'<script src="/template-nav.js" data-template="test-notes" data-page="demo" defer>', content)
        self.assertEqual(json.loads(self.request('/api/comments?doc=test-notes--demo')[2]), [])
        # Its comment group shows as a chip in the panel header (click copies it), as on Confluence pages.
        self.assertIn(b'<h5>Comments</h5><div class="cf-meta am-group-slot" id="cf-meta"></div>', content)
        self.assertNotIn(b'am-group-slot', self.request('/pages/pr-review/self.html')[2])  # has its own header

    def test_pages_made_from_a_bundled_template_join_it(self):
        """A workspace folder named after a bundled template adds pages to it: /pages/<template>/<page>.html."""
        folder = self.root / 'templates' / 'confluence-doc'
        folder.mkdir(parents=True)
        sample = (Path(__file__).parents[1] / 'artifact_manager/templates/confluence-doc/sample.html').read_text(encoding='utf-8')
        (folder / 'checkout-retries.html').write_text(sample.replace('data-doc="sample"', 'data-doc="x"'), encoding='utf-8')
        (folder / 'template.json').write_text(json.dumps({'pages': [
            {'id': 'checkout-retries', 'title': 'Checkout retries', 'file': 'checkout-retries.html'}]}), encoding='utf-8')
        catalog = json.loads(self.request('/api/catalog')[2])
        confluence, = [t for t in catalog['templates'] if t['id'] == 'confluence-doc']
        self.assertEqual(([p['id'] for p in confluence['pages']], confluence['name'], confluence['sidebar']),
                         (['sample', 'checkout-retries'], 'Confluence doc', 'own'))
        self.assertNotIn('checkout-retries', [t['id'] for t in catalog['templates']])
        _, _, page = self.request('/pages/confluence-doc/checkout-retries.html')
        self.assertIn(b'data-doc="confluence-doc--checkout-retries"', page)
        pages = {p['doc']: p for p in json.loads(self.request('/api/pages')[2])}
        self.assertEqual(pages['confluence-doc--checkout-retries']['kind'], 'doc')  # listed in the Confluence sidebar
        # The sample keeps working, at the same kind of address; its earlier one redirects there.
        self.assertEqual(self.request('/pages/confluence-doc/sample.html')[0], 200)
        with urlopen(self.url + '/confluence-docs/sample.html', timeout=3) as response:
            self.assertEqual(response.url, self.url + '/pages/confluence-doc/sample.html')
        # A page id the template already has is refused, and the template is left as it was.
        (folder / 'template.json').write_text(json.dumps({'pages': [
            {'id': 'sample', 'title': 'Again', 'file': 'checkout-retries.html'}]}), encoding='utf-8')
        catalog = json.loads(self.request('/api/catalog')[2])
        self.assertIn('already used', catalog['warnings'][0]['error'])
        confluence, = [t for t in catalog['templates'] if t['id'] == 'confluence-doc']
        self.assertEqual([p['title'] for p in confluence['pages']], ['Sample page'])

    def test_templates_are_read_again_only_when_they_change(self):
        folder = self.root / 'templates' / 'notes'
        folder.mkdir(parents=True)

        def write(pages, group='Alpha'):
            for page in pages:
                (folder / f'{page}.html').write_text(f'<body data-group="{group}"><p>{page}</p></body>', encoding='utf-8')
            (folder / 'template.json').write_text(json.dumps({'name': 'Notes', 'version': 1, 'pages': [
                {'id': page, 'title': page.title(), 'file': f'{page}.html'} for page in pages]}), encoding='utf-8')

        def notes():
            return {p['title']: p['group'] for p in self.call('/api/pages') if p['doc'].startswith('notes--')}

        names = [f'page-{i}' for i in range(40)]
        write(names)
        with patch.object(Catalog, '_load_pages', side_effect=Catalog._load_pages) as load:
            self.assertEqual(len(notes()), 40)
            self.assertEqual(load.call_count, 5)  # each template folder once, however many pages it has
            for path in ('/api/pages', '/api/comments', '/api/leases', '/pages/notes/page-1.html', '/api/catalog'):
                self.request(path)
            self.assertEqual(load.call_count, 5)
        # Every change shows on the next request: a page's group (same file size), a new page, a removed one.
        write(names, group='Bravo')
        self.assertEqual(set(notes().values()), {'Bravo'})
        (folder / 'page-3.html').write_text('<body data-group="Gamma"></body>', encoding='utf-8')
        self.assertEqual(notes()['Page-3'], 'Gamma')
        write([*names, 'extra'])
        self.assertIn('Extra', notes())
        (folder / 'page-7.html').unlink()
        self.assertEqual(notes(), {})
        self.assertIn('missing', self.call('/api/catalog')['warnings'][0]['error'])
        write(names[:2])
        self.assertEqual(list(notes()), ['Page-0', 'Page-1'])
        # A folder whose state can't be told is read every time, never served from an old result.
        with patch('artifact_manager.catalog.os.scandir', side_effect=PermissionError):
            self.catalog.discover()
            (folder / 'page-0.html').write_text('<body data-group="Delta"></body>', encoding='utf-8')
            self.assertEqual(notes()['Page-0'], 'Delta')
        for file in folder.iterdir():
            file.unlink()
        folder.rmdir()
        self.assertEqual((notes(), self.call('/api/catalog')['warnings']), ({}, []))

    def test_template_options(self):
        pack = self.root / 'templates' / 'checklist'
        pack.mkdir(parents=True)
        manifest = {'name': 'Checklist', 'version': 1, 'sidebar': 'own', 'comments': 'items',
                    'pages': [{'id': 'demo', 'title': 'Demo', 'file': 'demo.html'}]}
        (pack / 'template.json').write_text(json.dumps(manifest), encoding='utf-8')
        (pack / 'demo.html').write_text('<html><body class="x"><p>Item</p></body></html>', encoding='utf-8')
        _, _, content = self.request('/pages/checklist/demo.html')
        self.assertIn(b'<body class="x" data-doc="checklist--demo" data-group="Checklist" data-comments-only data-item-comments>', content)
        self.assertNotIn(b'template-nav.js', content)  # the template brings its own page sidebar
        # Pages that already include the viewer are served unchanged apart from the page list.
        _, _, sample = self.request('/pages/pr-review/self.html')
        self.assertEqual(sample.count(b'/confluence.js'), 1)
        self.assertNotIn(b'@layer am-viewer', sample)
        # A page copied from another template keeps its own comments: the server sets its data-doc.
        copy = self.root / 'templates' / 'reviews'
        copy.mkdir()
        (copy / 'template.json').write_text(json.dumps({'name': 'Reviews', 'version': 1, 'comments': 'items',
                                                        'pages': [{'id': 'pr-7', 'title': 'PR 7', 'file': 'pr-7.html'}]}))
        (copy / 'pr-7.html').write_bytes((Path(__file__).resolve().parents[1] / 'artifact_manager/templates/pr-review/self.html').read_bytes())
        _, _, copied = self.request('/pages/reviews/pr-7.html')
        self.assertIn(b' data-doc="reviews--pr-7" ', copied)
        self.assertNotIn(b'pr-review--self', copied)
        self.call('/api/comments', 'POST', {'doc': 'reviews--pr-7', 'body': 'Make the change.', 'item': 'c1'})
        self.assertEqual(self.call('/api/comments?doc=pr-review--self'), [])
        _, _, confluence = self.request('/pages/confluence-doc/sample.html')
        self.assertNotIn(b'template-nav.js', confluence)
        # An invalid option is reported, not served.
        (pack / 'template.json').write_text(json.dumps({**manifest, 'sidebar': 'left'}), encoding='utf-8')
        warnings = json.loads(self.request('/api/catalog')[2])['warnings']
        self.assertEqual(warnings[0]['template'], 'checklist')
        self.assertIn('sidebar must be one of', warnings[0]['error'])

    def call(self, *args, **headers):
        return json.loads(self.request(*args, **headers)[2])

    def test_comments_are_scoped_persistent_and_threaded(self):
        doc, other = 'sample', 'artifact-template-1--sample'
        root = self.call('/api/comments', 'POST', {'doc': doc, 'author': 'Reviewer', 'body': 'Clarify this.', 'quote': 'Heading'})
        self.assertEqual((root['doc'], root['quote'], root['replies']), (doc, 'Heading', []))
        thread = self.call(f"/api/comments/{root['id']}/replies", 'POST', {'author': 'Reviewer', 'body': 'Follow-up'})
        reply = thread['replies'][0]
        thread = self.call(f"/api/comments/{root['id']}/replies", 'POST', {'body': 'Nested', 'parent_id': reply['id']})
        self.assertEqual(thread['replies'][1]['parent_id'], reply['id'])
        self.call(f"/api/comments/{root['id']}", 'PATCH', {'resolved': True})
        self.assertEqual(len(Comments(self.root / 'review.sqlite3').list('confluence-doc/sample')), 3)
        self.assertEqual(self.call('/api/comments?doc=' + other), [])
        self.assertTrue(self.call('/api/comments?doc=' + doc)[0]['resolved'])
        # A reply can only nest under a reply in the same thread.
        elsewhere = self.call('/api/comments', 'POST', {'doc': other, 'body': 'Other page'})
        with self.assertRaises(HTTPError) as result:
            self.request(f"/api/comments/{elsewhere['id']}/replies", 'POST', {'body': 'Wrong thread', 'parent_id': reply['id']})
        self.assertEqual(result.exception.code, 400)
        with self.assertRaises(HTTPError) as result:
            self.request('/api/comments', 'POST', {'doc': 'no-such-page', 'body': 'Lost'})
        self.assertEqual(result.exception.code, 404)

    def test_inline_start(self):
        doc = 'artifact-template-1--sample'
        for start in (None, 0, 37):
            record = self.call('/api/comments', 'POST', {'doc': doc, 'body': 'note', 'quote': 'text', 'start': start})
            self.assertEqual(record['start'], start)
        self.assertEqual([r['start'] for r in self.call('/api/comments?doc=' + doc)], [None, 0, 37])
        for invalid in (-1, True, 1.5, '2', 2**63):
            with self.subTest(invalid=invalid), self.assertRaises(HTTPError) as error:
                self.request('/api/comments', 'POST', {'doc': doc, 'body': 'note', 'quote': 'text', 'start': invalid})
            self.assertEqual(error.exception.code, 400)

    def test_old_comments_migrate(self):
        path = self.root / 'legacy.db'
        db = sqlite3.connect(path)
        with db:
            db.execute('CREATE TABLE comments(id TEXT PRIMARY KEY, page TEXT, parent TEXT, author TEXT, body TEXT, quote TEXT, item TEXT, created TEXT, resolved INTEGER DEFAULT 0)')
            db.execute("INSERT INTO comments(id,page,body) VALUES('old','p','saved')")
            db.execute("INSERT INTO comments(id,page,author,body) VALUES('reply','p','Claude','from the agent')")
        db.close()
        record, reply = Comments(path).list('p')
        self.assertEqual(record['body'], 'saved')
        self.assertIsNone(record['start'])
        # Before messages recorded whether an agent wrote them, only the name could tell.
        self.assertEqual((record['agent'], reply['agent']), (False, True))

    def test_delete_thread(self):
        doc, other = 'artifact-template-1--sample', 'sample'

        def add(page):
            return self.call('/api/comments', 'POST', {'doc': page, 'body': 'note'})['id']

        root = add(doc)
        reply = self.call(f'/api/comments/{root}/replies', 'POST', {'body': 'reply'})['replies'][0]['id']
        self.call(f'/api/comments/{root}/replies', 'POST', {'body': 'nested', 'parent_id': reply})
        keep, elsewhere = add(doc), add(other)
        with self.assertRaises(HTTPError) as error:
            self.request(f'/api/comments/{reply}', 'DELETE')  # only whole threads are deleted
        self.assertEqual(error.exception.code, 404)
        self.call(f'/api/comments/{root}', 'DELETE')
        self.assertEqual([c['id'] for c in self.call('/api/comments?doc=' + doc)], [keep])
        self.assertEqual([c['id'] for c in self.call('/api/comments?doc=' + other)], [elsewhere])
        self.assertEqual(Comments(self.root / 'review.sqlite3').list('artifact-template-1/sample')[0]['id'], keep)

    def test_validation_and_browser_origin(self):
        with self.assertRaises(HTTPError) as result:
            self.request('/api/comments', 'POST', {'doc': 'sample', 'body': '   '})
        self.assertEqual(result.exception.code, 400)
        with self.assertRaises(HTTPError) as result:
            self.request('/api/comments', 'POST', {'doc': 'sample', 'body': 'External'}, Origin='https://elsewhere.example')
        self.assertEqual(result.exception.code, 403)

    def test_agent_protocol_matches_original_scripts(self):
        """The original watch_comments.py / comment.py calls: agent replies, flags and leases."""
        call = self.call
        root = call('/api/comments', 'POST', {'doc': 'artifact-template-1--sample', 'body': 'PING', 'author': 'Reviewer'})
        self.assertIsNotNone(root['working_at'])
        thread = call(f"/api/comments/{root['id']}/replies", 'POST', {'body': 'Pong', 'author': 'OpenAI', 'agent': True})
        self.assertIs(thread['replies'][0]['agent'], True)
        self.assertIsNone(thread['working_at'])
        self.assertIs(call(f"/api/comments/{root['id']}", 'PATCH', {'addressed': True})['addressed'], True)
        working = call(f"/api/comments/{root['id']}", 'PATCH', {'working': True, 'working_author': 'OpenAI'})
        self.assertEqual(working['working_author'], 'OpenAI')
        self.assertEqual([c['id'] for c in call('/api/comments')], [root['id']])

        lease = {'group': 'Samples', 'session': 'a'}
        self.assertEqual(call('/api/leases', 'POST', lease)['session'], 'a')
        with self.assertRaises(HTTPError) as held:
            self.request('/api/leases', 'POST', {'group': 'Samples', 'session': 'b'})
        self.assertEqual(held.exception.code, 409)
        self.assertEqual(call('/api/leases')['Samples']['session'], 'a')
        call('/api/leases?group=Samples&session=a', 'DELETE')
        self.assertEqual(call('/api/leases'), {})


if __name__ == '__main__':
    unittest.main()
