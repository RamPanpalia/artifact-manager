# Artifact Manager

Review agent-generated work in a local browser: open a page made from a template, comment on it, and let your coding agent read and answer the comments.

## Run

With Python 3.10 or newer, install it from this directory, then run the `artifact-manager` command from anywhere:

```sh
pip install .            # or: pipx install .
artifact-manager --port 8877
```

To run it without installing, use `python -m artifact_manager --port 8877` from this directory.

Open <http://127.0.0.1:8877/>. There are no third-party runtime dependencies, and the app listens on loopback only. Use `--workspace PATH` to choose a data directory; the default is `~/.artifact-manager`.

The home page lists the templates; pick one to see its pages. The bundled samples:

- **Confluence doc:** the original Confluence-style page, with its page sidebar, inline highlights, and sample history and comparison.
- **artifact-template-1:** a general sectioned document (the original design doc template), with section navigation, version switcher, and reading progress.
- **PR review:** one page per PR. On your own PR, each item is an Issue and a Fix; on someone else's, a review comment with an optional suggestion. Each item has Copy, Resolve, Ignore, and Comment.

Every page has the comments panel on the right: select text and use the **Comment** button beside it, or, on a PR review, a card's **Comment** button. Templates without their own page sidebar get a button in the top-left corner that lists the template's pages. See [template authoring](docs/templates.md) to add your own.

## Agents

Your coding agent watches a group of pages for comments and answers them on the page. Pages are grouped by `data-group` on their `<body>` (the samples are in "Samples"). Run the watcher in the background and give it a session id that stays the same each time it restarts:

```sh
artifact-manager watch --list                                   # groups, pages, unanswered comments, who is watching
artifact-manager watch --group "Samples" --session <id>         # one line per new comment or reply
```

On start the watcher also prints anything still unanswered (`UNHANDLED ...`). Only one session answers a group at a time; another session gets `GROUP HELD ...` unless it passes `--take-over`.

To answer:

```sh
artifact-manager comment reply <comment-id> "Done: ..."         # reply as the agent (--to-latest nests under the last reply)
artifact-manager comment addressed <comment-id>                 # or: resolve, working
artifact-manager comment list [doc]
artifact-manager comment status <doc> changed c1                # PR review item status: open, requested, changed, resolved, ignored
artifact-manager comment items <doc>
```

These use the same local API and print the same lines as the original docs viewer's `watch_comments.py` and `comment.py`, so instructions written for those carry over. Replies are posted as Claude, OpenAI, or Agent depending on the agent's model; set `ARTIFACT_MANAGER_AGENT` to choose the name. All commands take `--port` (`comment --port 8877 reply ...`).

The app keeps its own data: documents, comments, and versions from the original docs viewer are not imported, and the two use separate ports.

## Development

- [Template authoring](docs/templates.md)
- [Design and next steps](docs/implementation.md)
- Unit tests: `python -m unittest discover -s tests`
- Browser tests (Playwright; set `PLAYWRIGHT_CHROMIUM_PATH` if needed): `tests/native_page.py`, `tests/artifact_template_1_page.py`, `tests/pr_review_page.py`, `tests/template_defaults.py`

This preview does not yet include artifact creation in the browser, saving new revision snapshots, or publishing. Sample versions are bundled; they are not a workspace version store.

## License

[MIT](LICENSE)
