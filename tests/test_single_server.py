import contextlib
import io
from pathlib import Path
import tempfile
import threading
import unittest

from artifact_manager import __main__ as cli
from artifact_manager.catalog import Catalog
from artifact_manager.server import make_server
from artifact_manager.comments.storage import Comments


class SingleServerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.server = make_server(0, Catalog(self.work / 't'), Comments(self.work / 'c.db'), self.work)
        self.addCleanup(self.server.server_close)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.shutdown)
        self.port = self.server.server_port

    def test_port_is_not_shared(self):
        with self.assertRaises(OSError):
            make_server(self.port, Catalog(self.work / 't'), Comments(self.work / 'other.db'))

    def test_second_start_reuses_the_running_server(self):
        self.assertEqual(cli.running(self.port)['app'], 'artifact-manager')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.main(['--port', str(self.port), '--workspace', str(self.work / 'second')])
        self.assertIn('already running', out.getvalue())
        self.assertFalse((self.work / 'second').exists())


if __name__ == '__main__':
    unittest.main()
