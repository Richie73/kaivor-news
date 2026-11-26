"""SQLite persistence for the provider-independent reading domain."""
import sqlite3
from pathlib import Path
from typing import Optional, Iterable
from .models import Book, Note, ReadingList

STATUSES = {"to_read", "reading", "completed", "paused", "abandoned"}
FORMATS = {"ebook", "audiobook", "print", "magazine", "newspaper", "other"}
NOTE_KINDS = {"note", "idea", "question", "summary", "quote"}


class ReadingRepository:
    """Owns only reading tables; never alters Kaivor's existing tables."""

    def __init__(self, database_path):
        self.database_path = str(database_path)
        if self.database_path != ":memory:":
            Path(self.database_path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self):
        conn = sqlite3.connect(self.database_path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def _initialize(self):
        with self._connect() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS reading_books (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                authors TEXT NOT NULL DEFAULT '',
                format TEXT NOT NULL DEFAULT 'ebook',
                provider TEXT NOT NULL DEFAULT 'manual',
                provider_id TEXT NOT NULL DEFAULT '',
                source_url TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'to_read',
                progress INTEGER NOT NULL DEFAULT 0,
                rating INTEGER,
                description TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE UNIQUE INDEX IF NOT EXISTS idx_reading_provider_identity
                ON reading_books(provider, provider_id) WHERE provider_id <> '';
            CREATE INDEX IF NOT EXISTS idx_reading_books_title ON reading_books(title);
            CREATE INDEX IF NOT EXISTS idx_reading_books_status ON reading_books(status);
            CREATE TABLE IF NOT EXISTS reading_notes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                book_id INTEGER NOT NULL REFERENCES reading_books(id) ON DELETE CASCADE,
                kind TEXT NOT NULL DEFAULT 'note',
                content TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE INDEX IF NOT EXISTS idx_reading_notes_book ON reading_notes(book_id);
            CREATE TABLE IF NOT EXISTS reading_lists (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                description TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS reading_list_items (
                list_id INTEGER NOT NULL REFERENCES reading_lists(id) ON DELETE CASCADE,
                book_id INTEGER NOT NULL REFERENCES reading_books(id) ON DELETE CASCADE,
                position INTEGER NOT NULL DEFAULT 0,
                added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY(list_id, book_id)
            );
            """)

    @staticmethod
    def _book(row):
        return Book(**dict(row)) if row else None

    def add_book(self, title, authors="", format="ebook", provider="manual",
                 provider_id="", source_url="", description=""):
        title = str(title).strip()
        if not title:
            raise ValueError("Book title cannot be empty.")
        if format not in FORMATS:
            raise ValueError("Unsupported format: " + str(format))
        provider = str(provider).strip() or "manual"
        provider_id = str(provider_id).strip()
        with self._connect() as db:
            if provider_id:
                existing = db.execute(
                    "SELECT id FROM reading_books WHERE provider=? AND provider_id=?",
                    (provider, provider_id)).fetchone()
                if existing:
                    db.execute("""UPDATE reading_books SET title=?, authors=?, format=?,
                        source_url=?, description=?, updated_at=CURRENT_TIMESTAMP WHERE id=?""",
                        (title, authors.strip(), format, source_url.strip(),
                         description.strip(), existing["id"]))
                    book_id = existing["id"]
                else:
                    cur = db.execute("""INSERT INTO reading_books
                        (title,authors,format,provider,provider_id,source_url,description)
                        VALUES (?,?,?,?,?,?,?)""",
                        (title, authors.strip(), format, provider, provider_id,
                         source_url.strip(), description.strip()))
                    book_id = cur.lastrowid
            else:
                cur = db.execute("""INSERT INTO reading_books
                    (title,authors,format,provider,provider_id,source_url,description)
                    VALUES (?,?,?,?,?,?,?)""",
                    (title, authors.strip(), format, provider, "", source_url.strip(),
                     description.strip()))
                book_id = cur.lastrowid
        return self.get_book(book_id)

    def get_book(self, book_id):
        with self._connect() as db:
            return self._book(db.execute("SELECT * FROM reading_books WHERE id=?",
                                         (int(book_id),)).fetchone())

    def list_books(self, status=None, query=None, limit=100):
        if status and status not in STATUSES:
            raise ValueError("Unsupported status: " + str(status))
        limit = max(1, min(int(limit), 500))
        sql, params = "SELECT * FROM reading_books", []
        clauses = []
        if status:
            clauses.append("status=?")
            params.append(status)
        if query and query.strip():
            clauses.append("(title LIKE ? OR authors LIKE ? OR description LIKE ?)")
            needle = "%" + query.strip() + "%"
            params.extend([needle, needle, needle])
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY updated_at DESC, id DESC LIMIT ?"
        params.append(limit)
        with self._connect() as db:
            return [self._book(r) for r in db.execute(sql, params).fetchall()]

    def update_progress(self, book_id, progress, status=None, rating=None):
        progress = int(progress)
        if not 0 <= progress <= 100:
            raise ValueError("Progress must be between 0 and 100.")
        if status is not None and status not in STATUSES:
            raise ValueError("Unsupported status: " + str(status))
        if rating is not None and not 1 <= int(rating) <= 5:
            raise ValueError("Rating must be between 1 and 5.")
        updates, values = ["progress=?", "updated_at=CURRENT_TIMESTAMP"], [progress]
        if status is not None:
            updates.append("status=?"); values.append(status)
        elif progress == 100:
            updates.append("status='completed'")
        elif progress > 0:
            updates.append("status='reading'")
        if rating is not None:
            updates.append("rating=?"); values.append(int(rating))
        values.append(int(book_id))
        with self._connect() as db:
            cur = db.execute("UPDATE reading_books SET " + ",".join(updates) + " WHERE id=?", values)
            if not cur.rowcount:
                raise KeyError("Book not found: " + str(book_id))
        return self.get_book(book_id)

    def add_note(self, book_id, content, kind="note"):
        content = str(content).strip()
        if not content:
            raise ValueError("Note content cannot be empty.")
        if kind not in NOTE_KINDS:
            raise ValueError("Unsupported note type: " + str(kind))
        with self._connect() as db:
            if not db.execute("SELECT 1 FROM reading_books WHERE id=?", (int(book_id),)).fetchone():
                raise KeyError("Book not found: " + str(book_id))
            cur = db.execute("INSERT INTO reading_notes(book_id,kind,content) VALUES (?,?,?)",
                             (int(book_id), kind, content))
            row = db.execute("SELECT * FROM reading_notes WHERE id=?", (cur.lastrowid,)).fetchone()
            return Note(**dict(row))

    def list_notes(self, book_id):
        with self._connect() as db:
            rows = db.execute("SELECT * FROM reading_notes WHERE book_id=? ORDER BY id",
                              (int(book_id),)).fetchall()
            return [Note(**dict(r)) for r in rows]

    def create_list(self, name, description=""):
        name = str(name).strip()
        if not name:
            raise ValueError("Reading list name cannot be empty.")
        with self._connect() as db:
            cur = db.execute("INSERT INTO reading_lists(name,description) VALUES (?,?)",
                             (name, str(description).strip()))
            row = db.execute("SELECT * FROM reading_lists WHERE id=?", (cur.lastrowid,)).fetchone()
            return ReadingList(**dict(row))

    def add_to_list(self, list_id, book_id):
        with self._connect() as db:
            if not db.execute("SELECT 1 FROM reading_lists WHERE id=?", (int(list_id),)).fetchone():
                raise KeyError("Reading list not found: " + str(list_id))
            if not db.execute("SELECT 1 FROM reading_books WHERE id=?", (int(book_id),)).fetchone():
                raise KeyError("Book not found: " + str(book_id))
            position = db.execute("SELECT COALESCE(MAX(position),0)+1 FROM reading_list_items WHERE list_id=?",
                                  (int(list_id),)).fetchone()[0]
            db.execute("INSERT OR IGNORE INTO reading_list_items(list_id,book_id,position) VALUES (?,?,?)",
                       (int(list_id), int(book_id), position))

    def list_items(self, list_id):
        with self._connect() as db:
            if not db.execute("SELECT 1 FROM reading_lists WHERE id=?", (int(list_id),)).fetchone():
                raise KeyError("Reading list not found: " + str(list_id))
            rows = db.execute("""SELECT b.* FROM reading_list_items i
                JOIN reading_books b ON b.id=i.book_id
                WHERE i.list_id=? ORDER BY i.position, b.title""", (int(list_id),)).fetchall()
            return [self._book(r) for r in rows]

    def summary(self):
        with self._connect() as db:
            counts = {r["status"]: r["n"] for r in db.execute(
                "SELECT status,COUNT(*) n FROM reading_books GROUP BY status")}
            return {"books": sum(counts.values()), "by_status": counts,
                    "notes": db.execute("SELECT COUNT(*) FROM reading_notes").fetchone()[0],
                    "lists": db.execute("SELECT COUNT(*) FROM reading_lists").fetchone()[0]}
