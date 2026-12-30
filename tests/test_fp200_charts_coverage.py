"""FP200: charts loading fix + wider universe."""
import pathlib, sys
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import investing_store as inv

TPL = (ROOT / "templates/investing.html").read_text()
SW = (ROOT / "static/service-worker.js").read_text()

def test_every_seed_has_price_symbol():
    for name, ticker, *_ in inv.SEED_COMPANIES:
        assert ticker in inv.PRICE_SYMBOLS, ticker
        assert ticker in inv.PLAIN_WHAT, ticker

def test_universe_size_and_mappings():
    assert len(inv.SEED_COMPANIES) >= 30
    assert inv.PRICE_SYMBOLS["005930"] == "005930.KS"
    assert inv.PRICE_SYMBOLS["BRK.B"] == "BRK-B"
    assert inv.LIVE_SYMBOLS["BRK.B"] == "BRK.B"
    assert "005930" not in inv.LIVE_SYMBOLS
    for t in ("AMZN","TSM","B","FNV","PAAS"):
        assert t in inv.PRICE_SYMBOLS

def test_new_companies_not_in_pie():
    pie = {x["ticker"] for x in inv.PIE_PLAN}
    assert pie == {"NVDA","AVGO","ASML","GOOGL","AEM","WPM","MU"}

def test_template_search_and_unavailable():
    assert "chartFilter" in TPL and "wlFilter" in TPL
    assert "price unavailable" in TPL
    assert "retryPrices" in TPL
    assert "FP202" in TPL
    assert "fp221-v1" in SW
    assert "\\u2" not in TPL

def test_focus_sets_cover_new():
    assert "AMD" in inv.REC_FOCUS["tech"][1]
    assert "GOLD" in inv.REC_FOCUS["metals"][1]

def test_market_universe_all_sectors():
    from market_universe import MARKET, SECTORS
    assert len(MARKET) == 11 and len(SECTORS) == 11
    total = sum(len(v) for v in MARKET.values())
    assert total >= 200, total
    for sec, rows in MARKET.items():
        assert 15 <= len(rows) <= 30, (sec, len(rows))
        assert SECTORS[sec]
    v = inv.market_view("Energy")
    assert v["total"] == len(MARKET["Energy"])
    assert len(v["companies"]) <= 25
    assert inv.market_view(query="tesco")["companies"][0]["ticker"] == "TSCO.L"

def test_market_prices_capped_and_lookup():
    calls = []
    def fake(symbol):
        calls.append(symbol)
        return {"chart": {"result": [{"meta": {
            "regularMarketPrice": 10.0, "currency": "USD",
            "regularMarketTime": 1767225600,
            "regularMarketChangePercent": 1.0},
            "timestamp": [1, 2],
            "indicators": {"quote": [{"close": [9.0, 10.0]}]}}]}}
    out = inv.fetch_market_prices(["ZZZ%d" % i for i in range(40)],
                                  fetcher=fake, now=10**9)
    assert len(calls) == 25 and len(out) == 25
    hit = inv.lookup_ticker("TSCO.L", fetcher=fake, now=10**9 + 1000)
    assert hit["name"] == "Tesco" and hit["price"]["price"] == 10.0
    assert inv.lookup_ticker("bad ticker!", fetcher=fake) is None

def test_market_ui_and_routes():
    main = (ROOT / "main.py").read_text()
    for bit in ("/api/investing/market", "market/lookup",
                "market/prices", "check_mutation_access"):
        assert bit in main
    for bit in ("Whole market, by sector", "Search any ticker",
                "data-sector", "In your pie plan"):
        assert bit in TPL
