"""Kaivor FP170 pack 4 store: selling tracker.

Same pattern as fp163_store.py (FP163) / hub_tools_store.py
(FP162): the table is created on first use in the Supabase
database Reading already uses (KAIVOR_READING_DATABASE_URL),
row-level security is enabled with no policies, so the postgres
user bypasses RLS and the public anon key is locked out.
Postgres-only: without a database URL routes report 503.

Starts empty — no seed items in code. Floor prices and listing
copy are personal: PIN-gated routes only, never logged here.
"""
from __future__ import annotations

from db_ensure import advisory_lock_sql, ensure_once

import os
from contextlib import contextmanager
from typing import Iterator

from fp170_packs import SELLING_FIELDS, clean_selling_item


def _iso(value):
    return value.isoformat() if value is not None else None


def _int_id(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class Fp170Store:
    def __init__(self, database_url: str):
        if not database_url:
            raise ValueError("KAIVOR_READING_DATABASE_URL is required.")
        if not database_url.startswith(("postgresql://", "postgres://")):
            raise ValueError("Database URL must use postgresql://.")
        if "sslmode=" not in database_url.lower():
            separator = "&" if "?" in database_url else "?"
            database_url = database_url + separator + "sslmode=require"
        self.database_url = database_url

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
            ("fp170_store-ensure_tables", getattr(self, "database_url", "")),
            self._ensure_tables_once)

    def _ensure_tables_once(self):
        with self._connection() as conn:
            conn.execute(advisory_lock_sql("fp170_store"))  # FP180
            conn.execute("""
                CREATE TABLE IF NOT EXISTS public.selling_items (
                    id BIGSERIAL PRIMARY KEY,
                    item TEXT NOT NULL DEFAULT '',
                    platform TEXT NOT NULL DEFAULT 'other',
                    list_price NUMERIC(12,2),
                    floor_price NUMERIC(12,2),
                    expected_price NUMERIC(12,2),
                    postage NUMERIC(12,2),
                    status TEXT NOT NULL DEFAULT 'not listed',
                    listing_title TEXT NOT NULL DEFAULT '',
                    listing_text TEXT NOT NULL DEFAULT '',
                    notes TEXT NOT NULL DEFAULT '',
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )""")
            conn.execute(
                "ALTER TABLE public.selling_items "
                "ENABLE ROW LEVEL SECURITY")

    _COLS = ("id, item, platform, list_price, floor_price, "
             "expected_price, postage, status, listing_title, "
             "listing_text, notes, created_at, updated_at")

    @staticmethod
    def _row(row):
        def money(value):
            return float(value) if value is not None else None
        return {
            "id": row[0], "item": row[1], "platform": row[2],
            "list_price": money(row[3]), "floor_price": money(row[4]),
            "expected_price": money(row[5]), "postage": money(row[6]),
            "status": row[7], "listing_title": row[8],
            "listing_text": row[9], "notes": row[10],
            "created_at": _iso(row[11]), "updated_at": _iso(row[12]),
        }

    def list_items(self):
        self.ensure_tables()
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT {} FROM public.selling_items "
                "ORDER BY CASE status WHEN 'offer' THEN 0 "
                "WHEN 'listed' THEN 1 WHEN 'not listed' THEN 2 "
                "ELSE 3 END, updated_at DESC, id DESC"
                .format(self._COLS)).fetchall()
            return [self._row(r) for r in rows]

    def add_item(self, data):
        cleaned = clean_selling_item(data)
        self.ensure_tables()
        with self._connection() as conn:
            row = conn.execute(
                "INSERT INTO public.selling_items (item, platform, "
                "list_price, floor_price, expected_price, postage, "
                "status, listing_title, listing_text, notes) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                "RETURNING " + self._COLS,
                tuple(cleaned[field] for field in SELLING_FIELDS),
            ).fetchone()
            return self._row(row)

    def update_item(self, item_id, data):
        """Merge-update: only supplied fields change, so a
        status-only PUT (the Hub/page status picker) works without
        resending the whole listing copy."""
        item_id = _int_id(item_id)
        if item_id is None:
            return None
        data = data if isinstance(data, dict) else {}
        self.ensure_tables()
        with self._connection() as conn:
            existing = conn.execute(
                "SELECT {} FROM public.selling_items WHERE id=%s"
                .format(self._COLS), (item_id,)).fetchone()
            if existing is None:
                return None
            merged = self._row(existing)
            merged.update({k: v for k, v in data.items()
                           if k in SELLING_FIELDS})
            cleaned = clean_selling_item(merged)
            if not cleaned["item"]:
                cleaned["item"] = merged["item"]
            row = conn.execute(
                "UPDATE public.selling_items SET item=%s, "
                "platform=%s, list_price=%s, floor_price=%s, "
                "expected_price=%s, postage=%s, status=%s, "
                "listing_title=%s, listing_text=%s, notes=%s, "
                "updated_at=now() WHERE id=%s RETURNING " + self._COLS,
                tuple(cleaned[field] for field in SELLING_FIELDS)
                + (item_id,)).fetchone()
            return self._row(row) if row else None

    def delete_item(self, item_id) -> bool:
        item_id = _int_id(item_id)
        if item_id is None:
            return False
        self.ensure_tables()
        with self._connection() as conn:
            cursor = conn.execute(
                "DELETE FROM public.selling_items WHERE id = %s",
                (item_id,))
            return cursor.rowcount > 0


def fp170_store_or_none():
    url = os.environ.get("KAIVOR_READING_DATABASE_URL", "").strip()
    if not url:
        return None
    try:
        return Fp170Store(url)
    except ValueError:
        return None
