"""FP179 Investing store.

Create-on-first-use Supabase tables, RLS on, no policies (the
cis/selling/genretube pattern). Research and manual tracking only:
no prices are fetched, no trades are placed, and scorecard ratings
are never combined into a recommendation.
"""
from __future__ import annotations

from db_ensure import advisory_lock_sql, ensure_once

import json
import os
from contextlib import contextmanager
from typing import Iterator

STAGES = ("idea", "researching", "watching", "parked")
RATINGS = ("", "strong", "mixed", "concern")
CHECK_KEYS = (
    "sells",
    "growth",
    "cash",
    "debt",
    "priced_in",
    "kill_risk",
    "sell_reason",
)
CHECK_LABELS = {
    "sells": "What it sells, and to whom",
    "growth": "Growth over several years",
    "cash": "Real cash generation",
    "debt": "Debt",
    "priced_in": "What's already priced in",
    "kill_risk": "What could kill the idea",
    "sell_reason": "Why I would sell",
}

_NEXT = (
    "Check Trading 212 ISA availability, then work through the "
    "seven scorecard checks."
)

# Richie's 24 Dec 2026 hunting grounds: tech, AI and precious
# metals, best-known companies regardless of country. Research
# candidates only — seeding a name here is not a recommendation.
SEED_COMPANIES = [
    ("Nvidia", "NVDA", "Tech / AI hunting ground",
     "AI chips / GPUs. US."),
    ("Broadcom", "AVGO", "Tech / AI hunting ground",
     "Custom AI chips and networking. US."),
    ("TSMC", "TSM", "Tech / AI hunting ground",
     "Contract chip manufacturing. Taiwan. Extra check: "
     "geopolitical risk."),
    ("ASML", "ASML", "Tech / AI hunting ground",
     "Chipmaking equipment / EUV lithography. Netherlands. "
     "Extra check: listing and currency."),
    ("Samsung Electronics", "005930", "Tech / AI hunting ground",
     "Memory chips, phones and electronics. South Korea. Extra "
     "check first: whether an ISA-eligible line exists in "
     "Trading 212."),
    ("Microsoft", "MSFT", "Tech / AI hunting ground",
     "Cloud and AI software. US."),
    ("Alphabet", "GOOGL", "Tech / AI hunting ground",
     "Cloud, AI models and advertising. US. Extra check: "
     "regulation risk."),
    ("Amazon", "AMZN", "Tech / AI hunting ground",
     "Cloud, AI and retail. US."),
    ("Micron", "MU", "Tech / AI hunting ground",
     "AI memory / HBM. US. Extra check: memory cycle."),
    ("Newmont", "NEM", "Precious metals hunting ground",
     "Gold miner. US."),
    ("Agnico Eagle Mines", "AEM", "Precious metals hunting ground",
     "Gold miner. Canada."),
    ("Wheaton Precious Metals", "WPM",
     "Precious metals hunting ground",
     "Precious-metals streaming company, not a miner. Canada."),
    ("Franco-Nevada", "FNV", "Precious metals hunting ground",
     "Royalty company, not a miner. Canada."),
    ("Barrick Mining", "B", "Precious metals hunting ground",
     "Gold miner. Canada. Extra check: country risk."),
    ("Pan American Silver", "PAAS",
     "Precious metals hunting ground",
     "Silver and gold miner. Canada. Extra check: country risk."),
]

DEFAULT_SETTINGS = {
    "weekly": 25.0,
    "years": 20,
    "holdings_count": 7,
    "custom_return_pct": 6.0,
}

