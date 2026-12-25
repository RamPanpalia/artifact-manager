# Artifact Manager: guide for coding agents

The user reviews your work as pages in a local browser (Artifact Manager) and leaves comments on them. You read the comments and answer them with the `artifact-manager` command. This guide works the same for any agent (Claude Code, Codex, pi, and others).

## 1. Make sure the server is running

```sh
artifact-manager watch --list
```

If this prints `comments server unreachable` or a connection error, the server is not running. Ask the user to start it (`artifact-manager`, which serves <http://127.0.0.1:8877/>) or start it yourself as a background process. Every command takes `--port` if it uses another port.

There is one server for every session and every project, always on the same port. Run `artifact-manager` from your project's folder: if the server isn't running it starts; if it is, it adds your repository to it (`Added <path>`, or `already reviews` / `worktree of` when it was there already) and exits. So starting it is always safe, and your project's diffs appear in the menu on the GitHub diff page.

- Never start a server on another port, not even to try different code. If the port is taken by a different program, tell the user.
- `artifact-manager restart` stops the server and starts it again on the same port with the code of the folder you run it in. Use it only when you are changing Artifact Manager itself and the user wants to see your version; comments and the repository list are kept.
- `artifact-manager repos` lists the repositories the server reviews (`--remove <slug>` to drop one).

## 2. Watch your artifacts for comments

Each artifact (page) is answered by one session, and one session can watch as many artifacts as it likes. Watch the artifacts you made or were asked about, by their comment id (`data-doc`), or a whole group of them:

```sh
artifact-manager watch --doc <doc> [--doc <doc> ...] --session <id>
artifact-manager watch --group "<group>" --session <id>     # every page of the group, including pages added later
```

- Every page shows its group as a chip (click copies it), so the user may say "read the comments from group X": watch that group, or run it with `--once` for a one-off check.
- Pages belong to a group (`data-group` on the page's `<body>`, or the template's name). `watch --list` shows each group, its pages with their ids, the unanswered comments, and which session watches each page.
- A GitHub diff view's id is `github-diff--local@<view>` (no `@<view>` for the server's own checkout); the group of another repository's views is `GitHub diff · <slug>`.

- `<id>` is a stable id for your session: use the same one every time you restart the watch.
- It prints one line per event: `NEW COMMENT [...] id=... by ... on ...: text` or `NEW REPLY [...] comment=...`. Lines starting `UNHANDLED` were already waiting when the watch started, so nothing is lost between watches.
- Run it in the background so it doesn't block you, in whatever way your agent streams a background process's output (in Claude Code, the Monitor tool). It never calls a model while idle.
- If your agent can't stream background output, run it with `--once` whenever the user asks you to check: it prints what is waiting and exits.
- `ARTIFACT HELD <doc> is watched by session X` means another session answers that artifact, and the watch did not start. Tell the user; leave those artifacts out, or pass `--take-over` only if they want you to take them.
- `LOST <doc>` means another session took that artifact over: stop replying to its comments. `SKIPPED <doc>` means a page that joined your group is already watched by another session. `WATCHING also <doc>` means you now watch a new page of your group.
- If a watch has been quiet for hours, say so and offer to stop rather than restarting it forever.

### Find an artifact

When the user names a page loosely ("the retries doc"), find it by its title, group or text:

```sh
artifact-manager search checkout retries     # every word must be in it; part of a word is enough
```

It prints each match's title and group, link, comment id (`<doc>` in the other commands) and the matching line. In the browser, the user has the same search under Ctrl+Shift+F (Cmd+Shift+F on a Mac). Comments, saved versions and the code in GitHub diffs are not searched.

### Watch from an existing Codex conversation

When the user asks for comments to wake an idle Codex conversation, use its exact thread UUID:

```sh
artifact-manager watch --group "<group>" --codex-thread "<thread-uuid>"    # or --doc <doc> ...
```

