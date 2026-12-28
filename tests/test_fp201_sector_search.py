"""FP201: sector search decoupled from chart/ticker search (28 Dec screenshot:
Technology (29) showing 0 of 0 because FILTER/SPACEX leaked into q=)."""
import pathlib, sys
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import investing_store as inv

TPL = (ROOT / "templates/investing.html").read_text()
SW = (ROOT / "static/service-worker.js").read_text()
MAIN = (ROOT / "main.py").read_text()

def test_sector_default_nonempty():
    v = inv.market_view("Technology")
    assert v["total"] == 29
    assert len(v["companies"]) == 25  # page cap, not empty
    v2 = inv.market_view("Technology", query="")
    assert v2["companies"]

def test_sector_filter_and_clear_restores():
    v = inv.market_view("Technology", query="SPACEX")
    assert v["companies"] == []
    cleared = inv.market_view("Technology", query="")
    assert len(cleared["companies"]) == 25
    hit = inv.market_view("Technology", query="nvidia")
    assert hit["companies"]

def test_search_state_decoupled():
    # sector endpoint query comes only from its own box
    assert "encodeURIComponent(MKT_FILTER)" in TPL
    assert "encodeURIComponent(FILTER)" not in TPL
    # chart filter no longer resets/reloads the market
    assert "if(id==='chartFilter'){MARKET=null" not in TPL
    # own sector search box + clear buttons
    assert 'id="mktFilter"' in TPL
    assert "Search this sector" in TPL
    assert "mktClear" in TPL and "Clear search" in TPL
    assert "MKT_FILTER='';reloadMarket()" in TPL
    # ticker lookup state persists and never filters the sector list
    assert "ANY_TICKER" in TPL and "ANY_RESULT" in TPL

def test_private_company_message():
    # SpaceX is PUBLIC (Nasdaq SPCX since 12 Jun 2026); the
    # message must never claim otherwise.
    assert "private and" in MAIN and "not on the stock market" in MAIN
    assert "companies (like SpaceX)" not in " ".join(MAIN.split())
    assert "SPCX" in MAIN

def test_name_aliases_and_fuzzy():
    assert inv.resolve_ticker_query("SPACEX") == "SPCX"
    assert inv.resolve_ticker_query("SpaceX") == "SPCX"
    assert inv.resolve_ticker_query("TESLA") == "TSLA"
    assert inv.resolve_ticker_query("apple") == "AAPL"
    assert inv.resolve_ticker_query("GOOGLE") == "GOOGL"
    assert inv.resolve_ticker_query("tesco") == "TSCO.L"
    assert inv.resolve_ticker_query("nvid") == "NVDA"  # fuzzy
    assert inv.resolve_ticker_query("ZZZZ") == "ZZZZ"
    # lookup by name resolves through a fake fetcher
    def fake(symbol):
        assert symbol == "SPCX"
        return {"chart": {"result": [{"meta": {
            "regularMarketPrice": 155.15, "currency": "USD",
            "regularMarketTime": 1767225600,
            "regularMarketChangePercent": 0.15},
            "timestamp": [1767225600],
            "indicators": {"quote": [{"close": [155.15]}]}}]}}
    x = inv.lookup_ticker("SPACEX", fetcher=fake)
    assert x["ticker"] == "SPCX" and x["name"] == "SpaceX"
    assert x["price"]["price"] == 155.15

def test_spacex_in_universe():
    from market_universe import MARKET
    rows = MARKET["Industry & transport"]
    assert ("SPCX", "SpaceX") in [(t, n) for t, n, _ in rows]
    assert inv.market_view("Industry & transport")["total"] == 26
    assert "SPCX" in inv.PRICE_SYMBOLS
    assert "SPCX" in inv.PLAIN_WHAT
    assert "SPCX" in [t for _n, t, _s, _d in inv.SEED_COMPANIES]
    pie = {x["ticker"] for x in inv.PIE_PLAN}
    assert "SPCX" not in pie

def test_release_markers():
    assert "FP204" in TPL
    assert "fp204-v1" in SW
    assert "\\u2" not in TPL
