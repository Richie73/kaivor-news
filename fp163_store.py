"""Kaivor FP163 store: widget feed key, deal keywords, tool
inventory and quote drafts.

Same pattern as hub_tools_store.py (FP162) / cis_store.py (FP158):
tables are created on first use in the Supabase database Reading
already uses (KAIVOR_READING_DATABASE_URL), row-level security is
enabled with no policies on each, so the postgres user bypasses RLS
and the public anon key is locked out. Postgres-only: without a
database URL the routes report 503.

Privacy notes:
- The KWGT widget feed key is stored ONLY as a SHA-256 hash. The
  plain key is shown to Richie once, when he creates/regenerates it
  in PIN-gated Settings, and can never be read back from the server.
- Tool serial numbers are personal data: PIN-gated routes only and
  never written to logs by this module.

Pure helpers (keyword matching, quote maths, data cleaning) have no
I/O so they can be unit-tested without a database.
"""
from __future__ import annotations

from db_ensure import advisory_lock_sql, ensure_once

import hashlib
import hmac
import json
import math
import os
import re
import secrets
from contextlib import contextmanager
from datetime import date, datetime
from typing import Iterator

TOOL_LOCATIONS = ("van", "site", "home", "other")
MAX_KEYWORDS = 50


# ------------------------------------------------------------------
# Cleaning helpers
# ------------------------------------------------------------------

def _trim(value, cap):
    if value is None:
        return ""
    return str(value).strip()[:cap]


def _money(value):
    """None, or a non-negative amount rounded to 2dp."""
    if value is None or value == "":
        return None
    try:
        amount = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(amount) or amount < 0:
        return None
    return round(amount, 2)


def _number(value, cap=1000000.0):
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number < 0 or number > cap:
        return None
    return round(number, 4)


def _bool(value):
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes", "on")
    return bool(value)


def _date_or_none(value):
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    cleaned = _trim(value, 10)
    if not cleaned:
        return None
    try:
        return date.fromisoformat(cleaned).isoformat()
    except ValueError:
        return None


def _iso(value):
    return value.isoformat() if value is not None else None


# ------------------------------------------------------------------
# Pack 1: widget feed key (hash only at rest)
# ------------------------------------------------------------------

def generate_widget_key() -> str:
    """A fresh feed key. Shown once; only its hash is stored."""
    return "kv_" + secrets.token_urlsafe(32)


def hash_widget_key(key: str) -> str:
    return hashlib.sha256(str(key or "").encode("utf-8")).hexdigest()


def widget_key_matches(supplied: str, stored_hash: str) -> bool:
    if not supplied or not stored_hash:
        return False
    return hmac.compare_digest(hash_widget_key(supplied), stored_hash)


# ------------------------------------------------------------------
# Pack 3: deal keyword matching (pure)
# ------------------------------------------------------------------

def clean_keyword(value) -> str:
    """A keyword as stored: trimmed, single-spaced, capped."""
    return re.sub(r"\s+", " ", _trim(value, 60)).strip()


def keyword_matches(keyword: str, text: str) -> bool:
    """Case-insensitive match with sensible boundaries.

    Single words must match as whole words (so "kindle" does not
    fire on "kindled"); phrases match on word boundaries at both
    ends. A trailing plural s/es on the keyword's last word is
    tolerated ("charger" matches "chargers").
    """
    kw = clean_keyword(keyword).lower()
    if not kw:
        return False
    pattern = r"(?<!\w)" + re.escape(kw) + r"(?:e?s)?(?!\w)"
    return re.search(pattern, str(text or "").lower()) is not None


def find_deal_matches(articles, keywords) -> list:
    """New-match candidates from a refresh's Deals articles.

    Returns [{keyword, article, dedupe_key}] — dedupe_key is stable
    per deal+keyword so the alerts table can dedupe repeats across
    refreshes. Only category == "Deals" articles are considered.
    """
    matches = []
    seen = set()
    for article in articles or []:
        if not isinstance(article, dict):
            continue
        if str(article.get("category") or "") != "Deals":
            continue
        text = "{} {}".format(article.get("title") or "",
                              article.get("description") or "")
        deal_ref = str(article.get("link") or article.get("id") or
                       article.get("title") or "").strip()
        if not deal_ref:
            continue
        for keyword in keywords or []:
            kw = clean_keyword(keyword)
            if not kw or not keyword_matches(kw, text):
                continue
            digest = hashlib.sha256(
                (kw.lower() + "|" + deal_ref).encode("utf-8")
            ).hexdigest()[:24]
            dedupe_key = "deal-kw-" + digest
            if dedupe_key in seen:
                continue
            seen.add(dedupe_key)
            matches.append({"keyword": kw, "article": article,
                            "dedupe_key": dedupe_key})
    return matches


