"""
Kaivor prompt library store — PostgreSQL.

FP139. The chat section's prompt library lives here: the curated
prompts.chat set, Richie's own prompts mined from his Gemini/ChatGPT
history, the official Gemini prompting-guide examples, and any custom
prompts he saves from the chat picker. Backed by the public.prompts
table in the Supabase database Reading already uses
(KAIVOR_READING_DATABASE_URL). Like parcels and Todoist, the store
creates the table itself with CREATE TABLE IF NOT EXISTS on first use,
and enables row-level security on it (no policies: the service key and
the postgres database user bypass RLS, the public anon key is locked
out — the same posture as the other tables since 2026-12-01).
Postgres-only: without a database URL the routes report not
configured (503) instead of inventing a store.
"""
from __future__ import annotations

from db_ensure import advisory_lock_sql, ensure_once

import os
import re
from contextlib import contextmanager
from datetime import datetime
from typing import Iterator

SOURCES = ("prompts_chat", "mine", "official_gemini", "custom")

_COLUMNS = "id, title, prompt, category, source, created_at"

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def slugify(text: str) -> str:
    """URL-safe slug for a custom prompt id (max 60 chars)."""
    return _SLUG_RE.sub("-", (text or "").lower()).strip("-")[:60] or "prompt"


def clean_text(value, limit: int) -> str:
    """Strip a posted string value and cap its length."""
    if value is None:
        return ""
    return str(value).strip()[:limit]


class PromptsNotSetupError(RuntimeError):
    """The prompts table could not be created (database unavailable)."""


