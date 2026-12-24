"""Adapt the original viewer's comment and item protocol to the shared store."""
from datetime import datetime, timezone
import re
import threading
import time
from urllib.parse import parse_qs, urlsplit


# The original viewer names a page by its data-doc id; `docs` maps it to the store key, template/page.
_ROUTE = re.compile(r"/api/comments(?:/([0-9a-f]{32})(/replies)?)?")
_COMMENT_ID = re.compile(r"[0-9a-f]{32}")
_ITEM_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,39}")
_ITEM_STATES = ("open", "requested", "changed", "resolved", "ignored")


def text_field(data, key, size):
    """An optional text field of a request: stripped, or None when missing or blank."""
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > size:
        raise ValueError("invalid " + key)
    return value.strip() or None


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _message(row):
    return {"id": row["id"], "body": row["body"], "author": row["author"],
            "agent": row["agent"], "created_at": row["created"]}


def _thread(doc, row):
    thread = dict(_message(row), doc=doc, quote=row["quote"], item=row["item"],
                  start=row["start"], resolved=row["resolved"], addressed=row["addressed"],
                  working_at=row["working_at"], replies=[])
    if row["working_author"]:
        thread["working_author"] = row["working_author"]
    return thread


def _threads(comments, docs, doc):
    """A page's threads by root id, and the root id of every message."""
    roots, owners = {}, {}
    # The store lists in insertion order: a parent always precedes its replies.
    for row in comments.list(docs[doc]):
        key, parent = row["id"], row["parent"]
        if parent is None:
            roots[key] = _thread(doc, row)
            owners[key] = key
        else:
            root = owners[key] = owners[parent]
            roots[root]["replies"].append(dict(_message(row), parent_id=None if parent == root else parent))
    return roots, owners


def _roots(comments, docs, doc):
    roots, _ = _threads(comments, docs, doc)
    return roots


def _doc(docs, value):
    if value not in docs:
        raise LookupError("page not found")
    return value


def _query_page(docs, query):
    """The store key of the page named by ?doc=."""
    if "doc" not in query:
        raise ValueError("doc is required")
    return docs[_doc(docs, query["doc"][0])]


def _find(comments, docs, root):
    page = comments.page_of_thread(root)
    for doc, key in docs.items():
        if key == page:
            return doc, *_threads(comments, docs, doc)
    raise LookupError("root comment not found")


def _update_thread(comments, docs, doc, root, data):
    """PATCH a thread with the original server's fields; agents use addressed, working and item."""
    if type(data.get("resolved")) is bool:
        comments.resolve(docs[doc], root, data["resolved"])
    fields = {}
    if type(data.get("addressed")) is bool:
        fields["addressed"] = data["addressed"]
    if "item" in data:
        fields["item"] = text_field(data, "item", 600)
    if type(data.get("working")) is bool:
        if data["working"]:
            fields["working_at"] = _now()
            fields["working_author"] = text_field(data, "working_author", 80)
        else:
            fields["working_at"] = None
            fields["working_author"] = None
    if fields:
        comments.update_thread(docs[doc], root, **fields)
    return _roots(comments, docs, doc)[root]


def _add_message(comments, docs, doc, root, owners, data):
    """Start a thread on `doc` (no root), or reply in the thread `root`."""
    body = text_field(data, "body", 5000)
    if not body:
        raise ValueError("comment text is required")
    parent = text_field(data, "parent_id", 32)
    reply_to = text_field(data, "reply_to", 32)
    if reply_to:
        if parent or not root or owners.get(reply_to) != root or data.get("agent") is not True:
            raise ValueError("reply_to must identify a comment in this thread for an agent reply")
        parent = reply_to if reply_to != root else ""
    if parent and (not root or parent == root or owners.get(parent) != root):
        raise ValueError("parent_id must be a reply on this comment")
    quote, item = text_field(data, "quote", 2000), text_field(data, "item", 600)
    if sum(bool(target) for target in (root, quote, item)) > 1:
        raise ValueError("choose one comment target")
    author = text_field(data, "author", 80) or "Reviewer"
    agent = data.get("agent") is True
    row = comments.add(docs[doc], dict(body=body, author=author, agent=agent,
                                       parent=parent or root, quote=quote, item=item, start=data.get("start")),
                       reply_once_in=root if reply_to else None)
    # Like the original server: a human message starts the "is replying" indicator; an agent's ends it.
    thread_id = root or row["id"]
    if not reply_to:
        comments.update_thread(docs[doc], thread_id, working_at=None if agent else _now(), working_author=None)
    return 201, _roots(comments, docs, doc)[thread_id]


