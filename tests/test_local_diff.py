from http.client import HTTPConnection
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from artifact_manager import server
from artifact_manager.diff import local_diff


class LocalDiffTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'repo'
        self.root.mkdir()
        self.git('init', '-q', '-b', 'topic')
        self.git('config', 'user.email', 'test@example.invalid')
        self.git('config', 'user.name', 'Test')
        self.git('config', 'core.autocrlf', 'false')

    def git(self, *args):
        subprocess.run(['git', *args], cwd=self.root, check=True, capture_output=True)

    def put(self, path, data):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    def files(self):
        data = local_diff.snapshot(self.root)
        self.assertEqual(data['branch'], 'topic')
        self.assertFalse(data['truncated'])
        return {f['path']: f for f in data['files']}

    def test_unborn_and_privacy(self):
        self.assertEqual(self.files(), {})
        self.put('staged', b'staged\n')
        self.git('add', 'staged')
        self.put('.gitignore', b'secret*\n')
        self.put('secret.txt', b'hidden')
        self.put('research/private', b'hidden')
        self.put('new file', b'untracked\n')
        files = self.files()
        self.assertEqual(set(files), {'staged', '.gitignore', 'new file'})
        self.assertIn('+untracked', files['new file']['patch'])
        self.assertEqual(files['staged']['status'], 'added')

    def test_net_changes_and_read_only(self):
        for name in ['both', 'gone', 'before']:
            self.put(name, name.encode() + b'\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'base')
        self.put('both', b'intermediate\n')
        self.git('add', 'both')
        self.put('both', b'final\n')
        self.git('mv', 'before', 'after')
        (self.root / 'gone').unlink()
        self.put('image', b'\0\x01xyz')
        self.git('config', 'diff.external', 'exit 1')
        index = self.root / '.git/index'
        before = index.read_bytes(), index.stat().st_mtime_ns
        files = self.files()
        self.assertEqual(before, (index.read_bytes(), index.stat().st_mtime_ns))
        self.assertEqual(files['after']['oldPath'], 'before')
        self.assertEqual(files['after']['status'], 'renamed')
        self.assertEqual(files['gone']['status'], 'deleted')
        self.assertTrue(files['image']['binary'])
        self.assertIn('-both', files['both']['patch'])
        self.assertIn('+final', files['both']['patch'])
        self.assertNotIn('intermediate', files['both']['patch'])

    def test_configured_drivers_are_not_run(self):
        self.put('example.txt', b'initial\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'base')
        self.put('.gitattributes', b'*.txt diff=custom filter=custom\n')
        self.git('config', 'diff.custom.textconv', 'touch DRIVER_RAN; cat')
        self.git('config', 'filter.custom.clean', 'touch DRIVER_RAN; cat')
        self.git('config', 'filter.custom.required', 'true')
        self.put('example.txt', b'changed\n')
        self.assertIn('+changed', self.files()['example.txt']['patch'])
        self.assertFalse((self.root / 'DRIVER_RAN').exists())

    def test_symlink_does_not_expose_target(self):
        outside = self.root.parent / 'private'
        outside.write_text('not for display')
        try:
            os.symlink(outside, self.root / 'link')
        except OSError:
            self.skipTest('symlinks unavailable')
        self.assertNotIn('not for display', str(self.files()))

    def test_full_context_and_repo_key(self):
        original = b''.join(b'line %d\n' % i for i in range(100))
        self.put('tracked', original)
        self.git('add', 'tracked')
        self.git('commit', '-qm', 'base')
        self.put('tracked', original.replace(b'line 50', b'changed'))
        compact = local_diff.snapshot(self.root)
        full = local_diff.snapshot(self.root, full_context=True)
        self.assertFalse(full['truncated'])
        for line in (' line 0\n', ' line 99\n'):
            self.assertNotIn(line, compact['files'][0]['patch'])
            self.assertIn(line, full['files'][0]['patch'])
        key = compact['repoKey']
        self.assertRegex(key, r'^[0-9a-f]{64}$')
        self.assertEqual(full['repoKey'], key)
        with patch.object(local_diff, '_TOTAL_BYTES', 128):
            clipped = local_diff.snapshot(self.root, full_context=True)
        self.assertTrue(clipped['truncated'])
        self.assertTrue(clipped['files'][0]['truncated'])
        self.assertLessEqual(len(clipped['files'][0]['patch']), 128)
        other = self.root.parent / 'other'
        self.git('init', '-q', str(other))
        self.assertNotEqual(local_diff.snapshot(other)['repoKey'], key)

    def test_context_query(self):
        httpd = server.make_server(0, None, None, repo=self.root)
        self.addCleanup(httpd.server_close)
        thread = threading.Thread(target=httpd.serve_forever)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(httpd.shutdown)
        conn = HTTPConnection('127.0.0.1', httpd.server_port, timeout=5)
        self.addCleanup(conn.close)
        with patch.object(local_diff, 'snapshot', return_value={'branch': 'topic'}) as snapshot:
            for suffix, full in [('', False), ('?context=full', True)]:
                conn.request('GET', '/api/local-diff' + suffix)
                response = conn.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual(json.load(response)['branch'], 'topic')
                snapshot.assert_called_with(str(self.root.resolve()), full, only=None)
            snapshot.reset_mock()
            for query, headers in [('path=x', {}), ('context=full&path=x', {}),
                                   ('context=', {}), ('context=other', {}),
                                   ('context=full&context=full', {}), ('target=local&target=local', {}),
                                   ('file=a', {}), ('context=full&file=a&file=b', {}),
                                   ('context=full', {'Sec-Fetch-Site': 'cross-site'})]:
                with self.subTest(query=query, headers=headers):
                    conn.request('GET', '/api/local-diff?' + query, headers=headers)
                    response = conn.getresponse()
                    self.assertEqual(response.status, 403)
                    response.read()
            snapshot.assert_not_called()
            conn.request('GET', '/api/local-diff?context=full&file=app.py')
            response = conn.getresponse()
            self.assertEqual(response.status, 200)
            response.read()
            snapshot.assert_called_with(str(self.root.resolve()), True, only='app.py')
            snapshot.reset_mock()
            conn.request('GET', '/api/local-diff?target=../elsewhere')
            response = conn.getresponse()
            self.assertEqual(response.status, 404)
            response.read()
            snapshot.assert_not_called()

    def test_targets(self):
        self.git('checkout', '-qb', 'main')
        self.put('app.py', b'one\ntwo\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'base')
        self.git('branch', 'feature/retry')
        self.git('branch', 'parked')
        other = self.root.parent / 'retry-tree'
        self.git('worktree', 'add', '-q', str(other), 'feature/retry')
        (other / 'retry.py').write_bytes(b'tries = 3\n')
        subprocess.run(['git', 'add', '.'], cwd=other, check=True, capture_output=True)
        subprocess.run(['git', 'commit', '-qm', 'retry'], cwd=other, check=True, capture_output=True)
        (other / 'app.py').write_bytes(b'one\nTWO\n')  # uncommitted, in the worktree only
        self.git('checkout', '-q', '-b', 'parked-work', 'parked')
        self.put('parked.txt', b'parked\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'parked')
        self.git('checkout', '-q', 'main')
        self.put('app.py', b'ONE\ntwo\n')  # uncommitted, in the main checkout

        listed = local_diff.targets(self.root)
        self.assertEqual(listed['base'], 'main')
        by_id = {t['id']: t for t in listed['targets']}
        self.assertEqual(by_id['local']['changes'], 1)
        self.assertTrue(by_id['local']['current'])
        self.assertEqual(by_id['wt.retry-tree']['branch'], 'feature/retry')
        self.assertEqual(by_id['br.feature~retry']['commits'], 1)
        self.assertEqual(by_id['br.parked-work']['commits'], 1)

        def paths(target):
            return sorted(f['path'] for f in local_diff.snapshot_target(self.root, target)['files'])
        self.assertEqual(paths('local'), ['app.py'])
        self.assertEqual(paths('wt.retry-tree'), ['app.py'])
        # Checked out: committed work plus that worktree's uncommitted changes, against the fork point.
        branch = local_diff.snapshot_target(self.root, 'br.feature~retry')
        self.assertEqual(branch['branch'], 'feature/retry')
        self.assertEqual(sorted(f['path'] for f in branch['files']), ['app.py', 'retry.py'])
        self.assertEqual([c['subject'] for c in branch['commits']], ['retry'])
        self.assertEqual(len(branch['commits'][0]['sha']), 40)
        self.assertIn('+TWO', next(f for f in branch['files'] if f['path'] == 'app.py')['patch'])
        # Not checked out anywhere: commits only, and the main checkout's edits stay out of it.
        self.assertEqual(paths('br.parked-work'), ['parked.txt'])
        self.assertNotIn('path', branch['target'])
        for bad in ['../x', 'br.nope', 'wt.', '']:
            with self.assertRaises(LookupError):
                local_diff.snapshot_target(self.root, bad)

    def test_one_file_with_full_context(self):
        self.put('big.txt', b''.join(b'line %d\n' % n for n in range(20000)))
        self.put('other.txt', b'x\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'base')
        self.put('big.txt', (self.root / 'big.txt').read_bytes().replace(b'line 10000\n', b'changed\n'))
        self.put('other.txt', b'y\n')
        whole = local_diff.snapshot(self.root, full_context=True)
        self.assertTrue(next(f for f in whole['files'] if f['path'] == 'big.txt')['truncated'])
        one = local_diff.snapshot(self.root, full_context=True, only='big.txt')
        self.assertEqual([f['path'] for f in one['files']], ['big.txt'])
        self.assertFalse(one['files'][0]['truncated'])
        self.assertIn(' line 19999', one['files'][0]['patch'])
        self.assertEqual(local_diff.snapshot(self.root, full_context=True, only='../etc/passwd')['files'], [])

    def test_base_is_the_remote_main(self):
        self.git('checkout', '-qb', 'main')
        self.put('a.txt', b'one\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'pushed')
        remote = self.root.parent / 'remote.git'
        subprocess.run(['git', 'init', '-q', '--bare', str(remote)], check=True, capture_output=True)
        self.git('remote', 'add', 'origin', str(remote))
        self.git('push', '-q', 'origin', 'main')
        self.put('a.txt', b'two\n')
        self.git('commit', '-qam', 'not pushed yet')
        listed = local_diff.targets(self.root)
        self.assertEqual(listed['base'], 'origin/main')
        main = next(t for t in listed['targets'] if t['id'] == 'br.main')
        self.assertEqual(main['commits'], 1)
        view = local_diff.snapshot_target(self.root, 'br.main')
        self.assertEqual([c['subject'] for c in view['commits']], ['not pushed yet'])
        self.assertIn('+two', view['files'][0]['patch'])

    def test_limits(self):
        self.put('large', b'1234567890\n' * 2000)
        with patch.object(local_diff, '_PATCH_BYTES', 512):
            data = local_diff.snapshot(self.root)
        self.assertTrue(data['truncated'])
        self.assertTrue(data['files'][0]['truncated'])
        self.assertLessEqual(len(data['files'][0]['patch']), 512)
        with patch.object(local_diff, '_SECONDS', 0):
            self.assertTrue(local_diff.snapshot(self.root)['truncated'])
