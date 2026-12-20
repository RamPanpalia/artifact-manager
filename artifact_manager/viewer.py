"""Serve every template page in the original viewer.

Each catalog page gets a URL and a data-doc id (the key the original viewer's comment API uses).
Pages are served as their files are, plus the defaults their template does not provide itself:
- no own page sidebar ("sidebar": "overlay"): the overlay page list (/template-nav.js);
- no comment panel in the page: the original viewer's comments-only panel, which comments on
  selected text, or on the page's items when the template sets "comments": "items".
"""
import html
import re
from pathlib import Path

ROOT = Path(__file__).parent
ASSETS = ROOT / 'web' / 'original'
WEB = ROOT / 'web'
# The bundled samples keep the URLs and ids of the original viewer's own pages.
SAMPLES = {
    'confluence-doc/sample': ('/pages/confluence-doc/sample.html', 'sample', 'doc'),
}
STATIC = {'/confluence.css', '/comments-only.css', '/confluence.js', '/diff.js', '/sidebar.js', '/resize.js',
          '/history.html', '/openai-blossom-white.svg'}
TEMPLATES = ROOT / 'templates'
# The app's own files, by URL: shared ones in web/, and those of one template in its folder.
APP_FILES = {
    '/template-nav.js': WEB / 'template-nav.js',
    '/codex.svg': WEB / 'codex.svg',
    '/confluence-panel.js': TEMPLATES / 'confluence-doc' / 'confluence-panel.js',
    '/diff-sidebar.js': TEMPLATES / 'github-diff' / 'diff-sidebar.js',
    '/diff-syntax.js': TEMPLATES / 'github-diff' / 'diff-syntax.js',
    '/diff-syntax.css': TEMPLATES / 'github-diff' / 'diff-syntax.css',
}
MEDIA = {'css': 'text/css; charset=utf-8', 'html': 'text/html; charset=utf-8', 'js': 'text/javascript; charset=utf-8',
         'svg': 'image/svg+xml'}
