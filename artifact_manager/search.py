"""Search every artifact by title, group and text.

    GET /api/search?q=<words>   the artifacts that contain every word, best match first
    GET /api/search             the most recently changed artifacts

Page texts are kept in memory and read again only when the page's file changes. Matching is a plain scan
of them, about 20 ms for 500 long pages, so there is no index to keep in step with the files.
"""
from html.parser import HTMLParser
import json
import re
import threading
from urllib.parse import quote

from . import viewer
from .catalog import BUILTINS

_BUNDLED = BUILTINS.resolve()
MAX_QUERY = 200     # characters
MAX_RESULTS = 20
MAX_RECENT = 8
SNIPPET = 160       # characters of the matching line shown with a result
_LEAD = 50          # of which at most this many come before the match

_VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param', 'source', 'track', 'wbr'}
# Elements within a line of text; any other element starts a new line.
_INLINE = {'a', 'abbr', 'b', 'bdi', 'bdo', 'cite', 'code', 'data', 'del', 'dfn', 'em', 'font', 'i', 'img', 'ins',
           'kbd', 'label', 'mark', 'q', 's', 'samp', 'small', 'span', 'strong', 'sub', 'sup', 'time', 'u', 'var', 'wbr'}
_HEADINGS = {'h1', 'h2', 'h3', 'h4', 'h5', 'h6'}
# Not the page's own text: code and styles, and its navigation, which repeats the headings.
_SKIPPED = {'style', 'template', 'title', 'noscript', 'svg', 'nav'}
_CONTENT = re.compile(rb'\sid="content"')


# ---------- the text of a page ----------

class _PageText(HTMLParser):
    """Collects a page's visible text as lines, each (is a heading, text).

    With `content_only`, just the text inside #content: a page with its own comments panel has the
    panel's and header's text around it, the same on every page. The data blocks of a PR review page
    (#config and #items), which its script draws as the review, count as text wherever they are.
    """

    def __init__(self, content_only):
        super().__init__()
        self.lines = []
        self._pieces = []
        self._heading = False
        self._pre = 0
        self._content_only = content_only
        self._content = None    # [tag, depth] inside #content
        self._skipped = None    # [tag, depth] inside an element that is left out
        self._script = None     # (id, pieces) inside a script

    def _flush(self):
        text = ' '.join(''.join(self._pieces).split())
        self._pieces = []
        if text:
            self.lines.append((self._heading, text))

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'script':
            self._script = (attrs.get('id'), [])
        elif self._skipped:
            if tag == self._skipped[0]:
                self._skipped[1] += 1
        elif tag in _VOID:
            if tag not in _INLINE:
                self._flush()
        elif tag in _SKIPPED or 'hidden' in attrs:
            self._flush()
            self._skipped = [tag, 1]
        else:
            if self._content and tag == self._content[0]:
                self._content[1] += 1
            elif self._content_only and not self._content and attrs.get('id') == 'content':
                self._content = [tag, 1]
            if tag not in _INLINE:
                self._flush()
                self._heading = tag in _HEADINGS
                self._pre += tag == 'pre'

    def handle_endtag(self, tag):
        if tag == 'script':
            if self._script:
                name, pieces = self._script
                self._script = None
                self.lines += [(False, line) for line in _data_block(name, ''.join(pieces))]
        elif self._skipped:
            if tag == self._skipped[0]:
                self._skipped[1] -= 1
                if not self._skipped[1]:
                    self._skipped = None
        elif tag not in _VOID:
            if tag not in _INLINE:
                self._flush()
                self._heading = False
                self._pre -= tag == 'pre' and self._pre > 0
            if self._content and tag == self._content[0]:
                self._content[1] -= 1
                if not self._content[1]:
                    self._content = None

    def handle_data(self, data):
        if self._script:
            self._script[1].append(data)
        elif self._skipped or (self._content_only and not self._content):
            return
        elif self._pre:
            first, *rest = data.split('\n')
            self._pieces.append(first)
            for line in rest:
                self._flush()
                self._pieces.append(line)
        else:
            self._pieces.append(data)

    def close(self):
        super().close()
        self._flush()


# What the PR review page turns into formatting: links, bold, emphasis and code, in this order.
_MARKDOWN = (re.compile(r'\[([^\]]+)\]\(https?://[^)\s]+\)'), re.compile(r'\*\*([^*]+)\*\*'),
             re.compile(r'(?<!\*)\*([^*\s][^*]*)\*'), re.compile(r'`([^`]+)`'))