# ------------------------------------------------------------------
# Pack 4: tool inventory cleaning (pure)
# ------------------------------------------------------------------

def clean_tool(data) -> dict:
    data = data if isinstance(data, dict) else {}
    location = _trim(data.get("location"), 20).lower()
    if location not in TOOL_LOCATIONS:
        # Free-text locations Richie types ("garage", "unit 4") are
        # kept as typed, capped — the preset list is a shortcut,
        # not a straitjacket. Empty falls back to "other".
        location = _trim(data.get("location"), 60) or "other"
    lent_out = _bool(data.get("lent_out"))
    return {
        "name": _trim(data.get("name"), 200),
        "category": _trim(data.get("category"), 80),
        "location": location,
        "serial": _trim(data.get("serial"), 120),
        "purchase_date": _date_or_none(data.get("purchase_date")),
        "cost": _money(data.get("cost")),
        "lent_out": lent_out,
        "lent_to": _trim(data.get("lent_to"), 120) if lent_out else "",
        "lent_since": _date_or_none(data.get("lent_since")) if lent_out else None,
        "notes": _trim(data.get("notes"), 2000),
    }


def tools_summary(items) -> dict:
    """Honest totals: value only counts items with a cost entered."""
    items = items or []
    costed = [i for i in items if i.get("cost") is not None]
    return {
        "count": len(items),
        "lent_out": sum(1 for i in items if i.get("lent_out")),
        "total_value": round(sum(float(i["cost"]) for i in costed), 2),
        "costed_count": len(costed),
    }


# ------------------------------------------------------------------
# Pack 5: quote maths (pure). Arithmetic only — no tax advice.
# ------------------------------------------------------------------

def clean_quote(data) -> dict:
    data = data if isinstance(data, dict) else {}
    lines = []
    for raw in (data.get("lines") or [])[:60]:
        if not isinstance(raw, dict):
            continue
        label = _trim(raw.get("label"), 200)
        qty = _number(raw.get("qty"))
        rate = _money(raw.get("rate"))
        if not label and qty is None and rate is None:
            continue
        lines.append({"label": label, "qty": qty if qty is not None else 0,
                      "rate": rate if rate is not None else 0})
    vat_on = _bool(data.get("vat_on"))
    vat_rate = _number(data.get("vat_rate"), cap=100)
    return {
        "customer": _trim(data.get("customer"), 200),
        "job": _trim(data.get("job"), 300),
        "lines": lines,
        "vat_on": vat_on,
        "vat_rate": vat_rate if vat_rate is not None else 20,
        "notes": _trim(data.get("notes"), 3000),
        "validity": _trim(data.get("validity"), 200),
    }


def compute_quote(data) -> dict:
    """Line totals, subtotal, VAT (if toggled on) and total."""
    quote = clean_quote(data)
    lines = []
    subtotal = 0.0
    for line in quote["lines"]:
        total = round(line["qty"] * line["rate"], 2)
        subtotal += total
        lines.append({**line, "total": total})
    subtotal = round(subtotal, 2)
    vat = round(subtotal * quote["vat_rate"] / 100.0, 2) if quote["vat_on"] else 0.0
    return {**quote, "lines": lines, "subtotal": subtotal,
            "vat": vat, "total": round(subtotal + vat, 2)}


def quote_as_text(data, today=None) -> str:
    """Copyable plain-text quote. Totals from compute_quote."""
    quote = compute_quote(data)
    day = today or date.today()
    out = ["QUOTE — " + day.strftime("%d %B %Y")]
    if quote["customer"]:
        out.append("For: " + quote["customer"])
    if quote["job"]:
        out.append("Job: " + quote["job"])
    out.append("")
    for line in quote["lines"]:
        out.append("- {}: {} × £{:.2f} = £{:.2f}".format(
            line["label"] or "Item", _fmt_qty(line["qty"]),
            line["rate"], line["total"]))
    out.append("")
    out.append("Subtotal: £{:.2f}".format(quote["subtotal"]))
    if quote["vat_on"]:
        out.append("VAT ({}%): £{:.2f}".format(
            _fmt_qty(quote["vat_rate"]), quote["vat"]))
    out.append("Total: £{:.2f}".format(quote["total"]))
    if quote["validity"]:
        out.append("")
        out.append("Valid: " + quote["validity"])
    if quote["notes"]:
        out.append("")
        out.append(quote["notes"])
    return "\n".join(out)


def _fmt_qty(value) -> str:
    number = float(value or 0)
    return str(int(number)) if number == int(number) else str(number)


# ------------------------------------------------------------------
# Postgres store
# ------------------------------------------------------------------