# FP181: one-time sync of the research recorded in Richie's Muse
# Space Investment Tool on 24 Dec 2026 (hypothetical pie shape he
# accepted as a working shape, first-pass scorecards). Applied once
# on first authenticated investing access after deploy, guarded by
# an applied-flag, and never overwriting anything Richie edited
# himself: company fields update only from seeded defaults, checks
# insert only where absent/empty, simulator holdings_count moves
# 5 -> 7 only if still at the old default. No sell_reason check is
# synced for anyone: that stays Richie's decision. Ratings map
# from the Space scale 3/2/1 to strong/mixed/concern.
FP181_SYNC_KEY = "fp181-space-sync-2026-12-24"
FP181_COMPANIES = {
    "NVDA": {
        "stage": "researching",
        "next_question": "Confirm Trading 212 ISA listing/currency. "
        "Pie shape accepted 24 Dec: hypothetical 20% slice, "
        "pending final decision.",
        "notes": "Research candidate only, not a recommendation. "
        "AI chips/GPUs and rack systems. First-pass scorecard "
        "saved 24 Dec 2026 from latest reported quarter.",
        "checks": {
            "sells": ("strong", "AI processors, rack systems and "
                      "CUDA software; data centre $107.6bn of "
                      "$115.8bn revenue in latest quarter "
                      "(Q3 FY27, reported Nov 2026)."),
            "growth": ("strong", "Revenue +103% YoY latest quarter; "
                       "Q4 guide $130bn, FY28 growth outlook ~75%."),
            "cash": ("strong", "Free cash flow $43.8bn in quarter, "
                     "$113.7bn nine months."),
            "debt": ("strong", "Cash/securities far exceed debt "
                     "(~$163bn vs ~$32bn reported Dec 2026)."),
            "priced_in": ("mixed", "Forward P/E ~9x and shares well "
                          "off high, but earnings assume AI capex "
                          "keeps surging; margin guided down to "
                          "71-72%."),
            "kill_risk": ("mixed", "Customer concentration (top 3 = "
                          "36% revenue), hyperscaler capex pause, "
                          "custom chips, China export rules."),
        },
    },
    "AVGO": {
        "stage": "researching",
        "next_question": "Confirm Trading 212 ISA listing/currency. "
        "Pie shape accepted 24 Dec: hypothetical 15% slice, "
        "pending final decision.",
        "notes": "Research candidate only, not a recommendation. "
        "Custom AI chips, networking and infrastructure software. "
        "First-pass scorecard saved 24 Dec 2026.",
        "checks": {
            "sells": ("strong", "Custom AI chips (XPUs), networking, "
                      "plus infrastructure software ballast."),
            "growth": ("strong", "Q4 FY26 revenue $35.4bn +97% YoY, "
                       "AI chips $22.3bn +245%; FY27 AI guide "
                       "raised to $125bn."),
            "cash": ("strong", "Free cash flow $13.3bn in quarter, "
                     "$45.3bn FY26."),
            "debt": ("mixed", "Debt ~$57bn vs cash $28.6bn; being "
                     "paid down but real. Residual-value guarantees "
                     "to two customers heading to ~$50bn contingent "
                     "exposure."),
            "priced_in": ("mixed", "Forward P/E ~13x; guide requires "
                          "AI revenue to more than double again from "
                          "few large customers."),
            "kill_risk": ("mixed", "Customer concentration, "
                          "vendor-financing/guarantee exposure, "
                          "hyperscaler digestion."),
        },
    },
    "ASML": {
        "stage": "researching",
        "next_question": "Scorecard pass still to do. Pie shape "
        "accepted 24 Dec: hypothetical 15% slice if it passes.",
        "notes": "Research candidate only, not a recommendation. "
        "Chipmaking equipment / EUV lithography. Netherlands. "
        "Scorecard not yet done.",
        "checks": {},
    },
    "MSFT": {
        "stage": "researching",
        "next_question": "Compare with Alphabet for one hypothetical "
        "15% pie slice; scorecard pass still to do.",
        "notes": "Research candidate only, not a recommendation. "
        "Cloud and AI software. US. Scorecard not yet done.",
        "checks": {},
    },
    "GOOGL": {
        "stage": "researching",
        "next_question": "Compare with Microsoft for one "
        "hypothetical 15% pie slice; scorecard pass still to do.",
        "notes": "Research candidate only, not a recommendation. "
        "Cloud, AI models/chips and advertising. US. Scorecard "
        "not yet done.",
        "checks": {},
    },
    "AEM": {
        "stage": "researching",
        "next_question": "Confirm which listing Trading 212 ISA "
        "shows (Toronto/CAD or New York/USD). Pie shape accepted "
        "24 Dec: hypothetical 15% slice.",
        "notes": "Research candidate only, not a recommendation. "
        "Gold miner, Canada. First-pass scorecard saved "
        "24 Dec 2026.",
        "checks": {
            "sells": ("strong", "Gold miner, "
                      "Canada/Australia/Finland/Mexico; price-taker "
                      "on gold."),
            "growth": ("mixed", "Production roughly flat (~3.4m oz), "
                       "revenue growth mostly gold price; 20-30% "
                       "production growth targeted over decade."),
            "cash": ("strong", "Q3 2026 free cash flow $852m; "
                     "realised gold $4,264/oz vs AISC $1,648/oz."),
            "debt": ("strong", "Net cash $3.4bn at Sep 2026 "
                     "(cash $3.6bn, debt $0.2bn)."),
            "priced_in": ("mixed", "P/E ~14x, premium to Newmont for "
                          "steadier jurisdictions."),
            "kill_risk": ("mixed", "Gold price reversal, cost "
                          "inflation, mine disruption (Barnat rock "
                          "movement hit Q3 output)."),
        },
    },
    "WPM": {
        "stage": "researching",
        "next_question": "Confirm Trading 212 ISA listing/currency. "
        "Pie shape accepted 24 Dec: hypothetical 10% slice, "
        "pending final decision.",
        "notes": "Research candidate only, not a recommendation. "
        "Streaming company, not a miner. Canada. First-pass "
        "scorecard saved 24 Dec 2026.",
        "checks": {
            "sells": ("strong", "Streaming: pays miners upfront, "
                      "buys gold/silver at fixed low prices; no "
                      "mines operated. 57 assets."),
            "growth": ("strong", "Q3 2026 revenue +62% YoY, "
                       "production +13%, helped by bought Antamina "
                       "silver stream and metal prices."),
            "cash": ("strong", "Operating cash flow $645m Q3, "
                     "$2.1bn nine months; 60% net margin."),
            "debt": ("mixed", "Net debt $1.5bn after $4.3bn Antamina "
                     "deal; being repaid fast but only one of "
                     "AEM/NEM/WPM carrying real debt."),
            "priced_in": ("concern", "P/E ~29x, roughly double the "
                          "miners; premium for streaming model."),
            "kill_risk": ("mixed", "Gold and silver price falls "
                          "(silver 46% of Q3 revenue), partner mine "
                          "failure, overpaying for next stream."),
        },
    },
    "MU": {
        "stage": "researching",
        "next_question": "Confirm Trading 212 ISA listing/currency. "
        "Pie shape accepted 24 Dec: hypothetical 10% slice, "
        "pending final decision.",
        "notes": "Research candidate only, not a recommendation. "
        "AI memory/HBM. US. First-pass scorecard saved "
        "24 Dec 2026; memory cycle is the key risk.",
        "checks": {
            "sells": ("strong", "HBM memory for AI accelerators plus "
                      "DRAM/NAND; HBM sold out for calendar 2027."),
            "growth": ("mixed", "Revenue $63.6bn +366% YoY latest "
                       "quarter, but memory is deeply cyclical; "
                       "growth is shortage pricing."),
            "cash": ("strong", "Adjusted free cash flow $36.5bn in "
                     "quarter; cash/investments ~$119bn."),
            "debt": ("strong", "Low debt relative to cash "
                     "(debt/equity ~0.03 reported Dec 2026)."),
            "priced_in": ("strong", "Forward P/E ~4-5x IF current "
                          "earnings hold; market clearly doubts "
                          "they do."),
            "kill_risk": ("concern", "Memory cycle turn: 87% gross "
                          "margin is a shortage price, new capacity "
                          "can halve margins fast."),
        },
    },
    "NEM": {
        "stage": "watching",
        "next_question": "Compared with AEM/Wheaton 24 Dec; not in "
        "accepted pie shape unless Richie changes it.",
        "notes": "Research candidate only, not a recommendation. "
        "Gold miner, US. First-pass scorecard saved 24 Dec 2026.",
        "checks": {
            "sells": ("strong", "World's biggest gold miner, "
                      "~5.3m oz guided 2026 plus silver/copper."),
            "growth": ("mixed", "2026 production trough, growth "
                       "expected from 2027 projects."),
            "cash": ("strong", "Q3 2026 free cash flow $1.9bn, "
                     "adjusted net income $2.3bn."),
            "debt": ("strong", "Cash $8.8bn, net cash $3.2bn at "
                     "Sep 2026 (before $1.95bn Nevada payment)."),
            "priced_in": ("strong", "P/E ~12x, cheapest of "
                          "AEM/NEM/WPM comparison Dec 2026."),
            "kill_risk": ("mixed", "Gold price, costs (AISC guided "
                          "$1,520/oz FY26), mine/project execution, "
                          "wider country spread."),
        },
    },
}


