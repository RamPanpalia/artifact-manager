"""Agent-side commands: watch artifacts' comments and answer them.

These talk to a running Artifact Manager over the same local API as the original docs viewer's
scripts (watch_comments.py and comment.py), with the same output, so an agent's instructions carry over.

    artifact-manager watch --doc <doc> [--doc <doc>...] --session <id> [--take-over]   # one line per new comment
    artifact-manager watch --group "<group>" --session <id>     # every page of a group, including later ones
    artifact-manager watch --group "<group>" --session <id> --once            # print what is waiting, then exit
    artifact-manager watch --list                                # groups, pages, unanswered, who watches each

Each artifact (page) is answered by one session; one session can watch many.
    artifact-manager search <words>                              # artifacts by title, group and text
    artifact-manager guide                                                  # how agents should use all this
    artifact-manager comment reply <comment_id> "<text>" [--to-latest]
    artifact-manager comment addressed|resolve|working <comment_id>
    artifact-manager comment list [doc]
    artifact-manager comment status <doc> <open|requested|changed|resolved|ignored> <item_id>...
    artifact-manager comment items <doc>
    artifact-manager comment snapshot <doc> "<note>"        # save the page as its next version
    artifact-manager comment published <doc> <version>      # which version is on Confluence ("Changes" compares with it)

All take --port (default: the PORT environment variable, else 8877).
"""
import http.client
import json
import os
from pathlib import Path
import signal
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

DEFAULT_PORT = int(os.environ.get("PORT", "8877"))
RENEW_EVERY = 10  # seconds between lease renewals; the server drops a lease after 60
# What a request raises when the server is down, too slow, or cuts its answer short.
UNREACHABLE = (OSError, http.client.HTTPException, ValueError)


def say(line):
    """Print one line of watch output at once: agents read it as it streams."""
    print(line, flush=True)


def error_text(status, result):
    return "error %d: %s" % (status, result.get("error", result))


def exit_with_error(status, result):
    sys.exit(error_text(status, result))


def exit_unreachable(error):
    sys.exit("comments server unreachable: %s" % error)


