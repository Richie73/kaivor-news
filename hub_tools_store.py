"""Kaivor Hub tools store (FP162).

Backs the FP162 Hub tools — custom news sources, RAMS drafts, watch
projects/parts and reading progress — in the Supabase database
Reading already uses (KAIVOR_READING_DATABASE_URL). Following
cis_store.py (FP158) exactly: the store creates its tables itself on
first use and enables row-level security with no policies on each:
the postgres user bypasses RLS, the public anon key is locked out.
Postgres-only: without a database URL routes report 503.

``reading_progress_summary`` is a pure function (no I/O) so the
pace/finish-date maths can be tested without a database, and it is
honest about what it cannot estimate yet rather than inventing a
pace from a single log entry.
"""
from __future__ import annotations

from db_ensure import advisory_lock_sql, ensure_once

import json
import math
import os
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from typing import Iterator

WATCH_STATUSES = ("wanted", "ordered", "fitted")
PROJECT_STATUSES = ("planning", "in progress", "done", "paused")


# ------------------------------------------------------------------
# Data cleaning helpers (shared by the store methods)
# ------------------------------------------------------------------

def _trim(value, cap):
    """Trim a string value and cap its length; non-strings -> ''."""
    if value is None:
        return ""
    return str(value).strip()[:cap]


def _status(value, allowed, fallback):
    cleaned = _trim(value, 40).lower()
    return cleaned if cleaned in allowed else fallback


def _cost(value):
    """A part cost: None, or a non-negative amount rounded to 2dp."""
    if value is None or value == "":
        return None
    try:
        amount = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(amount) or amount < 0:
        return None
    return round(amount, 2)


def _bool(value):
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes", "on")
    return bool(value)


def _page(value, allow_zero=True):
    """A page count: a non-negative int, or None if unusable."""
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        page = int(round(float(value)))
    except (TypeError, ValueError):
        return None
    if page < 0 or (page == 0 and not allow_zero):
        return None
    return page


def _entry_date(value):
    """A YYYY-MM-DD date string; falls back to today if unusable."""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    cleaned = _trim(value, 10)
    try:
        return date.fromisoformat(cleaned).isoformat()
    except ValueError:
        return date.today().isoformat()


def _iso(value):
    return value.isoformat() if value is not None else None


def _clean_project(data):
    data = data if isinstance(data, dict) else {}
    return {
        "name": _trim(data.get("name"), 200),
        "base_watch": _trim(data.get("base_watch"), 200),
        "movement": _trim(data.get("movement"), 200),
        "status": _status(data.get("status"), PROJECT_STATUSES, "planning"),
        "notes": _trim(data.get("notes"), 2000),
    }


def _clean_part(data):
    data = data if isinstance(data, dict) else {}
    return {
        "name": _trim(data.get("name"), 200),
        "status": _status(data.get("status"), WATCH_STATUSES, "wanted"),
        "cost": _cost(data.get("cost")),
        "supplier": _trim(data.get("supplier"), 200),
        "genuine": _bool(data.get("genuine")),
        "notes": _trim(data.get("notes"), 2000),
    }


def _int_id(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------
# Reading progress summary (pure)
# ------------------------------------------------------------------

def _parse_day(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value or "").strip()[:10])
    except ValueError:
        return None


