"""Adapt the original viewer's comment and item protocol to the shared store."""
from datetime import datetime, timezone
import re
import threading
import time
import urllib.parse


# The original viewer names a page by its data-doc id; `docs` maps it to the store key, template/page.
_ROUTE = re.compile(r"/api/comments(?:/([0-9a-f]{32})(/replies)?)?")
_ITEM_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,39}")
_ITEM_STATES = ("open", "requested", "changed", "resolved", "ignored")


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


def _doc(docs, value):
    if value not in docs:
        raise LookupError("page not found")
    return value


def _find(comments, docs, root):
    for doc in docs:
        roots, owners = _threads(comments, docs, doc)
        if root in roots:
            return doc, roots, owners
    raise LookupError("root comment not found")


def _comments(handler, method, root, query, comments, docs):
    from .server import text_field

    data = handler._payload() if method in ("POST", "PATCH") else {}
    if method == "GET":
        if "doc" not in query:
            return 200, [t for doc in docs for t in _threads(comments, docs, doc)[0].values()]
        return 200, list(_threads(comments, docs, _doc(docs, query["doc"][0]))[0].values())

    if root:
        doc, roots, owners = _find(comments, docs, root)
        thread = roots[root]
        if method == "DELETE":
            comments.delete(docs[doc], root)
            return 200, {"ok": True}
        if method == "PATCH":
            # Same fields as the original server; agents use addressed, working and item.
            if type(data.get("resolved")) is bool:
                comments.resolve(docs[doc], root, data["resolved"])
            fields = {}
            if type(data.get("addressed")) is bool:
                fields["addressed"] = data["addressed"]
            if "item" in data:
                fields["item"] = text_field(data, "item", 600)
            if type(data.get("working")) is bool:
                fields["working_at"] = _now() if data["working"] else None
                fields["working_author"] = text_field(data, "working_author", 80) if data["working"] else None
            if fields:
                comments.update_thread(docs[doc], root, **fields)
            return 200, _threads(comments, docs, doc)[0][root]
    else:
        if "doc" not in data:
            raise ValueError("doc is required")
        doc, owners = _doc(docs, data["doc"]), {}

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
    agent = data.get("agent") is True or author == "Claude"
    row = comments.add(docs[doc], dict(body=body, author=author, agent=agent,
                                       parent=parent or root, quote=quote, item=item, start=data.get("start")),
                       reply_once_in=root if reply_to else None)
    # Like the original server: a human message starts the "is replying" indicator; an agent's ends it.
    thread_id = root or row["id"]
    if not reply_to:
        comments.update_thread(docs[doc], thread_id, working_at=None if agent else _now(), working_author=None)
    return 201, _threads(comments, docs, doc)[0][thread_id]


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
        cutoff = time.time() - self.TTL
        for doc in [d for d, lease in self._leases.items() if lease["renewed"] < cutoff]:
            del self._leases[doc]
        return {d: {"session": l["session"], "age": int(time.time() - l["renewed"]), "agent_author": l["agent_author"]}
                for d, l in self._leases.items()}

    @staticmethod
    def _groups(listed):
        groups = {}
        for page in listed:
            groups.setdefault(page["group"], []).append(page["doc"])
        return groups

    def _by_group(self, handler, live, listed):
        result = {}
        for group, docs in self._groups(listed).items():
            sessions = {live[d]["session"] for d in docs if d in live}
            if len(sessions) == 1 and all(d in live for d in docs):
                result[group] = live[docs[0]]
        referer = urllib.parse.urlsplit(handler.headers.get("Referer") or "")
        target = urllib.parse.parse_qs(referer.query).get("target", [""])[0]
        for page in listed:
            file, _, page_query = page["file"].partition("?")
            if "/" + file == referer.path and page_query == ("target=" + target if target else ""):
                if page["doc"] in live:
                    result[page["group"]] = live[page["doc"]]
                else:
                    result.pop(page["group"], None)
        return result

    def serve(self, handler, method, query, listed=()):
        from .server import text_field

        with self._lock:
            live = self._live()
            if method == "GET":
                return 200, {**self._by_group(handler, live, listed), **live}
            if method == "DELETE":
                session = query.get("session", [""])[0]
                docs = query.get("doc", []) + [d for g in query.get("group", [])
                                                for d in self._groups(listed).get(g, [])]
                for doc in [d for d, l in self._leases.items()
                            if l["session"] == session and (not docs or d in docs)]:
                    del self._leases[doc]
                return 200, {"ok": True}
            data = handler._payload()
            session = text_field(data, "session", 100)
            docs = data.get("docs")
            if docs is None and isinstance(data.get("group"), str):
                docs = self._groups(listed).get(data["group"], [])
                if not docs:
                    raise LookupError("no pages in group %r" % data["group"])
            if (not session or not isinstance(docs, list) or not docs or len(docs) > 1000
                    or not all(isinstance(d, str) and 0 < len(d) <= 200 for d in docs)):
                raise ValueError("session and docs (1 to 1000 artifact ids) are required")
            docs = list(dict.fromkeys(docs))
            take_over, partial = data.get("take_over") is True, data.get("partial") is True
            held = {d: live[d] for d in docs if d in live and live[d]["session"] != session}
            if held and not take_over and not partial:
                first = next(iter(held.values()))
                return 409, {"held": held, "held_by": first["session"], "age": first["age"],
                             "error": "%d artifact(s) are watched by another session" % len(held)}
            granted = docs if take_over else [d for d in docs if d not in held]
            author = text_field(data, "agent_author", 80)
            for doc in granted:
                self._leases[doc] = {"session": session, "renewed": time.time(), "agent_author": author}
            previous = {d: l["session"] for d, l in held.items()} if take_over else {}
            return 200, {"session": session, "granted": granted, "held": {} if take_over else held,
                         "previous": previous, "group": data.get("group")}


