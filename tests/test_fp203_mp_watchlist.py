"""FP203: MP Materials added to Kaivor Investing watchlist
(28 Dec 2026, Richie approved; synced from Muse Space).
Idea stage, empty scorecard, not in pie, insert-only."""
import pathlib, sys
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import investing_store as inv
from market_universe import MARKET

SW = (ROOT / "static/service-worker.js").read_text()
STORE = (ROOT / "investing_store.py").read_text()


class FakeCursor:
    def __init__(self, row):
        self._row = row
    def fetchone(self):
        return self._row


class FakeConn:
    """Minimal conn: flag lookup, company lookup, writes logged."""
    def __init__(self, flag=None, company=None):
        self.flag = flag
        self.company = company
        self.writes = []
    def execute(self, sql, params=()):
        if "SELECT sync_key" in sql:
            return FakeCursor((inv.FP203_SYNC_KEY,) if self.flag else None)
        if "SELECT id,source,next_question,notes" in sql:
            return FakeCursor(self.company)
        self.writes.append((sql, params))
        return FakeCursor(None)


def test_mp_not_preexisting_in_seeds_or_pie():
    assert "MP" not in [t for _, t, _, _ in inv.SEED_COMPANIES]
    assert "MP" not in [p["ticker"] for p in inv.PIE_PLAN]


def test_plan_insert_exact():
    plan = inv.plan_fp203_sync(None)
    assert plan["name"] == "MP Materials" and plan["ticker"] == "MP"
    assert plan["stage"] == "idea"
    assert plan["source"] == "Rare earths headline 28 Dec 2026"
    assert "Trading 212 ISA" in plan["next_question"]
    assert "not a recommendation" in plan["notes"]
    assert "$147.7m" in plan["notes"]


def test_plan_gap_fill_only_defaults():
    plan = inv.plan_fp203_sync(
        {"source": "", "next_question": inv._NEXT, "notes": ""})
    assert set(plan) == {"source", "next_question", "notes"}
    edited = inv.plan_fp203_sync(
        {"source": "Mine", "next_question": "My question",
         "notes": "My notes"})
    assert edited == {}


def test_sync_inserts_once_and_flags():
    conn = FakeConn()
    assert inv.InvestingStore._apply_fp203_sync(conn) is True
    inserts = [w for w in conn.writes
               if "INSERT INTO public.investing_companies" in w[0]]
    assert len(inserts) == 1
    assert inserts[0][1][1] == "MP" and inserts[0][1][2] == "idea"
    assert any(inv.FP203_SYNC_KEY in w[1] for w in conn.writes
               if "investing_sync_flags" in w[0])


def test_sync_no_duplicate_when_mp_exists():
    conn = FakeConn(company=(99, "Mine", "My question", "My notes"))
    assert inv.InvestingStore._apply_fp203_sync(conn) is True
    assert not [w for w in conn.writes
                if "INSERT INTO public.investing_companies" in w[0]]
    assert not [w for w in conn.writes
                if w[0].startswith("UPDATE")]


def test_sync_idempotent_flag_set():
    conn = FakeConn(flag=True)
    assert inv.InvestingStore._apply_fp203_sync(conn) is False
    assert conn.writes == []


def test_price_mapping_and_plain_line():
    assert inv.PRICE_SYMBOLS["MP"] == "MP"
    assert inv.LIVE_SYMBOLS["MP"] == "MP"
    assert "rare earths" in inv.PLAIN_WHAT["MP"]
    # every seeded ticker still price-mapped (FP200 lesson)
    for _, ticker, _, _ in inv.SEED_COMPANIES:
        assert ticker in inv.PRICE_SYMBOLS, ticker


def test_sector_browser_and_aliases():
    materials = [t for t, _, _ in MARKET["Materials & mining"]]
    assert materials.count("MP") == 1
    assert inv.resolve_ticker_query("MP Materials") == "MP"
    assert inv.NEWS_ALIASES["MP"] == ("mp materials",)


def test_wiring_and_sw():
    assert "self._apply_fp203_sync(conn)" in STORE
    assert "fp204-v1" in SW
