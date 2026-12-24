"""
Kaivor Hardcover store (FP142).

Muse reads Richie's Hardcover shelves through its own Hardcover
connection (the API token lives only in Muse's Secure Vault; this
app never holds it) and pushes them here on a schedule, exactly
like the Todoist sync. The Reading tab reads the shelves back,
book-search "Add to Want to Read" taps land in an action queue
that the same Muse sync run processes, and the manual
want-to-borrow list (for BorrowBox, which has no API) lives here
too. Backed by public.hardcover_books, public.hardcover_add_queue
and public.want_to_borrow in the Supabase database Reading
already uses (KAIVOR_READING_DATABASE_URL). The store creates the
tables itself on first use and enables row-level security with no
policies, matching every other KaivorDatabase table. Postgres-
only: without a database URL the routes report not configured
(503) instead of inventing a store.
"""
from __future__ import annotations

from db_ensure import advisory_lock_sql, ensure_once

import os
import re
from contextlib import contextmanager
from datetime import datetime
from typing import Iterator

SHELF_STATUSES = ("want_to_read", "currently_reading", "read")
QUEUE_STATUSES = ("pending", "done", "failed")


class HardcoverNotSetupError(RuntimeError):
    """The Hardcover tables could not be created (database unavailable)."""


def _clean(value, limit):
    return str(value or "").strip()[:limit]


def _clean_isbn(value):
    return re.sub(r"[^0-9Xx]", "", str(value or ""))[:13].upper()


def _clean_rating(value):
    try:
        rating = float(value)
    except (TypeError, ValueError):
        return None
    if rating <= 0 or rating > 5:
        return None
    return round(rating, 2)


