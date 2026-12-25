"""Search across artifacts: what text each template has, how results are matched and ordered, and the API."""
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import quote, unquote
from urllib.request import Request, urlopen

from artifact_manager import search
from artifact_manager.catalog import Catalog
from artifact_manager.comments.storage import Comments
from artifact_manager.server import make_server
from artifact_manager.viewer import Pages

TEMPLATES = Path(search.__file__).with_name('templates')


def lines(html):
    return [line for _, line in search.page_lines(html.encode())]


class PageTextTests(unittest.TestCase):
    def test_lines_follow_the_page(self):
        self.assertEqual(search.page_lines(
            b'<title>Tab</title><style>p{color:red}</style><h2>Plan <em>B</em></h2><p>Re<b>deploy</b>ment &amp; more<br>next'
            b'<ul><li>One<li>Two</ul><table><tr><td>a</td><td>b</td></tr></table><pre>x = 1\n  y = 2</pre><script>var z</script>tail'),
            [(True, 'Plan B'), (False, 'Redeployment & more'), (False, 'next'), (False, 'One'), (False, 'Two'),
             (False, 'a'), (False, 'b'), (False, 'x = 1'), (False, 'y = 2'), (False, 'tail')])

    def test_hidden_and_navigation_text_is_left_out(self):
        self.assertEqual(lines('<nav><div>Menu</div></nav><div hidden><div>Old</div><br>older</div><p>New</p>'
                               '<input hidden><p>Last</p>'), ['New', 'Last'])

    def test_only_the_content_of_a_page_with_its_own_panel(self):
        page = ('<div>Header</div><div id="content"><div>Body</div><p>text</p></div><aside>Comments</aside>'
                '<script src="/confluence.js"></script>')
        self.assertEqual(lines(page), ['Body', 'text'])
        # Another template's page may use the same id; without the viewer's panel, all of it is its text.
        self.assertEqual(lines(page.replace('/confluence.js', '/own.js')), ['Header', 'Body', 'text', 'Comments'])

    def test_review_items_show_as_the_page_draws_them(self):
        page = ('<script id="config">{"title": "Retries", "prs": [{"repo": "shop/api", "number": 7, "branch": "fix/retry"}]}'
                '</script><script id="items" type="text/plain">\n# note\n'
                r'c1@2026-12-01 10:00|main:warn|pay.py:9|Uses `retry()` **twice**, see [the log](https://x.test/a).|'
                r'- Drop *one*\n```py\na ** b\n```' '\nbroken line\n</script>')
        self.assertEqual(lines(page), ['Retries', 'shop/api#7', 'fix/retry', 'pay.py:9',
                                       'Uses retry() twice, see the log.', 'Drop one', 'a ** b'])
        for config in ('', '[]', '{"prs": 3}', '{"prs": [1]}', '{"title": 5}', '{not json'):
            with self.subTest(config=config):
                self.assertEqual(lines(f'<script id="config">{config}</script><p>x</p>'), ['x'])

    def test_broken_markup_keeps_what_could_be_read(self):
        self.assertEqual(lines('<p>Before</p><![x[ oops ]]><p>After</p>')[0], 'Before')
        self.assertEqual(search.page_lines(b'<p>caf\xe9 bar</p>'), [(False, 'caf\ufffd bar')])
        self.assertEqual(lines('</div></p>Text'), ['Text'])
        self.assertEqual(lines(''), [])

    def test_folding_keeps_positions(self):
        for text in ('İstanbul Deploy', 'STRASSE ß', 'ÀÉ'):
            self.assertEqual(len(search._fold(text)), len(text))
        self.assertEqual(search._fold('İstanbul Deploy').index('deploy'), 9)


class SearchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.pages = {}
        self.folder = self.root / 'templates' / 'notes'
        self.folder.mkdir(parents=True)
        self.comments = Comments(self.root / 'review.sqlite3')
        self.catalog = Catalog(self.root / 'templates')
        self.search = search.Search(Pages(self.catalog))

    def write(self, page, title, body, group='Notes', changed=None):
        file = self.folder / f'{page}.html'
        file.write_text(f'<body data-group="{group}">{body}</body>', encoding='utf-8')
        if changed:
            os.utime(file, (changed, changed))
        self.pages[page] = title
        (self.folder / 'template.json').write_text(json.dumps({'name': 'Notebook', 'version': 1, 'pages': [
            {'id': key, 'title': name, 'file': f'{key}.html'} for key, name in self.pages.items()]}), encoding='utf-8')

    def find(self, query):
        return self.search.find(query, self.comments)

    def docs(self, query):
        return [result['doc'] for result in self.find(query)['results']]

    def test_every_bundled_template_is_searched(self):
        for query, doc in (('formatting review controls', 'sample'),
                           ('chats and open tabs', 'artifact-template-1--sample'),
                           ('delivery key', 'pr-review--self'), ('reading-tools#42', 'pr-review--self'),
                           ('local changes', 'github-diff--local')):
            with self.subTest(query=query):
                self.assertEqual(self.docs(query), [doc])

    def test_text_around_every_page_is_not_searched(self):
        for query in ('comments unavailable', 'server.py', '8765', 'your name', 'storekey', 'am-pr-review-self', 'getelementbyid'):
            with self.subTest(query=query):
                self.assertEqual(self.docs(query), [])

    def test_all_words_in_any_order_and_part_of_a_word(self):
        self.write('a', 'Release plan', '<p>The deployment runs on Friday.</p>')
        self.write('b', 'Other', '<p>Friday lunch.</p>')
        self.assertEqual(self.docs('FRIDAY deploy'), ['notes--a'])
        self.assertEqual(self.docs('release friday'), ['notes--a'])  # the title and the text together
        self.assertEqual(self.docs('ploym'), ['notes--a'])
        self.assertEqual(self.docs('friday zebra'), [])
        self.assertEqual(self.docs('.*'), [])  # words, not patterns

    def test_order(self):
        self.write('text', 'One', '<p>zebra</p>', changed=5000)
        self.write('heading', 'Two', '<h2>Zebra</h2>', changed=4000)
        self.write('group', 'Three', '<p>x</p>', group='Zebra team', changed=3000)
        self.write('title', 'Zebra', '<p>x</p>', changed=2000)
        self.write('newer', 'Six', '<p>zebra</p>', changed=6000)
        self.assertEqual(self.docs('zebra'), ['notes--title', 'notes--group', 'notes--heading', 'notes--newer', 'notes--text'])
        # A template's name or a comment id finds a page too, after any other match; samples come last.
        self.write('last', 'Seven', '<p>A notebook.</p>', changed=1000)
        self.assertEqual(self.docs('notebook')[0], 'notes--last')
        self.assertEqual(self.docs('notes--title'), ['notes--title'])
        self.write('sample-size', 'Eight', '<p>sample</p>', changed=900)
        self.assertEqual(self.docs('sample')[:2], ['notes--sample-size', 'sample'])

    def test_recent_pages_for_an_empty_query(self):
        for number in range(3):
            self.write(f'p{number}', f'Page {number}', '<p>x</p>', changed=1000 + number)
        found = self.find('')
        self.assertEqual([r['doc'] for r in found['results']][:4],
                         ['notes--p2', 'notes--p1', 'notes--p0', 'github-diff--local'])
        self.assertEqual(found['results'][0]['snippet'], '')
        for number in range(3, 12):
            self.write(f'p{number}', f'Page {number}', '<p>x</p>', changed=1000 + number)
        self.assertEqual((len(self.find('')['results']), self.docs('')[0]), (search.MAX_RECENT, 'notes--p11'))

    def test_results_are_capped_and_counted(self):
        for number in range(search.MAX_RESULTS + 5):
            self.write(f'p{number}', f'Page {number}', '<p>zebra</p>')
        found = self.find('zebra')
        self.assertEqual((found['total'], len(found['results'])), (search.MAX_RESULTS + 5, search.MAX_RESULTS))

    def test_snippet_is_the_matching_line(self):
        self.write('a', 'Notes', '<p>alpha</p><p>beta</p><p>alpha and <code>beta</code> &lt;b&gt;</p><p>' + 'word ' * 60
                   + 'needle in the hay ' + 'word ' * 60 + '</p>')
        result = self.find('beta alpha')['results'][0]
        self.assertEqual((result['snippet'], result['matches']), ('alpha and beta <b>', [[0, 5], [10, 14]]))
        result = self.find('needle')['results'][0]
        self.assertTrue(result['snippet'].startswith('… word') and result['snippet'].endswith(' …'), result)
        self.assertLess(len(result['snippet']), search.SNIPPET + 6)
        (start, end), = result['matches']
        self.assertEqual(result['snippet'][start:end], 'needle')
        # One very long word, with nowhere to cut between words.
        self.write('b', 'Long', '<p>' + 'x' * 500 + 'zebra' + 'y' * 500 + '</p>')
        result = self.find('zebra')['results'][0]
        (start, end), = result['matches']
        self.assertEqual(result['snippet'][start:end], 'zebra')

    def test_link_to_the_matching_text(self):
        self.write('a', 'Notes', '<p>Intro text</p><h2>Rollout</h2><p>Ship the re-deployment, slowly.</p>'
                                 '<h2>Risks</h2><h3>Late</h3><p>None.</p>')

        def fragment(query):
            return self.find(query)['results'][0]['fragment']

        self.assertEqual(fragment('deploy'), '#:~:text=re%2Ddeployment%2C%20slowly.')  # whole words
        self.assertEqual(fragment('rollout'), '#:~:text=Rollout,-Ship%20the%20re%2Ddeployment%2C')
        self.assertEqual(fragment('risks'), '#:~:text=re%2Ddeployment%2C%20slowly.-,Risks'.replace('re%2D', 'the%20re%2D'))
        self.assertEqual(self.find('notes')['results'][0]['fragment'], '')  # found by its title
        self.assertNotIn('\n', unquote(fragment('none')))

    def test_changes_show_and_only_changed_files_are_read_again(self):
        for page in ('a', 'b', 'c'):
            self.write(page, page.upper(), '<p>zebra</p>', changed=1000)
        self.assertEqual(len(self.docs('zebra')), 3)
        with patch.object(search, '_Text', side_effect=search._Text) as read:
            self.docs('zebra')
            self.assertEqual(read.call_count, 0)
            self.write('b', 'B', '<p>horse</p>')
            self.assertEqual(self.docs('horse'), ['notes--b'])
            self.assertEqual(read.call_count, 1)
        self.assertEqual(sorted(self.docs('zebra')), ['notes--a', 'notes--c'])
        del self.pages['c']
        self.write('a', 'A', '<p>zebra</p>')
        self.assertEqual(self.docs('zebra'), ['notes--a'])

    def test_diff_views_are_found_by_branch(self):
        self.comments.add('github-diff/local@br.feature~retry', {'parent': None, 'author': 'You', 'body': 'x',
                                                                 'quote': None, 'item': None})
        result, = self.find('feature/retry')['results']
        self.assertEqual((result['doc'], result['file']),
                         ('github-diff--local@br.feature~retry', 'pages/github-diff/local.html?target=br.feature~retry'))
        self.assertEqual(self.docs('changes br.feature~retry'), ['github-diff--local@br.feature~retry'])
        self.assertEqual(self.docs('split unified'), [])  # the page's controls are not its content


class SearchApiTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.server = make_server(0, Catalog(root / 'templates'), Comments(root / 'review.sqlite3'))
        self.server.RequestHandlerClass.log_message = lambda *args: None
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f'http://127.0.0.1:{self.server.server_port}'

    def get(self, path, **headers):
        with urlopen(Request(self.url + path, headers=headers), timeout=10) as response:
            return response.read().decode('utf-8')

    def test_result_fields(self):
        found = json.loads(self.get('/api/search?q=' + quote(' Delivery  key ')))
        page, = [p for p in json.loads(self.get('/api/pages')) if p['doc'] == 'pr-review--self']
        self.assertEqual(found, {'query': 'Delivery  key', 'total': 1, 'results': [{
            **page, 'template': 'PR review', 'title_matches': [[20, 28]],
            'snippet': 'Reuse a delivery key for each recipient and issue.', 'matches': [[8, 16], [17, 20]],
            'fragment': '#:~:text=delivery%20key%20for%20each%20recipient%20and%20issue.'}]})

    def test_odd_requests(self):
        for query in ('', '?q=', '?q=%20', '?q=a&q=b', '?q=%00', '?q=%F0%9F%98%80', '?q=' + 'a' * 200, '?q=%ff'):
            with self.subTest(query=query):
                self.assertIn('results', json.loads(self.get('/api/search' + query)))
        for path, headers, status in (('/api/search?q=' + 'a' * 201, {}, 400), ('/api/search/x', {}, 404),
                                      ('/api/search?q=a', {'Host': 'elsewhere.example'}, 403)):
            with self.subTest(path=path[:20], headers=headers), self.assertRaises(HTTPError) as error:
                self.get(path, **headers)
            self.assertEqual(error.exception.code, status)
            error.exception.close()

    def test_every_page_loads_the_search_window_once(self):
        self.assertIn('am-search', self.get('/search.js'))
        pages = ['/', '/history.html', '/versions/sample/v1.html', *('/' + p['file'] for p in json.loads(self.get('/api/pages')))]
        self.assertEqual(len(pages), 8)
        for path in pages:
            with self.subTest(path=path):
                self.assertEqual(self.get(path).count('<script src="/search.js" defer></script>'), 1)
        original = (Path(search.__file__).with_name('web') / 'original' / 'history.html').read_text(encoding='utf-8')
        self.assertNotIn('search.js', original)


if __name__ == '__main__':
    unittest.main()
