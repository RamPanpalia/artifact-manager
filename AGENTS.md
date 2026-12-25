# AGENTS.md

Instructions for coding agents (Claude Code, Codex, pi, and others) working in this repository.

## Using Artifact Manager

If you are here to answer review comments or create review pages, rather than to change the app, run `artifact-manager guide` (or `python -m artifact_manager guide` without installing) and follow it.

## The project

Artifact Manager serves review pages made from templates in a local browser, adds a comments panel, and lets a coding agent watch and answer the comments from the command line. Python 3.10+, standard library only, no runtime dependencies.

| Path | What |
|---|---|
| `artifact_manager/server.py`, `catalog.py` | HTTP dispatch; template discovery and validation |
| `artifact_manager/viewer.py` | Serves each template page, adding the overlay page list and the comments panel where the template has neither |
| `artifact_manager/versions.py` | Saved versions of Confluence docs: the original viewer's `/api/versions`, on the same SQLite store |
| `artifact_manager/search.py` | Search across every artifact: the text of each template's pages, matching and ranking (`/api/search`) |
| `artifact_manager/comments/` | `storage.py`, the SQLite store; `original_comments.py`, the original docs viewer's API (`/api/comments`, `/api/items`, `/api/leases`) on it |
| `artifact_manager/diff/` | `local_diff.py`, the working tree's changes behind the GitHub diff template, served read-only; `repos.py`, the repositories the server reviews |
| `artifact_manager/agent/` | `commands.py` and `guide.md`: the `watch`, `search`, `comment` and `guide` commands for agents; `codex_watch.py`, watching from a Codex conversation |
| `artifact_manager/templates/` | Bundled templates (`confluence-doc`, `artifact-template-1`, `pr-review`, `github-diff`), each folder with its pages and its own scripts and styles |
| `artifact_manager/web/original/` | The original viewer's shared files (`confluence.js`, `confluence.css`, …) |
| `artifact_manager/web/` | App files every template shares: `template-nav.js` (the overlay page list), `search.js` (the search window), `home.html`, and what `viewer.py` adds to the original scripts it serves (`confluence-scroll.js`, `diff-myers.js`) |
| `docs/` | [Template authoring](docs/templates.md) and [implementation notes](docs/implementation.md) |

## Rules

- **Templates must look and behave exactly like their originals.** Only the backend may differ. Don't restyle a template page, wrap it in extra UI, or change its controls unless asked. What the app adds (page list, comments panel) must leave the page itself unchanged; the browser tests check this pixel for pixel.
- **Keep `web/original/` as the original viewer's files.** Don't edit them for app features; adapt the backend or `viewer.py` instead.
- **No runtime dependencies.** Standard library only.
- **No AI attribution** in commits, pull requests, or files: no `Co-Authored-By` trailers for agents and no "Generated with" lines.
- `research/` (if present) holds the maintainer's private originals and notes. It is not published; never commit it or link to it from public files.

## Run and test

```sh
python -m artifact_manager --port 8877          # or: pip install . && artifact-manager
python -m unittest discover -s tests            # unit tests, including the agent commands
```

Browser tests use Playwright with Chromium (set `PLAYWRIGHT_CHROMIUM_PATH` if its bundled browser isn't installed). Run the ones related to your change:

```sh
python tests/pr_review_page.py                  # PR review template
python tests/template_defaults.py               # page list overlay, comments added to any template
python tests/versions_page.py                   # saved versions, Changes and history of a Confluence doc
python tests/search_page.py                     # search window on every kind of page
python tests/github_diff_page.py                # GitHub diff template
python tests/diff_comments_page.py              # line comments on the GitHub diff template
python tests/native_page.py                     # Confluence doc vs the original (needs research/)
python tests/artifact_template_1_page.py        # artifact-template-1 vs the original (needs research/)
```
