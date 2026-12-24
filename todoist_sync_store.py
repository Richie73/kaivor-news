"""
Kaivor Todoist sync store — PostgreSQL.

Muse reads Richie's Todoist through its own Todoist connection
(no personal API token needed) and pushes the today + overdue
tasks here on a schedule. The Hub card reads them back from
GET /api/todoist/tasks. Backed by the public.todoist_tasks table
in the Supabase database Reading already uses
(KAIVOR_READING_DATABASE_URL). Like parcels, the store creates
the table itself with CREATE TABLE IF NOT EXISTS on first use.
Postgres-only: without a database URL the routes report not
configured (503) instead of inventing a store.
"""
from __future__ import annotations

from db_ensure import advisory_lock_sql, ensure_once

import os
from contextlib import contextmanager
from datetime import datetime
from typing import Iterator

_COLUMNS = (
    "task_id, content, due_date, priority, project_id, url, "
    "synced_at"
)


class TodoistNotSetupError(RuntimeError):
    """The Todoist sync table could not be created (database unavailable)."""


class PostgresTodoistStore:
    """PostgreSQL storage for synced Todoist tasks."""

    def __init__(self, database_url):
        self.database_url = database_url
        if not self.database_url:
            raise ValueError("KAIVOR_READING_DATABASE_URL is required.")
        if not self.database_url.startswith(("postgresql://", "postgres://")):
            raise ValueError("Todoist database URL must use postgresql://.")
        if "sslmode=" not in self.database_url.lower():
            separator = "&" if "?" in self.database_url else "?"
            self.database_url += separator + "sslmode=require"

    @contextmanager
    def _connection(self) -> Iterator[object]:
        try:
            import psycopg
        except ImportError as exc:
            raise RuntimeError(
                "PostgreSQL Todoist storage requires psycopg. "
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
            ("todoist_sync_store-ensure_table", getattr(self, "database_url", "")),
            self._ensure_table_once)

    def _ensure_table_once(self):
        """Create public.todoist_tasks if it does not exist yet."""
        with self._connection() as conn:
            conn.execute(advisory_lock_sql("todoist_sync_store"))  # FP180
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS public.todoist_tasks (
                    task_id TEXT PRIMARY KEY,
                    content TEXT NOT NULL DEFAULT '',
                    due_date TEXT NOT NULL DEFAULT '',
                    priority TEXT NOT NULL DEFAULT 'p4',
                    project_id TEXT NOT NULL DEFAULT '',
                    url TEXT NOT NULL DEFAULT '',
                    synced_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )
                """
            )

    @staticmethod
    def _task(row):
        values = list(row)
        if isinstance(values[6], datetime):
            values[6] = values[6].strftime("%Y-%m-%d %H:%M:%S")
        keys = (
            "task_id", "content", "due_date", "priority",
            "project_id", "url", "synced_at",
        )
        return dict(zip(keys, values))

    def list_tasks(self):
        self.ensure_table()
        with self._connection() as conn:
            rows = conn.execute(
                f"""
                SELECT {_COLUMNS}
                FROM public.todoist_tasks
                ORDER BY
                    CASE WHEN due_date = '' THEN 1 ELSE 0 END,
                    due_date ASC,
                    content ASC
                """
            ).fetchall()
            return [self._task(row) for row in rows]

    def replace_all(self, tasks):
        """Replace the whole synced list with the posted tasks."""
        self.ensure_table()
        with self._connection() as conn:
            conn.execute("DELETE FROM public.todoist_tasks")
            for task in tasks or []:
                task_id = str(task.get("id") or task.get("task_id") or "").strip()
                if not task_id:
                    continue
                conn.execute(
                    """
                    INSERT INTO public.todoist_tasks
                        (task_id, content, due_date, priority, project_id, url)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    (
                        task_id,
                        str(task.get("content") or "")[:500],
                        str(task.get("dueDate") or task.get("due_date") or "")[:20],
                        str(task.get("priority") or "p4")[:5],
                        str(task.get("projectId") or task.get("project_id") or "")[:50],
                        str(task.get("url") or "")[:500],
                    ),
                )
        return len([t for t in (tasks or []) if str(t.get("id") or t.get("task_id") or "").strip()])


def todoist_store_or_none():
    """The Todoist sync store, or None when no database URL is configured."""
    database_url = os.environ.get("KAIVOR_READING_DATABASE_URL")
    if not database_url:
        return None
    return PostgresTodoistStore(database_url)