# The original viewer sends no CSP; this allows what its pages use (inline code, Google Fonts, data: icons).
POLICY = ("default-src 'self'; script-src 'self' 'unsafe-inline'; "
          "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; "
          "img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
_GROUP = re.compile(rb'<body[^>]*\sdata-group="([^"]*)"')
_BODY = re.compile(r'<body\b[^>]*>', re.I)
_CLOSE_BODY = re.compile(r'</body\s*>', re.I)
_CLOSE_HEAD = re.compile(r'</head\s*>', re.I)

# The comments-only additions, as the original review template has them.
_PANEL_HEAD = '''<style>
/* Comments panel added by Artifact Manager. The viewer styles load in a layer, so every rule of the
   page itself wins and the page looks as it does on its own; am-reset also undoes the viewer's base
   styles (body font, colours, headings) on the page. Then only what the panel needs to work. */
@layer am-viewer, am-reset;
@import url("/comments-only.css") layer(am-viewer);
@layer am-reset{body,#content,#content *:not(mark.ic-mark),#content ::placeholder,#content ::marker{all:revert}}
body[data-comments-only].panel-open{padding-right:var(--panel-w,360px)}
:is(#c-panel,#ic-pop) :is(p,a){margin:revert-layer;max-width:revert-layer;color:revert-layer}
:is(#c-panel,#ic-pop,#ic-fab,#panel-btn,#cf-banner,.mark-toggle){font-family:"Atlassian Sans",-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Helvetica Neue",sans-serif}
#ic-fab,#ic-pop{z-index:10001}
</style>
'''
_PANEL_TOP = '''<div class="cf-banner" id="cf-banner">Comments are unavailable: start Artifact Manager with <code>python -m artifact_manager</code>, then reload this page.</div>
<button class="btn btn-subtle cf-panel-toggle" id="panel-btn" type="button">Comments <span class="cf-count" id="panel-count">0</span></button>
<div id="content">
'''
_PANEL_BOTTOM = '''</div>
<aside class="c-panel" id="c-panel">
  <div class="c-head">
    <h5>Comments</h5>
    <div class="c-tabs"><button id="tab-open" type="button">Open</button><button id="tab-done" type="button">Resolved</button></div>
  </div>
  <div id="c-list"></div>
  <div class="c-compose">
    <textarea id="c-page-text" placeholder="Add a page comment"></textarea>
    <div class="row"><input type="text" id="c-author" placeholder="Your name"><button class="btn btn-primary" id="c-page-send" type="button">Comment</button></div>
  </div>
</aside>

<button class="ic-fab" id="ic-fab" type="button">Comment</button>
<div class="ic-pop" id="ic-pop">
  <div class="q" id="ic-quote"></div>
  <textarea id="ic-text" placeholder="Add a comment (Cmd+Enter to save)"></textarea>
  <input type="text" id="ic-author" placeholder="Your name" style="margin-top:8px">
  <div class="row"><button class="btn btn-subtle" id="ic-cancel" type="button">Cancel</button><button class="btn btn-primary" id="ic-save" type="button">Save</button></div>
</div>

<script src="/confluence.js"></script>
'''

# Every page shows its comment group as a chip that copies the name (and shows whether a session
# answers the page's comments): the original viewer draws it in the page's #cf-meta header. A page
# without one gets that header in its comments panel, beside the "Comments" title.
_PANEL_TITLE = re.compile(r'(<div class="c-head">\s*<h5>Comments</h5>)')
_GROUP_SLOT = '<div class="cf-meta am-group-slot" id="cf-meta"></div>'
_GROUP_STYLE = ('<style>.c-head>.am-group-slot{position:absolute;top:11px;right:16px;max-width:calc(100% - 130px);'
                'margin:0;display:flex;justify-content:flex-end}.c-head>.am-group-slot .meta-chips{margin:0}</style>\n')

# The GitHub diff page reviews one of several targets (worktrees and branches, chosen in its sidebar);
# each has its own comments under "github-diff--local@<target id>". They exist on demand, so they are
# matched by pattern rather than listed in the catalog.
DIFF_DOC, DIFF_KEY = 'github-diff--local', 'github-diff/local'
_DIFF_TARGET = re.compile(r'github-diff--local@([A-Za-z0-9][A-Za-z0-9._~-]{0,103})')

# The sample's earlier versions, as the original viewer's history lists them.
_SAMPLE_VERSIONS = {'doc': 'sample', 'group': 'Samples', 'title': 'Sample page', 'kind': 'doc',
                    'file': 'pages/confluence-doc/sample.html', 'versions': [
                        {'v': 1, 'date': '2026-01-01T12:00:00Z', 'note': 'Initial sample'},
                        {'v': 2, 'date': '2026-01-02T12:00:00Z', 'note': 'Update the introduction'}]}


def diff_group(group, target):
    """The group of a GitHub diff view: another repository's views ("shop.br.x") get "<group> · shop"."""
    first = target.split('.', 1)[0]
    return group if first in ('local', 'wt', 'br') else f'{group} · {first}'


def _diff_targets(comments):
    """The targets of the GitHub diff views that have comments."""
    prefix = DIFF_KEY + '@'
    return [key[len(prefix):] for key in comments.pages(prefix)]


class DiffDocs(dict):
    """data-doc id -> comment store key, which also knows every GitHub diff view's id."""

    def __contains__(self, doc):
        return dict.__contains__(self, doc) or bool(isinstance(doc, str) and _DIFF_TARGET.fullmatch(doc))

    def __getitem__(self, doc):
        if dict.__contains__(self, doc):
            return dict.__getitem__(self, doc)
        match = _DIFF_TARGET.fullmatch(doc) if isinstance(doc, str) else None
        if match:
            return DIFF_KEY + '@' + match.group(1)
        raise KeyError(doc)


def _page_group(data, default):
    """The comment group a page names on its <body> (data-group), or else its template's name."""
    match = _GROUP.search(data[:65536])
    if match:
        return html.unescape(match.group(1).decode())
    return default


class Pages:
    """The catalog's pages as the original viewer sees them."""

    def __init__(self, catalog):
        self.catalog = catalog

    def entries(self):
        result = []
        for template in self.catalog.listing()['templates']:
            for page in template['pages']:
                result.append(self._entry(template, page))
        return result

    def _entry(self, template, page):
        key = f"{template['id']}/{page['id']}"
        path = self.catalog.document(template['id'], page['id'])
        url, doc, kind = SAMPLES.get(key, (f'/pages/{key}.html', f"{template['id']}--{page['id']}", 'page'))
        data = path.read_bytes()
        if template['sidebar'] == 'own' and b'/confluence.js' in data:
            # A Confluence-style page: the original viewer's page sidebar lists only "doc" pages.
            kind = 'doc'
        return {'key': key, 'template': template['id'], 'url': url, 'doc': doc, 'kind': kind,
                'title': page['title'], 'path': path, 'group': _page_group(data, template['name']),
                'sidebar': template['sidebar'], 'comments': template['comments']}

    def listed(self, comments=None):
        """The pages for /api/pages and `watch`: catalog pages, then GitHub diff views that have comments.

        Each diff view's group is the GitHub diff template's, followed by its repository's slug for a
        repository other than the server's own, so each project's agent can watch its own diffs.
        """
        entries = self.entries()
        listed = [{'file': e['url'][1:], 'title': e['title'], 'group': e['group'], 'doc': e['doc'],
                   'kind': e['kind']} for e in entries]
        diff = next((e for e in entries if e['key'] == DIFF_KEY), None)
        if diff is None or comments is None:
            return listed
        for target in _diff_targets(comments):
            listed.append({'file': diff['url'][1:] + '?target=' + target, 'title': diff['title'] + ' · ' + target,
                           'group': diff_group(diff['group'], target), 'doc': DIFF_DOC + '@' + target,
                           'kind': diff['kind']})
        return listed

    def doc_keys(self, comments=None):
        """data-doc id -> comment store key, including GitHub diff views (see DiffDocs)."""
        docs = DiffDocs({entry['doc']: entry['key'] for entry in self.entries()})
        if comments is not None:
            for target in _diff_targets(comments):
                docs[DIFF_DOC + '@' + target] = DIFF_KEY + '@' + target
        return docs


def _insert(text, index, snippet):
    return text[:index] + snippet + text[index:]


def _replace_match(text, match, replacement):
    return text[:match.start()] + replacement + text[match.end():]


def _tag_diff_page(text, entry):
    """Give the GitHub diff page its comment id and group; it owns its navigation and line comments."""
    body = _BODY.search(text)
    if not body:
        return text
    tag = re.sub(r'\sdata-(doc|group)="[^"]*"', '', body.group(0))
    tag = tag[:-1] + f' data-doc="{entry["doc"]}" data-group="{html.escape(entry["group"])}">'
    return _replace_match(text, body, tag)


def _set_doc_id(text, doc):
    """Give a page that brings its own panel the server's comment id.

    A page copied from another one (with that page's data-doc) so keeps its own comments.
    """
    body = _BODY.search(text)
    if not body:
        return text
    tag, found = re.subn(r'(\sdata-doc=")[^"]*"', rf'\g<1>{doc}"', body.group(0))
    if not found:
        tag = tag[:-1] + f' data-doc="{doc}">'
    return _replace_match(text, body, tag)


def _with_body(text):
    """Make <body> explicit in a fragment, or a page that leaves it implicit as HTML allows.

    Everything after the head is the body.
    """
    if _BODY.search(text):
        return text
    head = _CLOSE_HEAD.search(text)
    if head is None:
        return '<head><meta charset="utf-8"></head><body>' + text + '</body>'
    return text[:head.end()] + '<body>' + text[head.end():] + '</body>'


def _add_comments_panel(text, entry):
    """Wrap the page's content in the original viewer's comments-only panel."""
    attrs = f' data-doc="{entry["doc"]}" data-group="{html.escape(entry["group"])}" data-comments-only'
    if entry['comments'] == 'items':
        attrs += ' data-item-comments'
    text = _with_body(text)
    body = _BODY.search(text)
    close = _CLOSE_BODY.search(text, body.end())
    if not close:
        return text
    tag = body.group(0)
    for name in ('data-doc', 'data-group'):
        tag = re.sub(rf'\s{name}="[^"]*"', '', tag)
    text = (text[:body.start()] + tag[:-1] + attrs + '>\n' + _PANEL_TOP + text[body.end():close.start()]
            + _PANEL_BOTTOM + text[close.start():])
    head = _CLOSE_HEAD.search(text)
    if head:
        text = _insert(text, head.start(), _PANEL_HEAD)
    return text


def _group_chip(text):
    """Put the group chip's #cf-meta header in the comments panel of a page that has none."""
    if '/confluence.js' not in text or 'id="cf-meta"' in text:
        return text
    text, found = _PANEL_TITLE.subn(lambda m: m.group(1) + _GROUP_SLOT, text, count=1)
    if not found:
        return text
    head = _CLOSE_HEAD.search(text)
    if not head:
        return text
    return _insert(text, head.start(), _GROUP_STYLE)


def _add_page_list(text, entry):
    """Load the overlay page list before the last </body>, or at the end of the page."""
    page_id = entry['key'].split('/', 1)[1]
    script = (f'<script src="/template-nav.js" data-template="{entry["template"]}" data-page="{page_id}" defer>'
              '</script>\n')
    closes = list(_CLOSE_BODY.finditer(text))
    if not closes:
        return text + script
    return _insert(text, closes[-1].start(), script)


def decorate(page, entry):
    """Add the overlay page list and the comment panel where the template has neither."""
    text = page.decode('utf-8')
    if entry['key'] == DIFF_KEY:
        return _tag_diff_page(text, entry).encode('utf-8')
    if '/confluence.js' in text:
        text = _set_doc_id(text, entry['doc'])
    else:
        text = _add_comments_panel(text, entry)
    text = _group_chip(text)
    if entry['template'] == 'confluence-doc':
        text = text.replace('<script src="/confluence.js">', '<script src="/confluence-panel.js"></script>\n<script src="/confluence.js">', 1)
    if entry['sidebar'] == 'overlay':
        text = _add_page_list(text, entry)
    return text.encode('utf-8')


def _media(path):
    return MEDIA[path.rsplit('.', 1)[1]]


def _confluence_js():
    """The original viewer's script, after the app's scroll helper and with Codex's avatar added."""
    script = (ASSETS / 'confluence.js').read_bytes().replace(
        b'function avatar(name) {',
        b'function avatar(name) {\n'
        b'    if (name === "Codex") return h("span", { class: "cf-avatar codex", title: name, '
        b'style: "background:transparent" },\n'
        b'      h("img", { src: "/codex.svg", alt: "", style: "width:100%;height:100%" }));', 1)
    return (WEB / 'confluence-scroll.js').read_bytes() + b'\n' + script


def _is_page_request(path):
    return (path in ('/', '/api/pages', '/api/versions') or path.startswith(('/content/', '/versions/'))
            or path.endswith('.html'))


def _requested_key(path, query):
    """The catalog key of a page asked for by an address that redirects to its URL, or ''."""
    if path == '/confluence-docs/sample.html':  # the sample's earlier address
        return 'confluence-doc/sample'
    if path.startswith('/content/'):
        return path[len('/content/'):]
    if path == '/':
        return query.get('page', [''])[0]
    return ''


def _redirect(handler, location):
    handler.send_response(302)
    handler.send_header('Location', location)
    handler.send_header('Content-Length', '0')
    handler.end_headers()


def serve(handler, path, query, pages, comments=None):
    if path in STATIC:
        if path == '/confluence.js':
            asset = _confluence_js()
        else:
            asset = (ASSETS / path[1:]).read_bytes()
        handler._send(200, asset, _media(path), POLICY if path.endswith('.html') else None)
        return True
    if path in APP_FILES:
        handler._send(200, APP_FILES[path].read_bytes(), _media(path))
        return True
    if path == '/' and 'page' not in query:
        # Template picker; uses the original viewer's inline styles and script.
        handler._send(200, (WEB / 'home.html').read_bytes(), MEDIA['html'], POLICY)
        return True
    if not _is_page_request(path):
        return False
    entries = pages.entries()
    by_key = {entry['key']: entry for entry in entries}
    by_url = {entry['url']: entry for entry in entries}
    requested = _requested_key(path, query)
    if requested in by_key:
        _redirect(handler, by_key[requested]['url'] + ('?changes' if 'changes' in query else ''))
    elif path in by_url:
        entry = by_url[path]
        handler._send(200, decorate(entry['path'].read_bytes(), entry), MEDIA['html'], POLICY)
    elif path in ('/versions/sample/v1.html', '/versions/sample/v2.html'):
        entry = by_key['confluence-doc/sample']
        page = entry['path'].read_bytes()
        if path.endswith('/v1.html'):
            page = page.replace(b'formatting and review controls', b'formatting')
        handler._send(200, decorate(page, entry), MEDIA['html'], POLICY)
    elif path == '/api/pages':
        handler._json(200, pages.listed(comments))
    elif path == '/api/versions' and query.get('doc') == ['sample']:
        handler._json(200, _SAMPLE_VERSIONS)
    elif path == '/api/versions' and query.get('doc', [''])[0] in {entry['doc'] for entry in entries}:
        # Like the original server for a page without saved versions.
        handler._json(200, {'doc': query['doc'][0], 'file': None, 'versions': []})
    else:
        return False
    return True