def _reactions(handler, method, query, comments, docs):
    from .server import text_field

    data = handler._payload() if method == 'POST' else {}
    doc = data.get('doc') if method == 'POST' else query.get('doc', [None])[0]
    if not isinstance(doc, str) or not doc.strip():
        raise ValueError('doc is required')
    page = docs[_doc(docs, doc)]
    if method == 'GET':
        return 200, comments.reactions(page)
    key = data.get('id')
    if not isinstance(key, str) or not re.fullmatch(r'[0-9a-f]{32}', key):
        raise ValueError('invalid comment id')
    author = text_field(data, 'author', 80)
    if not author:
        raise ValueError('author is required')
    return 200, comments.toggle_reaction(page, key, data.get('emoji'), author)


def _items(handler, method, query, comments, docs):
    if method == "GET":
        if "doc" not in query:
            raise ValueError("doc is required")
        return 200, comments.item_states(docs[_doc(docs, query["doc"][0])])
    data = handler._payload()
    ids, status = data.get("ids"), data.get("status")
    if (not isinstance(ids, list) or not ids or len(ids) > 100 or status not in _ITEM_STATES
            or any(not isinstance(key, str) or not _ITEM_ID.fullmatch(key) for key in ids)):
        raise ValueError("doc, ids and status (%s) are required" % "|".join(_ITEM_STATES))
    return 200, comments.set_item_states(docs[_doc(docs, data.get("doc"))], ids, status)


def _description(handler, method, query, comments, docs):
    """A GitHub diff view's pull request description: GET ?doc=..., or POST {doc, title, body, author}."""
    if method == "GET":
        if "doc" not in query:
            raise ValueError("doc is required")
        return 200, comments.description(docs[_doc(docs, query["doc"][0])]) or {}
    data = handler._payload()
    title, body, author = data.get("title"), data.get("body"), data.get("author")
    if (not isinstance(title, str) or not title.strip() or len(title) > 256 or not isinstance(body, str)
            or len(body) > 65536 or not isinstance(author, str) or not author.strip() or len(author) > 80):
        raise ValueError("doc, title (1-256), body (up to 65536) and author are required")
    return 200, comments.set_description(docs[_doc(docs, data.get("doc"))], title.strip(), body.strip(),
                                         author.strip())


def handle(handler, method, path, query, comments, pages, leases):
    if path == "/api/description" and method in ("GET", "POST"):
        serve = lambda: _description(handler, method, query, comments, pages.doc_keys(comments))
    elif path == "/api/items" and method in ("GET", "PATCH"):
        serve = lambda: _items(handler, method, query, comments, pages.doc_keys(comments))
    elif path == "/api/reactions" and method in ("GET", "POST"):
        serve = lambda: _reactions(handler, method, query, comments, pages.doc_keys(comments))
    elif path == "/api/leases" and method in ("GET", "POST", "DELETE"):
        serve = lambda: leases.serve(handler, method, query, pages.listed(comments))
    else:
        match = _ROUTE.fullmatch(path)
        if not match:
            return False
        root, replies = match.groups()
        methods = ("POST",) if replies else ("PATCH", "DELETE") if root else ("GET", "POST")
        if method not in methods:
            return False
        serve = lambda: _comments(handler, method, root, query, comments, pages.doc_keys(comments))
    try:
        status, result = serve()
    except ValueError as error:
        status, result = 400, {"error": str(error)}
    except LookupError as error:
        status, result = 404, {"error": str(error)}
    handler._json(status, result)
    return True
