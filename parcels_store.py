"""
Kaivor Parcels Hub — PostgreSQL store.

Backed by the public.parcels table in the Supabase database
Reading already uses (KAIVOR_READING_DATABASE_URL). Unlike
shopping_items (migration 004), there is no versioned migration
for parcels: the store creates the table itself with
CREATE TABLE IF NOT EXISTS on first use, so nothing manual is
needed on the server. Postgres-only, like tasks: without a
database URL the routes report not configured (503) instead of
inventing a store.

Carriers keep their official tracking pages as one-tap links —
DPD, Royal Mail, Evri, Amazon and DHL all render tracking in
JavaScript apps, so no server-side scrape can read a live status
reliably; the card links out and the status field is a free-text
note Richie (or a future checker) updates. A universal tracking
API key (e.g. 17track) would be needed for live in-Hub status.
"""
from __future__ import annotations

from db_ensure import advisory_lock_sql, ensure_once

import os
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Iterator

_COLUMNS = (
    "id, name, carrier, tracking_number, status, "
    "created_at, updated_at, last_checked_at"
)

# FP156 parcel honesty: tracking that has not been checked (or has
# produced no status) for longer than this is flagged stale rather
# than silently looking current (the Elvis LP lesson: 17TRACK sat
# silent while the Hub showed a blank status).
STALE_AFTER = timedelta(hours=48)


def _parse_ts(value):
    if isinstance(value, datetime):
        parsed = value
    elif value:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def parcel_staleness(parcel, now=None) -> dict:
    """Pure FP156 stale check: {stale, stale_reason}.

    Stale when the last check is over 48h old, or when there is no
    status and no check has ever been recorded. A blank status with
    a recent check is honest (checked, nothing yet), not stale.
    """
    now = now or datetime.now(timezone.utc)
    checked = _parse_ts(parcel.get("last_checked_at"))
    status = str(parcel.get("status") or parcel.get("live_status") or "").strip()
    if checked is not None and now - checked > STALE_AFTER:
        return {"stale": True, "stale_reason": "not checked for over 48 hours"}
    if checked is None and not status:
        return {"stale": True, "stale_reason": "no tracking update yet"}
    if checked is None:
        # Pre-FP156 rows: fall back to when the status last changed.
        updated = _parse_ts(parcel.get("updated_at"))
        if updated is not None and now - updated > STALE_AFTER:
            return {"stale": True,
                    "stale_reason": "status unchanged for over 48 hours"}
    return {"stale": False, "stale_reason": ""}

# Carrier -> official tracking URL template ({no} = tracking number).
CARRIER_TRACK_URLS = {
    "DPD": "https://www.dpd.co.uk/apps/tracking/?parcel={no}",
    "Royal Mail": "https://www.royalmail.com/track-your-item#/tracking-results/{no}",
    "Evri": "https://www.evri.com/track/parcel/{no}",
    "Amazon": "https://www.amazon.co.uk/your-orders",
    "DHL": "https://www.dhl.com/gb-en/home/tracking/tracking-parcel.html?submit=1&tracking-id={no}",
    "Yodel": "https://www.yodel.co.uk/track/{no}",
    "Other": "",
}

CARRIERS = tuple(CARRIER_TRACK_URLS)


def track_url(carrier: str, tracking_number: str) -> str:
    """Official tracking link for a carrier + number ('' when unknown)."""
    template = CARRIER_TRACK_URLS.get(carrier or "", "")
    if not template:
        return ""
    if "{no}" in template:
        return template.format(no=tracking_number)
    return template


class ParcelsNotSetupError(RuntimeError):
    """The parcels table could not be created (database unavailable)."""