class Client:
    def __init__(self, port):
        self.base = "http://127.0.0.1:%d" % port

    def call(self, method, path, body=None, timeout=5):
        """(status, JSON) for a request; HTTP errors are returned, not raised."""
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(self.base + path, data=data, method=method,
                                         headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as error:
            return error.code, json.load(error)

    def ok(self, method, path, body=None, timeout=5):
        """The JSON of a successful request; exits with the server's error otherwise."""
        try:
            status, result = self.call(method, path, body, timeout)
        except UNREACHABLE as error:
            exit_unreachable(error)
        if status >= 400:
            exit_with_error(status, result)
        return result

    def poll(self, path):
        """The JSON at `path`, for a caller that waits out an outage; an error answer is one too."""
        status, result = self.call("GET", path)
        if status >= 400:
            raise OSError(error_text(status, result))
        return result


def agent_author():
    """The name agent replies are posted under: the model's maker, from the agent's environment."""
    if os.environ.get("ARTIFACT_MANAGER_AGENT"):
        return os.environ["ARTIFACT_MANAGER_AGENT"]
    provider = os.environ.get("PI_PROVIDER", "").lower()
    model = os.environ.get("PI_MODEL", "").lower().rsplit("/", 1)[-1]
    if provider.startswith("openai") or model.startswith("gpt-"):
        return "OpenAI"
    if provider.startswith("anthropic") or model.startswith("claude-") or not (provider or model):
        return "Claude"
    return "Agent"


def is_agent(message):
    """Whether an agent wrote it: these commands say so when they post. A person may have any name."""
    return message.get("agent") is True


def has_agent_reply(comment):
    return any(is_agent(reply) for reply in comment["replies"])


def unanswered(comment):
    return (not is_agent(comment) and not comment["resolved"] and not comment.get("addressed")
            and not has_agent_reply(comment))


# ---------- watch ----------

def list_groups(client):
    pages = client.ok("GET", "/api/pages")
    comments = client.ok("GET", "/api/comments")
    leases = client.ok("GET", "/api/leases")
    groups = {}
    for page in pages:
        groups.setdefault(page["group"] or "(no group)", []).append(page["doc"])
    for group, docs in sorted(groups.items()):
        open_count = sum(1 for c in comments if c["doc"] in docs and unanswered(c))
        print("%s — %d page(s), %d unanswered" % (group, len(docs), open_count))
        for doc in docs:
            lease = leases.get(doc)
            if lease:
                owner = "watched by %s (%ss ago)" % (lease["session"], lease["age"])
            else:
                owner = "not watched"
            print("    %s  %s" % (doc, owner))


def events(comments, docs):
    """Event lines keyed by message id, and the ids still waiting for an agent."""
    lines, pending = {}, set()
    for c in comments:
        if c["doc"] not in docs:
            continue
        if not is_agent(c):
            if c.get("item"):
                target = "item " + c["item"]
            else:
                target = (c["quote"] or "(page)")[:80]
            lines[c["id"]] = "NEW COMMENT [%s] id=%s by %s on %r: %s" % (c["doc"], c["id"], c["author"], target,
                                                                         c["body"])
            if not c.get("addressed") and not has_agent_reply(c):
                pending.add(c["id"])
        for r in c["replies"]:
            if not is_agent(r):
                lines[r["id"]] = "NEW REPLY [%s] comment=%s by %s: %s" % (c["doc"], c["id"], r["author"], r["body"])
        if has_agent_reply(c):
            # The user's replies after the agent's last one are still waiting.
            for r in reversed(c["replies"]):
                if is_agent(r):
                    break
                pending.add(r["id"])
    return lines, pending


def report_lease_changes(result, held, skipped):
    """Print what a lease renewal changed (artifacts lost, skipped or added); returns the artifacts now held."""
    for doc, lease in result["held"].items():
        if doc in held:
            say("LOST %s to session %s; stop answering its comments from this session." % (doc, lease["session"]))
        elif doc not in skipped:
            say("SKIPPED %s: session %s watches it." % (doc, lease["session"]))
        skipped.add(doc)
    added = [d for d in result["granted"] if d not in held]
    if added:
        say("WATCHING also %s" % ", ".join(added))
    return list(result["granted"])


def print_new_events(comments, held, seen, reported):
    """Print each event on the held artifacts once. Updates `seen` (event ids) and `reported` (docs)."""
    fresh = [d for d in held if d not in reported]
    if fresh:
        # Newly watched artifacts: report what was already waiting, not their whole history.
        current, pending = events(comments, set(fresh))
        for key in pending:
            say("UNHANDLED " + current[key].replace("\n", " "))
        seen.update(current)
        reported.update(fresh)
    current, _ = events(comments, set(held))
    for key, line in current.items():
        if key not in seen:
            say(line.replace("\n", " "))
    seen.update(current)


def watch(client, group, session, take_over, once=False, codex=None, docs=()):
    """Watch the comments of some artifacts: the given docs, and every page of `group` (new ones too).

    Each artifact is answered by one session. Asking for one another session watches fails with
    ARTIFACT HELD, unless --take-over; while watching, artifacts that appear in the group later are
    added, or reported as SKIPPED when another session already watches them.
    """
    author = "Codex" if codex else agent_author()
    fixed = list(dict.fromkeys(docs))

    def wanted(pages):
        in_group = [p["doc"] for p in pages if group and p["group"] == group and p["doc"] not in fixed]
        return fixed + in_group

    def claim(names, force=False, partial=False):
        return client.call("POST", "/api/leases", {"docs": names, "session": session, "take_over": force,
                                                  "partial": partial, "agent_author": author})

    def release(*_):
        try:
            client.call("DELETE", "/api/leases?" + urllib.parse.urlencode({"session": session}))
        finally:
            sys.exit(0)

    down = False

    def wait_out(error):
        """Report an outage once, then wait before the next try; --once stops instead."""
        nonlocal down
        if once:
            exit_unreachable(error)
        if not down:
            say("comments server unreachable: %s" % error)
            down = True
        time.sleep(2)

    while True:
        try:
            names = wanted(client.poll("/api/pages"))
            if not names:
                sys.exit("Nothing to watch: no pages in group %r. Name artifacts with --doc." % group)
            status, result = claim(names, take_over)
            break
        except UNREACHABLE as error:
            wait_out(error)
    if status == 409:
        for doc, lease in result["held"].items():
            say("ARTIFACT HELD %s is watched by session %s (active %ss ago)" % (doc, lease["session"], lease["age"]))
        say("Not watching. Each artifact is answered by one session: leave these out, or re-run with --take-over "
            "to take them.")
        sys.exit(2)
    if status >= 400:
        exit_with_error(status, result)
    held = list(result["granted"])
    taken = ""
    if result.get("previous"):
        taken = " (taken over: %s)" % ", ".join("%s from %s" % kv for kv in result["previous"].items())
    say("WATCHING %d artifact(s) as session %s%s: %s" % (len(held), session, taken, ", ".join(held)))
    signal.signal(signal.SIGTERM, release)
    signal.signal(signal.SIGINT, release)

    seen, reported, skipped = set(), set(), set()
    renewed = time.time()
    while True:
        renewal = None
        try:
            pages = client.poll("/api/pages")
            comments = client.poll("/api/comments")
            if time.time() - renewed >= RENEW_EVERY:
                status, result = claim(wanted(pages), partial=True)
                if status < 400:
                    renewal = result
                renewed = time.time()
        except UNREACHABLE as error:
            wait_out(error)
            continue
        if down:
            say("server back up")
            down = False
        if renewal:
            held = report_lease_changes(renewal, held, skipped)
            if not held:
                say("LOST every artifact; stopping.")
                sys.exit(3)
        if codex:
            codex.deliver(comments, set(held))
        else:
            print_new_events(comments, held, seen, reported)
        if once:
            release()
        time.sleep(2)


# ---------- search ----------

def search(client, words):
    """Print the artifacts that contain every word: title and group, link, comment id, and the matching line."""
    # The first search after a start reads every page, which takes a while in a large workspace.
    found = client.ok("GET", "/api/search?" + urllib.parse.urlencode({"q": words}), timeout=60)
    shown = "" if found["total"] == len(found["results"]) else ", the best %d shown" % len(found["results"])
    print("%d artifact(s) match%s" % (found["total"], shown))
    for result in found["results"]:
        print("%s — %s" % (result["title"], result["group"]))
        print("    %s/%s" % (client.base, result["file"]))
        print("    %s" % result["doc"])
        if result["snippet"]:
            print("    %s" % result["snippet"])


# ---------- comment ----------

MARKS = {"addressed": "addressed", "resolve": "resolved", "working": "working"}  # command -> comment field


def comment(client, command, args):
    if command == "reply":
        body = {"author": args.author or agent_author(), "agent": True, "body": args.text}
        if args.to_comment:
            body["reply_to"] = args.to_comment
        if args.to_latest:
            thread = next((c for c in client.ok("GET", "/api/comments") if c["id"] == args.id), None)
            user_replies = [r["id"] for r in thread["replies"] if not is_agent(r)] if thread else []
            if user_replies:
                body["parent_id"] = user_replies[-1]
        print("replies:", len(client.ok("POST", "/api/comments/%s/replies" % args.id, body)["replies"]))
    elif command in MARKS:
        field = MARKS[command]
        payload = {field: True}
        shown = field
        if command == "working":
            payload["working_author"] = agent_author()
            shown = "working_at"
        print(command, client.ok("PATCH", "/api/comments/%s" % args.id, payload).get(shown))
    elif command == "list":
        query = "?doc=%s" % urllib.parse.quote(args.doc) if args.doc else ""
        for c in client.ok("GET", "/api/comments" + query):
            if c.get("resolved"):
                flag = "done"
            elif c.get("addressed"):
                flag = "addressed"
            else:
                flag = "open"
            on = " on %s" % c["item"] if c.get("item") else ""
            print("%s [%s]%s %s: %s (%d replies)" % (c["id"], flag, on, c["author"], c["body"][:70], len(c["replies"])))
    elif command == "describe":
        body = args.body if args.body is not None else sys.stdin.read()
        saved = client.ok("POST", "/api/description", {"doc": args.doc, "title": args.title, "body": body,
                                                       "author": agent_author()})
        print("description %s: %s" % (args.doc, saved["title"]))
    elif command == "status":
        page = client.ok("PATCH", "/api/items", {"doc": args.doc, "status": args.status, "ids": args.ids})
        print(", ".join("%s=%s" % (i, page[i]["status"]) for i in args.ids))
    elif command == "items":
        states = client.ok("GET", "/api/items?doc=%s" % urllib.parse.quote(args.doc))
        for item_id, state in sorted(states.items(), key=lambda kv: (len(kv[0]), kv[0])):
            print("%s %s (%s)" % (item_id, state["status"], state["updated_at"]))
    elif command == "snapshot":
        body = {"doc": args.doc, "note": args.note}
        if args.file:
            body["file"] = args.file
        print("saved v%d" % client.ok("POST", "/api/versions", body)["versions"][-1]["v"])
    elif command == "published":
        saved = client.ok("POST", "/api/versions/published", {"doc": args.doc, "v": args.version})
        print("published = v%d" % saved["published"])


def add_parsers(subparsers):
    """Register the watch, search, comment and guide subcommands on the CLI."""
    port = dict(type=int, default=DEFAULT_PORT, help="Artifact Manager port (default: $PORT or 8877)")

    watch_parser = subparsers.add_parser(
        "watch", help="stream new comments and replies on a group of pages, one line each",
        description="Stream new comments and replies for one group of pages, one line per event. On start it "
        "also reports anything still unanswered. Only one session answers a group: the watcher holds a lease on it.")
    watch_parser.add_argument("--doc", action="append", default=[], metavar="DOC",
                              help="an artifact to watch, by its comment id (data-doc); repeat for several")
    watch_parser.add_argument("--group",
                              help="watch every page of this group (data-group), including pages added later")
    watch_parser.add_argument("--session", help="a stable id for this agent session, the same on every re-arm")
    watch_parser.add_argument("--take-over", action="store_true",
                              help="take the artifacts from the session watching them")
    watch_parser.add_argument("--list", action="store_true",
                              help="list groups, their pages, unanswered comments and owner")
    watch_parser.add_argument("--once", action="store_true",
                              help="print what is waiting and exit "
                              "(for agents that cannot stream a background process)")
    watch_parser.add_argument("--codex-thread", metavar="ID",
                              help="send comments to this existing local Codex conversation when it is idle "
                              "(requires pwsh)")
    watch_parser.add_argument("--port", **port)
    watch_parser.set_defaults(run=run_watch)

    search_parser = subparsers.add_parser(
        "search", help="find artifacts by title, group and text",
        description="Find the artifacts that contain every word, in any order; part of a word is enough.")
    search_parser.add_argument("words", nargs="+")
    search_parser.add_argument("--port", **port)
    search_parser.set_defaults(run=run_search)

    comment_parser = subparsers.add_parser("comment", help="reply to comments, mark them, and set item status",
                                           description="Reply to and update comments, as an agent.")
    comment_parser.add_argument("--port", **port)
    commands = comment_parser.add_subparsers(dest="command", required=True, metavar="command")
    reply = commands.add_parser("reply", help="reply to a comment as the agent")
    reply.add_argument("id")
    reply.add_argument("text")
    target = reply.add_mutually_exclusive_group()
    target.add_argument("--to-latest", action="store_true", help="nest the reply under the user's last reply")
    target.add_argument("--to-comment", metavar="ID", help="answer this exact comment once (root or nested)")
    reply.add_argument("--author", help="display name for the agent reply")
    for name, text in (("addressed", "mark a comment addressed"), ("resolve", "resolve a comment"),
                       ("working", "show the agent as working on a comment")):
        commands.add_parser(name, help=text).add_argument("id")
    describe = commands.add_parser("describe", help="set a GitHub diff view's pull request description")
    describe.add_argument("doc", help="the view's doc id, e.g. github-diff--local@br.feature~retry")
    describe.add_argument("--title", required=True)
    describe.add_argument("--body", default=None, help="markdown; omit to read it from standard input")
    listing = commands.add_parser("list", help="list comments, optionally for one page")
    listing.add_argument("doc", nargs="?")
    status = commands.add_parser("status", help="set the status of review items")
    status.add_argument("doc")
    status.add_argument("status", choices=("open", "requested", "changed", "resolved", "ignored"))
    status.add_argument("ids", nargs="+")
    commands.add_parser("items", help="show review item statuses").add_argument("doc")
    snapshot = commands.add_parser("snapshot", help="save a Confluence-style page as its next version")
    snapshot.add_argument("doc")
    snapshot.add_argument("file", nargs="?", help="the page's file name, as the original script takes it (optional)")
    snapshot.add_argument("note", help="one line saying what changed")
    published = commands.add_parser("published", help="record which saved version is on Confluence")
    published.add_argument("doc")
    published.add_argument("version", type=int)
    comment_parser.set_defaults(run=run_comment)

    guide_parser = subparsers.add_parser(
        "guide", help="print the guide for coding agents",
        description="Print the guide that tells a coding agent how to watch and answer comments.")
    guide_parser.set_defaults(run=run_guide)


def run_watch(args, parser):
    client = Client(args.port)
    if args.codex_thread and (args.list or args.once or not (args.group or args.doc)):
        parser.error("--codex-thread requires --group or --doc and cannot be combined with --list or --once")
    if args.list:
        return list_groups(client)
    if args.codex_thread:
        return run_codex_watch(client, args, parser)
    if not (args.group or args.doc) or not args.session:
        parser.error("watch needs --session and --group or --doc (or --list)")
    watch(client, args.group, args.session, args.take_over, args.once, docs=args.doc)


def run_codex_watch(client, args, parser):
    """Watch, sending each comment to an existing Codex conversation instead of printing it."""
    from .codex_watch import CodexWatch

    try:
        thread_id = str(uuid.UUID(args.codex_thread))
    except ValueError:
        parser.error("--codex-thread must be the UUID of an existing Codex conversation")
    codex = CodexWatch(thread_id, args.port)
    try:
        codex.request()
    except RuntimeError as error:
        sys.exit(f"Could not attach to Codex: {error}")
    return watch(client, args.group, args.session or thread_id, args.take_over, codex=codex, docs=args.doc)


def run_search(args, parser):
    search(Client(args.port), " ".join(args.words))


def run_comment(args, parser):
    comment(Client(args.port), args.command, args)


def run_guide(args, parser):
    package = Path(__file__).parent.parent
    print(Path(__file__).with_name("guide.md").read_text(encoding="utf-8").rstrip())
    print("\n## Paths on this machine\n")
    print("- Bundled templates (copy pages from here): %s" % (package / "templates"))
    print("- Your templates (add your own here): %s" % (Path.home() / ".artifact-manager" / "templates"))
