"""SQLite implementation of the comment store."""
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
from uuid import uuid4

# Columns added to `comments` after its first version, added to older stores on open.
_ADDED_COLUMNS = (
    ("start", "INTEGER CHECK(start IS NULL OR (typeof(start) = 'integer' AND start >= 0))"),
    # Thread state used by agents: who wrote a message, and the root's addressed/working flags.
    ("agent", "INTEGER NOT NULL DEFAULT 0"),
    ("addressed", "INTEGER NOT NULL DEFAULT 0"),
    ("working_at", "TEXT"),
    ("working_author", "TEXT"),
)
_EMOJI = ("👍", "❤️", "🎉", "👀")


def _now():
    return datetime.now(timezone.utc).isoformat()


class Comments:
    def __init__(self, database):
        self.database = Path(database)
        self.database.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db, db:
            db.execute("PRAGMA journal_mode = WAL")
            db.execute("""CREATE TABLE IF NOT EXISTS comments (
                id TEXT PRIMARY KEY, page TEXT NOT NULL, parent TEXT REFERENCES comments(id),
                author TEXT NOT NULL, body TEXT NOT NULL, quote TEXT, item TEXT, created TEXT NOT NULL,
                resolved INTEGER NOT NULL DEFAULT 0
            )""")
            columns = {row["name"] for row in db.execute("PRAGMA table_info(comments)")}
            for name, definition in _ADDED_COLUMNS:
                if name not in columns:
                    db.execute(f"ALTER TABLE comments ADD COLUMN {name} {definition}")
                    if name == "agent":  # until then, only the name told an agent's messages apart
                        db.execute("UPDATE comments SET agent=1 WHERE author='Claude'")
            db.execute("CREATE INDEX IF NOT EXISTS comments_page ON comments(page)")
            db.execute("""CREATE TABLE IF NOT EXISTS reactions (
                comment_id TEXT NOT NULL REFERENCES comments(id) ON DELETE CASCADE,
                emoji TEXT NOT NULL, author TEXT NOT NULL,
                PRIMARY KEY (comment_id, emoji, author)
            )""")
            # A GitHub diff view's pull request description (its Conversation tab), one per page.
            db.execute("""CREATE TABLE IF NOT EXISTS descriptions (
                page TEXT PRIMARY KEY, title TEXT NOT NULL, body TEXT NOT NULL, author TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS review_items (
                page TEXT NOT NULL, id TEXT NOT NULL, status TEXT NOT NULL, updated_at TEXT NOT NULL,
                PRIMARY KEY (page, id)
            )""")
            # A page's saved versions, numbered from 1: the page file as it was. At most one is published.
            db.execute("""CREATE TABLE IF NOT EXISTS versions (
                page TEXT NOT NULL, v INTEGER NOT NULL, date TEXT NOT NULL, note TEXT NOT NULL,
                html BLOB NOT NULL, published INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (page, v)
            )""")

    def _connect(self):
        db = sqlite3.connect(self.database)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        return db

    @staticmethod
    def _record(row):
        result = dict(row)
        for flag in ("resolved", "agent", "addressed"):
            result[flag] = bool(result[flag])
        return result

    def _fetch(self, db, key):
        return self._record(db.execute("SELECT * FROM comments WHERE id=?", (key,)).fetchone())

    def pages(self, prefix):
        """Store keys of pages with comments that start with `prefix`."""
        with closing(self._connect()) as db:
            return [row[0] for row in db.execute(
                "SELECT DISTINCT page FROM comments WHERE substr(page, 1, ?) = ? ORDER BY page", (len(prefix), prefix))]

    def page_of_thread(self, key):
        """The store key of the page a root comment is on, or None."""
        with closing(self._connect()) as db:
            row = db.execute("SELECT page FROM comments WHERE id=? AND parent IS NULL", (key,)).fetchone()
        return row["page"] if row else None

    def list(self, page):
        with closing(self._connect()) as db:
            return [self._record(row) for row in db.execute(
                "SELECT * FROM comments WHERE page=? ORDER BY rowid", (page,))]

    def _earlier_agent_reply(self, db, page, parent, root):
        """Check an agent reply made at most once per message; return the earlier one if it exists."""
        message = db.execute("SELECT agent FROM comments WHERE page=? AND id=?", (page, parent)).fetchone()
        if not message or message["agent"]:
            raise ValueError("reply target must be a human comment")
        earlier = db.execute("SELECT * FROM comments WHERE page=? AND parent=? AND agent=1 ORDER BY rowid",
                             (page, parent)).fetchone()
        if earlier:
            return self._record(earlier)
        thread = db.execute("SELECT resolved FROM comments WHERE page=? AND id=? AND parent IS NULL",
                            (page, root)).fetchone()
        if not thread or thread["resolved"]:
            raise ValueError("reply target must be in an open thread")
        return None

    def add(self, page, comment, *, reply_once_in=None):
        start = comment.get("start")
        if start is not None and (type(start) is not int or not 0 <= start < 2**63 or not comment["quote"]):
            raise ValueError("start must be a nonnegative SQLite integer on an inline comment")
        with closing(self._connect()) as db, db:
            if reply_once_in:
                db.execute("BEGIN IMMEDIATE")
                earlier = self._earlier_agent_reply(db, page, comment["parent"], reply_once_in)
                if earlier:
                    return earlier
            if comment["parent"] and not db.execute(
                "SELECT 1 FROM comments WHERE page=? AND id=?", (page, comment["parent"])
            ).fetchone():
                raise LookupError("parent comment not found on this page")
            key = uuid4().hex
            db.execute("""INSERT INTO comments(id,page,parent,author,body,quote,item,start,created,agent)
                VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (key, page, comment["parent"], comment["author"], comment["body"],
                 comment["quote"], comment["item"], start, _now(), bool(comment.get("agent"))))
            if reply_once_in:
                db.execute("UPDATE comments SET working_at=NULL, working_author=NULL WHERE page=? AND id=?",
                           (page, reply_once_in))
            return self._fetch(db, key)

    @staticmethod
    def _reactions(db, page):
        result = {}
        for key, emoji, author in db.execute("""SELECT r.comment_id, r.emoji, r.author
                FROM comments c JOIN reactions r ON r.comment_id=c.id
                WHERE c.page=? ORDER BY r.comment_id, r.emoji, r.author""", (page,)):
            result.setdefault(key, {}).setdefault(emoji, []).append(author)
        return result

    def reactions(self, page):
        with closing(self._connect()) as db:
            return self._reactions(db, page)

    def toggle_reaction(self, page, key, emoji, author):
        if emoji not in _EMOJI:
            raise ValueError("invalid emoji")
        with closing(self._connect()) as db, db:
            # Serialize the lookup and toggle with other writers (including thread deletion).
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM comments WHERE page=? AND id=?", (page, key)).fetchone():
                raise LookupError("comment not found on this page")
            reaction = (key, emoji, author)
            removed = db.execute("DELETE FROM reactions WHERE comment_id=? AND emoji=? AND author=?", reaction)
            if not removed.rowcount:
                db.execute("INSERT INTO reactions(comment_id, emoji, author) VALUES(?,?,?)", reaction)
            return self._reactions(db, page)

    def item_states(self, page):
        with closing(self._connect()) as db:
            return {row["id"]: {"status": row["status"], "updated_at": row["updated_at"]}
                    for row in db.execute("SELECT * FROM review_items WHERE page=? ORDER BY id", (page,))}

    def set_item_states(self, page, ids, status):
        now = _now()
        with closing(self._connect()) as db, db:
            db.executemany("""INSERT INTO review_items(page,id,status,updated_at) VALUES(?,?,?,?)
                ON CONFLICT(page,id) DO UPDATE SET status=excluded.status, updated_at=excluded.updated_at""",
                ((page, key, status, now) for key in ids))
        return self.item_states(page)

    def description(self, page):
        with closing(self._connect()) as db:
            row = db.execute("SELECT title, body, author, updated_at FROM descriptions WHERE page=?", (page,)).fetchone()
        return dict(row) if row else None

    def set_description(self, page, title, body, author):
        with closing(self._connect()) as db, db:
            db.execute("""INSERT INTO descriptions(page, title, body, author, updated_at) VALUES(?,?,?,?,?)
                ON CONFLICT(page) DO UPDATE SET title=excluded.title, body=excluded.body,
                author=excluded.author, updated_at=excluded.updated_at""", (page, title, body, author, _now()))
        return self.description(page)

    @staticmethod
    def _versions(db, page):
        rows = db.execute("SELECT v, date, note, published FROM versions WHERE page=? ORDER BY v", (page,)).fetchall()
        published = next((row["v"] for row in rows if row["published"]), None)
        return [{"v": row["v"], "date": row["date"], "note": row["note"]} for row in rows], published

    def versions(self, page):
        """The page's versions, oldest first, and the number of the published one (or None)."""
        with closing(self._connect()) as db:
            return self._versions(db, page)

    def version(self, page, number):
        """The page's HTML as saved in that version."""
        with closing(self._connect()) as db:
            row = db.execute("SELECT html FROM versions WHERE page=? AND v=?", (page, number)).fetchone()
        if not row:
            raise LookupError("version not found")
        return row["html"]

    def add_version(self, page, note, html):
        """Save the next version; the page's versions as of this save, so the new one is the last."""
        with closing(self._connect()) as db, db:
            db.execute("""INSERT INTO versions(page, v, date, note, html)
                SELECT ?, COALESCE(MAX(v), 0) + 1, ?, ?, ? FROM versions WHERE page=?""",
                       (page, _now(), note, html, page))
            return self._versions(db, page)

    def publish_version(self, page, number):
        """Mark one saved version as the published one; the page's versions as of this change."""
        with closing(self._connect()) as db, db:
            db.execute("UPDATE versions SET published = (v = ?) WHERE page = ?", (number, page))
            versions, published = self._versions(db, page)
            if published != number:  # no such version; raising undoes the update
                raise ValueError("v must be the number of a saved version")
            return versions, published

    def delete(self, page, key):
        with closing(self._connect()) as db, db:
            db.execute("""WITH RECURSIVE thread(id) AS (
                SELECT id FROM comments WHERE page=? AND id=? AND parent IS NULL
                UNION ALL
                SELECT c.id FROM comments c JOIN thread t ON c.parent=t.id WHERE c.page=?
            ) DELETE FROM comments WHERE page=? AND id IN (SELECT id FROM thread)""",
                       (page, key, page, page))
            if not db.execute("SELECT changes()").fetchone()[0]:
                raise LookupError("thread not found")

    THREAD_FIELDS = ("addressed", "item", "working_at", "working_author")

    def update_thread(self, page, key, **fields):
        """Set thread-level fields on a root comment."""
        if not fields or set(fields) - set(self.THREAD_FIELDS):
            raise ValueError("unknown thread field")
        with closing(self._connect()) as db, db:
            updated = db.execute("UPDATE comments SET " + ", ".join(f"{name}=?" for name in fields)
                                 + " WHERE page=? AND id=? AND parent IS NULL", (*fields.values(), page, key))
            if not updated.rowcount:
                raise LookupError("thread not found")

    def resolve(self, page, key, resolved):
        with closing(self._connect()) as db, db:
            updated = db.execute("UPDATE comments SET resolved=? WHERE page=? AND id=? AND parent IS NULL",
                                 (resolved, page, key))
            if not updated.rowcount:
                raise LookupError("thread not found")
            return self._fetch(db, key)
