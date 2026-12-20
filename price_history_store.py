"""
Kaivor price tracker — price history store (FP140).

Every successful automatic price check writes one point here, so
each watchlist item gets a price-over-time chart. Backed by the
public.price_history table in the Supabase database Reading already
uses (KAIVOR_READING_DATABASE_URL). Like prompts (FP139), the store
creates the table itself with CREATE TABLE IF NOT EXISTS on first
use, and enables row-level security on it (no policies: the service
key and the postgres database user bypass RLS, the public anon key
is locked out — the same posture as the other tables since
2026-12-01). Rows are deleted automatically when their item is
deleted (ON DELETE CASCADE). Postgres-only: without a database URL
the routes report not configured (503) instead of inventing a
store.
"""
from __future__ import annotations

import os
from contextlib import contextmanager
from datetime import datetime
from typing import Iterator


class PriceHistoryNotSetupError(RuntimeError):
    """The price_history table could not be created (database unavailable)."""


class PostgresPriceHistoryStore:
    """PostgreSQL storage for watchlist price history."""

    def __init__(self, database_url: str):
        self.database_url = database_url
        if not self.database_url:
            raise ValueError("KAIVOR_READING_DATABASE_URL is required.")
        if not self.database_url.startswith(("postgresql://", "postgres://")):
            raise ValueError("Price history database URL must use postgresql://.")
        if "sslmode=" not in self.database_url.lower():
            separator = "&" if "?" in self.database_url else "?"
            self.database_url += f"{separator}sslmode=require"

    @contextmanager
    def _connection(self) -> Iterator[object]:
        try:
            import psycopg
        except ImportError as exc:
            raise RuntimeError(
                "PostgreSQL price history storage requires psycopg. "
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
        """Create public.price_history if it does not exist yet."""
        with self._connection() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS public.price_history (
                    id SERIAL PRIMARY KEY,
                    item_id INTEGER NOT NULL
                        REFERENCES public.shopping_items(id)
                        ON DELETE CASCADE,
                    price NUMERIC(10, 2) NOT NULL,
                    checked_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_price_history_item_checked
                    ON public.price_history (item_id, checked_at)
                """
            )
            # Same RLS posture as the other KaivorDatabase tables:
            # enabled, no policies — the postgres user bypasses it.
            # FP169: where a point came from (e.g. serpapi-amazon
            # auto-check vs a manual/server check) and its currency.
            conn.execute(
                "ALTER TABLE public.price_history "
                "ADD COLUMN IF NOT EXISTS source TEXT NOT NULL DEFAULT ''"
            )
            conn.execute(
                "ALTER TABLE public.price_history "
                "ADD COLUMN IF NOT EXISTS currency TEXT NOT NULL DEFAULT 'GBP'"
            )
            conn.execute(
                "ALTER TABLE public.price_history ENABLE ROW LEVEL SECURITY"
            )

    @staticmethod
    def _point(row):
        price, checked_at = row[0], row[1]
        if isinstance(checked_at, datetime):
            checked_at = checked_at.strftime("%Y-%m-%d %H:%M:%S")
        point = {"price": float(price), "checked_at": checked_at}
        if len(row) > 2:
            point["source"] = row[2] or ""
        if len(row) > 3:
            point["currency"] = row[3] or "GBP"
        return point

    def record(self, item_id, price, checked_at=None, source="",
               currency="GBP"):
        """Append one history point. Returns True on success, False
        when the price is not a usable positive number or the exact
        point (item + price + checked_at + source) already exists —
        a re-sent sync must not duplicate history (FP169)."""
        try:
            price = float(price)
        except (TypeError, ValueError):
            return False
        if price <= 0:
            return False
        self.ensure_table()
        with self._connection() as conn:
            if checked_at is not None:
                existing = conn.execute(
                    "SELECT 1 FROM public.price_history WHERE item_id = %s "
                    "AND price = %s AND checked_at = %s AND source = %s",
                    (int(item_id), round(price, 2), checked_at,
                     str(source or "")[:60]),
                ).fetchone()
                if existing:
                    return False
                conn.execute(
                    "INSERT INTO public.price_history "
                    "(item_id, price, checked_at, source, currency) "
                    "VALUES (%s, %s, %s, %s, %s)",
                    (int(item_id), round(price, 2), checked_at,
                     str(source or "")[:60], str(currency or "GBP")[:8]),
                )
            else:
                conn.execute(
                    "INSERT INTO public.price_history "
                    "(item_id, price, source, currency) VALUES (%s, %s, %s, %s)",
                    (int(item_id), round(price, 2),
                     str(source or "")[:60], str(currency or "GBP")[:8]),
                )
        return True

    def latest_sources(self):
        """{item_id: latest point} — one query for the shopping list
        so the UI can show auto-checked time/source (FP169)."""
        self.ensure_table()
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT DISTINCT ON (item_id)
                    item_id, price, checked_at, source, currency
                FROM public.price_history
                ORDER BY item_id, checked_at DESC, id DESC
                """
            ).fetchall()
        return {row[0]: self._point(row[1:]) for row in rows}

    def history(self, item_id, limit=90):
        """Oldest-first history points for one item (max `limit`)."""
        self.ensure_table()
        limit = max(1, min(int(limit or 90), 500))
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT price, checked_at, source, currency
                FROM public.price_history
                WHERE item_id = %s
                ORDER BY checked_at ASC, id ASC
                LIMIT %s
                """,
                (int(item_id), limit),
            ).fetchall()
            return [self._point(row) for row in rows]


def price_history_store_or_none():
    """The price history store, or None when no database URL is configured."""
    database_url = os.environ.get("KAIVOR_READING_DATABASE_URL", "").strip()
    if not database_url:
        return None
    return PostgresPriceHistoryStore(database_url)