class PostgresPromptsStore:
    """PostgreSQL storage for the prompt library."""

    def __init__(self, database_url: str):
        self.database_url = database_url
        if not self.database_url:
            raise ValueError("KAIVOR_READING_DATABASE_URL is required.")
        if not self.database_url.startswith(("postgresql://", "postgres://")):
            raise ValueError("Prompts database URL must use postgresql://.")
        if "sslmode=" not in self.database_url.lower():
            separator = "&" if "?" in self.database_url else "?"
            self.database_url += f"{separator}sslmode=require"

    @contextmanager
    def _connection(self) -> Iterator[object]:
        try:
            import psycopg
        except ImportError as exc:
            raise RuntimeError(
                "PostgreSQL prompt storage requires psycopg. "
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

    def ensure_table(self):
        # FP180: DDL once per process, not per request (deadlock fix).
        return ensure_once(
            ("prompts_store-ensure_table", getattr(self, "database_url", "")),
            self._ensure_table_once)

    def _ensure_table_once(self):
        """Create public.prompts if it does not exist yet."""
        with self._connection() as conn:
            conn.execute(advisory_lock_sql("prompts_store"))  # FP180
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS public.prompts (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL DEFAULT '',
                    prompt TEXT NOT NULL DEFAULT '',
                    category TEXT NOT NULL DEFAULT 'General',
                    source TEXT NOT NULL DEFAULT 'custom',
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )
                """
            )
            # Same RLS posture as the other KaivorDatabase tables:
            # enabled, no policies — the postgres user bypasses it.
            conn.execute(
                "ALTER TABLE public.prompts ENABLE ROW LEVEL SECURITY"
            )

    @staticmethod
    def _prompt(row):
        values = list(row)
        if isinstance(values[5], datetime):
            values[5] = values[5].strftime("%Y-%m-%d %H:%M:%S")
        keys = ("id", "title", "prompt", "category", "source", "created_at")
        return dict(zip(keys, values))

    def list_prompts(self, search: str = "", source: str = "",
                     category: str = "", limit: int = 200):
        """List prompts, optionally filtered by text/source/category."""
        self.ensure_table()
        search = (search or "").strip()
        source = (source or "").strip()
        category = (category or "").strip()
        limit = max(1, min(int(limit or 200), 500))
        where = []
        params: list = []
        if search:
            where.append("(title ILIKE %s OR prompt ILIKE %s OR category ILIKE %s)")
            like = f"%{search}%"
            params.extend([like, like, like])
        if source:
            where.append("source = %s")
            params.append(source)
        if category:
            where.append("category = %s")
            params.append(category)
        clause = ("WHERE " + " AND ".join(where)) if where else ""
        with self._connection() as conn:
            rows = conn.execute(
                f"""
                SELECT {_COLUMNS}
                FROM public.prompts
                {clause}
                ORDER BY
                    CASE source
                        WHEN 'mine' THEN 0
                        WHEN 'official_gemini' THEN 1
                        WHEN 'prompts_chat' THEN 2
                        ELSE 3
                    END,
                    title ASC
                LIMIT %s
                """,
                (*params, limit),
            ).fetchall()
            return [self._prompt(row) for row in rows]

    def list_sources(self):
        """Distinct sources present, in library order."""
        self.ensure_table()
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT DISTINCT source FROM public.prompts"
            ).fetchall()
        present = {row[0] for row in rows}
        return [s for s in SOURCES if s in present]

    def list_categories(self):
        """Distinct categories present, alphabetical."""
        self.ensure_table()
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT DISTINCT category FROM public.prompts "
                "WHERE category <> '' ORDER BY category ASC"
            ).fetchall()
        return [row[0] for row in rows]

    def count(self) -> int:
        self.ensure_table()
        with self._connection() as conn:
            return conn.execute(
                "SELECT COUNT(*) FROM public.prompts"
            ).fetchone()[0]

    def upsert_many(self, prompts):
        """Insert or update seed prompts by id. Custom prompts (ids not
        in the posted list) are untouched, so re-seeding never wipes
        anything Richie saved himself."""
        self.ensure_table()
        inserted = 0
        with self._connection() as conn:
            for item in prompts or []:
                if not isinstance(item, dict):
                    continue
                pid = clean_text(item.get("id"), 80)
                title = clean_text(item.get("title"), 200)
                text = clean_text(item.get("prompt"), 4000)
                category = clean_text(item.get("category"), 60) or "General"
                source = clean_text(item.get("source"), 20)
                if not pid or not text or source not in SOURCES:
                    continue
                conn.execute(
                    """
                    INSERT INTO public.prompts
                        (id, title, prompt, category, source)
                    VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (id) DO UPDATE SET
                        title = EXCLUDED.title,
                        prompt = EXCLUDED.prompt,
                        category = EXCLUDED.category,
                        source = EXCLUDED.source
                    """,
                    (pid, title, text, category, source),
                )
                inserted += 1
        return inserted

    def add_custom(self, title: str, text: str, category: str = ""):
        """Save one of Richie's own prompts. Returns the stored row."""
        self.ensure_table()
        title = clean_text(title, 200)
        text = clean_text(text, 4000)
        category = clean_text(category, 60) or "My prompts"
        if not title or not text:
            raise ValueError("A title and prompt text are required.")
        pid = "custom-" + slugify(title)
        with self._connection() as conn:
            row = conn.execute(
                "SELECT id FROM public.prompts WHERE id = %s", (pid,)
            ).fetchone()
            suffix = 2
            base = pid
            while row is not None:
                pid = f"{base}-{suffix}"
                suffix += 1
                row = conn.execute(
                    "SELECT id FROM public.prompts WHERE id = %s", (pid,)
                ).fetchone()
            conn.execute(
                """
                INSERT INTO public.prompts
                    (id, title, prompt, category, source)
                VALUES (%s, %s, %s, %s, 'custom')
                """,
                (pid, title, text, category),
            )
            saved = conn.execute(
                f"SELECT {_COLUMNS} FROM public.prompts WHERE id = %s",
                (pid,),
            ).fetchone()
        return self._prompt(saved)

    def delete_custom(self, prompt_id: str) -> bool:
        """Delete a saved custom prompt. Only source='custom' rows can
        be deleted — the curated sets are never removed this way."""
        self.ensure_table()
        with self._connection() as conn:
            cur = conn.execute(
                "DELETE FROM public.prompts WHERE id = %s AND source = 'custom'",
                (clean_text(prompt_id, 80),),
            )
            return cur.rowcount > 0


def prompts_store_or_none():
    """The prompt library store, or None when no database URL is configured."""
    database_url = os.environ.get("KAIVOR_READING_DATABASE_URL", "").strip()
    if not database_url:
        return None
    return PostgresPromptsStore(database_url)
