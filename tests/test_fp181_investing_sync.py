import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from investing_store import (  # noqa: E402
    CHECK_KEYS,
    FP181_COMPANIES,
    FP181_SYNC_KEY,
    InvestingStore,
    plan_company_sync,
    plan_settings_sync,
    seeded_defaults,
)

SRC = (ROOT / "investing_store.py").read_text()
SW = (ROOT / "static/service-worker.js").read_text()


class _Cursor:
    def __init__(self, one=None, all_=None):
        self._one = one
        self._all = all_ or []

    def fetchone(self):
        return self._one

    def fetchall(self):
        return self._all


class _FakeConn:
    """Records statements; canned reads for the FP181 sync."""

    def __init__(self, flag_applied=False, company_rows=None,
                 settings_payload=None):
        self.flag_applied = flag_applied
        self.company_rows = company_rows or []
        self.settings_payload = settings_payload
        self.statements = []

    def execute(self, sql, params=None):
        self.statements.append((sql, params))
        if "FROM public.investing_sync_flags" in sql:
            return _Cursor(one=(FP181_SYNC_KEY,)
                           if self.flag_applied else None)
        if "FROM public.investing_companies" in sql \
                and sql.strip().startswith("SELECT"):
            return _Cursor(all_=self.company_rows)
        if "FROM public.investing_settings" in sql:
            if self.settings_payload is None:
                return _Cursor(one=None)
            return _Cursor(one=(self.settings_payload,))
        return _Cursor()


def _seeded_row(company_id, ticker):
    d = seeded_defaults(ticker)
    return (company_id, ticker, d["stage"], d["next_question"],
            d["notes"])


def test_sync_data_shape():
    assert set(FP181_COMPANIES) == {
        "NVDA", "AVGO", "ASML", "MSFT", "GOOGL", "AEM", "WPM",
        "MU", "NEM"}
    for ticker in ("NVDA", "AVGO", "ASML", "MSFT", "GOOGL",
                   "AEM", "WPM", "MU"):
        assert FP181_COMPANIES[ticker]["stage"] == "researching"
    assert FP181_COMPANIES["NEM"]["stage"] == "watching"
    scored = {t for t, c in FP181_COMPANIES.items() if c["checks"]}
    assert scored == {"NVDA", "AVGO", "MU", "AEM", "WPM", "NEM"}
    for company in FP181_COMPANIES.values():
        # Richie's sell-reason check is never synced.
        assert "sell_reason" not in company["checks"]
        for key, (rating, notes) in company["checks"].items():
            assert key in CHECK_KEYS
            assert rating in ("strong", "mixed", "concern")
            assert notes
    for ticker in scored:
        assert len(FP181_COMPANIES[ticker]["checks"]) == 6
    # Hypothetical pie wording carried across, not advice.
    assert "hypothetical 20% slice" in \
        FP181_COMPANIES["NVDA"]["next_question"]
    assert "not a recommendation" in \
        FP181_COMPANIES["AEM"]["notes"]


def test_plan_company_sync_only_from_seeded_defaults():
    defaults = seeded_defaults("NVDA")
    plan = plan_company_sync(dict(defaults), "NVDA")
    assert plan == {
        "stage": "researching",
        "next_question": FP181_COMPANIES["NVDA"]["next_question"],
        "notes": FP181_COMPANIES["NVDA"]["notes"],
    }
    edited = dict(defaults, stage="watching", notes="my own note")
    plan = plan_company_sync(edited, "NVDA")
    assert "stage" not in plan and "notes" not in plan
    assert plan["next_question"] == \
        FP181_COMPANIES["NVDA"]["next_question"]
    assert plan_company_sync(dict(defaults), "TSM") == {}


def test_plan_settings_sync():
    assert plan_settings_sync(None) == {
        "weekly": 25.0, "years": 20, "holdings_count": 7,
        "custom_return_pct": 6.0}
    old_default = {"weekly": 25.0, "years": 20,
                   "holdings_count": 5, "custom_return_pct": 6.0}
    assert plan_settings_sync(old_default)["holdings_count"] == 7
    his = {"weekly": 40.0, "years": 10, "holdings_count": 5,
           "custom_return_pct": 3.0}
    planned = plan_settings_sync(his)
    assert planned == {"weekly": 40.0, "years": 10,
                       "holdings_count": 7,
                       "custom_return_pct": 3.0}
    assert plan_settings_sync(dict(his, holdings_count=9)) is None


def test_fresh_seed_path_applies_everything_once():
    rows = [_seeded_row(i + 1, t) for i, t in enumerate(
        ("NVDA", "AVGO", "ASML", "MSFT", "GOOGL", "AEM", "WPM",
         "MU", "NEM", "TSM"))]
    conn = _FakeConn(company_rows=rows, settings_payload=None)
    assert InvestingStore._apply_fp181_sync(conn) is True
    updates = [s for s in conn.statements
               if s[0].startswith("UPDATE public.investing_companies")]
    assert len(updates) == 9  # TSM untouched
    check_inserts = [s for s in conn.statements
                     if "INSERT INTO public.investing_checks" in s[0]]
    assert len(check_inserts) == 36
    for sql, _ in check_inserts:
        # Never overwrite a check Richie edited himself.
        assert "WHERE public.investing_checks.rating=''" in sql
        assert "AND public.investing_checks.notes=''" in sql
    settings = [s for s in conn.statements
                if "INSERT INTO public.investing_settings" in s[0]]
    assert len(settings) == 1
    assert json.loads(settings[0][1][0])["holdings_count"] == 7
    flags = [s for s in conn.statements
             if "INSERT INTO public.investing_sync_flags" in s[0]]
    assert len(flags) == 1 and flags[0][1] == (FP181_SYNC_KEY,)


def test_existing_tables_path_keeps_richies_edits():
    nvda = list(_seeded_row(1, "NVDA"))
    nvda[2] = "watching"          # stage Richie set himself
    nvda[4] = "my own notes"      # notes Richie wrote
    conn = _FakeConn(
        company_rows=[tuple(nvda)],
        settings_payload={"weekly": 40.0, "years": 10,
                          "holdings_count": 9,
                          "custom_return_pct": 3.0})
    assert InvestingStore._apply_fp181_sync(conn) is True
    updates = [s for s in conn.statements
               if s[0].startswith("UPDATE public.investing_companies")]
    assert len(updates) == 1
    assert "stage=" not in updates[0][0]
    assert "notes=" not in updates[0][0]
    assert "next_question=" in updates[0][0]
    # His simulator values (holdings 9) are left alone entirely.
    assert not [s for s in conn.statements
                if "INSERT INTO public.investing_settings" in s[0]]


def test_idempotent_when_flag_already_applied():
    conn = _FakeConn(flag_applied=True,
                     company_rows=[_seeded_row(1, "NVDA")])
    assert InvestingStore._apply_fp181_sync(conn) is False
    assert len(conn.statements) == 1  # flag read only, no writes


def test_sync_wiring_and_sw():
    # Sync runs inside the FP180 ensure-once DDL transaction,
    # after seeding, so both fresh and existing tables are covered
    # and no DDL runs per request.
    ensure = SRC.split("def _ensure_tables_once", 1)[1]
    assert ensure.index("SEED_COMPANIES") < \
        ensure.index("_apply_fp181_sync(conn)")
    assert "investing_sync_flags" in ensure
    assert "ensure_once(" in SRC
    assert "advisory_lock_sql" in SRC
    assert "fp182d-v1" in SW