def seeded_defaults(ticker):
    """FP179 seeded field values for a ticker, or None."""
    for name, tick, source, detail in SEED_COMPANIES:
        if tick == ticker:
            return {
                "stage": "idea",
                "next_question": _NEXT,
                "notes": "Research candidate only, not a "
                         "recommendation. " + detail,
            }
    return None


def plan_company_sync(current, ticker):
    """Fields FP181 may set: only where still at seeded default.

    current: dict with stage/next_question/notes. A field Richie
    changed himself is left out of the plan, so his edit wins.
    """
    defaults = seeded_defaults(ticker)
    sync = FP181_COMPANIES.get(ticker)
    if defaults is None or sync is None:
        return {}
    plan = {}
    for field in ("stage", "next_question", "notes"):
        if current.get(field) == defaults[field]:
            plan[field] = sync[field]
    return plan


def plan_settings_sync(payload):
    """Simulator payload FP181 should store, or None for no change.

    No saved row yet: store the synced defaults (holdings 7).
    Saved row: move holdings_count 5 -> 7 only if still at the old
    default, preserving every other value Richie chose.
    """
    if not payload:
        return dict(DEFAULT_SETTINGS)
    settings = clean_settings(payload)
    if settings["holdings_count"] == 5:
        settings["holdings_count"] = 7
        return settings
    return None


