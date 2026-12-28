"""FP195 plain-English Investing rebuild."""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import investing_store as inv  # noqa: E402

HTML = (ROOT / "templates" / "investing.html").read_text()
SW = (ROOT / "static" / "service-worker.js").read_text()


def test_plain_questions_and_words():
    assert inv.CHECK_LABELS["sells"] == "Does it sell something real?"
    assert inv.CHECK_LABELS["priced_in"] == "Is it already expensive?"
    assert inv.CHECK_LABELS["sell_reason"] == "Why would I sell?"
    assert inv.RATING_WORDS == {"strong": "Strong", "mixed": "OK",
                                "concern": "Weak",
                                "": "Not checked yet"}
    # Same keys as before: saved answers carry over.
    assert inv.CHECK_KEYS == ("sells", "growth", "cash", "debt",
                              "priced_in", "kill_risk", "sell_reason")


def test_pie_plan_slices_add_to_25():
    assert sum(x["pct"] for x in inv.PIE_PLAN) == 100
    slices = {x["name"]: 25 * x["pct"] / 100 for x in inv.PIE_PLAN}
    assert slices["Nvidia"] == 5.0
    assert slices["Broadcom"] == 3.75
    assert slices["Wheaton Precious Metals"] == 2.5
    assert sum(slices.values()) == 25.0


def test_every_seed_company_has_plain_line():
    for _name, ticker, _src, _detail in inv.SEED_COMPANIES:
        assert inv.PLAIN_WHAT[ticker]
    assert inv.PLAIN_WHAT["SNPS"]


def test_dashboard_facts_honest():
    # Deposits seeded, not invested.
    assert sum(a for _, a, _, _ in inv.SEED_DEPOSITS) == 25


def test_suggestions_dated_sourced_no_promises():
    assert len(inv.SUGGESTIONS) == 4
    for s in inv.SUGGESTIONS:
        assert s["date"] == "28 Dec 2026"
        assert s["why"] and s["risk"] and s["next"]
        for _label, url in s["sources"]:
            assert url.startswith("https://")
    syn = [s for s in inv.SUGGESTIONS if s["id"] == "synopsys"][0]
    assert syn["add_name"] == "Synopsys"
    # Synopsys is a suggestion, not seeded into the pie/watchlist.
    assert "SNPS" not in [t for _n, t, _s, _d in inv.SEED_COMPANIES]
    assert "SNPS" not in [x["ticker"] for x in inv.PIE_PLAN]


def test_fp195_checks_gap_fill_only():
    for ticker in ("ASML", "MSFT", "GOOGL"):
        checks = inv.FP195_COMPANIES[ticker]["checks"]
        assert len(checks) == 6
        assert "sell_reason" not in checks  # Richie's call
        for rating, notes in checks.values():
            assert rating in inv.RATINGS and notes
    # Plan applies only where still at FP181 text.
    prior = inv.FP181_COMPANIES["ASML"]
    plan = inv.plan_fp195_company_sync(
        {"next_question": prior["next_question"],
         "notes": prior["notes"]}, "ASML")
    assert set(plan) == {"next_question", "notes"}
    edited = inv.plan_fp195_company_sync(
        {"next_question": "my own words", "notes": "mine"}, "ASML")
    assert edited == {}


def test_template_plain_english():
    for text in ("Your investing plan", "Dashboard", "Watchlist",
                 "Insights", "Charts", "News", "What it could grow to",
                 "What you own", "In your pie plan", "Also watching",
                 "Next step", "What does this mean?",
                 "Eddie's research, your decision",
                 "guess, not a promise", "You own nothing yet",
                 "Checked", "Partly checked", "Not checked yet",
                 "never add up to a buy verdict"):
        assert text in HTML, text
    assert "FP199" in HTML
    assert "fp199-v1" in SW


def test_glossary_terms():
    terms = [t for t, _m in inv.GLOSSARY]
    for term in ("Pie", "Slice", "ISA", "Scorecard"):
        assert term in terms


def test_concentration_maths():
    m = inv.concentration_maths(25)
    assert m["pot_after_year"] == 1300
    assert m["single_stock_fall_loss"] == 390
    assert m["pie_largest_fall_loss"] == 78
    assert m["pie_smallest_fall_loss"] == 39


