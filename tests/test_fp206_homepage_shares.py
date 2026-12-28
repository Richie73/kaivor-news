"""FP206: owned share prices on homepage ticker (28 Dec 2026).
12 tickers, ASML Amsterdam EUR, prices only, no £ amounts."""
import pathlib, sys, time
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import investing_store as inv

INDEX = (ROOT / "templates/index.html").read_text()
MAIN = (ROOT / "main.py").read_text()
SW = (ROOT / "static/service-worker.js").read_text()
EXPECTED = ("ASML","AVGO","MU","SPCX","NVDA","AEM","GOOGL",
            "AAPL","META","AMZN","MSFT","WPM")

def yahoo(price, currency="USD", pct=1.25):
    now = int(time.time())
    return {"chart": {"result": [{
        "meta": {"regularMarketPrice": price, "currency": currency,
                 "regularMarketTime": now,
                 "regularMarketChangePercent": pct},
        "timestamp": [now - 86400, now],
        "indicators": {"quote": [{"close": [price, price]}]},
    }]}}

def delayed(symbol):
    if symbol == "ASML.AS":
        return yahoo(1298.0, "EUR", -0.5)
    return yahoo(100.0)

def live(symbol):
    assert symbol != "ASML", "ASML must not use US Finnhub line"
    return {"c": 101.0, "dp": 2.0, "t": int(time.time())}

def fresh(**kw):
    inv._homepage_share_cache.update(at=0.0, data=None, key_last4="")
    inv._market_price_cache.clear()
    return inv.homepage_share_prices(**kw)

def test_twelve_tickers_and_asml_eur():
    rows = fresh(delayed_fetcher=delayed)
    assert [r["ticker"] for r in rows] == list(EXPECTED)
    assert rows[0]["currency"] == "EUR" and rows[0]["price"] == 1298.0
    assert all(r["currency"] == "USD" for r in rows[1:])
    assert all(r["kind"] == "delayed" for r in rows)

def test_live_wins_us_only_and_cache():
    calls = []
    def counting(symbol):
        calls.append(symbol); return live(symbol)
    rows = fresh(api_key="testkey1234", live_fetcher=counting,
                 delayed_fetcher=delayed)
    assert len(calls) == 11 and "ASML" not in calls
    assert rows[0]["kind"] == "delayed"  # ASML Amsterdam
    assert all(r["price"] == 101.0 for r in rows[1:])
    again = inv.homepage_share_prices(
        api_key="testkey1234", live_fetcher=counting,
        delayed_fetcher=delayed)
    assert again == rows and len(calls) == 11  # 60s cache

def test_no_amounts_leak():
    rows = fresh(delayed_fetcher=delayed)
    for r in rows:
        assert set(r) == {"ticker","price","currency",
                          "day_change_pct","kind","label"}
    assert '"shares": shares' in MAIN
    assert "homepage_share_prices" in MAIN

def test_feed_down_graceful():
    def boom(symbol): raise RuntimeError("down")
    assert fresh(delayed_fetcher=boom) == []
    rows = fresh(api_key="testkey1234", live_fetcher=boom,
                 delayed_fetcher=delayed)
    assert len(rows) == 12  # delayed fallback fills

def test_ticker_render_and_anchors():
    assert INDEX.count('class="fp206-shares"') == 2
    assert "renderFp206Shares(result.shares || [])" in INDEX
    assert "Your shares" in INDEX and "fp206-shares-label" in INDEX
    assert "110s linear infinite" in INDEX
    for glyph in "🌅📰🌤️💬★📚":
        assert glyph in INDEX
    assert "Freedium" in INDEX and "Read clean" in INDEX
    assert "fp206-v1" in SW
