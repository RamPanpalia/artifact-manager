# Template packs

A template is a directory with a manifest and one or more HTML pages. To add one, put it under `<workspace>/templates/<template-id>/` (the workspace defaults to `~/.artifact-manager`), then refresh the home page. For example:

```text
templates/
  meeting-notes/
    template.json
    demo.html
```

```json
{
  "name": "Meeting notes",
  "version": 1,
  "pages": [
    {"id": "demo", "title": "Sample meeting notes", "file": "demo.html"}
  ]
}
```

Use lowercase letters, digits, and hyphens for IDs and file stems. Keep page IDs stable: comments belong to the page. Built-in template IDs are reserved. An invalid pack is skipped and listed under `warnings` in `/api/catalog`.

Each page is served at `/pages/<template-id>/<page-id>.html`. Its comment ID (`data-doc`) is `<template-id>--<page-id>`, and its comment group is the page's `data-group` on `<body>`, or the template name. Agents watch comments by group.

## What every template gets

Write the page as it should look on its own. The app adds only what the template does not provide itself, and the page keeps its own look.

| Setting in `template.json` | Default | What the app does |
|---|---|---|
| `"sidebar"` | `"overlay"` | A button in the top-left corner opens an overlay sidebar listing the template's pages, with a link to all templates. Set `"own"` when the template has its own page sidebar (the Confluence doc does). |
| `"comments"` | `"text"` | Adds the comments panel on the right. Readers select any text and click **Comment**. Set `"items"` when the template has its own way of commenting, like the PR review template: comments then belong to items, and the page provides `window.cfItems` and a way to call `window.cfComment(itemId)` (see `artifact_manager/templates/pr-review/self.html`). |

Every page can be searched, and opens the search window with Ctrl+Shift+F. Its text is what the page file contains, except `<nav>` elements, elements with the `hidden` attribute, and text that a script adds.

The comments panel is the original viewer's comments-only mode (`/comments-only.css` and `/confluence.js`). Its styles load in a lower cascade layer, so the page's own CSS always wins and the page looks exactly as it does standalone. A page that already includes `/confluence.js` keeps its own panel markup and is served as is.

## Bundled templates

| Template | Page sidebar | Comments | Based on |
|---|---|---|---|
| Confluence doc | own (`"sidebar": "own"`) | selected text | the original Confluence-style doc template, content replaced only; served at `/pages/confluence-doc/sample.html` (the original viewer's `/confluence-docs/sample.html` redirects there) |
| artifact-template-1 | overlay | selected text | the original design doc template, content replaced only. A general sectioned document: contents sidebar, numbered sections, version switcher |
| PR review | overlay | items (`"comments": "items"`) | the original PR self-review template, extended to cover other people's PRs |
| GitHub diff | own | line comments | GitHub's pull request "Files changed" view, for the uncommitted changes in your checkout |

**GitHub diff** shows the working tree's changes (`git diff` against `HEAD`, plus untracked files) of the repository the server was started in, or `--repo PATH`, the way GitHub's "Files changed" tab does: file tree, unified and split views, syntax colours, Viewed, and expanding hidden lines 20 at a time or all at once. Hover a line and click **+** to comment on it, as in a GitHub review; drag the **+** across lines, or click a line number and shift-click another, to comment on several. Comments are GitHub-flavoured markdown, including ```` ```suggestion ```` blocks; threads take replies and can be resolved. A comment's item is `<path>:R<n>` (line `n` of the current file), `<path>:L<n>` (line `n` of the committed file), or a range such as `<path>:R38-R41`, so your agent knows exactly which line it is about; it answers in the thread and makes the change in your working tree. The ☰ button beside the heading switches what the page reviews: any worktree's uncommitted changes, or any branch compared with `origin/main` (as of your last fetch; local `main` without a remote) from where it forked, as its pull request would show it, so `main` itself shows what you haven't pushed, including the uncommitted changes of the worktree it is checked out in. You choose per review; each view keeps its own comments (`github-diff--local@<view id>`), and `GET /api/local-diff/targets` lists the views. Like a pull request, the page has **Conversation**, **Commits** (for a branch) and **Files changed** tabs: the Conversation tab holds the view's title and description, which you can edit on the page or your agent can write with `artifact-manager comment describe`, followed by the commits and comment threads. The page itself is read-only: it never stages, commits, or contacts GitHub.

**PR review** covers both kinds of PR review. `"own"` in the page's CONFIG block chooses the kind:

- `"own": true` (your own PR): each item is an **Issue** and a **Fix**, which you or the agent fix. To ask for a change, comment on the item; the agent sets its status (requested, changed) as it works.
- `"own": false` (someone else's PR): each item is a review **Comment**, with an optional **Suggestion**. There is no "In progress" status.

Each item has **Copy** (a review comment as GitHub markdown, ready to paste; on your own PR, the Issue and Fix), **Resolve**, **Ignore** and **Comment**. Item lines and the rest of the format are documented at the top of the template's pages. The sample pages are `self` (your own PR) and `teammate` (someone else's).
