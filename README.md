# Artifact Manager

> **TL;DR:** Your coding agent creates artifacts as local pages; you comment on them in the browser, and the agent (Claude Code, Codex, pi, and others) reads your comments and replies right on the page.

Review agent-generated work in a local browser: open a page made from a template, comment on it, and let your coding agent read and answer the comments.

![A Confluence-style doc in Artifact Manager: a highlighted sentence with a reviewer's comment, Claude's reply marked addressed, and a second comment Claude is replying to](docs/images/confluence-doc.png)

*The Confluence doc template. Select text to comment; your coding agent watches the page and replies in the thread.*

## Run

With Python 3.10 or newer, install it from this directory, then run the `artifact-manager` command from anywhere:

```sh
pip install .            # or: pipx install .
artifact-manager --port 8877
```

To run it without installing, use `python -m artifact_manager --port 8877` from this directory.

Open <http://127.0.0.1:8877/>. One server serves every project and every agent session: running `artifact-manager` in another project while it is up adds that project to it (its diffs appear in the GitHub diff page's menu) instead of starting a second server. `artifact-manager restart` restarts it with the code of the current checkout, and `artifact-manager repos` lists the projects it reviews. There are no third-party runtime dependencies, and the app listens on loopback only. Use `--workspace PATH` to choose a data directory; the default is `~/.artifact-manager`.

The home page lists the templates; pick one to see its pages. The bundled samples:

- **Confluence doc:** the original Confluence-style page, with its page sidebar, inline highlights, and page history: saved versions, comparison, and highlighted changes.
- **artifact-template-1:** a general sectioned document (the original design doc template), with section navigation, version switcher, and reading progress.
- **PR review:** one page per PR. On your own PR, each item is an Issue and a Fix; on someone else's, a review comment with an optional suggestion. Each item has Copy, Resolve, Ignore, and Comment.

- **GitHub diff:** open [Local changes](http://127.0.0.1:8877/pages/github-diff/local.html) to review the checkout where you started the server, or specify `--repo PATH`. Its ☰ menu switches to another worktree's uncommitted changes or to a branch compared with `origin/main`, including your unpushed commits on `main`. This read-only view needs Git on PATH; no GitHub credentials or network access are needed.

![The GitHub diff template: a branch's changed files with a file tree, and a review thread on one line where a reviewer suggested a change and Claude replied that it applied it](docs/images/github-diff.png)

*The GitHub diff template: review your agent's changes before you commit, the way you'd review a pull request. Comment on a line or a range of lines, or suggest the exact replacement; the agent reads the thread, edits the file, and replies. Use the ☰ menu to pick what to review: a worktree's uncommitted changes, or a whole branch compared with `origin/main`.*

Press **Ctrl+Shift+F** (Cmd+Shift+F on a Mac) on any page, or use the box on the home page, to search every artifact by title, group and text. Opening a result scrolls to the matching text.

Document review pages have the comments panel on the right: select text and use the **Comment** button beside it, or, on a PR review, a card's **Comment** button. Templates without their own page sidebar get a button in the top-left corner that lists the template's pages. See [template authoring](docs/templates.md) to add your own.

## Use it with your coding agent

Your agent reads and answers the comments with the `artifact-manager` command. `artifact-manager guide` prints the full instructions for agents: watching a group of pages, how to handle each kind of comment, PR review items, and creating pages. Point your agent at it from the instruction file it reads in **your** project:

| Agent | Reads | Add |
|---|---|---|
| Claude Code | `CLAUDE.md` | the snippet below to `CLAUDE.md` (or put it in `AGENTS.md` and add the line `@AGENTS.md` to `CLAUDE.md`) |
| Codex | `AGENTS.md` | the snippet below to `AGENTS.md` |
| pi | `AGENTS.md` or `CLAUDE.md` | the snippet below to either |
| Other agents | usually `AGENTS.md` | the snippet below to the file your agent reads |

```markdown
## Review comments (Artifact Manager)

I review your work as pages in Artifact Manager (http://127.0.0.1:8877/) and leave comments there.
Before watching, answering, or creating review pages, run `artifact-manager guide` and follow it.
```

Then ask the agent, for example, "watch the comments on Samples". The commands it uses:

```sh
artifact-manager watch --list                                   # groups, pages, unanswered comments, who is watching
artifact-manager watch --group "Samples" --session <id>         # one line per new comment or reply, in the background
artifact-manager watch --group "Samples" --session <id> --once  # what is waiting, for agents that can't stream output
artifact-manager search checkout retries                        # find artifacts by title, group and text
artifact-manager comment reply <comment-id> "Done: ..."         # reply as the agent
artifact-manager comment addressed <comment-id>                 # also: resolve, working, list, status, items
```

How it runs differs by agent only in the background step. Claude Code streams the watcher with its Monitor tool and is woken for each new comment. An agent that can run a background process and read its output does the same. Otherwise it checks with `--once` when you ask it to. An idle watch never calls a model.

Each page is answered by one session at a time, so two agents never reply to the same comment; one session can watch any number of pages (`--doc <id>` for each, or `--group` for all of a group), and a second session asking for a page that's taken gets an error. Replies show under the agent's name: Claude, OpenAI, or Agent (set `ARTIFACT_MANAGER_AGENT` to choose). These commands use the same API and print the same lines as the original docs viewer's `watch_comments.py` and `comment.py`.

This repository's own [`AGENTS.md`](AGENTS.md) (and `CLAUDE.md`, which imports it) is for agents working on Artifact Manager itself.

The app keeps its own data: documents, comments, and versions from the original docs viewer are not imported, and the two use separate ports.

## Development

- [Template authoring](docs/templates.md)
- [Design and next steps](docs/implementation.md)
- Unit tests: `python -m unittest discover -s tests`
- Browser tests (Playwright; set `PLAYWRIGHT_CHROMIUM_PATH` if needed): `tests/native_page.py`, `tests/artifact_template_1_page.py`, `tests/pr_review_page.py`, `tests/template_defaults.py`, `tests/versions_page.py`, `tests/search_page.py`

This preview does not yet include artifact creation in the browser or publishing. Versions are saved for Confluence docs only, by the agent (`artifact-manager comment snapshot`).

## License

[MIT](LICENSE)