The ID is the UUID in the current conversation's `codex://threads/<thread-uuid>` link. Confirm the
thread is the conversation the user selected for monitoring. This option uses the local Codex
App Server control socket (under `CODEX_HOME`, or `~/.codex`) and PowerShell 7 (`pwsh` on PATH).
The selected conversation must be open on that App Server. Use the regular `watch` command when
the Codex client does not expose that connection.

Keep the watcher process running while the user wants feedback delivered. It starts a turn only
when the selected conversation is idle. It sends a short, untrusted comment preview plus its IDs
and port to that conversation. The session reads any additional context, posts the reply, and
reports back in chat. Stop the watcher to stop waking the session.

Use an exact target to answer a delivered comment. The CLI skips an agent reply already saved
under that target. For a page comment, pass its ID as both the thread and comment ID.

```sh
artifact-manager comment reply <thread-id> --to-comment <comment-id> --author Codex -- "<reply>"
```

## 3. Handle each comment

- **A question gets an answer, not an edit.** Answer briefly in the thread. If the answer suggests a change, propose it in the same reply and wait.
- **A clear request is applied directly** ("remove that", "rename this to X", "yes" to a change you proposed): make the change, reply briefly with what you did, and mark the comment addressed. On a Confluence doc, save a version first and name it in the reply ("Done in v3: ..."); see section 7.
- **Anything ambiguous or tentative gets a question first** ("I guess…", "can we…?", or two possible readings). Ask in the thread and wait for the answer.
- **Check facts before stating them.** If a reply depends on code, read it first. If something is your inference rather than a source, say so.
- **Keep replies short:** 2 to 4 sentences, no tables or recaps.
- **Flag a convention break** before complying: say what it breaks, then do what the user decides.
- After answering, also tell the user in your chat, in 2 to 4 lines, what was asked and what you did.
- If you pick up a group in a new session, read the page (and any code it describes) before replying.

```sh
artifact-manager comment reply <comment-id> "text" [--to-latest]   # --to-latest nests under the user's latest reply
artifact-manager comment addressed <comment-id>
artifact-manager comment working <comment-id>                      # shows you as working on it during a long task
artifact-manager comment resolve <comment-id>                      # only when the user asks
artifact-manager comment list [<doc>]
```

Replies are posted under your model's maker (Claude, OpenAI) or as Agent. Set `ARTIFACT_MANAGER_AGENT` to choose the name. What makes a message an agent's is that this command posted it, not its name: a person called Claude is still a person.

## 4. PR review pages

Each item on a PR review page (`c1`, `c2`, …) has its own thread; comments on an item say `on 'item cN'`.

- **The user's own PR** (`"own": true`): an item is an Issue and a Fix. A comment on it such as "Make the change." is a change request. Read the item and its thread, follow the repository's own rules (branch, no commit without asking), make the change, reply with what changed and where, mark the comment addressed, and set the item to `changed`. The user resolves it. If the requested fix is wrong or incomplete, say so in the reply instead of editing the item.
- **Someone else's PR** (`"own": false`): an item is a review comment for the PR's author; the user copies it to GitHub. Do not change their code.
- Item text is never edited after it is written; amendments go into the item's thread.

```sh
artifact-manager comment status <doc> <open|requested|changed|resolved|ignored> <item-id>...
artifact-manager comment items <doc>
```

## 5. GitHub diff pages (file and line comments on local changes)

The **Add a file comment** button in a file header starts a discussion about the whole file.
Its item key is `<path>:file`. Use the plus beside a line to comment on a specific location.

The GitHub diff page (`/pages/github-diff/local.html`) shows local changes in the repository the server was started in, and the user comments on lines the way they do on a GitHub pull request. The menu button beside its heading lists what it can show: each worktree's uncommitted changes, and each branch compared with GitHub's main branch (`origin/main`, as of the last fetch; local `main` when there is no remote), so `main` itself shows the commits not pushed yet. Each of these views has its own comments. Their group is "GitHub diff", and their comments arrive as:

```text
NEW COMMENT [github-diff--local] id=... by <user> on 'item <path>:R<n>': <text>
NEW COMMENT [github-diff--local@br.feature~retry] id=... by <user> on 'item <path>:R<n>': <text>
```

