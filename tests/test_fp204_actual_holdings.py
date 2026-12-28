"""FP204: Kaivor Investing reflects Richie's actual stocks
(Trading 212 screenshot 28 Dec 2026 16:23). £25 deposited,
£25 invested, 9 holdings, insert-only one-time sync."""
import pathlib, sys
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import investing_store as inv

SW = (ROOT / "static/service-worker.js").read_text()
HTML = (ROOT / "templates/investing.html").read_text()
STORE = (ROOT / "investing_store.py").read_text()


class FakeCursor:
    def __init__(self, row=None, rows=None):
        self._row, self._rows = row, rows or []
    def fetchone(self):
        return self._row
    def fetchall(self):
        return self._rows


class FakeConn:
    def __init__(self, flag=None, holdings=None):
        self.flag, self.holdings = flag, holdings or []
        self.writes = []
    def execute(self, sql, params=()):
        if "SELECT sync_key" in sql:
            return FakeCursor((inv.FP204_SYNC_KEY,)
                              if self.flag else None)
        if "SELECT name,ticker FROM public.investing_holdings" in sql:
            return FakeCursor(rows=self.holdings)
        self.writes.append((sql, params))
        return FakeCursor()


def test_nine_holdings_exact_figures():
    h = inv.FP204_HOLDINGS
    assert len(h) == 9
    assert [x["ticker"] for x in h] == [
        "SPCX", "NVDA", "AEM", "GOOGL", "AAPL", "META",
        "AMZN", "MSFT", "WPM"]
    assert round(sum(x["paid_in"] for x in h), 2) == 24.99
    assert round(sum(x["current_value"] for x in h), 2) == 25.00
    spcx = h[0]
    assert spcx["paid_in"] == 3.39
    assert spcx["current_value"] == 3.40
    assert "MP" not in [x["ticker"] for x in h]


def test_plan_inserts_all_when_empty():
    assert len(inv.plan_fp204_holdings_sync([])) == 9
    assert len(inv.plan_fp204_holdings_sync(None)) == 9


def test_plan_never_duplicates_manual_entry():
    existing = [{"name": "Nvidia", "ticker": "nvda"},
                {"name": "Apple", "ticker": ""}]
    plan = inv.plan_fp204_holdings_sync(existing)
    tickers = [x["ticker"] for x in plan]
    assert "NVDA" not in tickers and "AAPL" not in tickers
    assert len(plan) == 7


def test_apply_inserts_once_and_flags():
    conn = FakeConn()
    assert inv.InvestingStore._apply_fp204_sync(conn) is True
    inserts = [w for w in conn.writes
               if "INSERT INTO public.investing_holdings" in w[0]]
    flags = [w for w in conn.writes
             if "investing_sync_flags" in w[0]]
    assert len(inserts) == 9 and len(flags) == 1
    assert flags[0][1] == (inv.FP204_SYNC_KEY,)


def test_apply_idempotent_when_flagged():
    conn = FakeConn(flag=True)
    assert inv.InvestingStore._apply_fp204_sync(conn) is False
    assert conn.writes == []


def test_apply_skips_existing_holdings():
    conn = FakeConn(holdings=[("Nvidia", "NVDA"),
                              ("Wheaton Precious Metals", "WPM")])
    assert inv.InvestingStore._apply_fp204_sync(conn) is True
    inserts = [w for w in conn.writes
               if "INSERT INTO public.investing_holdings" in w[0]]
    assert len(inserts) == 7


def test_price_symbols_for_all_holdings():
    for x in inv.FP204_HOLDINGS:
        assert x["ticker"] in inv.PRICE_SYMBOLS, x["ticker"]
        assert x["ticker"] in inv.LIVE_SYMBOLS, x["ticker"]
    assert inv.PRICE_SYMBOLS["MP"] == "MP"  # watchlist idea


def test_dashboard_wording_and_no_other_isa():
    assert "holdings_count" in STORE
    assert "cash_left" in STORE
    assert "You own {len(holdings)} holdings" in STORE
    for banned in ("standard ISA", "cash ISA", "£290"):
        assert banned not in HTML
    assert "You own this" in HTML
    assert "nothing bought" not in HTML.lower()
    assert "FP204" in HTML and "fp204-v1" in SW


def test_wiring_in_ensure():
    assert "self._apply_fp204_sync(conn)" in STORE
    assert STORE.index("self._apply_fp203_sync(conn)") < \
        STORE.index("self._apply_fp204_sync(conn)")
