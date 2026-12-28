"""FP199: Alphabet chosen, Microsoft reserve, price sanity."""
import pathlib, sys
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import investing_store as inv
HTML = (ROOT / "templates/investing.html").read_text()
SW = (ROOT / "static/service-worker.js").read_text()


def test_pie_finalised_alphabet():
    assert [(x["ticker"], x["pct"]) for x in inv.PIE_PLAN] == [
        ("NVDA", 20), ("AVGO", 15), ("ASML", 15),
        ("GOOGL", 15), ("AEM", 15), ("WPM", 10), ("MU", 10)]
    assert sum(x["pct"] for x in inv.PIE_PLAN) == 100
    assert "MSFT" not in [x["ticker"] for x in inv.PIE_PLAN]
    assert "Alphabet chosen for the 15% slice" in HTML
    assert "first reserve" in HTML
    assert "of 7 pie companies checked" in HTML
    assert "FP199" in HTML and "fp199-v1" in SW


def test_microsoft_reserve_recommendation():
    keys = ("sells", "growth", "cash", "debt", "priced_in",
            "kill_risk")
    companies = [{"ticker": t, "name": t, "archived": False,
                  "checks": {k: {"rating": "strong",
                                 "notes": "n"} for k in keys}}
                 for t in ("MSFT", "GOOGL")]
    view = inv.recommendation_view(companies, {})
    by = {c["ticker"]: c for c in view["cards"]}
    assert by["MSFT"]["stance"] == "Watch and wait"
    assert by["MSFT"]["slice_pct"] == 0
    assert "First reserve" in by["MSFT"]["reasons"][0]
    assert by["GOOGL"]["slice_pct"] == 15


def test_yahoo_day_change_not_range_start():
    # Real 24 Dec 2026 MSFT shape: close 466.63, +1.4% day,
    # chartPreviousClose 496.13 (close before 1mo range).
    payload = {"chart": {"result": [{
        "meta": {"regularMarketPrice": 466.63, "currency": "USD",
                 "regularMarketTime": 1798135201,
                 "regularMarketChangePercent": 1.395,
                 "chartPreviousClose": 496.13},
        "timestamp": [1, 2, 3],
        "indicators": {"quote": [
            {"close": [496.13, 460.21, 466.63]}]},
    }]}}
    facts = inv.parse_yahoo_chart(payload)
    assert facts["price"] == 466.63
    assert facts["day_change_pct"] == 1.4


def test_bad_closed_market_quote_ignored():
    delayed = {"MSFT": {"price": 466.63, "date": "24 Dec 2026",
                        "day_change_pct": 1.4,
                        "month_change_pct": -5.9, "spark": []}}
    live = {"MSFT": {"price": 486.63, "kind": "last",
                     "label": "Market closed · last price",
                     "day_change_pct": 1.4,
                     "month_change_pct": None}}
    merged = inv.merge_prices(live, delayed)
    assert merged["MSFT"]["price"] == 466.63
    assert "live feed disagreed, ignored" in \
        merged["MSFT"]["label"]
    # Genuinely live intraday gap still wins.
    live["MSFT"].update(price=486.63, kind="live",
                        label="Live")
    assert inv.merge_prices(live, delayed)["MSFT"]["price"] \
        == 486.63