def reading_progress_summary(entries, total_pages, today=None) -> dict:
    """Honest pace/finish estimate from logged reading progress.

    Pure function. ``entries`` is a list of dicts with
    ``current_page`` and ``entry_date`` (oldest first, as
    ``list_reading_progress`` returns, though they are re-sorted
    here). Pace needs at least two entries spanning at least one
    day with the page actually increasing; anything less gets an
    honest note instead of an invented estimate. ``finish_date``
    is today plus ceil(pages_left / pace) days, only when both a
    pace and a positive total are known and the book is unfinished.
    """
    total = _page(total_pages, allow_zero=False)
    today_date = _parse_day(today) or date.today()

    valid = []
    for index, entry in enumerate(entries or []):
        if not isinstance(entry, dict):
            continue
        page = _page(entry.get("current_page"))
        if page is None:
            continue
        valid.append((index, _parse_day(entry.get("entry_date")), page))
    # Oldest first; undated entries keep their given order at the end.
    valid.sort(key=lambda item: (item[1] is None, item[1] or date.min,
                                 item[0]))

    summary = {
        "current_page": None,
        "total_pages": total,
        "percent": None,
        "pages_left": None,
        "pace_pages_per_day": None,
        "finish_date": None,
        "entries_count": len(valid),
        "note": "No pages logged yet — log your current page to "
                "start tracking.",
    }
    if not valid:
        return summary

    current = valid[-1][2]
    summary["current_page"] = current
    if total is not None:
        summary["percent"] = round(min(current, total) / total * 100, 1)
        summary["pages_left"] = max(total - current, 0)

    if total is not None and current >= total:
        summary["note"] = "Finished — you've reached the last page."
        return summary

    pace = None
    if len(valid) >= 2:
        first_day, first_page = valid[0][1], valid[0][2]
        last_day, last_page = valid[-1][1], valid[-1][2]
        if first_day is not None and last_day is not None:
            days = (last_day - first_day).days
            if days >= 1 and last_page > first_page:
                pace = (last_page - first_page) / days
            elif days >= 1:
                summary["note"] = (
                    "Your page hasn't moved since your first log, so "
                    "there's no pace to estimate yet.")
                return summary

    if pace is None:
        summary["note"] = ("Log your page again tomorrow for a pace "
                           "estimate.")
        return summary

    summary["pace_pages_per_day"] = round(pace, 2)
    if total is None:
        summary["note"] = ("Add the book's total pages for a "
                           "finish-date estimate.")
        return summary

    days_left = math.ceil(summary["pages_left"] / pace)
    finish = today_date + timedelta(days=days_left)
    summary["finish_date"] = finish.isoformat()
    summary["note"] = (
        f"At {summary['pace_pages_per_day']:g} pages a day, you "
        f"should finish around {summary['finish_date']}.")
    return summary


# ------------------------------------------------------------------
# Postgres store
# ------------------------------------------------------------------

