import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from investing_store import (  # noqa: E402
    CHECK_KEYS,
    SEED_COMPANIES,
    clean_money,
    clean_rating,
    clean_settings,
    clean_stage,
    portfolio_summary,
    simulate,
    simulator_table,
)

MAIN = (ROOT / "main.py").read_text()
TPL = (ROOT / "templates/investing.html").read_text()
INDEX = (ROOT / "templates/index.html").read_text()
SW = (ROOT / "static/service-worker.js").read_text()
READING = (ROOT / "reading_web.py").read_text()


def test_seed_is_exactly_the_15_candidates():
    assert len(SEED_COMPANIES) == 32  # FP200 widened + FP201 SPCX; FP203 MP syncs, not seeded
    names = [c[0] for c in SEED_COMPANIES]
    assert names[:15] == [
        "Nvidia", "Broadcom", "TSMC", "ASML", "Samsung Electronics",
        "Microsoft", "Alphabet", "Amazon", "Micron",
        "Newmont", "Agnico Eagle Mines", "Wheaton Precious Metals",
        "Franco-Nevada", "Barrick Mining", "Pan American Silver",
    ]
    assert [c[2] for c in SEED_COMPANIES[:9]] == \
        ["Tech / AI hunting ground"] * 9
    assert [c[2] for c in SEED_COMPANIES[9:15]] == \
        ["Precious metals hunting ground"] * 6
    store_src = (ROOT / "investing_store.py").read_text()
    assert "Research candidate only, not a recommendation." in store_src
    assert "ON CONFLICT (name) DO NOTHING" in store_src


def test_seven_checks_and_cleaners():
    assert CHECK_KEYS == (
        "sells", "growth", "cash", "debt", "priced_in",
        "kill_risk", "sell_reason")
    assert clean_stage("researching") == "researching"
    assert clean_stage("buy") == "idea"
    assert clean_rating("concern") == "concern"
    assert clean_rating("buy") == ""
    assert clean_money("25.005") == 25.0 or clean_money("25.005") == 25.01
    assert clean_money("-1") is None
    assert clean_money("abc") is None
    assert clean_settings({}) == {
        "weekly": 25.0, "contribution_amount": 25.0,
        "contribution_frequency": "most_weeks",
        "years": 20, "holdings_count": 7,
        "custom_return_pct": 6.0, "price_alerts": False,
        "price_alert_pct": 3.0}
    assert clean_settings({"weekly": -5, "years": 999})["years"] == 50


def test_simulator_maths_independently_checked():
    # £25/week: paid in and +3% values quoted to Richie in chat.
    for years, paid, value in (
            (5, 6500, 7003), (10, 13000, 15121), (20, 26000, 35443)):
        out = simulate(25, years, 3)
        assert out["paid_in"] == paid
        assert abs(out["value"] - value) <= 1
    assert simulate(25, 10, 0) == {"paid_in": 13000.0, "value": 13000.0}
    neg = simulate(25, 20, -5)
    assert neg["value"] < neg["paid_in"]
    table = simulator_table(25, 6)
    pcts = [row["return_pct"] for row in table]
    assert pcts == [-5.0, 0.0, 3.0, 5.0, 6.0, 8.0]
    assert table[2]["years"]["20"]["paid_in"] == 26000


def test_portfolio_summary_neutral_maths():
    holdings = [
        {"name": "A", "paid_in": 100.0, "current_value": 90.0,
         "weekly": 5.0},
        {"name": "B", "paid_in": 50.0, "current_value": 60.0,
         "weekly": 5.0},
    ]
    summary = portfolio_summary(holdings)
    assert summary["paid_in"] == 150.0
    assert summary["current_value"] == 150.0
    assert summary["gain_loss"] == 0.0
    assert summary["weekly"] == 10.0
    assert summary["largest"] == {"name": "A", "pct": 60.0}
    assert portfolio_summary([])["largest"] is None


def test_routes_pin_gated_and_guarded():
    assert '@app.route("/investing")' in MAIN
    assert '@app.route("/api/investing", methods=["GET"])' in MAIN
    get_block = MAIN.split('def api_investing():', 1)[1][:400]
    assert "check_mutation_access()" in get_block
    for endpoint in (
            "api_investing_company_add", "api_investing_company_update",
            "api_investing_company_remove", "api_investing_check_save",
            "api_investing_holding_add", "api_investing_holding_update",
            "api_investing_holding_remove",
            "api_investing_settings_save"):
        assert f'"{endpoint}"' in MAIN
    # Locked page offers inline PIN unlock back to /investing, and
    # the login next-target allowlist accepts it (no open redirect).
    assert 'name=\\"next\\" value=\\"/investing\\"' in MAIN
    assert '"/investing"' in READING and '"/investing?"' in READING


def test_entry_point_hub_only_glyphs_untouched():
    assert INDEX.count("◆ Open Investing") == 1
    assert 'href="/investing"' in INDEX
    for glyph in ("🌅", "📰", "🌤️", "💬", "★", "📚"):
        assert glyph in INDEX
    assert "fp206-v1" in SW
    assert "url.pathname === '/investing'" in SW


def test_no_advice_or_trading_copy():
    combined = (TPL + MAIN.split("# FP179: Investing tool", 1)[1]).lower()
    for banned in ("you should buy", "we recommend", "top pick",
                   "buy now", "sell now"):
        assert banned not in combined
    assert "could get back less than you put in" in TPL
    assert "never add up to a buy verdict" in TPL
    assert "never logs into Trading 212 and never buys or sells" in TPL
    assert "FP196" in TPL
    assert "prefers-color-scheme:light" in TPL  # FP195 dark chart theme is default


def test_pin_inputs_never_numeric_keyboard():
    # FP179b: Richie's Reading PIN is all letters; a numeric
    # inputmode made unlock impossible. No PIN/password field may
    # force a numeric keyboard or digit pattern, and letter PINs
    # must be typed exactly (no autocapitalise/autocorrect).
    import re
    for src in (MAIN, INDEX, TPL):
        for tag in re.findall(r"<input[^>]*>", src):
            if 'name=\\"pin\\"' in tag or 'name="pin"' in tag \
                    or 'type=\\"password\\"' in tag \
                    or 'type="password"' in tag:
                assert "inputmode" not in tag, tag
                assert "pattern" not in tag, tag
    # Both inline unlock forms (Encore /media?add=, Investing)
    # plus the FP172 reader unlock keep exact-typing attributes.
    assert MAIN.count('name=\\"pin\\" autocapitalize=\\"none\\" '
                      'autocorrect=\\"off\\" spellcheck=\\"false\\"') == 2
    assert 'id="fp172-pin"' in INDEX
    assert 'autocapitalize="none" autocorrect="off" ' \
           'spellcheck="false"' in INDEX
