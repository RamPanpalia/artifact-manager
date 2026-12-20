"""One server for every repository: registering repositories, their diff views, and restart."""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from artifact_manager import __main__ as cli
from artifact_manager.catalog import Catalog
from artifact_manager.diff.repos import Repos
from artifact_manager.server import make_server
from artifact_manager.comments.storage import Comments


def git(cwd, *args):
    subprocess.run(['git', '-c', 'user.name=T', '-c', 'user.email=t@example.invalid', *args], cwd=cwd, check=True,
                   capture_output=True)


def repo(path, text='one\n'):
    path.mkdir(parents=True)
    git(path, 'init', '-q', '-b', 'main')
    (path / 'a.txt').write_text(text)
    git(path, 'add', '.')
    git(path, 'commit', '-qm', 'base')
    return path


class ReposTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.shop = repo(self.work / 'shop')
        self.blog = repo(self.work / 'blog')

    def test_register_and_views(self):
        store = self.work / 'ws' / 'repos.json'
        repos = Repos(self.shop, store)
        (self.blog / 'docs').mkdir()
        self.assertEqual(repos.add(self.blog / 'docs')[:2], ('added', 'blog'))   # any folder in the checkout
        self.assertEqual(repos.add(self.blog)[0], 'listed')
        git(self.shop, 'worktree', 'add', '-q', str(self.work / 'shop-wt'), '-b', 'feature')
        status, slug, owner = repos.add(self.work / 'shop-wt')
        self.assertEqual((status, slug, owner), ('worktree', '', self.shop))
        with self.assertRaises(ValueError):
            repos.add(self.work)

        (self.blog / 'a.txt').write_text('two\n')
        listed = repos.targets()
        self.assertEqual([r['slug'] for r in listed['repos']], ['', 'blog'])
        ids = {t['id'] for t in listed['targets']}
        self.assertTrue({'local', 'wt.shop-wt', 'br.feature', 'blog.local', 'blog.br.main'} <= ids)
        blog = repos.snapshot('blog.local')
        self.assertEqual([f['path'] for f in blog['files']], ['a.txt'])
        self.assertEqual(blog['target']['id'], 'blog.local')
        self.assertEqual(repos.snapshot('local')['files'], [])
        for bad in ('blog.nope', 'nope.local', '../x'):
            with self.assertRaises(LookupError):
                repos.snapshot(bad)

        # Kept in the workspace: a restarted server still reviews it.
        self.assertEqual(Repos(self.shop, store).listing()[1]['slug'], 'blog')
        repos.remove('blog')
        self.assertEqual(len(Repos(self.shop, store).listing()), 1)
        with self.assertRaises(LookupError):
            repos.remove('')

    def test_cli_registers_with_the_running_server_and_restarts_it(self):
        workspace = self.work / 'ws'
        server = make_server(0, Catalog(workspace / 't'), Comments(workspace / 'c.db'),
                             repos=Repos(self.shop, workspace / 'repos.json'))
        server.RequestHandlerClass.log_message = lambda *a: None
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        port = server.server_port
        base = f'http://127.0.0.1:{port}'

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.main(['--port', str(port), '--repo', str(self.blog), '--workspace', str(workspace)])
        self.assertIn('Added', out.getvalue())
        targets = json.load(urlopen(base + '/api/local-diff/targets'))
        self.assertIn('blog.local', {t['id'] for t in targets['targets']})

        # Only the CLI may change the server: a page (no CLI header) can't register or shut it down.
        for path, body in (('/api/repos', {'path': str(self.work)}), ('/api/shutdown', {})):
            request = Request(base + path, data=json.dumps(body).encode(), method='POST',
                              headers={'Content-Type': 'application/json'})
            with self.assertRaises(HTTPError) as caught:
                urlopen(request)
            self.assertEqual(caught.exception.code, 404)

        # restart: the old server stops and a new one takes the same port, with the same repositories.
        cli.control(port, 'POST', '/api/shutdown')
        thread.join(10)
        self.assertFalse(thread.is_alive())
        server.server_close()
        again = make_server(port, Catalog(workspace / 't'), Comments(workspace / 'c.db'),
                            repos=Repos(self.shop, workspace / 'repos.json'))
        self.addCleanup(again.server_close)
        threading.Thread(target=again.serve_forever, daemon=True).start()
        self.addCleanup(again.shutdown)
        self.assertIn('blog.local', {t['id'] for t in json.load(urlopen(base + '/api/local-diff/targets'))['targets']})


if __name__ == '__main__':
    unittest.main()