def _comments(handler, method, root, query, comments, docs):
    data = handler._payload() if method in ("POST", "PATCH") else {}
    if method == "GET":
        if "doc" not in query:
            commented = set(comments.pages(""))
            return 200, [thread for doc, key in docs.items() if key in commented
                         for thread in _roots(comments, docs, doc).values()]
        return 200, list(_roots(comments, docs, _doc(docs, query["doc"][0])).values())
    if not root:
        if "doc" not in data:
            raise ValueError("doc is required")
        return _add_message(comments, docs, _doc(docs, data["doc"]), None, {}, data)
    doc, _, owners = _find(comments, docs, root)
    if method == "DELETE":
        comments.delete(docs[doc], root)
        return 200, {"ok": True}
    if method == "PATCH":
        return 200, _update_thread(comments, docs, doc, root, data)
    return _add_message(comments, docs, doc, root, owners, data)


class Leases:
    """Which agent session answers each artifact's comments: doc -> {"session", "renewed", "agent_author"}.

    One session per artifact, and a session may hold any number of them. A session asking for an
    artifact another live session holds is refused (409) and gets none of what it asked for, unless it
    takes them over; with "partial" (used when a watcher renews) it gets the free ones and is told
    which are held. In memory only: watchers renew every few seconds and a lease lapses after TTL
    seconds, so after a restart the next renewal claims it again.

    The original API named a group instead of artifacts; that still works and means every page of the
    group. GET also answers by group, for pages that ask by their data-group: the lease of the asking
    page (from its Referer) or, otherwise, one session holding every page of the group.
    """
    TTL = 60

    def __init__(self):
        self._leases, self._lock = {}, threading.Lock()

    def _live(self):
        now = time.time()
        for doc in [doc for doc, lease in self._leases.items() if lease["renewed"] < now - self.TTL]:
            del self._leases[doc]
        return {doc: {"session": lease["session"], "age": int(now - lease["renewed"]),
                      "agent_author": lease["agent_author"]}
                for doc, lease in self._leases.items()}

    @staticmethod
    def _groups(listed):
        groups = {}
        for page in listed:
            groups.setdefault(page["group"], []).append(page["doc"])
        return groups

    def _by_group(self, handler, live, listed):
        result = {}
        for group, docs in self._groups(listed).items():
            sessions = {live[doc]["session"] for doc in docs if doc in live}
            if len(sessions) == 1 and all(doc in live for doc in docs):
                result[group] = live[docs[0]]
        # The asking page's own lease, or none, wins over its group's.
        referer = urlsplit(handler.headers.get("Referer") or "")
        target = parse_qs(referer.query).get("target", [""])[0]
        target_query = "target=" + target if target else ""
        for page in listed:
            file, _, page_query = page["file"].partition("?")
            if "/" + file != referer.path or page_query != target_query:
                continue
            if page["doc"] in live:
                result[page["group"]] = live[page["doc"]]
            else:
                result.pop(page["group"], None)
        return result

    def _release(self, query, listed):
        """DELETE ?session=...: drop the session's leases, or only those of the given docs and groups."""
        session = query.get("session", [""])[0]
        groups = self._groups(listed)
        docs = query.get("doc", []) + [doc for group in query.get("group", []) for doc in groups.get(group, [])]
        for doc, lease in list(self._leases.items()):
            if lease["session"] == session and (not docs or doc in docs):
                del self._leases[doc]

    def _claim(self, data, live, listed):
        """POST {session, docs or group, take_over, partial, agent_author}: claim or renew leases."""
        session = text_field(data, "session", 100)
        docs = data.get("docs")
        if docs is None and isinstance(data.get("group"), str):
            docs = self._groups(listed).get(data["group"], [])
            if not docs:
                raise LookupError("no pages in group %r" % data["group"])
        if (not session or not isinstance(docs, list) or not docs or len(docs) > 1000
                or not all(isinstance(doc, str) and 0 < len(doc) <= 200 for doc in docs)):
            raise ValueError("session and docs (1 to 1000 artifact ids) are required")
        docs = list(dict.fromkeys(docs))
        take_over = data.get("take_over") is True
        partial = data.get("partial") is True
        held = {doc: live[doc] for doc in docs if doc in live and live[doc]["session"] != session}
        if held and not take_over and not partial:
            first = next(iter(held.values()))
            return 409, {"held": held, "held_by": first["session"], "age": first["age"],
                         "error": "%d artifact(s) are watched by another session" % len(held)}
        if take_over:
            granted = docs
            previous = {doc: lease["session"] for doc, lease in held.items()}
            still_held = {}
        else:
            granted = [doc for doc in docs if doc not in held]
            previous = {}
            still_held = held
        author = text_field(data, "agent_author", 80)
        now = time.time()
        for doc in granted:
            self._leases[doc] = {"session": session, "renewed": now, "agent_author": author}
        return 200, {"session": session, "granted": granted, "held": still_held,
                     "previous": previous, "group": data.get("group")}

    def serve(self, handler, method, query, listed=()):
        with self._lock:
            live = self._live()
            if method == "GET":
                return 200, {**self._by_group(handler, live, listed), **live}
            if method == "DELETE":
                self._release(query, listed)
                return 200, {"ok": True}
            return self._claim(handler._payload(), live, listed)


