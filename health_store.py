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

from db_ensure import advisory_lock_sql, ensure_once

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
        # FP180: DDL once per process, not per request (deadlock fix).
        return ensure_once(
            ("health_store-ensure_tables", getattr(self, "database_url", "")),
            self._ensure_tables_once)

    def _ensure_tables_once(self):
        """Create the FP145 sleep table if it does not exist yet."""
        with self._connection() as conn:
            conn.execute(advisory_lock_sql("health_store"))  # FP180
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

    # FP160 pack 5: daily aggregates table, same store/DB.
    def ensure_health_table(self):
        # FP180: DDL once per process, not per request (deadlock fix).
        return ensure_once(
            ("health_store-ensure_health_table", getattr(self, "database_url", "")),
            self._ensure_health_table_once)

    def _ensure_health_table_once(self):
        with self._connection() as conn:
            conn.execute(advisory_lock_sql("health_store"))  # FP180
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS public.health_days (
                    day DATE PRIMARY KEY,
                    steps INTEGER,
                    heart_rate_avg NUMERIC(6,1),
                    distance_m NUMERIC(12,1),
                    synced_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )
                """
            )
            conn.execute(
                "ALTER TABLE public.health_days ENABLE ROW LEVEL SECURITY"
            )

    def upsert_health_days(self, days) -> int:
        self.ensure_health_table()
        with self._connection() as conn:
            for entry in days:
                conn.execute(
                    """
                    INSERT INTO public.health_days
                        (day, steps, heart_rate_avg, distance_m)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (day) DO UPDATE SET
                        steps = COALESCE(EXCLUDED.steps, public.health_days.steps),
                        heart_rate_avg = COALESCE(EXCLUDED.heart_rate_avg,
                                                  public.health_days.heart_rate_avg),
                        distance_m = COALESCE(EXCLUDED.distance_m,
                                              public.health_days.distance_m),
                        synced_at = now()
                    """,
                    (entry["date"], entry["steps"],
                     entry["heart_rate_avg"], entry["distance_m"]),
                )
        return len(days)

    def recent_health_days(self, limit=14) -> list:
        """Newest-first daily aggregates for the Hub trends tile."""
        limit = max(1, min(int(limit or 14), 31))
        self.ensure_health_table()
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT day, steps, heart_rate_avg, distance_m, synced_at
                FROM public.health_days
                ORDER BY day DESC
                LIMIT %s
                """,
                (limit,),
            ).fetchall()
        out = []
        for row in rows:
            out.append({
                "date": row[0].isoformat() if row[0] is not None else None,
                "steps": row[1],
                "heart_rate_avg": float(row[2]) if row[2] is not None else None,
                "distance_m": float(row[3]) if row[3] is not None else None,
                "synced_at": row[4].isoformat() if row[4] is not None else None,
            })
        return out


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


# ------------------------------------------------------------------
# FP160 pack 5: daily health aggregates (steps / heart rate /
# distance) alongside sleep. Same privacy pattern: Muse syncs
# daily aggregates only from Health Connect, never raw samples;
# the Hub reads them back PIN-gated.
# ------------------------------------------------------------------

def validate_health_payload(data) -> list:
    """Validate {"days":[{date,steps,heart_rate_avg,distance_m}]}.

    Pure. Raises ValueError on a malformed envelope; individual
    bad days are dropped rather than failing the whole sync.
    """
    if not isinstance(data, dict) or not isinstance(data.get("days"), list):
        raise ValueError("Health sync payload must be an object with a days list.")
    days = []
    seen = set()
    for raw in data["days"][:31]:
        if not isinstance(raw, dict):
            continue
        day = str(raw.get("date") or "").strip()
        if not _DATE_RE.match(day) or day in seen:
            continue
        try:
            parsed = date.fromisoformat(day)
        except ValueError:
            continue
        if parsed > date.today():
            continue

        def _num(field, lo, hi, integer=False):
            value = raw.get(field)
            if value is None or value == "":
                return None
            try:
                number = float(value)
            except (TypeError, ValueError):
                return None
            if number < lo or number > hi:
                return None
            return int(round(number)) if integer else round(number, 1)

        entry = {
            "date": day,
            "steps": _num("steps", 0, 200000, integer=True),
            "heart_rate_avg": _num("heart_rate_avg", 20, 240),
            "distance_m": _num("distance_m", 0, 500000),
        }
        if all(entry[k] is None for k in ("steps", "heart_rate_avg", "distance_m")):
            continue
        seen.add(day)
        days.append(entry)
    days.sort(key=lambda d: d["date"])
    return days


def health_trends(days) -> dict:
    """FP160: honest 7-day trend summary from daily aggregates.

    Pure. ``days`` newest-first dicts. Averages cover the latest
    up-to-7 days actually present per metric (never padded);
    trend compares with the previous up-to-7, None without one.
    """
    def _series(field):
        values = []
        for day in days or []:
            value = day.get(field) if isinstance(day, dict) else None
            if isinstance(value, (int, float)):
                values.append(float(value))
        return values

    out = {"days": len(days or [])}
    for field, key in (("steps", "steps"), ("heart_rate_avg", "heart_rate"),
                       ("distance_m", "distance")):
        values = _series(field)
        latest, previous = values[:7], values[7:14]
        if not latest:
            out[key] = {"days": 0, "average": None, "best": None,
                        "trend": None}
            continue
        average = sum(latest) / len(latest)
        trend = None
        if previous:
            trend = round(average - sum(previous) / len(previous), 1)
        out[key] = {
            "days": len(latest),
            "average": round(average, 1),
            "best": max(latest),
            "trend": trend,
        }
    return out
