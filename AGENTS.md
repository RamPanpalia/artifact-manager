# AGENTS.md

Instructions for coding agents (Claude Code, Codex, pi, and others) working in this repository.

## Using Artifact Manager

If you are here to answer review comments or create review pages, rather than to change the app, run `artifact-manager guide` (or `python -m artifact_manager guide` without installing) and follow it.

## The project

Artifact Manager serves review pages made from templates in a local browser, adds a comments panel, and lets a coding agent watch and answer the comments from the command line. Python 3.10+, standard library only, no runtime dependencies.

| Path | What |
|---|---|
| `artifact_manager/viewer.py` | Serves each template page, adding the overlay page list and the comments panel where the template has neither |
| `artifact_manager/original_comments.py` | The original docs viewer's API (`/api/comments`, `/api/items`, `/api/leases`) on the SQLite store |
| `artifact_manager/storage.py`, `catalog.py`, `server.py` | SQLite store; template discovery and validation; HTTP dispatch |
| `artifact_manager/agent.py`, `guide.md` | The `watch`, `comment` and `guide` commands for agents |
| `artifact_manager/templates/` | Bundled templates: `confluence-doc`, `artifact-template-1`, `pr-review`, `github-diff` |
| `artifact_manager/local_diff.py`, `web/diff-*.js`, `web/diff-syntax.css` | The GitHub diff template: the working tree's changes, served read-only |
| `artifact_manager/web/original/` | The original viewer's shared files (`confluence.js`, `confluence.css`, …) |
| `artifact_manager/web/template-nav.js` | The overlay page list |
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
python tests/github_diff_page.py                # GitHub diff template
python tests/diff_comments_page.py              # line comments on the GitHub diff template
python tests/native_page.py                     # Confluence doc vs the original (needs research/)
python tests/artifact_template_1_page.py        # artifact-template-1 vs the original (needs research/)
```
