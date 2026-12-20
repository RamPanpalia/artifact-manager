"""The agent commands (artifact-manager watch / comment) against a running server, as separate processes."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import unittest
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from artifact_manager.catalog import Catalog
from artifact_manager.server import make_server
from artifact_manager.comments.storage import Comments


class AgentCommandTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.server = make_server(0, Catalog(Path(tmp.name) / 'templates'), Comments(Path(tmp.name) / 'c.db'))
        self.server.RequestHandlerClass.log_message = lambda *args: None
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.port = str(self.server.server_port)
        self.env = {**os.environ, 'PYTHONPATH': str(ROOT), 'ARTIFACT_MANAGER_AGENT': 'Claude'}

    def api(self, path, method='GET', data=None):
        body = None if data is None else json.dumps(data).encode()
        request = Request(f'http://127.0.0.1:{self.port}{path}', data=body, method=method,
                          headers={'Content-Type': 'application/json'})
        with urlopen(request, timeout=3) as response:
            return json.load(response)

    def cli(self, *args):
        result = subprocess.run([sys.executable, '-m', 'artifact_manager', *args], capture_output=True, text=True,
                                env=self.env, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def watcher(self, *args):
        args = args if '--doc' in args else ('--group', 'Samples', *args)
        process = subprocess.Popen([sys.executable, '-u', '-m', 'artifact_manager', 'watch',
                                    '--port', self.port, *args], stdout=subprocess.PIPE, text=True, env=self.env)
        lines = queue.Queue()
        threading.Thread(target=lambda: [lines.put(line.rstrip('\n')) for line in process.stdout], daemon=True).start()
        self.addCleanup(lambda: (process.kill(), process.wait(), process.stdout.close()))
        return process, lines

    def test_describe_a_diff_view(self):
        doc = 'github-diff--local@br.feature~retry'
        self.assertEqual(self.api('/api/description?doc=' + doc), {})
        out = self.cli('comment', '--port', self.port, 'describe', doc, '--title', 'Retry charges', '--body', 'Adds **retries**.')
        self.assertIn('Retry charges', out)
        saved = self.api('/api/description?doc=' + doc)
        self.assertEqual((saved['title'], saved['body'], saved['author']), ('Retry charges', 'Adds **retries**.', 'Claude'))
        # The page edits it the same way; each view has its own.
        self.api('/api/description', 'POST', {'doc': doc, 'title': 'Retry payment charges', 'body': '', 'author': 'Alex'})
        self.assertEqual(self.api('/api/description?doc=' + doc)['title'], 'Retry payment charges')
        self.assertEqual(self.api('/api/description?doc=github-diff--local'), {})
        for bad in ({'doc': doc, 'title': ' ', 'body': '', 'author': 'A'}, {'doc': 'no-such-page', 'title': 'T', 'body': '', 'author': 'A'}):
            with self.assertRaises(Exception):
                self.api('/api/description', 'POST', bad)

    def test_watch_and_answer(self):
        old = self.api('/api/comments', 'POST', {'doc': 'sample', 'body': 'Waiting from before', 'quote': 'Heading'})
        listed = self.cli('watch', '--list', '--port', self.port)
        self.assertIn('Samples — 4 page(s), 1 unanswered', listed)
        self.assertIn('    sample  not watched', listed)

        _, lines = self.watcher('--session', 'one')
        self.assertTrue(lines.get(timeout=10).startswith("WATCHING 4 artifact(s) as session one: "))
        self.assertEqual(lines.get(timeout=10),
                         f"UNHANDLED NEW COMMENT [sample] id={old['id']} by Reviewer on 'Heading': Waiting from before")
        new = self.api('/api/comments', 'POST', {'doc': 'pr-review--self', 'body': 'Make the change.', 'item': 'c1'})
        self.assertEqual(lines.get(timeout=10),
                         f"NEW COMMENT [pr-review--self] id={new['id']} by Reviewer on 'item c1': Make the change.")
        # The page shows which agent is answering it.
        leases = self.api('/api/leases')
        self.assertEqual(leases['pr-review--self']['agent_author'], 'Claude')
        self.assertEqual(leases['Samples']['session'], 'one')  # by group too, for pages that ask that way
        self.assertIn('    sample  watched by one', self.cli('watch', '--list', '--port', self.port))

        # One session per artifact: a second session can't watch one of them without --take-over...
        process, other = self.watcher('--doc', 'pr-review--self', '--session', 'two')
        self.assertTrue(other.get(timeout=10).startswith("ARTIFACT HELD pr-review--self is watched by session one"))
        self.assertEqual(process.wait(timeout=10), 2)
        self.assertNotIn('github-diff--local', self.api('/api/leases'))
        # ...but it can watch other artifacts, as many as it likes.
        _, third = self.watcher('--doc', 'github-diff--local', '--doc', 'github-diff--local@br.main',
                                '--session', 'three')
        self.assertEqual(third.get(timeout=10),
                         'WATCHING 2 artifact(s) as session three: github-diff--local, github-diff--local@br.main')
        leases = self.api('/api/leases')
        self.assertEqual((leases['github-diff--local']['session'], leases['sample']['session']), ('three', 'one'))

        self.assertEqual(self.cli('comment', '--port', self.port, 'reply', new['id'], 'Done: reused the key.').strip(),
                         'replies: 1')
        self.assertEqual(self.cli('comment', '--port', self.port, 'addressed', new['id']).strip(), 'addressed True')
        self.assertEqual(self.cli('comment', '--port', self.port, 'status', 'pr-review--self', 'changed', 'c1').strip(),
                         'c1=changed')
        self.assertIn('c1 changed', self.cli('comment', '--port', self.port, 'items', 'pr-review--self'))
        thread, = self.api('/api/comments?doc=pr-review--self')
        reply, = thread['replies']
        self.assertEqual((reply['author'], reply['agent'], thread['addressed'], thread['working_at']),
                         ('Claude', True, True, None))
        listed = self.cli('comment', '--port', self.port, 'list', 'pr-review--self')
        self.assertIn(f"{new['id']} [addressed] on c1 Reviewer: Make the change. (1 replies)", listed)
        self.cli('comment', '--port', self.port, 'resolve', old['id'])
        self.assertIn('[done]', self.cli('comment', '--port', self.port, 'list', 'sample'))

    def test_watch_once_and_guide(self):
        waiting = self.api('/api/comments', 'POST', {'doc': 'sample', 'body': 'Still open'})
        result = subprocess.run([sys.executable, '-m', 'artifact_manager', 'watch', '--group', 'Samples', '--session',
                                 'polling', '--once', '--port', self.port], capture_output=True, text=True,
                                env=self.env, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), [
            "WATCHING 4 artifact(s) as session polling: artifact-template-1--sample, sample, pr-review--self, "
            "pr-review--teammate",
            f"UNHANDLED NEW COMMENT [sample] id={waiting['id']} by Reviewer on '(page)': Still open"])
        self.assertEqual(self.api('/api/leases'), {})  # --once leaves the artifacts free for the next session
        guide = self.cli('guide')
        self.assertIn('# Artifact Manager: guide for coding agents', guide)
        self.assertIn('artifact-manager comment reply', guide)
        self.assertIn(str(ROOT / 'artifact_manager' / 'templates'), guide)

    def test_errors_are_reported(self):
        result = subprocess.run([sys.executable, '-m', 'artifact_manager', 'comment', '--port', self.port, 'items',
                                 'no-such-page'], capture_output=True, text=True, env=self.env, timeout=30)
        self.assertEqual(result.returncode, 1)
        self.assertIn('error 404', result.stderr)

    def test_reply_to_exact_comment_is_idempotent(self):
        thread = self.api('/api/comments', 'POST', {'doc': 'sample', 'body': 'Question'})
        path = f"/api/comments/{thread['id']}/replies"
        first = self.api(path, 'POST', {'body': 'First follow-up'})['replies'][-1]
        second = self.api(path, 'POST', {'body': 'Second follow-up'})['replies'][-1]
        command = ('comment', '--port', self.port, 'reply', thread['id'], '--author', 'Codex',
                   '--to-comment', first['id'], '--', 'Answer')
        with ThreadPoolExecutor(max_workers=2) as pool:
            requests = [pool.submit(self.cli, *command) for _ in range(2)]
            for request in requests:
                request.result()
        saved, = self.api('/api/comments?doc=sample')
        first_reply, second_reply, answer = saved['replies']
        self.assertEqual((first_reply['id'], second_reply['id']), (first['id'], second['id']))
        self.assertEqual((answer['parent_id'], answer['author'], answer['body']), (first['id'], 'Codex', 'Answer'))


if __name__ == '__main__':
    unittest.main()