def _markdown_lines(text):
    """The lines a review item's markdown shows; its line breaks are written as \\n."""
    lines = []
    for number, part in enumerate(text.replace('\\n', '\n').split('```')):
        if number % 2:                                  # a code block, after its language
            part = re.sub(r'^[\w-]*\n', '', part)
        else:
            for pattern in _MARKDOWN:
                part = pattern.sub(r'\1', part)
            part = re.sub(r'(?m)^\s*[-*] ', '', part)
        lines += part.split('\n')
    return lines


def _data_block(name, data):
    """The text lines of a PR review page's data block; none for any other script."""
    lines = []
    if name == 'items':
        for line in data.split('\n'):                   # id|group:severity|path:line|issue|fix
            fields = line.strip().split('|', 4)
            if len(fields) > 3 and not line.lstrip().startswith('#'):
                lines += [fields[2], *(shown for field in fields[3:] for shown in _markdown_lines(field))]
    elif name == 'config':
        try:
            config = json.loads(data)
            lines = [config.get('title')]
            for pr in config.get('prs', ()):
                lines += ['%s#%s' % (pr.get('repo'), pr.get('number')), pr.get('branch')]
        except (ValueError, AttributeError, TypeError):
            pass                                        # not a PR review page's settings
    return [' '.join(line.split()) for line in lines if isinstance(line, str) and line.strip()]


def page_lines(data):
    """The visible text of a page file, as (is a heading, line) pairs."""
    parser = _PageText(content_only=b'/confluence.js' in data and bool(_CONTENT.search(data)))
    try:
        parser.feed(data.decode('utf-8', 'replace'))
        parser.close()
    except AssertionError:
        pass  # markup the parser gives up on (such as "<![x["): search what comes before it
    return parser.lines


def _fold(text):
    """Lower case, with every character at the position it had."""
    folded = text.lower()
    if len(folded) != len(text):  # a few capitals, such as İ, become two characters
        folded = ''.join(c.lower() if len(c.lower()) == 1 else c for c in text)
    return folded


class _Text:
    """One version of a page's text, ready to scan."""

    def __init__(self, stamp, data):
        self.stamp = stamp
        lines = page_lines(data)
        self.is_heading = [heading for heading, _ in lines]
        self.lines = [line for _, line in lines]
        self.folded_lines = [_fold(line) for line in self.lines]
        self.folded = '\n'.join(self.folded_lines)
        self.headings = '\n'.join(line for heading, line in zip(self.is_heading, self.folded_lines) if heading)


# ---------- a result ----------

def _matches(folded, words):
    """The [start, end] ranges where any of the words is, joined where they touch."""
    ranges = sorted([m.start(), m.end()] for word in words for m in re.finditer(re.escape(word), folded))
    joined = []
    for start, end in ranges:
        if joined and start <= joined[-1][1]:
            joined[-1][1] = max(end, joined[-1][1])
        else:
            joined.append([start, end])
    return joined


def _best_line(text, words):
    """The number of the line that holds most of the words, the first of equals; None when none has any."""
    candidates = set()
    for word in words:
        at = text.folded.find(word)
        if at >= 0:
            candidates.add(text.folded.count('\n', 0, at))
    if len(candidates) > 1:     # the words' first lines differ; one line may still hold them all
        candidates.update(n for n, line in enumerate(text.folded_lines) if all(word in line for word in words))
    return min(candidates, default=None,
               key=lambda n: (-sum(word in text.folded_lines[n] for word in words), n))


def _cut(line, start, end):
    """(from, to) of the part of a line to show around a match, cut between words where it can be."""
    if len(line) <= SNIPPET:
        return 0, len(line)
    first = max(0, min(start - _LEAD, len(line) - SNIPPET))
    if first:
        space = line.find(' ', first, start)
        first = space + 1 if space >= 0 else first
    last = min(len(line), max(first + SNIPPET, end))
    if last < len(line):
        space = line.rfind(' ', end, last)
        last = space if space >= 0 else last
    return first, last


def _encode(phrase):
    return quote(phrase, safe='').replace('-', '%2D')   # "-" and "," have a meaning in a text link