class Fp163Store:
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
            ("fp163_store-ensure_tables", getattr(self, "database_url", "")),
            self._ensure_tables_once)

    def _ensure_tables_once(self):
        with self._connection() as conn:
            conn.execute(advisory_lock_sql("fp163_store"))  # FP180
            conn.execute("""
                CREATE TABLE IF NOT EXISTS public.widget_feed_key (
                    id INTEGER PRIMARY KEY,
                    key_hash TEXT NOT NULL,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    last_used_at TIMESTAMPTZ
                )""")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS public.deal_keywords (
                    id BIGSERIAL PRIMARY KEY,
                    keyword TEXT NOT NULL,
                    keyword_lower TEXT NOT NULL UNIQUE,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )""")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS public.tool_items (
                    id BIGSERIAL PRIMARY KEY,
                    name TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT '',
                    location TEXT NOT NULL DEFAULT 'other',
                    serial TEXT NOT NULL DEFAULT '',
                    purchase_date DATE,
                    cost NUMERIC,
                    lent_out BOOLEAN NOT NULL DEFAULT FALSE,
                    lent_to TEXT NOT NULL DEFAULT '',
                    lent_since DATE,
                    notes TEXT NOT NULL DEFAULT '',
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )""")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS public.quote_drafts (
                    id BIGSERIAL PRIMARY KEY,
                    customer TEXT NOT NULL DEFAULT '',
                    job TEXT NOT NULL DEFAULT '',
                    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )""")
            for table in ("widget_feed_key", "deal_keywords",
                          "tool_items", "quote_drafts"):
                conn.execute(
                    "ALTER TABLE public.{} ENABLE ROW LEVEL SECURITY"
                    .format(table))

    # -- widget key -------------------------------------------------
    def widget_key_status(self) -> dict:
        self.ensure_tables()
        with self._connection() as conn:
            row = conn.execute(
                "SELECT created_at, last_used_at FROM public.widget_feed_key "
                "WHERE id = 1").fetchone()
        if row is None:
            return {"configured": False, "created_at": None,
                    "last_used_at": None}
        return {"configured": True, "created_at": _iso(row[0]),
                "last_used_at": _iso(row[1])}

    def set_widget_key(self, key: str) -> None:
        self.ensure_tables()
        with self._connection() as conn:
            conn.execute(
                "INSERT INTO public.widget_feed_key (id, key_hash) "
                "VALUES (1, %s) ON CONFLICT (id) DO UPDATE SET "
                "key_hash = EXCLUDED.key_hash, created_at = now(), "
                "last_used_at = NULL",
                (hash_widget_key(key),))

    def revoke_widget_key(self) -> bool:
        self.ensure_tables()
        with self._connection() as conn:
            cursor = conn.execute(
                "DELETE FROM public.widget_feed_key WHERE id = 1")
            return cursor.rowcount > 0

    def check_widget_key(self, supplied: str) -> bool:
        if not supplied:
            return False
        self.ensure_tables()
        with self._connection() as conn:
            row = conn.execute(
                "SELECT key_hash FROM public.widget_feed_key WHERE id = 1"
            ).fetchone()
            if row is None or not widget_key_matches(supplied, row[0]):
                return False
            conn.execute(
                "UPDATE public.widget_feed_key SET last_used_at = now() "
                "WHERE id = 1")
            return True

    # -- deal keywords ----------------------------------------------
    def list_keywords(self) -> list:
        self.ensure_tables()
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT id, keyword, created_at FROM public.deal_keywords "
                "ORDER BY keyword_lower").fetchall()
        return [{"id": r[0], "keyword": r[1], "created_at": _iso(r[2])}
                for r in rows]

    def add_keyword(self, keyword: str):
        kw = clean_keyword(keyword)
        if not kw:
            return None
        self.ensure_tables()
        with self._connection() as conn:
            count = conn.execute(
                "SELECT count(*) FROM public.deal_keywords").fetchone()[0]
            if count >= MAX_KEYWORDS:
                raise ValueError("Keyword list is full ({} max)."
                                 .format(MAX_KEYWORDS))
            row = conn.execute(
                "INSERT INTO public.deal_keywords (keyword, keyword_lower) "
                "VALUES (%s, %s) ON CONFLICT (keyword_lower) DO NOTHING "
                "RETURNING id, keyword, created_at",
                (kw, kw.lower())).fetchone()
            if row is None:  # already there — return the existing row
                row = conn.execute(
                    "SELECT id, keyword, created_at FROM public.deal_keywords "
                    "WHERE keyword_lower = %s", (kw.lower(),)).fetchone()
        return {"id": row[0], "keyword": row[1],
                "created_at": _iso(row[2])}

    def delete_keyword(self, keyword_id) -> bool:
        self.ensure_tables()
        with self._connection() as conn:
            cursor = conn.execute(
                "DELETE FROM public.deal_keywords WHERE id = %s",
                (int(keyword_id),))
            return cursor.rowcount > 0

    # -- tools --------------------------------------------------------
    @staticmethod
    def _tool_row(row):
        return {
            "id": row[0], "name": row[1], "category": row[2],
            "location": row[3], "serial": row[4],
            "purchase_date": _iso(row[5]),
            "cost": float(row[6]) if row[6] is not None else None,
            "lent_out": bool(row[7]), "lent_to": row[8],
            "lent_since": _iso(row[9]), "notes": row[10],
            "created_at": _iso(row[11]), "updated_at": _iso(row[12]),
        }

    _TOOL_COLS = ("id, name, category, location, serial, purchase_date, "
                  "cost, lent_out, lent_to, lent_since, notes, "
                  "created_at, updated_at")

    def list_tools(self) -> list:
        self.ensure_tables()
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT {} FROM public.tool_items "
                "ORDER BY lower(name)".format(self._TOOL_COLS)).fetchall()
        return [self._tool_row(r) for r in rows]

    def add_tool(self, data):
        tool = clean_tool(data)
        if not tool["name"]:
            return None
        self.ensure_tables()
        with self._connection() as conn:
            row = conn.execute(
                "INSERT INTO public.tool_items (name, category, location, "
                "serial, purchase_date, cost, lent_out, lent_to, "
                "lent_since, notes) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                "RETURNING " + self._TOOL_COLS,
                (tool["name"], tool["category"], tool["location"],
                 tool["serial"], tool["purchase_date"], tool["cost"],
                 tool["lent_out"], tool["lent_to"], tool["lent_since"],
                 tool["notes"])).fetchone()
        return self._tool_row(row)

    def update_tool(self, tool_id, data):
        tool = clean_tool(data)
        if not tool["name"]:
            return None
        self.ensure_tables()
        with self._connection() as conn:
            row = conn.execute(
                "UPDATE public.tool_items SET name=%s, category=%s, "
                "location=%s, serial=%s, purchase_date=%s, cost=%s, "
                "lent_out=%s, lent_to=%s, lent_since=%s, notes=%s, "
                "updated_at=now() WHERE id=%s RETURNING " + self._TOOL_COLS,
                (tool["name"], tool["category"], tool["location"],
                 tool["serial"], tool["purchase_date"], tool["cost"],
                 tool["lent_out"], tool["lent_to"], tool["lent_since"],
                 tool["notes"], int(tool_id))).fetchone()
        return self._tool_row(row) if row else None

    def delete_tool(self, tool_id) -> bool:
        self.ensure_tables()
        with self._connection() as conn:
            cursor = conn.execute(
                "DELETE FROM public.tool_items WHERE id = %s",
                (int(tool_id),))
            return cursor.rowcount > 0

    # -- quotes -------------------------------------------------------
    @staticmethod
    def _quote_row(row):
        payload = row[3] if isinstance(row[3], dict) else {}
        computed = compute_quote(payload)
        return {"id": row[0], "customer": row[1], "job": row[2],
                "quote": computed, "created_at": _iso(row[4]),
                "updated_at": _iso(row[5])}

    _QUOTE_COLS = "id, customer, job, payload, created_at, updated_at"

    def list_quotes(self) -> list:
        self.ensure_tables()
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT {} FROM public.quote_drafts "
                "ORDER BY updated_at DESC".format(self._QUOTE_COLS)).fetchall()
        return [self._quote_row(r) for r in rows]

    def add_quote(self, data):
        quote = clean_quote(data)
        self.ensure_tables()
        with self._connection() as conn:
            row = conn.execute(
                "INSERT INTO public.quote_drafts (customer, job, payload) "
                "VALUES (%s, %s, %s::jsonb) RETURNING " + self._QUOTE_COLS,
                (quote["customer"], quote["job"],
                 json.dumps(quote))).fetchone()
        return self._quote_row(row)

    def update_quote(self, quote_id, data):
        quote = clean_quote(data)
        self.ensure_tables()
        with self._connection() as conn:
            row = conn.execute(
                "UPDATE public.quote_drafts SET customer=%s, job=%s, "
                "payload=%s::jsonb, updated_at=now() WHERE id=%s "
                "RETURNING " + self._QUOTE_COLS,
                (quote["customer"], quote["job"], json.dumps(quote),
                 int(quote_id))).fetchone()
        return self._quote_row(row) if row else None

    def delete_quote(self, quote_id) -> bool:
        self.ensure_tables()
        with self._connection() as conn:
            cursor = conn.execute(
                "DELETE FROM public.quote_drafts WHERE id = %s",
                (int(quote_id),))
            return cursor.rowcount > 0


def fp163_store_or_none():
    url = os.environ.get("KAIVOR_READING_DATABASE_URL", "").strip()
    if not url:
        return None
    try:
        return Fp163Store(url)
    except ValueError:
        return None
