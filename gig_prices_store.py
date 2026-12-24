"""Kaivor gig prices store (FP160 pack 2).

Muse searches Ticketmaster through its own connector (Kaivor never
holds a Ticketmaster key, same pattern as Hardcover/parcels) and
syncs the results here: real gigs by Richie's saved artists with
the seat prices actually retrieved and the checkout link. Prices
are only ever what the sync retrieved — a gig whose prices could
not be checked carries null prices and an honest price_note, never
an invented figure.

One table, public.gig_prices, in the Supabase database Reading
already uses (KAIVOR_READING_DATABASE_URL), created on first use
with row-level security enabled and no policies, matching every
other KaivorDatabase table. Each sync replaces the whole list, so
sold-out/past gigs disappear instead of going stale.
"""
from __future__ import annotations

from db_ensure import advisory_lock_sql, ensure_once

import os
import re
from contextlib import contextmanager
from datetime import date, datetime
from typing import Iterator

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_MAX_GIGS = 50


def _clean_text(value, limit):
    return str(value or "").strip()[:limit]


def _clean_price(value):
    if value is None or value == "":
        return None
    try:
        price = float(value)
    except (TypeError, ValueError):
        return None
    if price < 0 or price > 100000:
        return None
    return round(price, 2)


def validate_gig_sync(data) -> list:
    """Validate one gig-prices sync payload. Pure; raises ValueError."""
    if not isinstance(data, dict) or not isinstance(data.get("gigs"), list):
        raise ValueError("Sync payload must be an object with a gigs list.")
    gigs = []
    seen = set()
    for raw in data["gigs"][:_MAX_GIGS]:
        if not isinstance(raw, dict):
            continue
        artist = _clean_text(raw.get("artist"), 120)
        event = _clean_text(raw.get("event"), 200) or artist
        gig_date = _clean_text(raw.get("date"), 10)
        if not artist or not _DATE_RE.match(gig_date):
            continue
        try:
            parsed = date.fromisoformat(gig_date)
        except ValueError:
            continue
        if parsed < date.today():
            continue
        link = _clean_text(raw.get("link"), 500)
        if link and not link.startswith(("https://", "http://")):
            link = ""
        image = _clean_text(raw.get("image"), 500)
        if image and not image.startswith(("https://", "http://")):
            image = ""
        price_min = _clean_price(raw.get("price_min"))
        price_max = _clean_price(raw.get("price_max"))
        if price_min is not None and price_max is not None and price_max < price_min:
            price_min, price_max = price_max, price_min
        key = (artist.lower(), event.lower(), gig_date)
        if key in seen:
            continue
        seen.add(key)
        gigs.append({
            "artist": artist,
            "event": event,
            "venue": _clean_text(raw.get("venue"), 160),
            "town": _clean_text(raw.get("town"), 80),
            "date": gig_date,
            "link": link,
            "image": image,
            "price_min": price_min,
            "price_max": price_max,
            "currency": _clean_text(raw.get("currency"), 8) or "GBP",
            "price_note": _clean_text(raw.get("price_note"), 200),
            "source": _clean_text(raw.get("source"), 40) or "ticketmaster",
        })
    gigs.sort(key=lambda g: (g["date"], g["artist"].lower()))
    return gigs


def merge_gigs(skiddle_gigs, synced_gigs) -> list:
    """Merge Skiddle listings with synced Ticketmaster gigs.

    Pure. A synced gig wins over a Skiddle listing for the same
    artist+date (it carries real prices + checkout link); Skiddle
    gigs with no synced match keep their honest no-price state.
    """
    merged = []
    synced_keys = set()
    for gig in synced_gigs or []:
        key = (str(gig.get("artist") or "").lower(), gig.get("date"))
        synced_keys.add(key)
        merged.append(dict(gig))
    for gig in skiddle_gigs or []:
        key = (str(gig.get("artist") or "").lower(), gig.get("date"))
        if key in synced_keys:
            continue
        entry = dict(gig)
        entry.setdefault("price_min", None)
        entry.setdefault("price_max", None)
        entry.setdefault("currency", "GBP")
        entry.setdefault("price_note", "prices not checked")
        entry.setdefault("source", "skiddle")
        merged.append(entry)
    merged.sort(key=lambda g: (g.get("date") or "9999",
                               str(g.get("artist") or "").lower()))
    return merged