def clean_text(value, limit):
    return str(value or "").strip()[:limit]


def clean_stage(value):
    stage = clean_text(value, 20).lower()
    return stage if stage in STAGES else "idea"


def clean_rating(value):
    rating = clean_text(value, 20).lower()
    return rating if rating in RATINGS else ""


def clean_money(value):
    """Non-negative amount in pounds, or None when invalid."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    try:
        amount = float(value)
    except (TypeError, ValueError):
        return None
    if amount < 0 or amount > 9999999.99:
        return None
    return round(amount, 2)


def clean_settings(data):
    data = data or {}
    weekly = clean_money(data.get("weekly"))
    if weekly is None or weekly <= 0 or weekly > 10000:
        weekly = DEFAULT_SETTINGS["weekly"]
    try:
        years = int(data.get("years"))
    except (TypeError, ValueError):
        years = DEFAULT_SETTINGS["years"]
    years = max(1, min(50, years))
    try:
        holdings = int(data.get("holdings_count"))
    except (TypeError, ValueError):
        holdings = DEFAULT_SETTINGS["holdings_count"]
    holdings = max(1, min(50, holdings))
    try:
        custom = float(data.get("custom_return_pct"))
    except (TypeError, ValueError):
        custom = DEFAULT_SETTINGS["custom_return_pct"]
    custom = max(-50.0, min(50.0, round(custom, 2)))
    return {
        "weekly": weekly,
        "years": years,
        "holdings_count": holdings,
        "custom_return_pct": custom,
    }


def simulate(weekly, years, annual_return_pct):
    """Illustrated value of weekly payments at a steady return.

    Payments at the end of each week; weekly rate derived from the
    annual rate. Illustration only — before fees and inflation,
    and real returns do not arrive smoothly.
    """
    weeks = int(years) * 52
    paid_in = round(float(weekly) * weeks, 2)
    rate = float(annual_return_pct) / 100.0
    if rate == 0:
        value = paid_in
    else:
        weekly_rate = (1.0 + rate) ** (1.0 / 52.0) - 1.0
        value = float(weekly) * (((1.0 + weekly_rate) ** weeks - 1.0)
                                  / weekly_rate)
    return {"paid_in": paid_in, "value": round(value, 2)}


def simulator_table(weekly, custom_return_pct):
    scenarios = [-5.0, 0.0, 3.0, 5.0, 8.0]
    custom = float(custom_return_pct)
    if custom not in scenarios:
        scenarios.append(custom)
    scenarios.sort()
    return [
        {
            "return_pct": pct,
            "years": {str(y): simulate(weekly, y, pct)
                      for y in (5, 10, 20)},
        }
        for pct in scenarios
    ]


def portfolio_summary(holdings):
    paid = round(sum(h["paid_in"] for h in holdings), 2)
    current = round(sum(h["current_value"] for h in holdings), 2)
    weekly = round(sum(h["weekly"] for h in holdings), 2)
    largest = None
    if holdings and current > 0:
        top = max(holdings, key=lambda h: h["current_value"])
        largest = {
            "name": top["name"],
            "pct": round(top["current_value"] / current * 100.0, 1),
        }
    return {
        "paid_in": paid,
        "current_value": current,
        "gain_loss": round(current - paid, 2),
        "weekly": weekly,
        "largest": largest,
        "count": len(holdings),
    }


class InvestingStore:
    def __init__(self, database_url: str):
        if not database_url:
            raise ValueError("KAIVOR_READING_DATABASE_URL is required.")
        if not database_url.startswith(("postgresql://", "postgres://")):
            raise ValueError("Database URL must use postgresql://.")
        if "sslmode=" not in database_url.lower():
            database_url += ("&" if "?" in database_url else "?") \
                + "sslmode=require"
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
            ("investing_store-ensure_tables", getattr(self, "database_url", "")),
            self._ensure_tables_once)

    def _ensure_tables_once(self):
        with self._connection() as conn:
            conn.execute(advisory_lock_sql("investing_store"))  # FP180
            conn.execute("""CREATE TABLE IF NOT EXISTS
                public.investing_companies (
                id BIGSERIAL PRIMARY KEY,
                name TEXT NOT NULL UNIQUE,
                ticker TEXT NOT NULL DEFAULT '',
                stage TEXT NOT NULL DEFAULT 'idea',
                source TEXT NOT NULL DEFAULT '',
                next_question TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                archived BOOLEAN NOT NULL DEFAULT FALSE,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now())""")
            conn.execute(
                "ALTER TABLE public.investing_companies "
                "ENABLE ROW LEVEL SECURITY")
            conn.execute("""CREATE TABLE IF NOT EXISTS
                public.investing_checks (
                company_id BIGINT NOT NULL
                    REFERENCES public.investing_companies(id)
                    ON DELETE CASCADE,
                check_key TEXT NOT NULL,
                rating TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                PRIMARY KEY (company_id, check_key))""")
            conn.execute(
                "ALTER TABLE public.investing_checks "
                "ENABLE ROW LEVEL SECURITY")
            conn.execute("""CREATE TABLE IF NOT EXISTS
                public.investing_holdings (
                id BIGSERIAL PRIMARY KEY,
                name TEXT NOT NULL,
                ticker TEXT NOT NULL DEFAULT '',
                paid_in NUMERIC NOT NULL DEFAULT 0,
                current_value NUMERIC NOT NULL DEFAULT 0,
                weekly NUMERIC NOT NULL DEFAULT 0,
                notes TEXT NOT NULL DEFAULT '',
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now())""")
            conn.execute(
                "ALTER TABLE public.investing_holdings "
                "ENABLE ROW LEVEL SECURITY")
            conn.execute("""CREATE TABLE IF NOT EXISTS
                public.investing_settings (
                id INT PRIMARY KEY,
                payload JSONB NOT NULL DEFAULT '{}'::jsonb,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now())""")
            conn.execute(
                "ALTER TABLE public.investing_settings "
                "ENABLE ROW LEVEL SECURITY")
            conn.execute("""CREATE TABLE IF NOT EXISTS
                public.investing_sync_flags (
                sync_key TEXT PRIMARY KEY,
                applied_at TIMESTAMPTZ NOT NULL DEFAULT now())""")
            conn.execute(
                "ALTER TABLE public.investing_sync_flags "
                "ENABLE ROW LEVEL SECURITY")
            for name, ticker, source, detail in SEED_COMPANIES:
                conn.execute(
                    "INSERT INTO public.investing_companies "
                    "(name,ticker,stage,source,next_question,notes) "
                    "VALUES (%s,%s,'idea',%s,%s,%s) "
                    "ON CONFLICT (name) DO NOTHING",
                    (name, ticker, source, _NEXT,
                     "Research candidate only, not a recommendation. "
                     + detail))
            # FP181: after seeding, so fresh tables and tables
            # Richie already created take the same path. Runs in
            # this transaction under the advisory lock; the flag
            # makes it one-time across instances and restarts.
            self._apply_fp181_sync(conn)

    @staticmethod
    def _apply_fp181_sync(conn):
        applied = conn.execute(
            "SELECT sync_key FROM public.investing_sync_flags "
            "WHERE sync_key=%s", (FP181_SYNC_KEY,)).fetchone()
        if applied:
            return False
        rows = conn.execute(
            "SELECT id,ticker,stage,next_question,notes "
            "FROM public.investing_companies").fetchall()
        for company_id, ticker, stage, next_q, notes in rows:
            sync = FP181_COMPANIES.get(ticker)
            if sync is None:
                continue
            plan = plan_company_sync(
                {"stage": stage, "next_question": next_q,
                 "notes": notes}, ticker)
            if plan:
                assignments = ", ".join(f"{k}=%s" for k in plan)
                conn.execute(
                    f"UPDATE public.investing_companies "
                    f"SET {assignments}, updated_at=now() "
                    f"WHERE id=%s",
                    (*plan.values(), company_id))
            for check_key, (rating, check_notes) in \
                    sync["checks"].items():
                # Insert only where absent, or fill a row Richie
                # left completely empty; never overwrite his edit.
                conn.execute(
                    "INSERT INTO public.investing_checks "
                    "(company_id,check_key,rating,notes) "
                    "VALUES (%s,%s,%s,%s) "
                    "ON CONFLICT (company_id,check_key) DO UPDATE "
                    "SET rating=EXCLUDED.rating, "
                    "notes=EXCLUDED.notes, updated_at=now() "
                    "WHERE public.investing_checks.rating='' "
                    "AND public.investing_checks.notes=''",
                    (company_id, check_key, rating, check_notes))
        row = conn.execute(
            "SELECT payload FROM public.investing_settings "
            "WHERE id=1").fetchone()
        payload = None
        if row and row[0]:
            payload = row[0] if isinstance(row[0], dict) \
                else json.loads(row[0])
        planned = plan_settings_sync(payload)
        if planned is not None:
            conn.execute(
                "INSERT INTO public.investing_settings (id,payload) "
                "VALUES (1,%s::jsonb) ON CONFLICT (id) DO UPDATE SET "
                "payload=EXCLUDED.payload, updated_at=now()",
                (json.dumps(planned),))
        conn.execute(
            "INSERT INTO public.investing_sync_flags (sync_key) "
            "VALUES (%s) ON CONFLICT (sync_key) DO NOTHING",
            (FP181_SYNC_KEY,))
        return True

    @staticmethod
    def _company(row, checks):
        done = sum(1 for c in checks.values() if c["rating"])
        return {
            "id": row[0], "name": row[1], "ticker": row[2],
            "stage": row[3], "source": row[4],
            "next_question": row[5], "notes": row[6],
            "archived": bool(row[7]),
            "checks": checks,
            "checks_done": done,
            "checks_total": len(CHECK_KEYS),
        }

    def list_companies(self):
        self.ensure_tables()
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT id,name,ticker,stage,source,next_question,"
                "notes,archived FROM public.investing_companies "
                "ORDER BY archived, name").fetchall()
            check_rows = conn.execute(
                "SELECT company_id,check_key,rating,notes "
                "FROM public.investing_checks").fetchall()
        checks = {}
        for company_id, key, rating, notes in check_rows:
            if key in CHECK_KEYS:
                checks.setdefault(company_id, {})[key] = {
                    "rating": rating or "", "notes": notes or ""}
        return [self._company(r, checks.get(r[0], {})) for r in rows]

    def add_company(self, data):
        self.ensure_tables()
        name = clean_text(data.get("name"), 120)
        if not name:
            return None
        with self._connection() as conn:
            row = conn.execute(
                "INSERT INTO public.investing_companies "
                "(name,ticker,stage,source,next_question,notes) "
                "VALUES (%s,%s,%s,%s,%s,%s) "
                "ON CONFLICT (name) DO UPDATE SET "
                "archived=FALSE, updated_at=now() "
                "RETURNING id",
                (name, clean_text(data.get("ticker"), 20),
                 clean_stage(data.get("stage")),
                 clean_text(data.get("source"), 120),
                 clean_text(data.get("next_question"), 500),
                 clean_text(data.get("notes"), 2000))).fetchone()
        return row[0] if row else None

    def update_company(self, company_id, data):
        self.ensure_tables()
        fields = {}
        if "name" in data and clean_text(data.get("name"), 120):
            fields["name"] = clean_text(data.get("name"), 120)
        if "ticker" in data:
            fields["ticker"] = clean_text(data.get("ticker"), 20)
        if "stage" in data:
            fields["stage"] = clean_stage(data.get("stage"))
        if "source" in data:
            fields["source"] = clean_text(data.get("source"), 120)
        if "next_question" in data:
            fields["next_question"] = clean_text(
                data.get("next_question"), 500)
        if "notes" in data:
            fields["notes"] = clean_text(data.get("notes"), 2000)
        if "archived" in data:
            fields["archived"] = bool(data.get("archived"))
        if not fields:
            return False
        assignments = ", ".join(f"{k}=%s" for k in fields)
        with self._connection() as conn:
            row = conn.execute(
                f"UPDATE public.investing_companies SET {assignments},"
                " updated_at=now() WHERE id=%s RETURNING id",
                (*fields.values(), company_id)).fetchone()
        return bool(row)

    def delete_company(self, company_id):
        self.ensure_tables()
        with self._connection() as conn:
            row = conn.execute(
                "DELETE FROM public.investing_companies "
                "WHERE id=%s RETURNING id", (company_id,)).fetchone()
        return bool(row)

    def save_check(self, company_id, check_key, rating, notes):
        if check_key not in CHECK_KEYS:
            return False
        self.ensure_tables()
        with self._connection() as conn:
            exists = conn.execute(
                "SELECT id FROM public.investing_companies "
                "WHERE id=%s", (company_id,)).fetchone()
            if not exists:
                return False
            conn.execute(
                "INSERT INTO public.investing_checks "
                "(company_id,check_key,rating,notes) VALUES (%s,%s,%s,%s) "
                "ON CONFLICT (company_id,check_key) DO UPDATE SET "
                "rating=EXCLUDED.rating, notes=EXCLUDED.notes, "
                "updated_at=now()",
                (company_id, check_key, clean_rating(rating),
                 clean_text(notes, 4000)))
        return True

    @staticmethod
    def _holding(row):
        return {
            "id": row[0], "name": row[1], "ticker": row[2],
            "paid_in": float(row[3] or 0),
            "current_value": float(row[4] or 0),
            "weekly": float(row[5] or 0),
            "notes": row[6] or "",
        }

    _HOLDING_COLS = "id,name,ticker,paid_in,current_value,weekly,notes"

    def list_holdings(self):
        self.ensure_tables()
        with self._connection() as conn:
            rows = conn.execute(
                f"SELECT {self._HOLDING_COLS} "
                "FROM public.investing_holdings ORDER BY name").fetchall()
        holdings = [self._holding(r) for r in rows]
        total = sum(h["current_value"] for h in holdings)
        for h in holdings:
            h["allocation_pct"] = (
                round(h["current_value"] / total * 100.0, 1)
                if total > 0 else 0.0)
            h["gain_loss"] = round(h["current_value"] - h["paid_in"], 2)
        return holdings

    def add_holding(self, data):
        self.ensure_tables()
        name = clean_text(data.get("name"), 120)
        if not name:
            return None
        with self._connection() as conn:
            row = conn.execute(
                "INSERT INTO public.investing_holdings "
                "(name,ticker,paid_in,current_value,weekly,notes) "
                "VALUES (%s,%s,%s,%s,%s,%s) RETURNING id",
                (name, clean_text(data.get("ticker"), 20),
                 clean_money(data.get("paid_in")) or 0,
                 clean_money(data.get("current_value")) or 0,
                 clean_money(data.get("weekly")) or 0,
                 clean_text(data.get("notes"), 2000))).fetchone()
        return row[0] if row else None

    def update_holding(self, holding_id, data):
        self.ensure_tables()
        fields = {}
        if "name" in data and clean_text(data.get("name"), 120):
            fields["name"] = clean_text(data.get("name"), 120)
        if "ticker" in data:
            fields["ticker"] = clean_text(data.get("ticker"), 20)
        for key in ("paid_in", "current_value", "weekly"):
            if key in data:
                amount = clean_money(data.get(key))
                if amount is not None:
                    fields[key] = amount
        if "notes" in data:
            fields["notes"] = clean_text(data.get("notes"), 2000)
        if not fields:
            return False
        assignments = ", ".join(f"{k}=%s" for k in fields)
        with self._connection() as conn:
            row = conn.execute(
                f"UPDATE public.investing_holdings SET {assignments},"
                " updated_at=now() WHERE id=%s RETURNING id",
                (*fields.values(), holding_id)).fetchone()
        return bool(row)

    def delete_holding(self, holding_id):
        self.ensure_tables()
        with self._connection() as conn:
            row = conn.execute(
                "DELETE FROM public.investing_holdings "
                "WHERE id=%s RETURNING id", (holding_id,)).fetchone()
        return bool(row)

    def settings(self):
        self.ensure_tables()
        with self._connection() as conn:
            row = conn.execute(
                "SELECT payload FROM public.investing_settings "
                "WHERE id=1").fetchone()
        if row and row[0]:
            payload = row[0] if isinstance(row[0], dict) \
                else json.loads(row[0])
            return clean_settings(payload)
        return dict(DEFAULT_SETTINGS)

    def save_settings(self, data):
        settings = clean_settings(data)
        self.ensure_tables()
        with self._connection() as conn:
            conn.execute(
                "INSERT INTO public.investing_settings (id,payload) "
                "VALUES (1,%s::jsonb) ON CONFLICT (id) DO UPDATE SET "
                "payload=EXCLUDED.payload, updated_at=now()",
                (json.dumps(settings),))
        return settings

    def state(self):
        companies = self.list_companies()
        holdings = self.list_holdings()
        settings = self.settings()
        return {
            "companies": companies,
            "holdings": holdings,
            "settings": settings,
            "check_labels": CHECK_LABELS,
            "stages": list(STAGES),
            "summary": portfolio_summary(holdings),
            "simulator": simulator_table(
                settings["weekly"], settings["custom_return_pct"]),
        }


def investing_store_or_none():
    url = (os.environ.get("KAIVOR_READING_DATABASE_URL") or "").strip()
    if not url:
        return None
    try:
        return InvestingStore(url)
    except ValueError:
        return None
