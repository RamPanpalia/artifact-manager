---
name: artifact-manager
description: Use Artifact Manager to create local review pages, watch a review group, or read and answer comments on an artifact, including line comments on the GitHub diff page for a worktree's or branch's changes. Use when the user asks to review work through Artifact Manager, not for ordinary code review.
---

# Artifact Manager

Run `artifact-manager guide` and follow its current instructions for the requested task. If the CLI is not on PATH, run `python -m artifact_manager guide` from the Artifact Manager checkout and use that module invocation for subsequent commands. If neither is available, ask for the checkout location.

Use the page or group the user named. If the target is ambiguous, ask rather than acting on another review. Return the page URL when creating a page, and post review replies to the corresponding threads. Only start watching when requested.
