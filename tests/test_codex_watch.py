import unittest
from unittest.mock import Mock

from artifact_manager.agent.codex_watch import CodexWatch


class CodexWatchTests(unittest.TestCase):
    def test_idle_delivery_is_scoped_and_retried_without_duplicates(self):
        watch = CodexWatch("existing-thread", 8878)
        watch.request = Mock(side_effect=["busy", "delivered", "delivered"])
        root = {"id": "root", "doc": "page", "body": "Question", "replies": [
            {"id": "answer", "agent": True, "parent_id": None},
            {"id": "first", "body": "Follow-up"},
            {"id": "second", "body": "Another follow-up"},
        ]}
        threads = [dict(root, doc="other"), dict(root, resolved=True), root]
        for _ in range(4):
            watch.deliver(threads, {"page"})

        requests = [call.args[0] for call in watch.request.call_args_list]
        self.assertEqual(len(requests), 3)
        self.assertEqual(requests[0], requests[1])
        self.assertIn("--to-comment first", requests[1])
        self.assertIn("--to-comment second", requests[2])
        self.assertIn("--port 8878", requests[0])
        self.assertNotIn("Question", requests[0])