class HubToolsStore:
    def __init__(self, database_url: str):
        self.database_url = (database_url or "").strip()
        if not self.database_url:
            raise ValueError("KAIVOR_READING_DATABASE_URL is required.")
        if not self.database_url.startswith(("postgresql://", "postgres://")):
            raise ValueError("Hub tools database URL must use postgresql://.")
        if "sslmode=" not in self.database_url.lower():
            sep = "&" if "?" in self.database_url else "?"
            self.database_url += sep + "sslmode=require"

    @contextmanager
    def _connection(self) -> Iterator[object]:
        import psycopg
        conn = psycopg.connect(self.database_url, connect_timeout=10,
                               prepare_threshold=None)
        try:
            with conn.transaction():
                yield conn
        finally:
            conn.close()

    def ensure_tables(self):
        # FP180: DDL once per process, not per request (deadlock fix).
        return ensure_once(
            ("hub_tools_store-ensure_tables", getattr(self, "database_url", "")),
            self._ensure_tables_once)

    def _ensure_tables_once(self):
        with self._connection() as conn:
            conn.execute(advisory_lock_sql("hub_tools_store"))  # FP180
            conn.execute("""
                CREATE TABLE IF NOT EXISTS public.custom_news_sources (
                    id SERIAL PRIMARY KEY,
                    name TEXT NOT NULL DEFAULT '',
                    url TEXT NOT NULL DEFAULT '',
                    category TEXT NOT NULL DEFAULT '',
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    UNIQUE (url, category)
                )""")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS public.rams_drafts (
                    id TEXT PRIMARY KEY,
                    task TEXT NOT NULL DEFAULT '',
                    site TEXT NOT NULL DEFAULT '',
                    doc JSONB NOT NULL DEFAULT '{}'::jsonb,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )""")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS public.watch_projects (
                    id SERIAL PRIMARY KEY,
                    name TEXT NOT NULL DEFAULT '',
                    base_watch TEXT NOT NULL DEFAULT '',
                    movement TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'planning',
                    notes TEXT NOT NULL DEFAULT '',
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )""")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS public.watch_parts (
                    id SERIAL PRIMARY KEY,
                    project_id INT NOT NULL
                        REFERENCES public.watch_projects(id)
                        ON DELETE CASCADE,
                    name TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'wanted',
                    cost NUMERIC(12,2),
                    supplier TEXT NOT NULL DEFAULT '',
                    genuine BOOLEAN NOT NULL DEFAULT false,
                    notes TEXT NOT NULL DEFAULT '',
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )""")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS public.reading_progress (
                    id SERIAL PRIMARY KEY,
                    book_key TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL DEFAULT '',
                    total_pages INT,
                    current_page INT,
                    entry_date DATE NOT NULL DEFAULT CURRENT_DATE,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    UNIQUE (book_key, entry_date)
                )""")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_watch_parts_project "
                         "ON public.watch_parts (project_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS "
                         "idx_reading_progress_book_date "
                         "ON public.reading_progress (book_key, entry_date)")
            for table in ("custom_news_sources", "rams_drafts",
                          "watch_projects", "watch_parts",
                          "reading_progress"):
                conn.execute(f"ALTER TABLE public.{table} "
                             "ENABLE ROW LEVEL SECURITY")

    # -- custom news sources ---------------------------------------

    _SOURCE_COLS = "id, name, url, category, created_at"

    @staticmethod
    def _source_row(row):
        return {"id": row[0], "name": row[1], "url": row[2],
                "category": row[3], "created_at": _iso(row[4])}

    def list_custom_sources(self):
        self.ensure_tables()
        with self._connection() as conn:
            rows = conn.execute(
                f"SELECT {self._SOURCE_COLS} FROM public.custom_news_sources "
                "ORDER BY category ASC, name ASC, id ASC").fetchall()
            return [self._source_row(r) for r in rows]

    def add_custom_source(self, name, url, category):
        self.ensure_tables()
        with self._connection() as conn:
            row = conn.execute(
                "INSERT INTO public.custom_news_sources (name, url, category) "
                "VALUES (%s,%s,%s) "
                "ON CONFLICT (url, category) DO UPDATE SET "
                "name = EXCLUDED.name "
                f"RETURNING {self._SOURCE_COLS}",
                (_trim(name, 200), _trim(url, 1000),
                 _trim(category, 100))).fetchone()
            return self._source_row(row)

    def delete_custom_source(self, source_id):
        source_id = _int_id(source_id)
        if source_id is None:
            return False
        self.ensure_tables()
        with self._connection() as conn:
            cur = conn.execute(
                "DELETE FROM public.custom_news_sources WHERE id=%s",
                (source_id,))
            return cur.rowcount > 0

    # -- RAMS drafts ------------------------------------------------

    @staticmethod
    def _rams_doc(row):
        """Row (id, doc, created_at, updated_at) -> doc dict."""
        doc = dict(row[1]) if isinstance(row[1], dict) else {}
        doc["id"] = row[0]
        doc["created"] = _iso(row[2])
        doc["updated"] = _iso(row[3])
        doc["created_at"] = doc["created"]
        doc["updated_at"] = doc["updated"]
        return doc

    def list_rams(self):
        self.ensure_tables()
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT id, doc, created_at, updated_at "
                "FROM public.rams_drafts "
                "ORDER BY updated_at DESC, id DESC").fetchall()
            return [self._rams_doc(r) for r in rows]

    def save_rams(self, doc):
        doc = dict(doc) if isinstance(doc, dict) else {}
        rams_id = _trim(doc.get("id"), 100) or "rams-" + uuid.uuid4().hex[:12]
        now = datetime.now(timezone.utc)
        doc["id"] = rams_id
        doc["created"] = now.isoformat()
        doc["updated"] = now.isoformat()
        doc["created_at"] = doc["created"]
        doc["updated_at"] = doc["updated"]
        self.ensure_tables()
        with self._connection() as conn:
            row = conn.execute(
                "INSERT INTO public.rams_drafts "
                "(id, task, site, doc, created_at, updated_at) "
                "VALUES (%s,%s,%s,%s::jsonb,%s,%s) "
                "RETURNING id, doc, created_at, updated_at",
                (rams_id, _trim(doc.get("task"), 500),
                 _trim(doc.get("site"), 500), json.dumps(doc),
                 now, now)).fetchone()
            return self._rams_doc(row)

    def get_rams(self, rams_id):
        self.ensure_tables()
        with self._connection() as conn:
            row = conn.execute(
                "SELECT id, doc, created_at, updated_at "
                "FROM public.rams_drafts WHERE id=%s",
                (_trim(rams_id, 100),)).fetchone()
            return self._rams_doc(row) if row else None

    def update_rams(self, rams_id, doc):
        rams_id = _trim(rams_id, 100)
        doc = dict(doc) if isinstance(doc, dict) else {}
        now = datetime.now(timezone.utc)
        self.ensure_tables()
        with self._connection() as conn:
            existing = conn.execute(
                "SELECT created_at FROM public.rams_drafts WHERE id=%s",
                (rams_id,)).fetchone()
            if existing is None:
                return None
            doc["id"] = rams_id
            doc["created"] = _iso(existing[0])
            doc["updated"] = now.isoformat()
            doc["created_at"] = doc["created"]
            doc["updated_at"] = doc["updated"]
            row = conn.execute(
                "UPDATE public.rams_drafts SET task=%s, site=%s, "
                "doc=%s::jsonb, updated_at=%s WHERE id=%s "
                "RETURNING id, doc, created_at, updated_at",
                (_trim(doc.get("task"), 500), _trim(doc.get("site"), 500),
                 json.dumps(doc), now, rams_id)).fetchone()
            return self._rams_doc(row) if row else None

    def delete_rams(self, rams_id):
        self.ensure_tables()
        with self._connection() as conn:
            cur = conn.execute(
                "DELETE FROM public.rams_drafts WHERE id=%s",
                (_trim(rams_id, 100),))
            return cur.rowcount > 0

    # -- watch projects & parts -------------------------------------

    _PROJECT_COLS = ("id, name, base_watch, movement, status, notes, "
                     "created_at, updated_at")
    _PART_COLS = ("id, project_id, name, status, cost, supplier, "
                  "genuine, notes, created_at, updated_at")

    @staticmethod
    def _project_row(row):
        return {"id": row[0], "name": row[1], "base_watch": row[2],
                "movement": row[3], "status": row[4], "notes": row[5],
                "created_at": _iso(row[6]), "updated_at": _iso(row[7])}

    @staticmethod
    def _part_row(row):
        return {"id": row[0], "project_id": row[1], "name": row[2],
                "status": row[3],
                "cost": float(row[4]) if row[4] is not None else None,
                "supplier": row[5], "genuine": bool(row[6]),
                "notes": row[7], "created_at": _iso(row[8]),
                "updated_at": _iso(row[9])}

    def _project_with_parts(self, conn, project_row):
        project = self._project_row(project_row)
        rows = conn.execute(
            f"SELECT {self._PART_COLS} FROM public.watch_parts "
            "WHERE project_id=%s ORDER BY id ASC",
            (project["id"],)).fetchall()
        parts = [self._part_row(r) for r in rows]
        project["parts"] = parts
        project["parts_count"] = len(parts)
        project["total_cost"] = round(
            sum(p["cost"] for p in parts if p["cost"] is not None), 2)
        return project

    def list_watch_projects(self):
        self.ensure_tables()
        with self._connection() as conn:
            rows = conn.execute(
                f"SELECT {self._PROJECT_COLS} FROM public.watch_projects "
                "ORDER BY updated_at DESC, id DESC").fetchall()
            return [self._project_with_parts(conn, r) for r in rows]

    def add_watch_project(self, data):
        cleaned = _clean_project(data)
        self.ensure_tables()
        with self._connection() as conn:
            row = conn.execute(
                "INSERT INTO public.watch_projects "
                "(name, base_watch, movement, status, notes) "
                f"VALUES (%s,%s,%s,%s,%s) RETURNING {self._PROJECT_COLS}",
                (cleaned["name"], cleaned["base_watch"],
                 cleaned["movement"], cleaned["status"],
                 cleaned["notes"])).fetchone()
            return self._project_with_parts(conn, row)

    def update_watch_project(self, project_id, data):
        project_id = _int_id(project_id)
        if project_id is None:
            return None
        data = data if isinstance(data, dict) else {}
        self.ensure_tables()
        with self._connection() as conn:
            existing = conn.execute(
                f"SELECT {self._PROJECT_COLS} FROM public.watch_projects "
                "WHERE id=%s", (project_id,)).fetchone()
            if existing is None:
                return None
            merged = self._project_row(existing)
            merged.update({k: v for k, v in data.items()
                           if k in ("name", "base_watch", "movement",
                                    "status", "notes")})
            cleaned = _clean_project(merged)
            if not cleaned["name"]:
                cleaned["name"] = merged["name"]
            row = conn.execute(
                "UPDATE public.watch_projects SET name=%s, base_watch=%s, "
                "movement=%s, status=%s, notes=%s, updated_at=now() "
                f"WHERE id=%s RETURNING {self._PROJECT_COLS}",
                (cleaned["name"], cleaned["base_watch"],
                 cleaned["movement"], cleaned["status"], cleaned["notes"],
                 project_id)).fetchone()
            return self._project_with_parts(conn, row) if row else None

    def delete_watch_project(self, project_id):
        project_id = _int_id(project_id)
        if project_id is None:
            return False
        self.ensure_tables()
        with self._connection() as conn:
            cur = conn.execute(
                "DELETE FROM public.watch_projects WHERE id=%s",
                (project_id,))
            return cur.rowcount > 0

    def add_watch_part(self, project_id, data):
        project_id = _int_id(project_id)
        if project_id is None:
            return None
        cleaned = _clean_part(data)
        self.ensure_tables()
        with self._connection() as conn:
            exists = conn.execute(
                "SELECT 1 FROM public.watch_projects WHERE id=%s",
                (project_id,)).fetchone()
            if exists is None:
                return None
            row = conn.execute(
                "INSERT INTO public.watch_parts "
                "(project_id, name, status, cost, supplier, genuine, notes) "
                f"VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING {self._PART_COLS}",
                (project_id, cleaned["name"], cleaned["status"],
                 cleaned["cost"], cleaned["supplier"], cleaned["genuine"],
                 cleaned["notes"])).fetchone()
            return self._part_row(row)

    def update_watch_part(self, part_id, data):
        part_id = _int_id(part_id)
        if part_id is None:
            return None
        data = data if isinstance(data, dict) else {}
        self.ensure_tables()
        with self._connection() as conn:
            existing = conn.execute(
                f"SELECT {self._PART_COLS} FROM public.watch_parts "
                "WHERE id=%s", (part_id,)).fetchone()
            if existing is None:
                return None
            merged = self._part_row(existing)
            merged.update({k: v for k, v in data.items()
                           if k in ("name", "status", "cost", "supplier",
                                    "genuine", "notes")})
            cleaned = _clean_part(merged)
            if not cleaned["name"]:
                cleaned["name"] = merged["name"]
            row = conn.execute(
                "UPDATE public.watch_parts SET name=%s, status=%s, "
                "cost=%s, supplier=%s, genuine=%s, notes=%s, "
                f"updated_at=now() WHERE id=%s RETURNING {self._PART_COLS}",
                (cleaned["name"], cleaned["status"], cleaned["cost"],
                 cleaned["supplier"], cleaned["genuine"], cleaned["notes"],
                 part_id)).fetchone()
            return self._part_row(row) if row else None

    def delete_watch_part(self, part_id):
        part_id = _int_id(part_id)
        if part_id is None:
            return False
        self.ensure_tables()
        with self._connection() as conn:
            cur = conn.execute(
                "DELETE FROM public.watch_parts WHERE id=%s", (part_id,))
            return cur.rowcount > 0

    # -- reading progress -------------------------------------------

    _PROGRESS_COLS = ("id, book_key, title, total_pages, current_page, "
                      "entry_date")

    @staticmethod
    def _progress_row(row):
        return {"id": row[0], "book_key": row[1], "title": row[2],
                "total_pages": row[3], "current_page": row[4],
                "entry_date": _iso(row[5])}

    def list_reading_progress(self, book_key=None):
        book_key = _trim(book_key, 500)
        self.ensure_tables()
        with self._connection() as conn:
            if book_key:
                rows = conn.execute(
                    f"SELECT {self._PROGRESS_COLS} "
                    "FROM public.reading_progress WHERE book_key=%s "
                    "ORDER BY entry_date ASC, id ASC",
                    (book_key,)).fetchall()
            else:
                rows = conn.execute(
                    f"SELECT {self._PROGRESS_COLS} "
                    "FROM public.reading_progress "
                    "ORDER BY entry_date ASC, id ASC").fetchall()
            return [self._progress_row(r) for r in rows]

    def add_reading_progress(self, book_key, title, total_pages,
                             current_page, entry_date):
        self.ensure_tables()
        with self._connection() as conn:
            row = conn.execute(
                "INSERT INTO public.reading_progress "
                "(book_key, title, total_pages, current_page, entry_date) "
                "VALUES (%s,%s,%s,%s,%s) "
                "ON CONFLICT (book_key, entry_date) DO UPDATE SET "
                "title = EXCLUDED.title, "
                "total_pages = EXCLUDED.total_pages, "
                "current_page = EXCLUDED.current_page "
                f"RETURNING {self._PROGRESS_COLS}",
                (_trim(book_key, 500), _trim(title, 500),
                 _page(total_pages, allow_zero=False),
                 _page(current_page), _entry_date(entry_date))).fetchone()
            return self._progress_row(row)


def hub_tools_store_or_none():
    url = os.environ.get("KAIVOR_READING_DATABASE_URL", "").strip()
    return HubToolsStore(url) if url else None