def _fragment(text, number, start, end):
    """A link fragment that makes the browser scroll to the match and highlight it.

    Browsers match whole words, so the phrase is widened to them. A heading is also in the page's
    contents list, so the text beside it is added to tell the two apart.
    """
    line = text.lines[number]
    first = line.rfind(' ', 0, start) + 1
    last = line.find(' ', min(len(line), max(end, first + 40)))
    phrase = _encode(line[first:] if last < 0 else line[first:last])

    def is_text(n):
        return 0 <= n < len(text.lines) and not text.is_heading[n]

    if text.is_heading[number]:
        if is_text(number + 1):
            phrase += ',-' + _encode(' '.join(text.lines[number + 1].split()[:3]))
        elif is_text(number - 1):
            phrase = _encode(' '.join(text.lines[number - 1].split()[-3:])) + '-,' + phrase
    return '#:~:text=' + phrase


def _snippet(text, words):
    """The matching line shown with a result, where the words are in it, and the link to it."""
    number = _best_line(text, words) if words else None
    if number is None:
        return {'snippet': '', 'matches': [], 'fragment': ''}
    start, end = _matches(text.folded_lines[number], words)[0]
    first, last = _cut(text.lines[number], start, end)
    before, after = '… ' if first else '', ' …' if last < len(text.lines[number]) else ''
    matches = _matches(text.folded_lines[number][first:last], words)
    return {'snippet': before + text.lines[number][first:last] + after,
            'matches': [[a + len(before), b + len(before)] for a, b in matches],
            'fragment': _fragment(text, number, start, end)}


class Search:
    """Searches the pages the viewer serves."""

    def __init__(self, pages):
        self._pages = pages
        self._lock = threading.Lock()
        self._read = (None, {})     # the entries the texts were read for, and the texts by page key

    def _texts(self, entries):
        """The pages' texts by key, reading only the files that changed since the last search."""
        with self._lock:
            if self._read[0] is not entries:    # the same object until a file changes
                known, texts = self._read[1], {}
                for entry in entries:
                    stat = entry['path'].stat()
                    stamp = (entry['path'], stat.st_mtime_ns, stat.st_size)
                    text = known.get(entry['key'])
                    if text is None or text.stamp != stamp:
                        # The GitHub diff page's text is its controls; what it shows is read live from Git.
                        data = b'' if entry['key'] == viewer.DIFF_KEY else entry['path'].read_bytes()
                        text = _Text(stamp, data)
                    texts[entry['key']] = text
                self._read = (entries, texts)
            return self._read[1]

    def find(self, query, comments=None):
        """The artifacts that contain every word of the query; the latest ones for an empty query."""
        words = list(dict.fromkeys(_fold(query).split()))
        entries = self._pages.entries()
        texts = self._texts(entries)
        by_doc = {entry['doc']: entry for entry in entries}
        found = []
        for page in self._pages.listed(comments, entries):
            doc, _, target = page['doc'].partition('@')     # a GitHub diff view is <doc>@<target>
            entry = by_doc[doc]
            text = texts[entry['key']]
            fields = (_fold(page['title'] + ' ' + target.replace('~', '/')), _fold(page['group']), text.headings,
                      text.folded, _fold(entry['template_name'] + ' ' + page['doc']))
            levels = [next((n for n, field in enumerate(fields) if word in field), None) for word in words]
            if None in levels:
                continue
            bundled = entry['path'].is_relative_to(_BUNDLED)
            sample = bundled and entry['key'] != viewer.DIFF_KEY
            changed = 0 if bundled else text.stamp[1]       # a bundled page's time is when the app was installed
            found.append(((sample, sum(levels), -changed), page, entry, text))
        found.sort(key=lambda result: result[0])
        return {'query': query, 'total': len(found), 'results': [
            {**page, 'template': entry['template_name'], 'title_matches': _matches(_fold(page['title']), words),
             **_snippet(text, words)}
            for _, page, entry, text in found[:MAX_RESULTS if words else MAX_RECENT]]}


def handle(handler, method, path, query, search, comments):
    """Answer a search request; False when it is not one."""
    if method != 'GET' or path != '/api/search':
        return False
    text = query.get('q', [''])[0].strip()
    if len(text) > MAX_QUERY:
        raise ValueError(f'a search can have at most {MAX_QUERY} characters')
    handler._json(200, search.find(text, comments))
    return True