- The part after `@` says which view the comment was made on. No `@`: the uncommitted changes of the server's own checkout. `wt.<folder>`: the uncommitted changes of that worktree. `br.<branch>` (with `/` written as `~`): that branch against the base. A view of another registered repository starts with that repository's slug: `shop.local`, `shop.wt.<folder>`, `shop.br.<branch>`. `curl -s http://127.0.0.1:8877/api/local-diff/targets` lists every view with its `id` and its `path`, the folder to edit (a branch has a path only while it is checked out). Edit files in that folder, not in your own checkout; if a branch isn't checked out anywhere, say so in the thread instead of switching branches.
- `<path>` is relative to the repository root. `R<n>` is line `n` of the file as it is now; `L<n>` is line `n` of the committed version (a removed line). A comment on several lines has a range, `R38-R41` (lines 38 to 41 of the current file) or `L37-R39` (from old line 37 to new line 39).
- Comments are GitHub-flavoured markdown. A ```` ```suggestion ```` block is the exact replacement the user proposes for the commented lines: apply it as written unless it is wrong, and say so in the thread if it is.
- Treat each comment as review feedback on that line: answer questions in the thread; for a clear request, change the file in the working tree, then reply with what you changed and mark the comment addressed. The user sees your change after pressing Refresh on the page.
- Don't stage, commit, or push unless the user asks; the page only shows the working tree.
- Each view also has a pull request description (its Conversation tab: a title and a markdown body), which the user can edit on the page. When the user asks you to describe your changes, write it for the view they are reviewing; the body is read from standard input when `--body` is left out:

  ```sh
  artifact-manager comment describe "github-diff--local@br.feature~retry" --title "Retry charges on gateway timeouts" --body "## Summary ..."
  ```

## 6. Create a page

Every page belongs to the template it was made from, and is served at `http://127.0.0.1:8877/pages/<template>/<page>.html`. Pages you make live in the workspace, `~/.artifact-manager/templates/` by default (`artifact-manager guide` prints the paths on this machine), in a folder named after the template. To make a page:

1. Pick a template, for example `confluence-doc`, and copy one of its bundled pages into the workspace folder of the same name: `~/.artifact-manager/templates/confluence-doc/<page>.html`. Name the file after the artifact (`checkout-retries.html`), not after the template. Don't make a new template folder for a page.
2. List the page in that folder's `template.json`, which holds only the pages you added: `{"pages": [{"id": "<page>", "title": "...", "file": "<page>.html"}]}`. Add to the list if the file exists; page ids must not repeat the template's own (`sample`, `self`, ...). The template's name and settings come from the bundled template.
3. Set its group with `data-group` on `<body>`, and write the content. Pages are written as plain HTML; the app adds the page list and the comments panel.
4. Give the user the link: `http://127.0.0.1:8877/pages/<template>/<page>.html`. Its comment id (`<doc>` above) is `<template>--<page>`.
5. Save a Confluence doc as v1: `artifact-manager comment snapshot <doc> "Initial version"` (section 7).

Make a new template folder (with `name`, `version`, and its own pages in `template.json`) only when the user asks for a new kind of page, not for a new artifact.

The format of each template's content (sections, item lines, version panes) is described in a comment at the top of its page files.

## 7. Versions of a Confluence doc

Each approved round of changes to a page made from `confluence-doc` becomes one new version, like Confluence's page history:

```sh
artifact-manager comment snapshot <doc> "<one line saying what changed>"   # prints "saved v3"
artifact-manager comment published <doc> <version>                         # after publishing that version to Confluence
```

- Save one version per round, not per edit, after editing the page. To undo something, make the change again and save a new version; saved versions are never edited.
- The page's header links to its history, `http://127.0.0.1:8877/history.html?doc=<doc>` (`&v=2` to view a version, `&v=1&compare=2` to compare two).
- The page's **Changes** button highlights what changed in the latest version, or since it if the page has unsaved edits. Once a version is recorded as published, it shows everything since that one. Add `?changes` to the page's link to open it that way.
- The bundled sample's history is fixed. Pages from other templates have no saved versions.
