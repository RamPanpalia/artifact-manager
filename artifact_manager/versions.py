"""Page history of Confluence-style pages: the original viewer's version API on the shared store.

    GET  /api/versions?doc=...       a page's versions, and which one is published
    POST /api/versions               {doc, note}: save the page as it is now as its next version
    POST /api/versions/published     {doc, v}: the version on Confluence, which "Changes" compares with
    GET  /versions/<doc>/v<n>.html   the page as it was in that version
"""
import re

from . import viewer
from .comments.original_comments import text_field

_VERSION_PAGE = re.compile(r'/versions/([a-z0-9-]+)/v([1-9][0-9]{0,8})\.html')
# The bundled sample's history is part of the app, so it is fixed.
_SAMPLE = 'sample'
_SAMPLE_VERSIONS = [{'v': 1, 'date': '2026-01-01T12:00:00Z', 'note': 'Initial sample'},
                    {'v': 2, 'date': '2026-01-02T12:00:00Z', 'note': 'Update the introduction'}]


def _entry(pages, doc):
    for entry in pages.entries():
        if entry['doc'] == doc:
            return entry
    raise LookupError('page not found')


def _index(entry, versions, published):
    """A page's versions as the original server lists them; one without any has no file."""
    index = {'doc': entry['doc'], 'file': entry['url'][1:] if versions else None, 'versions': versions}
    if published:
        index['published'] = published
    return index


def _versions(entry, comments):
    if entry['doc'] == _SAMPLE:
        return _SAMPLE_VERSIONS, None
    return comments.versions(entry['key'])


def _version_page(entry, number, comments):
    if entry['doc'] != _SAMPLE:
        return comments.version(entry['key'], number)
    if number > len(_SAMPLE_VERSIONS):
        raise LookupError('version not found')
    page = entry['path'].read_bytes()
    if number == 1:
        page = page.replace(b'formatting and review controls', b'formatting')
    return page


def _save(entry, data, comments):
    note = text_field(data, 'note', 300)
    if not note:
        raise ValueError('a note saying what changed is required')
    # The original script also names the page's file; it can only be this page's.
    if data.get('file') not in (None, entry['path'].name):
        raise ValueError(f"file must be {entry['path'].name}, the page of {entry['doc']}")
    page = entry['path'].read_bytes()
    try:
        page.decode('utf-8')
    except UnicodeDecodeError:
        raise ValueError(f"{entry['path'].name} is not UTF-8, so this version could not be shown") from None
    return comments.add_version(entry['key'], note, page)


def _publish(entry, data, comments):
    number = data.get('v')
    if type(number) is not int or not 0 < number < 2**63:  # what SQLite can hold
        raise ValueError('v must be a version number')
    return comments.publish_version(entry['key'], number)


_CHANGES = {'/api/versions': (_save, 201), '/api/versions/published': (_publish, 200)}


def handle(handler, method, path, query, comments, pages):
    """Answer a request about versions; False when it is not one."""
    if method == 'POST' and path in _CHANGES:
        change, status = _CHANGES[path]
        data = handler._payload()
        entry = _entry(pages, data.get('doc'))
        if entry['kind'] != 'doc' or entry['doc'] == _SAMPLE:
            raise ValueError('versions are saved for your own Confluence-style pages only')
        handler._json(status, _index(entry, *change(entry, data, comments)))
        return True
    if method != 'GET':
        return False
    if path == '/api/versions':
        entry = _entry(pages, query.get('doc', [''])[0])
        handler._json(200, _index(entry, *_versions(entry, comments)))
        return True
    match = _VERSION_PAGE.fullmatch(path)
    if not match:
        return False
    entry = _entry(pages, match.group(1))
    page = _version_page(entry, int(match.group(2)), comments)
    handler._send(200, viewer.decorate(page, entry), viewer.MEDIA['html'], viewer.POLICY)
    return True
