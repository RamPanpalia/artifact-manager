# Implementation notes

## How it works

- **Pages are served as their templates wrote them.** `viewer.py` gives every catalog page a URL (`/pages/<template>/<page>.html`, pages from the workspace included: a workspace folder named after a bundled template adds its pages to that template; the original viewer's `/confluence-docs/sample.html` redirects to the Confluence sample) and a `data-doc` id. It adds only what the template does not provide: the overlay page list (`web/template-nav.js`) when the template has no page sidebar, and the original viewer's comments-only panel when the page has no comment panel. See [template authoring](templates.md).
- **The viewer is the original one.** `web/original/` holds copies of the original docs viewer's shared files (`confluence.js`, `confluence.css`, `comments-only.css`, `sidebar.js`, `diff.js`, `resize.js`, `history.html`), unchanged except that `confluence.js` defaults the commenter's name to "You". The Confluence doc and artifact-template-1 samples are checked pixel for pixel against the original templates.
- **The API is the original one.** `comments/original_comments.py` implements the original viewer server's comment, item-status, and lease API (`/api/comments`, `/api/items`, `/api/leases`) on the SQLite store in `comments/storage.py`, so the original viewer's pages and agent scripts work unchanged. Leases are in memory, one set per server, as in the original.
- **Confluence docs have versions.** `versions.py` implements the original server's version API (`/api/versions`, `/api/versions/published`, `/versions/<doc>/v<n>.html`), so the original history page and Changes button work on workspace pages. Each version is a copy of the page file in the same SQLite store as the comments. The bundled sample keeps its fixed history. `/diff.js` is served with a faster token diff (`web/diff-myers.js`) that gives the original's result, because the original freezes on long documents.
- **Search reads the page files.** `search.py` keeps the text of every page in memory, reads a page again only when its file changes, and scans it for the words of a query, which takes about 20 ms for 500 long pages, so there is no index. It leaves out what is on every page (the header and comments panel around `#content`), navigation and hidden elements, and reads a PR review's items from its data blocks. The window (`web/search.js`) is on every page but adds nothing to it until Ctrl+Shift+F opens it; results are links with a [text fragment](https://developer.mozilla.org/en-US/docs/Web/URI/Reference/Fragment/Text_fragments), so the browser scrolls to the match. Confluence docs have no visible search control, because the page must look like the original.
- **Agents use the CLI.** `artifact-manager watch` and `artifact-manager comment` (`agent/commands.py`) are the original `watch_comments.py` and `comment.py`, packaged: same requests, same output.
- **Templates are declarative packs.** `catalog.py` discovers the built-in packs and any in `<workspace>/templates/`, and validates their `template.json`. It reads them again only when a file in them changes, since every request needs the list of pages.
- The original templates, prototypes and design notes are kept privately in `research/` (not published). The app has no runtime dependency on them.

## Remaining work

1. Add artifact creation in the browser.
2. Import an existing docs-viewer workspace (pages, comments, versions).
3. Verify a non-blocking watch integration for each release-target agent and operating system. Idle watching must not call a model.
4. Verify first install, upgrades, migration, and all supported workflows, then publish to PyPI under the MIT License.

## Verification

- Unit tests: `python -m unittest discover -s tests` covers the routes, templates and their defaults, the comment, item and lease API, and the agent commands run as separate processes against a live server.
- Browser tests (Playwright with Chromium; set `PLAYWRIGHT_CHROMIUM_PATH` if its bundled browser is not installed):
  - `tests/native_page.py` and `tests/artifact_template_1_page.py`: pixel comparison with the original templates, plus commenting. They need the private originals in `research/` and are skipped without them.
  - `tests/pr_review_page.py`: both kinds of PR review, Copy, card actions, and item comments.
  - `tests/template_defaults.py`: the overlay page list, and that a user-added page looks the same with the comments panel added.
  - `tests/search_page.py`: the search window on every kind of page, its keys, and landing on the matching text.
  - `tests/versions_page.py`: saving versions of a Confluence doc, its Changes button, and its history and comparison.
