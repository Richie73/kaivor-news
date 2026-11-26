"""SQLite-backed reading domain service; uses only the Python standard library."""
import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .models import Book, Note, ReadingList

STATUSES = {"to_read", "reading", "completed", "paused", "abandoned"}
FORMATS = {"ebook", "audiobook", "print", "other", "unknown"}
NOTE_KINDS = {"note", "idea", "quote", "question"}


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

def _id():
    return uuid.uuid4().hex

class ReadingService:
    """CRUD and search for books, notes, lists, and progress.

    Pass a database path outside the source tree for persistent user data.
    Use ':memory:' for isolated tests. No network, provider login, or AI call is made.
    """
    def __init__(self, db_path="data/reading.sqlite3"):
        self.db_path = str(db_path)
        if self.db_path != ":memory:":
            Path(self.db_path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.db_path)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._migrate()

    def close(self):
        self._conn.close()

    def _migrate(self):
        with self._conn:
            self._conn.executescript("""
            CREATE TABLE IF NOT EXISTS reading_books (
              id TEXT PRIMARY KEY, title TEXT NOT NULL, author TEXT NOT NULL DEFAULT '',
              format TEXT NOT NULL DEFAULT 'unknown', status TEXT NOT NULL DEFAULT 'to_read',
              source TEXT NOT NULL DEFAULT 'manual', source_url TEXT NOT NULL DEFAULT '',
              isbn TEXT NOT NULL DEFAULT '', description TEXT NOT NULL DEFAULT '',
              progress REAL NOT NULL DEFAULT 0 CHECK(progress >= 0 AND progress <= 100),
              progress_unit TEXT NOT NULL DEFAULT 'percent', created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_reading_books_status ON reading_books(status);
            CREATE INDEX IF NOT EXISTS idx_reading_books_title ON reading_books(title COLLATE NOCASE);
            CREATE TABLE IF NOT EXISTS reading_notes (
              id TEXT PRIMARY KEY, book_id TEXT NOT NULL REFERENCES reading_books(id) ON DELETE CASCADE,
              body TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'note', locator TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_reading_notes_book ON reading_notes(book_id, created_at);
            CREATE TABLE IF NOT EXISTS reading_lists (
              id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, description TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS reading_list_items (
              list_id TEXT NOT NULL REFERENCES reading_lists(id) ON DELETE CASCADE,
              book_id TEXT NOT NULL REFERENCES reading_books(id) ON DELETE CASCADE,
              position INTEGER NOT NULL DEFAULT 0, added_at TEXT NOT NULL,
              PRIMARY KEY(list_id, book_id)
            );
            CREATE TABLE IF NOT EXISTS reading_events (
              id TEXT PRIMARY KEY, book_id TEXT NOT NULL REFERENCES reading_books(id) ON DELETE CASCADE,
              event_type TEXT NOT NULL, details_json TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL
            );
            PRAGMA user_version = 1;
            """)

    @staticmethod
    def _book(row):
        if row is None: return None
        return Book(id=row["id"], title=row["title"], author=row["author"], format=row["format"], status=row["status"], source=row["source"], source_url=row["source_url"], isbn=row["isbn"], description=row["description"], created_at=row["created_at"], updated_at=row["updated_at"])

    def add_book(self, title, author="", format="unknown", status="to_read", source="manual", source_url="", isbn="", description=""):
        title = (title or "").strip()
        if not title: raise ValueError("Book title is required")
        if format not in FORMATS: raise ValueError(f"Invalid format: {format}")
        if status not in STATUSES: raise ValueError(f"Invalid status: {status}")
        now, book_id = _now(), _id()
        with self._conn:
            self._conn.execute("INSERT INTO reading_books(id,title,author,format,status,source,source_url,isbn,description,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)", (book_id,title,author.strip(),format,status,source,source_url,isbn,description,now,now))
            self._event(book_id, "book_added", {"source": source})
        return self.get_book(book_id)

    def get_book(self, book_id):
        return self._book(self._conn.execute("SELECT * FROM reading_books WHERE id=?", (book_id,)).fetchone())

    def list_books(self, status=None, query=None, limit=200):
        if limit < 1 or limit > 1000: raise ValueError("limit must be between 1 and 1000")
        sql, args, clauses = "SELECT * FROM reading_books", [], []
        if status is not None:
            if status not in STATUSES: raise ValueError(f"Invalid status: {status}")
            clauses.append("status=?"); args.append(status)
        if query and query.strip():
            clauses.append("(title LIKE ? OR author LIKE ? OR description LIKE ?)")
            term = "%" + query.strip() + "%"; args.extend([term,term,term])
        if clauses: sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY updated_at DESC LIMIT ?"; args.append(limit)
        return [self._book(r) for r in self._conn.execute(sql,args).fetchall()]

    def update_book(self, book_id, **fields):
        allowed = {"title", "author", "format", "status", "source", "source_url", "isbn", "description"}
        unknown = set(fields) - allowed
        if unknown: raise ValueError("Unsupported fields: " + ", ".join(sorted(unknown)))
        if "title" in fields and not fields["title"].strip(): raise ValueError("Book title is required")
        if "status" in fields and fields["status"] not in STATUSES: raise ValueError("Invalid status")
        if "format" in fields and fields["format"] not in FORMATS: raise ValueError("Invalid format")
        if not self.get_book(book_id): raise KeyError(book_id)
        if fields:
            fields["updated_at"] = _now()
            with self._conn:
                self._conn.execute("UPDATE reading_books SET " + ",".join(f"{k}=?" for k in fields) + " WHERE id=?", (*fields.values(),book_id))
                self._event(book_id,"book_updated",fields)
        return self.get_book(book_id)

    def set_progress(self, book_id, value, unit="percent"):
        if not isinstance(value,(int,float)) or not 0 <= value <= 100: raise ValueError("Progress must be between 0 and 100")
        if unit not in {"percent", "pages", "minutes", "chapter"}: raise ValueError("Unsupported progress unit")
        if not self.get_book(book_id): raise KeyError(book_id)
        with self._conn:
            self._conn.execute("UPDATE reading_books SET progress=?,progress_unit=?,updated_at=? WHERE id=?",(float(value),unit,_now(),book_id))
            self._event(book_id,"progress_updated",{"value":value,"unit":unit})
        return self.get_progress(book_id)

    def get_progress(self, book_id):
        row = self._conn.execute("SELECT progress,progress_unit FROM reading_books WHERE id=?",(book_id,)).fetchone()
        if row is None: raise KeyError(book_id)
        return {"book_id":book_id,"value":row["progress"],"unit":row["progress_unit"]}

    def add_note(self, book_id, body, kind="note", locator=""):
        if not self.get_book(book_id): raise KeyError(book_id)
        if not body or not body.strip(): raise ValueError("Note body is required")
        if kind not in NOTE_KINDS: raise ValueError("Invalid note kind")
        note_id, created = _id(), _now()
        with self._conn:
            self._conn.execute("INSERT INTO reading_notes(id,book_id,body,kind,locator,created_at) VALUES(?,?,?,?,?,?)",(note_id,book_id,body.strip(),kind,locator,created))
            self._event(book_id,"note_added",{"kind":kind})
        return Note(note_id,book_id,body.strip(),kind,locator,created)

    def list_notes(self, book_id):
        if not self.get_book(book_id): raise KeyError(book_id)
        rows = self._conn.execute("SELECT * FROM reading_notes WHERE book_id=? ORDER BY created_at",(book_id,)).fetchall()
        return [Note(r["id"],r["book_id"],r["body"],r["kind"],r["locator"],r["created_at"]) for r in rows]

    def create_list(self, name, description=""):
        name = (name or "").strip()
        if not name: raise ValueError("List name is required")
        list_id, created = _id(), _now()
        try:
            with self._conn: self._conn.execute("INSERT INTO reading_lists(id,name,description,created_at) VALUES(?,?,?,?)",(list_id,name,description,created))
        except sqlite3.IntegrityError as exc: raise ValueError("A reading list with that name already exists") from exc
        return ReadingList(list_id,name,description,created)

    def add_to_list(self, list_id, book_id):
        if not self._conn.execute("SELECT 1 FROM reading_lists WHERE id=?",(list_id,)).fetchone(): raise KeyError(list_id)
        if not self.get_book(book_id): raise KeyError(book_id)
        position = self._conn.execute("SELECT COALESCE(MAX(position),-1)+1 FROM reading_list_items WHERE list_id=?",(list_id,)).fetchone()[0]
        with self._conn: self._conn.execute("INSERT OR IGNORE INTO reading_list_items(list_id,book_id,position,added_at) VALUES(?,?,?,?)",(list_id,book_id,position,_now()))
        return self.get_list_books(list_id)

    def get_list_books(self, list_id):
        if not self._conn.execute("SELECT 1 FROM reading_lists WHERE id=?",(list_id,)).fetchone(): raise KeyError(list_id)
        rows = self._conn.execute("SELECT b.* FROM reading_books b JOIN reading_list_items i ON i.book_id=b.id WHERE i.list_id=? ORDER BY i.position",(list_id,)).fetchall()
        return [self._book(r) for r in rows]

    def summary(self):
        counts = {r["status"]:r["n"] for r in self._conn.execute("SELECT status,COUNT(*) n FROM reading_books GROUP BY status")}
        return {"total_books":sum(counts.values()),"by_status":{s:counts.get(s,0) for s in sorted(STATUSES)},"total_notes":self._conn.execute("SELECT COUNT(*) FROM reading_notes").fetchone()[0],"total_lists":self._conn.execute("SELECT COUNT(*) FROM reading_lists").fetchone()[0]}

    def _event(self, book_id, event_type, details):
        self._conn.execute("INSERT INTO reading_events(id,book_id,event_type,details_json,created_at) VALUES(?,?,?,?,?)",(_id(),book_id,event_type,json.dumps(details,default=str),_now()))
