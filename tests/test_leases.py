"""Who answers comments: one session per artifact, any number of artifacts per session."""
import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from artifact_manager.catalog import Catalog
from artifact_manager.server import make_server
from artifact_manager.comments.storage import Comments
from artifact_manager.viewer import diff_group


class LeaseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.server = make_server(0, Catalog(root / 'templates'), Comments(root / 'comments.db'), repo=root)
        self.server.RequestHandlerClass.log_message = lambda *a: None
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f'http://127.0.0.1:{self.server.server_port}'

    def call(self, path, body=None, method=None, headers=None):
        request = Request(self.base + path, data=None if body is None else json.dumps(body).encode(),
                          method=method or ('POST' if body is not None else 'GET'),
                          headers={'Content-Type': 'application/json', **(headers or {})})
        try:
            with urlopen(request) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            return error.code, json.load(error)

    def claim(self, session, *docs, **flags):
        return self.call('/api/leases', {'session': session, 'docs': list(docs), 'agent_author': 'Claude', **flags})

    def test_one_session_per_artifact(self):
        self.assertEqual(self.claim('a', 'sample', 'pr-review--self')[0], 200)
        # Another session asking for a held artifact is refused and gets nothing, not even the free one.
        status, result = self.claim('b', 'pr-review--teammate', 'pr-review--self')
        self.assertEqual((status, list(result['held']), result['held_by']), (409, ['pr-review--self'], 'a'))
        leases = self.call('/api/leases')[1]
        self.assertNotIn('pr-review--teammate', leases)
        # It can watch others, as many as it likes; the holder renewing changes nothing.
        self.assertEqual(self.claim('b', 'pr-review--teammate', 'github-diff--local@br.main')[1]['granted'],
                         ['pr-review--teammate', 'github-diff--local@br.main'])
        self.assertEqual(self.claim('a', 'sample', 'pr-review--self')[0], 200)
        # A renewal (partial) gets what is free and is told what isn't.
        status, result = self.claim('a', 'sample', 'pr-review--teammate', partial=True)
        self.assertEqual((status, result['granted'], list(result['held'])), (200, ['sample'], ['pr-review--teammate']))
        # Taking over moves the artifact and says from whom.
        status, result = self.claim('b', 'sample', take_over=True)
        self.assertEqual(result['previous'], {'sample': 'a'})
        leases = self.call('/api/leases')[1]
        self.assertEqual((leases['sample']['session'], leases['pr-review--self']['session']), ('b', 'a'))
        # Releasing frees only that session's artifacts.
        self.call('/api/leases?session=b', method='DELETE')
        self.assertEqual({d for d in self.call('/api/leases')[1] if '--' in d}, {'pr-review--self'})
        self.assertEqual(self.call('/api/leases', {'session': 'c', 'docs': []})[0], 400)

    def test_pages_asking_by_group(self):
        # The original API's group still works: every page of it.
        self.assertEqual(self.call('/api/leases', {'session': 'a', 'group': 'Samples'})[1]['granted'],
                         ['artifact-template-1--sample', 'sample', 'pr-review--self', 'pr-review--teammate'])
        self.call('/api/leases?session=a&doc=sample', method='DELETE')
        # Not every page of the group is watched now, but a page asking by its group gets its own lease.
        self.assertNotIn('Samples', self.call('/api/leases')[1])
        own = self.call('/api/leases', headers={'Referer': self.base + '/pages/pr-review/self.html'})[1]
        self.assertEqual(own['Samples']['session'], 'a')
        other = self.call('/api/leases', headers={'Referer': self.base + '/sample.html'})[1]
        self.assertNotIn('Samples', other)

    def test_each_repository_has_its_own_diff_group(self):
        self.assertEqual(diff_group('GitHub diff', 'br.feature'), 'GitHub diff')
        self.assertEqual(diff_group('GitHub diff', 'wt.checkout'), 'GitHub diff')
        self.assertEqual(diff_group('GitHub diff', 'shop.br.feature'), 'GitHub diff · shop')


if __name__ == '__main__':
    unittest.main()
