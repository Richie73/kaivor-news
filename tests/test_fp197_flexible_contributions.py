"""FP197 money wording + flexible contributions."""
import pathlib, sys
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import investing_store as inv
HTML = (ROOT / "templates/investing.html").read_text()
MAIN = (ROOT / "main.py").read_text()
SW = (ROOT / "static/service-worker.js").read_text()

def test_seed_deposits_are_email_deposits_not_invested():
    # Richie 28 Dec: £290 was standard ISA, not investing money;
    # £25 account unconfirmed in the emails.
    assert inv.SEED_DEPOSITS[0][1:3] == (290.0, "standard_isa")
    assert inv.SEED_DEPOSITS[1][1:3] == (25.0, "unconfirmed")
    assert sum(a for _, a, acct, _ in inv.SEED_DEPOSITS
               if acct == "stocks_isa") == 0

def test_no_invested_315_or_weekly_obligation_wording():
    assert "£315 invested" not in HTML
    assert "Your £25 a week plan" not in HTML
    assert "planned every week" not in HTML
    assert "deposited into stocks ISA" in HTML
    assert "invested so far" in HTML
    assert "You don" in HTML and "have to invest every week" in HTML

def test_most_weeks_range_not_false_precision():
    plan = inv.contribution_plan({"contribution_amount": 25,
                                  "contribution_frequency": "most_weeks"})
    assert (plan["annual_low"], plan["annual_high"]) == (1000, 1300)
    assert plan["is_range"] and plan["annual_typical"] == 1150

def test_frequencies():
    for freq, low, high in [("weekly",1300,1300),("monthly",300,300),
                            ("when_can",300,1000)]:
        p = inv.contribution_plan({"contribution_amount":25,
                                   "contribution_frequency":freq})
        assert (p["annual_low"], p["annual_high"]) == (low, high)

def test_settings_defaults_and_bad_frequency():
    s = inv.clean_settings({})
    assert s["contribution_amount"] == 25
    assert s["contribution_frequency"] == "most_weeks"
    assert inv.clean_settings({"contribution_frequency":"daily"})[
        "contribution_frequency"] == "most_weeks"
    # legacy weekly still accepted as amount
    assert inv.clean_settings({"weekly":40})["contribution_amount"] == 40

def test_decision_maths_example_from_plan():
    plan = inv.contribution_plan({"contribution_amount":25,
                                  "contribution_frequency":"most_weeks"})
    view = inv.decision_view([], [], {}, contribution=plan)
    assert view["maths"]["pot_after_year"] == 1150
    assert view["maths"]["example_only"] is True
    joined = " ".join(view["reasons"])
    assert "Example only" in joined and "most weeks" in joined
    assert "£25 a week" not in joined

def test_deposit_validation():
    assert inv.InvestingStore._clean_deposit(
        {"date":"2026-12-23","amount":"290",
         "account":"standard_isa","source":"email"}) == \
        ("2026-12-23", 290.0, "standard_isa", "email")
    assert inv.InvestingStore._clean_deposit(
        {"date":"2026-12-24","amount":25,"account":"bogus"})[2] \
        == "unconfirmed"
    assert inv.InvestingStore._clean_deposit(
        {"date":"nope","amount":10}) is None
    assert inv.InvestingStore._clean_deposit(
        {"date":"2026-12-23","amount":0}) is None

def test_deposit_endpoints_guarded_and_sw():
    for name in ("api_investing_deposit_add",
                 "api_investing_deposit_update",
                 "api_investing_deposit_remove"):
        assert name in MAIN
    assert "/api/investing/deposits" in MAIN
    assert "investing_deposits" in (ROOT/"investing_store.py").read_text()
    assert "fp197-v1" in SW and "FP197" in HTML

def test_no_literal_unicode_escapes_in_investing_ui():
    import re
    # Richie screenshot 28 Dec: checklist showed literal \u2713.
    assert not re.search(r"\\+u[0-9a-fA-F]{4}", HTML)
    assert "✓" in HTML
