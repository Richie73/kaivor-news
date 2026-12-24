"""Kaivor CIS mileage & expenses tracker store (FP158).

One table, public.cis_entries, in the Supabase database Reading
already uses (KAIVOR_READING_DATABASE_URL). Like price history
(FP140) the store creates the table itself on first use and enables
row-level security with no policies: the postgres user bypasses RLS,
the public anon key is locked out. Kinds: mileage, expense, income.
Postgres-only: without a database URL routes report 503.
"""
from __future__ import annotations

from db_ensure import advisory_lock_sql, ensure_once

import os
from contextlib import contextmanager
from datetime import date, datetime
from typing import Iterator

KINDS = ("mileage", "expense", "income")
CATEGORIES = ("fuel", "tools", "materials", "phone", "clothing/PPE",
              "parking/tolls", "other")


class PostgresCisStore:
    def __init__(self, database_url: str):
        self.database_url = (database_url or "").strip()
        if not self.database_url:
            raise ValueError("KAIVOR_READING_DATABASE_URL is required.")
        if not self.database_url.startswith(("postgresql://", "postgres://")):
            raise ValueError("CIS database URL must use postgresql://.")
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

    def ensure_table(self):
        # FP180: DDL once per process, not per request (deadlock fix).
        return ensure_once(
            ("cis_store-ensure_table", getattr(self, "database_url", "")),
            self._ensure_table_once)

    def _ensure_table_once(self):
        with self._connection() as conn:
            conn.execute(advisory_lock_sql("cis_store"))  # FP180
            conn.execute("""
                CREATE TABLE IF NOT EXISTS public.cis_entries (
                    id SERIAL PRIMARY KEY,
                    kind TEXT NOT NULL CHECK (kind IN ('mileage','expense','income')),
                    entry_date DATE NOT NULL,
                    category TEXT NOT NULL DEFAULT '',
                    label TEXT NOT NULL DEFAULT '',
                    detail TEXT NOT NULL DEFAULT '',
                    miles NUMERIC(10,1),
                    amount NUMERIC(12,2),
                    gross NUMERIC(12,2),
                    cis_deducted NUMERIC(12,2),
                    net NUMERIC(12,2),
                    receipt_ref TEXT NOT NULL DEFAULT '',
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )""")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_cis_entries_date "
                         "ON public.cis_entries (entry_date, id)")
            conn.execute("ALTER TABLE public.cis_entries ENABLE ROW LEVEL SECURITY")

    @staticmethod
    def _row(row):
        keys = ("id", "kind", "entry_date", "category", "label", "detail",
                "miles", "amount", "gross", "cis_deducted", "net", "receipt_ref")
        out = dict(zip(keys, row))
        if isinstance(out["entry_date"], (date, datetime)):
            out["entry_date"] = out["entry_date"].strftime("%Y-%m-%d")
        for k in ("miles", "amount", "gross", "cis_deducted", "net"):
            out[k] = float(out[k]) if out[k] is not None else None
        return out

    _COLS = ("id, kind, entry_date, category, label, detail, miles, "
             "amount, gross, cis_deducted, net, receipt_ref")

    def list_entries(self, limit=2000):
        self.ensure_table()
        with self._connection() as conn:
            rows = conn.execute(
                f"SELECT {self._COLS} FROM public.cis_entries "
                "ORDER BY entry_date DESC, id DESC LIMIT %s",
                (max(1, min(int(limit), 5000)),)).fetchall()
            return [self._row(r) for r in rows]

    def add(self, e):
        self.ensure_table()
        with self._connection() as conn:
            row = conn.execute(
                "INSERT INTO public.cis_entries (kind, entry_date, category, "
                "label, detail, miles, amount, gross, cis_deducted, net, receipt_ref) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING " + self._COLS,
                (e["kind"], e["entry_date"], e["category"], e["label"], e["detail"],
                 e["miles"], e["amount"], e["gross"], e["cis_deducted"],
                 e["net"], e["receipt_ref"])).fetchone()
            return self._row(row)

    def delete(self, entry_id):
        self.ensure_table()
        with self._connection() as conn:
            cur = conn.execute("DELETE FROM public.cis_entries WHERE id=%s",
                               (int(entry_id),))
            return cur.rowcount > 0


def cis_store_or_none():
    url = os.environ.get("KAIVOR_READING_DATABASE_URL", "").strip()
    return PostgresCisStore(url) if url else None
