"""FP205: second £25 (ASML £10, Broadcom £9, Micron £6,
28 Dec 2026). £50 deposited, £49.99 paid in, worth £50.00,
12 holdings, metals 10%. Insert-only one-time sync."""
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
    def __init__(self, flag=None, holdings=None, deposited=25.0):
        self.flag, self.holdings = flag, holdings or []
        self.deposited, self.writes = deposited, []
    def execute(self, sql, params=()):
        if "SELECT sync_key" in sql:
            return FakeCursor((inv.FP205_SYNC_KEY,)
                              if self.flag else None)
        if "SELECT name,ticker FROM public.investing_holdings" in sql:
            return FakeCursor(rows=self.holdings)
        if "SUM(amount)" in sql:
            return FakeCursor((self.deposited,))
        self.writes.append((sql, params))
        return FakeCursor()


def test_three_holdings_and_totals():
    h = inv.FP205_HOLDINGS
    assert [(x["ticker"], x["paid_in"]) for x in h] == [
        ("ASML", 10.00), ("AVGO", 9.00), ("MU", 6.00)]
    assert round(sum(x["paid_in"] for x in h), 2) == 25.00
    all_h = inv.FP204_HOLDINGS + h
    assert len(all_h) == 12
    assert round(sum(x["paid_in"] for x in all_h), 2) == 49.99
    assert round(sum(x["current_value"] for x in all_h), 2) == 50.00
    metals = sum(x["current_value"] for x in all_h
                 if x["ticker"] in ("AEM", "WPM"))
    assert metals == 5.00  # 10% of £50 pot
    assert "MP" not in [x["ticker"] for x in all_h]


def test_plan_never_duplicates_manual_entry():
    existing = [{"name": "ASML", "ticker": "asml"},
                {"name": "Micron", "ticker": ""}]
    plan = inv.plan_fp205_holdings_sync(existing)
    assert [x["ticker"] for x in plan] == ["AVGO"]
    assert len(inv.plan_fp205_holdings_sync([])) == 3
    assert len(inv.plan_fp205_holdings_sync(None)) == 3


def test_deposit_plan_caps_at_50():
    assert inv.plan_fp205_deposit(25.0) == 25.0
    assert inv.plan_fp205_deposit(50.0) == 0.0
    assert inv.plan_fp205_deposit(75.0) == 0.0
    assert inv.plan_fp205_deposit(0) == 50.0
    assert inv.plan_fp205_deposit(None) == 50.0


def test_apply_inserts_holdings_deposit_and_flag():
    conn = FakeConn()
    assert inv.InvestingStore._apply_fp205_sync(conn) is True
    holdings = [w for w in conn.writes
                if "INSERT INTO public.investing_holdings" in w[0]]
    deposits = [w for w in conn.writes
                if "INSERT INTO public.investing_deposits" in w[0]]
    flags = [w for w in conn.writes
             if "investing_sync_flags" in w[0]]
    assert len(holdings) == 3 and len(flags) == 1
    assert flags[0][1] == (inv.FP205_SYNC_KEY,)
    assert len(deposits) == 1
    assert deposits[0][1][1] == 25.0
    assert deposits[0][1][2] == "stocks_isa"


def test_apply_no_deposit_double_when_already_logged():
    conn = FakeConn(deposited=50.0)
    assert inv.InvestingStore._apply_fp205_sync(conn) is True
    assert not [w for w in conn.writes
                if "INSERT INTO public.investing_deposits" in w[0]]


def test_apply_idempotent_when_flagged():
    conn = FakeConn(flag=True)
    assert inv.InvestingStore._apply_fp205_sync(conn) is False
    assert conn.writes == []


def test_apply_skips_existing_holdings():
    conn = FakeConn(holdings=[("ASML", "ASML"),
                              ("Broadcom", "AVGO")])
    assert inv.InvestingStore._apply_fp205_sync(conn) is True
    inserts = [w for w in conn.writes
               if "INSERT INTO public.investing_holdings" in w[0]]
    assert len(inserts) == 1
    assert inserts[0][1][1] == "MU"


def test_price_symbols_mapped():
    for t in ("ASML", "AVGO", "MU"):
        assert t in inv.PRICE_SYMBOLS and t in inv.LIVE_SYMBOLS
    assert inv.PRICE_SYMBOLS["MP"] == "MP"  # watchlist idea


def test_dashboard_copy_and_no_other_isa():
    assert "metals about 10% of the pot after the" in STORE
    assert "rebalance toward metals" in STORE
    assert "Second £25 bought: ASML £10, Broadcom £9, Micron £6" in HTML
    assert "You own this" in HTML
    for banned in ("standard ISA", "cash ISA", "£290", "Santander"):
        assert banned not in HTML
        assert banned not in STORE.split("FP205")[1].split("FP181")[0]
    assert "FP206" in HTML and "fp206-v1" in SW


def test_wiring_after_fp204():
    assert "self._apply_fp205_sync(conn)" in STORE
    assert STORE.index("self._apply_fp204_sync(conn)") < \
        STORE.index("self._apply_fp205_sync(conn)")