class PostgresParcelsStore:
    """PostgreSQL parcel storage."""

    def __init__(self, database_url):
        self.database_url = database_url
        if not self.database_url:
            raise ValueError("KAIVOR_READING_DATABASE_URL is required.")
        if not self.database_url.startswith(("postgresql://", "postgres://")):
            raise ValueError("Parcels database URL must use postgresql://.")
        if "sslmode=" not in self.database_url.lower():
            separator = "&" if "?" in self.database_url else "?"
            self.database_url += separator + "sslmode=require"

    @contextmanager
    def _connection(self) -> Iterator[object]:
        try:
            import psycopg
        except ImportError as exc:
            raise RuntimeError(
                "PostgreSQL parcels storage requires psycopg. "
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
            ("parcels_store-ensure_table", getattr(self, "database_url", "")),
            self._ensure_table_once)

    def _ensure_table_once(self):
        """Create public.parcels if it does not exist yet."""
        with self._connection() as conn:
            conn.execute(advisory_lock_sql("parcels_store"))  # FP180
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS public.parcels (
                    id SERIAL PRIMARY KEY,
                    name TEXT NOT NULL,
                    carrier TEXT NOT NULL DEFAULT 'Other',
                    tracking_number TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT '',
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    last_checked_at TIMESTAMPTZ
                )
                """
            )
            # FP156: existing tables gain the check timestamp.
            conn.execute(
                "ALTER TABLE public.parcels "
                "ADD COLUMN IF NOT EXISTS last_checked_at TIMESTAMPTZ"
            )

    @staticmethod
    def _parcel(row):
        values = list(row)
        for index in (5, 6, 7):
            if isinstance(values[index], datetime):
                values[index] = values[index].isoformat()
        keys = (
            "id", "name", "carrier", "tracking_number", "status",
            "created_at", "updated_at", "last_checked_at",
        )
        parcel = dict(zip(keys, values))
        parcel["track_url"] = track_url(parcel["carrier"], parcel["tracking_number"])
        parcel.update(parcel_staleness(parcel))
        return parcel

    def list_parcels(self):
        self.ensure_table()
        with self._connection() as conn:
            rows = conn.execute(
                f"""
                SELECT {_COLUMNS}
                FROM public.parcels
                ORDER BY created_at ASC, id ASC
                """
            ).fetchall()
            return [self._parcel(row) for row in rows]

    def add_parcel(self, name, carrier="Other", tracking_number="", status=""):
        self.ensure_table()
        with self._connection() as conn:
            row = conn.execute(
                """
                INSERT INTO public.parcels
                    (name, carrier, tracking_number, status)
                VALUES (%s, %s, %s, %s)
                RETURNING id
                """,
                (name, carrier, tracking_number, status),
            ).fetchone()
            return row[0]

    def update_parcel(self, parcel_id, **fields):
        allowed = {"name", "carrier", "tracking_number", "status"}
        updates = {key: value for key, value in fields.items() if key in allowed}
        if not updates:
            return self.get_parcel(parcel_id)
        assignments = ", ".join(f"{key} = %s" for key in updates)
        self.ensure_table()
        with self._connection() as conn:
            row = conn.execute(
                f"""
                UPDATE public.parcels
                SET {assignments}, updated_at = now(), last_checked_at = now()
                WHERE id = %s
                RETURNING {_COLUMNS}
                """,
                (*updates.values(), parcel_id),
            ).fetchone()
            return self._parcel(row) if row else None

    def mark_checked(self, parcel_id):
        """FP156: record that tracking was checked just now."""
        self.ensure_table()
        with self._connection() as conn:
            row = conn.execute(
                f"""
                UPDATE public.parcels SET last_checked_at = now()
                WHERE id = %s
                RETURNING {_COLUMNS}
                """,
                (parcel_id,),
            ).fetchone()
            return self._parcel(row) if row else None

    def get_parcel(self, parcel_id):
        self.ensure_table()
        with self._connection() as conn:
            row = conn.execute(
                f"SELECT {_COLUMNS} FROM public.parcels WHERE id = %s",
                (parcel_id,),
            ).fetchone()
            return self._parcel(row) if row else None

    def delete_parcel(self, parcel_id):
        self.ensure_table()
        with self._connection() as conn:
            row = conn.execute(
                "DELETE FROM public.parcels WHERE id = %s RETURNING id",
                (parcel_id,),
            ).fetchone()
            return row is not None


def parcels_store_or_none():
    """The parcels store, or None when no database URL is configured."""
    database_url = os.environ.get("KAIVOR_READING_DATABASE_URL")
    if not database_url:
        return None
    return PostgresParcelsStore(database_url)