def test_decision_lean_pie_with_reasons():
    companies = [{"ticker": t, "name": t, "checks_done": 6,
                  "checks": {}} for t in
                 ("NVDA", "AVGO", "ASML", "MSFT", "GOOGL",
                  "AEM", "WPM", "MU")]
    d = inv.decision_view(companies, [], {})
    assert d["lean"] == "pie"
    assert d["headline"] == "Right now: the pie."
    assert d["checked_count"] == 7  # FP199: Alphabet chosen, MSFT reserve
    assert d["prices_live"] is False
    assert any("£390" in r and "£78" in r for r in d["reasons"])
    assert d["what_would_change"]
    assert "your decision" in d["framing"]


def test_decision_names_unchecked():
    d = inv.decision_view(
        [{"ticker": "ASML", "name": "ASML", "checks_done": 0,
          "checks": {}}], [], {})
    assert any("ASML" in r for r in d["reasons"])


def test_parse_yahoo_chart():
    payload = {"chart": {"result": [{
        "meta": {"regularMarketPrice": 141.83, "currency": "USD",
                 "regularMarketTime": 1798135200,
                 "chartPreviousClose": 140.0},
        "timestamp": [1, 2],
        "indicators": {"quote": [{"close": [130.0, 141.83]}]},
    }]}}
    facts = inv.parse_yahoo_chart(payload)
    assert facts["price"] == 141.83
    assert facts["currency"] == "USD"
    assert facts["date"]
    assert facts["source"]
    assert inv.parse_yahoo_chart({}) is None
    assert inv.parse_yahoo_chart({"chart": {"result": []}}) is None


def test_fetch_prices_never_raises():
    inv._price_cache.update({"at": 0.0, "data": None})
    def boom(symbol):
        raise RuntimeError("down")
    assert inv.fetch_prices(fetcher=boom, now=10**9) == {}


def test_decision_ui_present():
    for text in ("Pie or single stock right now?",
                 "Show the working", "What would change the lean",
                 "Prices are not live right now",
                 "Latest prices (with dates)"):
        assert text in HTML, text
    main = (ROOT / "main.py").read_text()
    assert "/api/investing/decision" in main


def test_parse_yahoo_history():
    payload = {"chart": {"result": [{
        "meta": {"regularMarketPrice": 110.0, "currency": "USD",
                 "regularMarketTime": 1798135200},
        "timestamp": [100, 200, 300],
        "indicators": {"quote": [{
            "open": [100.0, 105.0, 108.0],
            "high": [106.0, 109.0, 112.0],
            "low": [99.0, 104.0, 107.0],
            "close": [105.0, 108.0, 110.0]}]},
    }]}}
    h = inv.parse_yahoo_history(payload)
    assert len(h["series"]) == 3
    assert h["range_change_pct"] == 4.8
    assert h["high"] == 112.0 and h["low"] == 99.0
    assert "not live" in h["delay_note"]
    assert inv.parse_yahoo_history({}) is None


def test_fetch_history_allowlist():
    assert inv.fetch_history("NOPE", "1Y") is None
    assert inv.fetch_history("NVDA", "9Y") is None
    def fake(symbol, rng, iv):
        assert symbol == "NVDA" and rng == "1y"
        return {"chart": {"result": [{
            "meta": {"regularMarketPrice": 110.0, "currency": "USD",
                     "regularMarketTime": 1798135200},
            "timestamp": [100, 200],
            "indicators": {"quote": [{
                "open": [100.0, 105.0], "high": [106.0, 112.0],
                "low": [99.0, 104.0], "close": [105.0, 110.0]}]},
        }]}}
    inv._history_cache.clear()
    h = inv.fetch_history("NVDA", "1Y", fetcher=fake, now=1000)
    assert h["ticker"] == "NVDA" and h["range"] == "1Y"


def test_chart_ui_present():
    for text in ("priceChart", "Candles", "Price chart",
                 "highest in this period", "not live",
                 "Past movement does not predict"):
        assert text in HTML, text
    for rng in ("1M", "6M", "1Y", "5Y"):
        assert rng in HTML
    main = (ROOT / "main.py").read_text()
    assert "/api/investing/history/<ticker>" in main
    # No TradingView embeds or scraping.
    assert "tradingview" not in HTML.lower()
    assert "tradingview" not in main.lower()
