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

## 2. Watch a group for comments

Pages belong to a group (`data-group` on the page's `<body>`, or the template's name). `watch --list` shows each group, its pages, the unanswered comments, and which session is watching it. Watch the group of the pages you are working on, or the group the user names:

```sh
artifact-manager watch --group "<group>" --session <id>
```

- `<id>` is a stable id for your session: use the same one every time you restart the watch.
- It prints one line per event: `NEW COMMENT [...] id=... by ... on ...: text` or `NEW REPLY [...] comment=...`. Lines starting `UNHANDLED` were already waiting when the watch started, so nothing is lost between watches.
- Run it in the background so it doesn't block you, in whatever way your agent streams a background process's output (in Claude Code, the Monitor tool). It never calls a model while idle.
- If your agent can't stream background output, run it with `--once` whenever the user asks you to check: it prints what is waiting and exits.
- Only one session answers a group. `GROUP HELD ... by session X` means another session has it: tell the user, and pass `--take-over` only if they want you to take it. `LOST ...` means another session took over: stop replying on that group.
- If a watch has been quiet for hours, say so and offer to stop rather than restarting it forever.

### Watch from an existing Codex conversation

When the user asks for comments to wake an idle Codex conversation, use its exact thread UUID:

```sh
artifact-manager watch --group "<group>" --codex-thread "<thread-uuid>"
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
- **A clear request is applied directly** ("remove that", "rename this to X", "yes" to a change you proposed): make the change, reply briefly with what you did, and mark the comment addressed.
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

Replies are posted under your model's maker (Claude, OpenAI) or as Agent. Set `ARTIFACT_MANAGER_AGENT` to choose the name.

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

The GitHub diff page (`/pages/github-diff/local.html`) shows local changes in the repository the server was started in, and the user comments on lines the way they do on a GitHub pull request. The menu button beside its heading lists what it can show: each worktree's uncommitted changes, and each branch compared with the base branch (`main` or `master`). Each of these views has its own comments. Their group is "GitHub diff", and their comments arrive as:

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

Pages live in template folders under the workspace, `~/.artifact-manager/templates/` by default (`artifact-manager guide` prints the paths on this machine). To make a page:

1. Pick a template and copy one of its pages from the bundled templates into a template folder of your own in the workspace, for example `~/.artifact-manager/templates/reviews/`.
2. List the page in that folder's `template.json` (`{"name": "...", "version": 1, "pages": [{"id": "...", "title": "...", "file": "....html"}]}`), with the same `sidebar` and `comments` settings as the template you copied.
3. Set its group with `data-group` on `<body>`, and write the content. Pages are written as plain HTML; the app adds the page list and the comments panel.
4. Give the user the link: `http://127.0.0.1:8877/pages/<template>/<page>.html`. Its comment id (`<doc>` above) is `<template>--<page>`.

The format of each template's content (sections, item lines, version panes) is described in a comment at the top of its page files.
