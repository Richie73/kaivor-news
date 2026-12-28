"""FP198 Investing redesign: clean portfolio-app structure,
inspiration only (no third-party branding/data), plus Richie's
instruction to keep other accounts out of the app entirely."""
import pathlib, re, sys
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import investing_store as inv
HTML = (ROOT / "templates/investing.html").read_text()
MAIN = (ROOT / "main.py").read_text()
STORE = (ROOT / "investing_store.py").read_text()
SW = (ROOT / "static/service-worker.js").read_text()


def test_five_tabs_plain_english():
    for tab in ("dashboard", "watchlist", "charts", "news",
                "insights"):
        assert f'data-tab="{tab}"' in HTML
    for text in ("Dashboard", "Watchlist", "Charts", "News",
                 "Insights", "Your investing pot",
                 "Biggest rise today", "Biggest fall today",
                 "take, company by company",
                 "Price alerts", "3%+ daily moves"):
        assert text in HTML, text
    assert "FP204" in HTML and "fp204-v1" in SW


def test_no_other_account_details_anywhere_visible():
    for blob in (HTML, STORE):
        assert "standard" not in blob.lower()
        assert "290" not in blob
    assert set(inv.DEPOSIT_ACCOUNTS) == {"stocks_isa", "other"}
    assert inv.SEED_DEPOSITS == [
        ("2026-12-24", 25.0, "stocks_isa",
         "Stocks & shares ISA (Richie confirmed 28 Dec)")]
    # FP197-seeded rows for other accounts are deleted server-side
    assert "DELETE FROM public.investing_deposits" in STORE
    assert "account NOT IN ('stocks_isa','other')" in STORE


def test_no_third_party_branding_or_scraping():
    assert "investing.com" not in HTML.lower()
    assert "investing.com" not in STORE.lower()


def test_sparkline_and_change_pill():
    assert "sparkSvg" in HTML and "changePill" in HTML
    payload = {"chart": {"result": [{
        "meta": {"regularMarketPrice": 110, "currency": "USD",
                 "regularMarketTime": 1798437600,
                 "chartPreviousClose": 100},
        "timestamp": [1, 2, 3],
        "indicators": {"quote": [{"close": [90, 100, 110]}]},
    }]}}
    facts = inv.parse_yahoo_chart(payload)
    assert facts["spark"] == [90, 100, 110]
    assert facts["day_change_pct"] == 10.0
    merged = inv.merge_prices(
        {"NVDA": {"price": 111, "label": "Live",
                  "month_change_pct": None}},
        {"NVDA": facts})
    assert merged["NVDA"]["spark"] == [90, 100, 110]


def test_top_movers():
    prices = {
        "NVDA": {"day_change_pct": 2.5, "price": 10,
                 "currency": "USD", "label": "Live"},
        "MU": {"day_change_pct": -4.0, "price": 5,
               "currency": "USD", "label": "Live"},
        "ASML": {"day_change_pct": None, "price": 5},
    }
    m = inv.top_movers(prices)
    assert m["up"]["ticker"] == "NVDA"
    assert m["down"]["ticker"] == "MU"
    assert inv.top_movers({}) == {"up": None, "down": None}


def test_finnhub_news_parse_defensive():
    payload = [
        {"headline": "Nvidia does a thing",
         "url": "https://example.com/a", "source": "Reuters",
         "datetime": 1798437600, "summary": "Summary."},
        {"headline": "", "url": "https://example.com/b"},
        {"headline": "No link", "url": ""},
        "junk",
    ]
    items = inv.parse_finnhub_news(payload, "NVDA")
    assert len(items) == 1
    assert items[0]["source"] == "Reuters"
    assert items[0]["date"] == "28 Dec 2026"
    assert inv.parse_finnhub_news({"error": "x"}, "NVDA") == []
    assert inv.fetch_company_news("") == []


def test_news_endpoint_gated():
    assert "/api/investing/news" in MAIN
    i = MAIN.index("/api/investing/news")
    assert "check_mutation_access" in MAIN[i:i + 600]


def test_price_alerts_setting_roundtrip():
    s = inv.clean_settings({"price_alerts": True})
    assert s["price_alerts"] is True
    assert s["price_alert_pct"] == 3.0
    assert inv.clean_settings({})["price_alerts"] is False
    assert "checkPriceAlerts" in HTML


def test_eddie_take_present():
    for ticker in ("NVDA", "AVGO", "ASML", "MSFT", "GOOGL",
                   "AEM", "WPM", "MU"):
        assert inv.EDDIE_TAKE[ticker]


def test_no_literal_unicode_escapes():
    assert not re.search(r"\\+u[0-9a-fA-F]{4}", HTML)


def _company(ticker, ratings):
    keys = ("sells", "growth", "cash", "debt", "priced_in",
            "kill_risk")
    return {"ticker": ticker, "name": ticker, "archived": False,
            "checks": {k: {"rating": r, "notes": f"{k} note"}
                       for k, r in zip(keys, ratings)}}


def test_recommendations_stances_and_options():
    companies = [
        _company("NVDA", ["strong"] * 6),
        _company("MU", ["mixed"] * 6),
        _company("AEM", ["concern"] * 6),
        _company("SNPS", [""] * 6),
    ]
    plan = inv.contribution_plan(
        {"contribution_amount": 25,
         "contribution_frequency": "most_weeks"})
    view = inv.recommendation_view(companies, {}, plan)
    by = {c["ticker"]: c for c in view["cards"]}
    assert by["NVDA"]["stance"] == \
        "Worth buying as part of the pie"
    assert by["NVDA"]["slice_gbp"] == 5.0
    assert by["AEM"]["stance"] == "Avoid for now"
    assert by["SNPS"]["confidence"].startswith("No confidence")
    assert "not guaranteed" in view["framing"]
    # Focus filter re-ranks visibly
    metals = inv.recommendation_view(
        companies, {}, plan, focus="metals")
    assert [c["ticker"] for c in metals["cards"]] == ["AEM"]
    # Steady bar is stricter for cyclical Micron
    steady = inv.recommendation_view(
        companies, {}, plan, risk="steady")
    mu = {c["ticker"]: c for c in steady["cards"]}["MU"]
    assert mu["score"] < by["MU"]["score"]


def test_recommendations_endpoint_and_ui():
    assert "/api/investing/recommendations" in MAIN
    i = MAIN.index("/api/investing/recommendations")
    assert "check_mutation_access" in MAIN[i:i + 600]
    for text in ("AI recommendations", "Risk appetite",
                 "Higher risk (your stated choice)", "Steady",
                 "Tech &amp; AI", "Precious metals",
                 "Best of both", "Ask Eddie about"):
        assert text in HTML, text