class PostgresHardcoverStore:
    """PostgreSQL storage for synced Hardcover shelves and queues."""

    def __init__(self, database_url: str):
        self.database_url = database_url
        if not self.database_url:
            raise ValueError("KAIVOR_READING_DATABASE_URL is required.")
        if not self.database_url.startswith(("postgresql://", "postgres://")):
            raise ValueError("Hardcover database URL must use postgresql://.")
        if "sslmode=" not in self.database_url.lower():
            separator = "&" if "?" in self.database_url else "?"
            self.database_url += f"{separator}sslmode=require"

    @contextmanager
    def _connection(self) -> Iterator[object]:
        try:
            import psycopg
        except ImportError as exc:
            raise RuntimeError(
                "PostgreSQL Hardcover storage requires psycopg. "
                "Install requirements-postgres.txt."
            ) from exc
        conn = psycopg.connect(
            self.database_url,
            connect_timeout=10,
            prepare_threshold=None,  # Required for PgBouncer transaction pooling.
        )
        try:
            with conn.transaction():
                yield conn
        finally:
            conn.close()

    def ensure_tables(self):
        # FP180: DDL once per process, not per request (deadlock fix).
        return ensure_once(
            ("hardcover_store-ensure_tables", getattr(self, "database_url", "")),
            self._ensure_tables_once)

    def _ensure_tables_once(self):
        """Create the FP142 tables if they do not exist yet."""
        with self._connection() as conn:
            conn.execute(advisory_lock_sql("hardcover_store"))  # FP180
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS public.hardcover_books (
                    hardcover_book_id BIGINT NOT NULL,
                    shelf TEXT NOT NULL,
                    title TEXT NOT NULL DEFAULT '',
                    author TEXT NOT NULL DEFAULT '',
                    cover_url TEXT NOT NULL DEFAULT '',
                    rating NUMERIC(3, 2),
                    pages INTEGER,
                    synced_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    PRIMARY KEY (hardcover_book_id, shelf)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS public.hardcover_add_queue (
                    id SERIAL PRIMARY KEY,
                    title TEXT NOT NULL,
                    author TEXT NOT NULL DEFAULT '',
                    isbn TEXT NOT NULL DEFAULT '',
                    cover_url TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'pending',
                    hardcover_book_id BIGINT,
                    error TEXT NOT NULL DEFAULT '',
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    processed_at TIMESTAMPTZ
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS public.want_to_borrow (
                    id SERIAL PRIMARY KEY,
                    title TEXT NOT NULL,
                    author TEXT NOT NULL DEFAULT '',
                    note TEXT NOT NULL DEFAULT '',
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )
                """
            )
            # Same RLS posture as the other KaivorDatabase tables:
            # enabled, no policies — the postgres user bypasses it,
            # the public anon key is locked out.
            for table in ("hardcover_books", "hardcover_add_queue", "want_to_borrow"):
                conn.execute(
                    f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY"
                )

    # -- Shelves -----------------------------------------------------

    @staticmethod
    def _book(row):
        book_id, shelf, title, author, cover_url, rating, pages, synced_at = row
        if isinstance(synced_at, datetime):
            synced_at = synced_at.strftime("%Y-%m-%d %H:%M:%S")
        return {
            "hardcover_book_id": int(book_id),
            "shelf": shelf,
            "title": title,
            "author": author,
            "cover_url": cover_url,
            "rating": float(rating) if rating is not None else None,
            "pages": int(pages) if pages is not None else None,
            "synced_at": synced_at,
        }

    def replace_shelves(self, books):
        """Replace the whole synced shelf set with the posted books."""
        self.ensure_tables()
        cleaned = []
        seen = set()
        for book in books or []:
            if not isinstance(book, dict):
                continue
            try:
                book_id = int(book.get("hardcover_book_id") or book.get("id"))
            except (TypeError, ValueError):
                continue
            shelf = _clean(book.get("shelf") or book.get("status"), 30)
            if shelf not in SHELF_STATUSES or (book_id, shelf) in seen:
                continue
            seen.add((book_id, shelf))
            try:
                pages = int(book.get("pages"))
                if pages <= 0:
                    pages = None
            except (TypeError, ValueError):
                pages = None
            cleaned.append((
                book_id,
                shelf,
                _clean(book.get("title"), 500),
                _clean(book.get("author"), 300),
                _clean(book.get("cover_url"), 1000),
                _clean_rating(book.get("rating")),
                pages,
            ))
        with self._connection() as conn:
            conn.execute("DELETE FROM public.hardcover_books")
            for row in cleaned:
                conn.execute(
                    """
                    INSERT INTO public.hardcover_books
                        (hardcover_book_id, shelf, title, author,
                         cover_url, rating, pages)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    row,
                )
        return len(cleaned)

    def list_shelves(self):
        """Shelves grouped for the Reading tab, plus pending queue items."""
        self.ensure_tables()
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT hardcover_book_id, shelf, title, author,
                       cover_url, rating, pages, synced_at
                FROM public.hardcover_books
                ORDER BY shelf ASC, title ASC
                """
            ).fetchall()
            pending = conn.execute(
                """
                SELECT id, title, author, isbn, cover_url, created_at
                FROM public.hardcover_add_queue
                WHERE status = 'pending'
                ORDER BY created_at ASC, id ASC
                """
            ).fetchall()
        shelves = {status: [] for status in SHELF_STATUSES}
        synced_at = None
        for row in rows:
            book = self._book(row)
            shelves[book["shelf"]].append(book)
            synced_at = book["synced_at"]
        return {
            "shelves": shelves,
            "counts": {status: len(items) for status, items in shelves.items()},
            "synced_at": synced_at,
            "pending_adds": [self._queue_item(row) for row in pending],
        }

    # -- Add-to-Want-to-Read queue -----------------------------------

    @staticmethod
    def _queue_item(row):
        item_id, title, author, isbn, cover_url, created_at = row
        if isinstance(created_at, datetime):
            created_at = created_at.strftime("%Y-%m-%d %H:%M:%S")
        return {
            "id": int(item_id),
            "title": title,
            "author": author,
            "isbn": isbn,
            "cover_url": cover_url,
            "created_at": created_at,
        }

    def queue_add(self, title, author="", isbn="", cover_url=""):
        """Queue one book for the next Muse sync run.

        Returns (item, created). A duplicate pending request for the
        same ISBN (or same title + author) returns the existing item
        with created=False instead of queueing twice.
        """
        title = _clean(title, 500)
        if not title:
            raise ValueError("A book title is required.")
        author = _clean(author, 300)
        isbn = _clean_isbn(isbn)
        cover_url = _clean(cover_url, 1000)
        self.ensure_tables()
        with self._connection() as conn:
            if isbn:
                existing = conn.execute(
                    """
                    SELECT id, title, author, isbn, cover_url, created_at
                    FROM public.hardcover_add_queue
                    WHERE status = 'pending' AND isbn = %s
                    ORDER BY id ASC LIMIT 1
                    """,
                    (isbn,),
                ).fetchone()
            else:
                existing = conn.execute(
                    """
                    SELECT id, title, author, isbn, cover_url, created_at
                    FROM public.hardcover_add_queue
                    WHERE status = 'pending'
                      AND lower(title) = lower(%s)
                      AND lower(author) = lower(%s)
                    ORDER BY id ASC LIMIT 1
                    """,
                    (title, author),
                ).fetchone()
            if existing:
                return self._queue_item(existing), False
            row = conn.execute(
                """
                INSERT INTO public.hardcover_add_queue
                    (title, author, isbn, cover_url)
                VALUES (%s, %s, %s, %s)
                RETURNING id, title, author, isbn, cover_url, created_at
                """,
                (title, author, isbn, cover_url),
            ).fetchone()
        return self._queue_item(row), True

    def list_pending_queue(self, limit=20):
        self.ensure_tables()
        limit = max(1, min(int(limit or 20), 100))
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT id, title, author, isbn, cover_url, created_at
                FROM public.hardcover_add_queue
                WHERE status = 'pending'
                ORDER BY created_at ASC, id ASC
                LIMIT %s
                """,
                (limit,),
            ).fetchall()
        return [self._queue_item(row) for row in rows]

    def complete_queue_item(self, item_id, status, hardcover_book_id=None, error=""):
        if status not in ("done", "failed"):
            raise ValueError("Queue status must be done or failed.")
        try:
            book_id = int(hardcover_book_id) if hardcover_book_id else None
        except (TypeError, ValueError):
            book_id = None
        self.ensure_tables()
        with self._connection() as conn:
            row = conn.execute(
                """
                UPDATE public.hardcover_add_queue
                SET status = %s, hardcover_book_id = %s, error = %s,
                    processed_at = now()
                WHERE id = %s AND status = 'pending'
                RETURNING id
                """,
                (status, book_id, _clean(error, 500), int(item_id)),
            ).fetchone()
        return row is not None

    # -- Want-to-borrow list (BorrowBox, manual) ----------------------

    @staticmethod
    def _borrow_item(row):
        item_id, title, author, note, created_at = row
        if isinstance(created_at, datetime):
            created_at = created_at.strftime("%Y-%m-%d %H:%M:%S")
        return {
            "id": int(item_id),
            "title": title,
            "author": author,
            "note": note,
            "created_at": created_at,
        }

    def list_want_to_borrow(self):
        self.ensure_tables()
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT id, title, author, note, created_at
                FROM public.want_to_borrow
                ORDER BY created_at ASC, id ASC
                """
            ).fetchall()
        return [self._borrow_item(row) for row in rows]

    def add_want_to_borrow(self, title, author="", note=""):
        title = _clean(title, 500)
        if not title:
            raise ValueError("A book title is required.")
        self.ensure_tables()
        with self._connection() as conn:
            row = conn.execute(
                """
                INSERT INTO public.want_to_borrow (title, author, note)
                VALUES (%s, %s, %s)
                RETURNING id, title, author, note, created_at
                """,
                (title, _clean(author, 300), _clean(note, 500)),
            ).fetchone()
        return self._borrow_item(row)

    def remove_want_to_borrow(self, item_id):
        self.ensure_tables()
        with self._connection() as conn:
            row = conn.execute(
                "DELETE FROM public.want_to_borrow WHERE id = %s RETURNING id",
                (int(item_id),),
            ).fetchone()
        return row is not None


def hardcover_store_or_none():
    """The Hardcover store, or None when no database URL is configured."""
    database_url = os.environ.get("KAIVOR_READING_DATABASE_URL", "").strip()
    if not database_url:
        return None
    return PostgresHardcoverStore(database_url)