def _reactions(handler, method, query, comments, docs):
    data = handler._payload() if method == "POST" else {}
    doc = data.get("doc") if method == "POST" else query.get("doc", [None])[0]
    if not isinstance(doc, str) or not doc.strip():
        raise ValueError("doc is required")
    page = docs[_doc(docs, doc)]
    if method == "GET":
        return 200, comments.reactions(page)
    key = data.get("id")
    if not isinstance(key, str) or not _COMMENT_ID.fullmatch(key):
        raise ValueError("invalid comment id")
    author = text_field(data, "author", 80)
    if not author:
        raise ValueError("author is required")
    return 200, comments.toggle_reaction(page, key, data.get("emoji"), author)


def _items(handler, method, query, comments, docs):
    if method == "GET":
        return 200, comments.item_states(_query_page(docs, query))
    data = handler._payload()
    ids, status = data.get("ids"), data.get("status")
    if (not isinstance(ids, list) or not ids or len(ids) > 100 or status not in _ITEM_STATES
            or any(not isinstance(key, str) or not _ITEM_ID.fullmatch(key) for key in ids)):
        raise ValueError("doc, ids and status (%s) are required" % "|".join(_ITEM_STATES))
    return 200, comments.set_item_states(docs[_doc(docs, data.get("doc"))], ids, status)


def _description(handler, method, query, comments, docs):
    """A GitHub diff view's pull request description: GET ?doc=..., or POST {doc, title, body, author}."""
    if method == "GET":
        return 200, comments.description(_query_page(docs, query)) or {}
    data = handler._payload()
    title, body, author = data.get("title"), data.get("body"), data.get("author")
    if (not isinstance(title, str) or not title.strip() or len(title) > 256 or not isinstance(body, str)
            or len(body) > 65536 or not isinstance(author, str) or not author.strip() or len(author) > 80):
        raise ValueError("doc, title (1-256), body (up to 65536) and author are required")
    return 200, comments.set_description(docs[_doc(docs, data.get("doc"))], title.strip(), body.strip(),
                                         author.strip())


# The endpoints besides /api/comments and /api/leases: path -> (function, methods).
_ENDPOINTS = {
    "/api/description": (_description, ("GET", "POST")),
    "/api/items": (_items, ("GET", "PATCH")),
    "/api/reactions": (_reactions, ("GET", "POST")),
}


def _comment_methods(root, replies):
    if replies:
        return ("POST",)
    if root:
        return ("PATCH", "DELETE")
    return ("GET", "POST")


def _route(handler, method, path, query, comments, pages, leases):
    """Answer a request as (status, result), or None when it is not one of these endpoints."""
    if path == "/api/leases":
        if method not in ("GET", "POST", "DELETE"):
            return None
        return leases.serve(handler, method, query, pages.listed(comments))
    if path in _ENDPOINTS:
        endpoint, methods = _ENDPOINTS[path]
        if method not in methods:
            return None
        return endpoint(handler, method, query, comments, pages.doc_keys(comments))
    match = _ROUTE.fullmatch(path)
    if not match:
        return None
    root, replies = match.groups()
    if method not in _comment_methods(root, replies):
        return None
    return _comments(handler, method, root, query, comments, pages.doc_keys(comments))


def handle(handler, method, path, query, comments, pages, leases):
    try:
        response = _route(handler, method, path, query, comments, pages, leases)
    except ValueError as error:
        response = 400, {"error": str(error)}
    except LookupError as error:
        response = 404, {"error": str(error)}
    if response is None:
        return False
    status, result = response
    handler._json(status, result)
    return True
