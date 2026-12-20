import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

from artifact_manager.comments.original_comments import handle
from artifact_manager.comments.storage import Comments


class ReactionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'comments.db'
        self.store = Comments(self.path)
        self.pages = Mock()
        self.pages.doc_keys.return_value = {'a': 'pack/a', 'b': 'pack/b'}
        comment = dict(body='text', author='Writer', parent=None, quote=None, item=None)
        self.root = self.store.add('pack/a', comment)['id']
        self.reply = self.store.add('pack/a', dict(comment, parent=self.root))['id']
        self.data = dict(doc='a', id=self.root, emoji='👍', author='Ann')

    def call(self, data=None, query=None, status=200):
        handler = Mock()
        handler._payload.return_value = data
        self.assertTrue(handle(handler, 'GET' if data is None else 'POST', '/api/reactions',
                               query or {}, self.store, self.pages, None))
        actual, body = handler._json.call_args.args
        self.assertEqual(actual, status, body)
        return body

    def test_toggle_persist_and_delete_thread(self):
        self.assertEqual(self.call(query={'doc': ['a']}), {})
        self.assertEqual(self.call(self.data), {self.root: {'👍': ['Ann']}})
        self.call(dict(self.data, author='Bo'))
        self.call(dict(self.data, emoji='❤️'))
        self.call(dict(self.data, id=self.reply, emoji='👀'))
        self.assertEqual(self.call(dict(self.data, emoji='🎉')),
                         {self.root: {'👍': ['Ann', 'Bo'], '❤️': ['Ann'], '🎉': ['Ann']},
                          self.reply: {'👀': ['Ann']}})
        self.call(dict(self.data, emoji='🎉'))
        expected = {self.root: {'👍': ['Bo'], '❤️': ['Ann']}, self.reply: {'👀': ['Ann']}}
        self.assertEqual(self.call(self.data), expected)
        self.store = Comments(self.path)
        self.assertEqual(self.call(query={'doc': ['a']}), expected)
        self.assertEqual(self.call(query={'doc': ['b']}), {})
        self.store.delete('pack/a', self.root)
        self.assertEqual(self.call(query={'doc': ['a']}), {})
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM reactions').fetchone()[0], 0)

    def test_validation_and_page_ownership(self):
        self.call(status=400)
        self.call(query={'doc': ['unknown']}, status=404)
        for key in self.data:
            with self.subTest(missing=key):
                self.call({k: v for k, v in self.data.items() if k != key}, status=400)
        for key, value in [('doc', []), ('id', 'bad'), ('emoji', '❤'), ('emoji', []),
                           ('author', '  '), ('author', 2), ('author', 'x' * 81)]:
            with self.subTest(key=key, value=value):
                self.call(dict(self.data, **{key: value}), status=400)
        self.call(dict(self.data, doc='b'), status=404)
        self.call(dict(self.data, id='0' * 32), status=404)
        self.assertEqual(self.call(query={'doc': ['a']}), {})
