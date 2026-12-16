"""
Kaivor sleep store (FP145).

Muse reads Richie's Health Connect sleep sessions through its own
connection and pushes a one-line summary here on a schedule, exactly
like the Hardcover/Todoist syncs. Only sleep duration and start/end
times ever reach this app — no other health data. The Hub sleep ring
reads the latest summary back through a PIN-gated route.

Backed by public.sleep_summaries in the same Supabase database the
Reading tab uses (KAIVOR_READING_DATABASE_URL). The table is created
on first use with row-level security enabled and no policies,
matching every other KaivorDatabase table. Postgres-only: without a
database URL the routes report not configured (503) rather than
inventing a store.
"""
from __future__ import annotations

import os
import re
from contextlib import contextmanager
from datetime import date, datetime
from typing import Iterator

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def sleep_trends(nights) -> dict:
    """FP156: honest 7-night trend summary from synced durations.

    Pure function. ``nights`` is newest-first dicts with
    duration_minutes. Averages/best/worst cover the latest up-to-7
    nights actually present (never padded); trend compares that
    average with the previous up-to-7 nights and is None when
    there is no previous week to compare with.
    """
    durations = []
    for night in nights or []:
        try:
            value = int(night.get("duration_minutes"))
        except (TypeError, ValueError, AttributeError):
            continue
        if 0 <= value <= 24 * 60:
            durations.append(value)
    latest = durations[:7]
    previous = durations[7:14]
    if not latest:
        return {"nights": 0, "average_minutes": None, "best_minutes": None,
                "worst_minutes": None, "trend_minutes": None}
    average = round(sum(latest) / len(latest))
    trend = None
    if previous:
        trend = average - round(sum(previous) / len(previous))
    return {
        "nights": len(latest),
        "average_minutes": average,
        "best_minutes": max(latest),
        "worst_minutes": min(latest),
        "trend_minutes": trend,
    }


def validate_sleep_payload(data) -> dict:
    """Validate one sleep summary from the Muse sync.

    Pure (no I/O) so the tests can drive it directly. Raises
    ValueError with a plain-English reason on anything unusable.
    """
    if not isinstance(data, dict):
        raise ValueError("Sleep summary must be an object.")
    sleep_date = str(data.get("sleep_date") or "").strip()
    if not _DATE_RE.match(sleep_date):
        raise ValueError("sleep_date must be YYYY-MM-DD.")
    try:
        parsed_date = date.fromisoformat(sleep_date)
    except ValueError:
        raise ValueError("sleep_date must be a real date.")
    if parsed_date > date.today():
        raise ValueError("sleep_date cannot be in the future.")

    def _minutes(field, required):
        raw = data.get(field)
        if raw is None or raw == "":
            if required:
                raise ValueError(f"{field} is required.")
            return None
        try:
            value = int(round(float(raw)))
        except (TypeError, ValueError):
            raise ValueError(f"{field} must be a number of minutes.")
        if value < 0 or value > 24 * 60:
            raise ValueError(f"{field} must be between 0 and 1440 minutes.")
        return value

    duration = _minutes("duration_minutes", required=True)
    in_bed = _minutes("in_bed_minutes", required=False)
    if in_bed is not None and in_bed < duration:
        in_bed = duration

    def _timestamp(field):
        raw = str(data.get(field) or "").strip()
        if not raw:
            return None
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            raise ValueError(f"{field} must be an ISO timestamp.")
        return parsed.isoformat()

    return {
        "sleep_date": sleep_date,
        "duration_minutes": duration,
        "in_bed_minutes": in_bed,
        "start_at": _timestamp("start_at"),
        "end_at": _timestamp("end_at"),
    }


class PostgresSleepStore:
    """PostgreSQL storage for synced sleep summaries."""

    def __init__(self, database_url: str):
        if not database_url:
            raise ValueError("KAIVOR_READING_DATABASE_URL is required.")
        if not database_url.startswith(("postgresql://", "postgres://")):
            raise ValueError("Sleep database URL must use postgresql://.")
        if "sslmode=" not in database_url.lower():
            separator = "&" if "?" in database_url else "?"
            database_url += separator + "sslmode=require"
        self.database_url = database_url

    @contextmanager
    def _connection(self) -> Iterator[object]:
        try:
            import psycopg
        except ImportError as exc:
            raise RuntimeError(
                "PostgreSQL sleep storage requires psycopg. "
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
        """Create the FP145 sleep table if it does not exist yet."""
        with self._connection() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS public.sleep_summaries (
                    sleep_date DATE PRIMARY KEY,
                    duration_minutes INTEGER NOT NULL,
                    in_bed_minutes INTEGER,
                    start_at TIMESTAMPTZ,
                    end_at TIMESTAMPTZ,
                    synced_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )
                """
            )
            conn.execute(
                "ALTER TABLE public.sleep_summaries ENABLE ROW LEVEL SECURITY"
            )

    def upsert_sleep(self, summary: dict) -> dict:
        """Insert or replace one night's summary; returns it stored."""
        self.ensure_tables()
        with self._connection() as conn:
            row = conn.execute(
                """
                INSERT INTO public.sleep_summaries
                    (sleep_date, duration_minutes, in_bed_minutes, start_at, end_at)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (sleep_date) DO UPDATE SET
                    duration_minutes = EXCLUDED.duration_minutes,
                    in_bed_minutes = EXCLUDED.in_bed_minutes,
                    start_at = EXCLUDED.start_at,
                    end_at = EXCLUDED.end_at,
                    synced_at = now()
                RETURNING sleep_date, duration_minutes, in_bed_minutes,
                          start_at, end_at, synced_at
                """,
                (
                    summary["sleep_date"],
                    summary["duration_minutes"],
                    summary["in_bed_minutes"],
                    summary["start_at"],
                    summary["end_at"],
                ),
            ).fetchone()
        return _row_to_dict(row)

    def latest_sleep(self) -> dict | None:
        """The most recent night's summary, or None if never synced."""
        self.ensure_tables()
        with self._connection() as conn:
            row = conn.execute(
                """
                SELECT sleep_date, duration_minutes, in_bed_minutes,
                       start_at, end_at, synced_at
                FROM public.sleep_summaries
                ORDER BY sleep_date DESC
                LIMIT 1
                """
            ).fetchone()
        return _row_to_dict(row) if row else None

    def recent_sleep(self, limit=14) -> list:
        """FP156: newest-first summaries for the Hub trend tile."""
        limit = max(1, min(int(limit or 14), 31))
        self.ensure_tables()
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT sleep_date, duration_minutes, in_bed_minutes,
                       start_at, end_at, synced_at
                FROM public.sleep_summaries
                ORDER BY sleep_date DESC
                LIMIT %s
                """,
                (limit,),
            ).fetchall()
        return [_row_to_dict(row) for row in rows]


def _row_to_dict(row) -> dict:
    def _iso(value):
        return value.isoformat() if value is not None else None

    return {
        "sleep_date": _iso(row[0]),
        "duration_minutes": row[1],
        "in_bed_minutes": row[2],
        "start_at": _iso(row[3]),
        "end_at": _iso(row[4]),
        "synced_at": _iso(row[5]),
    }


def sleep_store_or_none():
    """The sleep store, or None when no database URL is configured."""
    database_url = os.environ.get("KAIVOR_READING_DATABASE_URL", "").strip()
    if not database_url:
        return None
    return PostgresSleepStore(database_url)