class PostgresGigPricesStore:
    """PostgreSQL storage for synced gig prices."""

    def __init__(self, database_url: str):
        self.database_url = database_url
        if not self.database_url:
            raise ValueError("KAIVOR_READING_DATABASE_URL is required.")
        if not self.database_url.startswith(("postgresql://", "postgres://")):
            raise ValueError("Gig prices database URL must use postgresql://.")
        if "sslmode=" not in self.database_url.lower():
            separator = "&" if "?" in self.database_url else "?"
            self.database_url += separator + "sslmode=require"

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
            ("gig_prices_store-ensure_table", getattr(self, "database_url", "")),
            self._ensure_table_once)

    def _ensure_table_once(self):
        with self._connection() as conn:
            conn.execute(advisory_lock_sql("gig_prices_store"))  # FP180
            conn.execute("""
                CREATE TABLE IF NOT EXISTS public.gig_prices (
                    id SERIAL PRIMARY KEY,
                    artist TEXT NOT NULL,
                    event TEXT NOT NULL,
                    venue TEXT NOT NULL DEFAULT '',
                    town TEXT NOT NULL DEFAULT '',
                    gig_date DATE NOT NULL,
                    link TEXT NOT NULL DEFAULT '',
                    image TEXT NOT NULL DEFAULT '',
                    price_min NUMERIC(10,2),
                    price_max NUMERIC(10,2),
                    currency TEXT NOT NULL DEFAULT 'GBP',
                    price_note TEXT NOT NULL DEFAULT '',
                    source TEXT NOT NULL DEFAULT 'ticketmaster',
                    synced_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )""")
            conn.execute("ALTER TABLE public.gig_prices ENABLE ROW LEVEL SECURITY")

    def replace_gigs(self, gigs) -> int:
        """Replace the whole synced list; returns rows stored."""
        self.ensure_table()
        with self._connection() as conn:
            conn.execute("DELETE FROM public.gig_prices")
            for gig in gigs:
                conn.execute(
                    """
                    INSERT INTO public.gig_prices
                        (artist, event, venue, town, gig_date, link, image,
                         price_min, price_max, currency, price_note, source)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    """,
                    (gig["artist"], gig["event"], gig["venue"], gig["town"],
                     gig["date"], gig["link"], gig["image"], gig["price_min"],
                     gig["price_max"], gig["currency"], gig["price_note"],
                     gig["source"]),
                )
        return len(gigs)

    def list_gigs(self) -> list:
        """Synced gigs from today onwards, soonest first."""
        self.ensure_table()
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT artist, event, venue, town, gig_date, link, image,
                       price_min, price_max, currency, price_note, source,
                       synced_at
                FROM public.gig_prices
                WHERE gig_date >= CURRENT_DATE
                ORDER BY gig_date, artist
                LIMIT 50
                """
            ).fetchall()
        out = []
        for row in rows:
            out.append({
                "artist": row[0], "event": row[1], "venue": row[2],
                "town": row[3],
                "date": row[4].strftime("%Y-%m-%d") if isinstance(row[4], (date, datetime)) else row[4],
                "link": row[5], "image": row[6],
                "price_min": float(row[7]) if row[7] is not None else None,
                "price_max": float(row[8]) if row[8] is not None else None,
                "currency": row[9], "price_note": row[10], "source": row[11],
                "synced_at": row[12].isoformat() if row[12] is not None else None,
            })
        return out


def gig_prices_store_or_none():
    database_url = os.environ.get("KAIVOR_READING_DATABASE_URL") or ""
    if not database_url:
        return None
    return PostgresGigPricesStore(database_url)
