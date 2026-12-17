"""FP163: KWGT widget feed, offline reading queue, deal keyword
alerts, tool inventory, quote builder (Richie, 17 Dec 2026 21:31:
"Build all five packs")."""
import os

import main
from fp163_store import (
    clean_tool, compute_quote, find_deal_matches, hash_widget_key,
    keyword_matches, quote_as_text, tools_summary, widget_key_matches,
)
from push_store import DEFAULT_PREFS, subscription_wants
from datetime import datetime
from zoneinfo import ZoneInfo

ROOT = os.path.join(os.path.dirname(__file__), "..")


def _read(*parts):
    with open(os.path.join(ROOT, *parts)) as fh:
        return fh.read()


class FakeStore:
    """In-memory stand-in with the Fp163Store surface routes use."""

    def __init__(self):
        self.key_hash = None
        self.key_used = False
        self.keywords = []
        self.tools = []
        self.quotes = []
        self._next = 0

    def _id(self):
        self._next += 1
        return self._next

    def widget_key_status(self):
        return {"configured": self.key_hash is not None,
                "created_at": "2026-12-17T21:40:00+00:00" if self.key_hash else None,
                "last_used_at": None}

    def set_widget_key(self, key):
        self.key_hash = hash_widget_key(key)

    def revoke_widget_key(self):
        was = self.key_hash is not None
        self.key_hash = None
        return was

    def check_widget_key(self, supplied):
        ok = widget_key_matches(supplied, self.key_hash or "")
        self.key_used = self.key_used or ok
        return ok

    def list_keywords(self):
        return list(self.keywords)

    def add_keyword(self, keyword):
        for row in self.keywords:
            if row["keyword"].lower() == keyword.lower():
                return row
        row = {"id": self._id(), "keyword": keyword, "created_at": "t"}
        self.keywords.append(row)
        return row

    def delete_keyword(self, keyword_id):
        before = len(self.keywords)
        self.keywords = [k for k in self.keywords if k["id"] != keyword_id]
        return len(self.keywords) != before

    def list_tools(self):
        return list(self.tools)

    def add_tool(self, data):
        tool = {"id": self._id(), **clean_tool(data)}
        self.tools.append(tool)
        return tool

    def update_tool(self, tool_id, data):
        for tool in self.tools:
            if tool["id"] == tool_id:
                tool.update(clean_tool(data))
                return tool
        return None

    def delete_tool(self, tool_id):
        before = len(self.tools)
        self.tools = [t for t in self.tools if t["id"] != tool_id]
        return len(self.tools) != before

    def list_quotes(self):
        return list(self.quotes)

    def add_quote(self, data):
        row = {"id": self._id(), "customer": data.get("customer", ""),
               "job": data.get("job", ""), "quote": compute_quote(data),
               "created_at": "t", "updated_at": "t"}
        self.quotes.append(row)
        return row

    def update_quote(self, quote_id, data):
        for row in self.quotes:
            if row["id"] == quote_id:
                row["quote"] = compute_quote(data)
                row["customer"] = data.get("customer", "")
                row["job"] = data.get("job", "")
                return row
        return None

    def delete_quote(self, quote_id):
        before = len(self.quotes)
        self.quotes = [q for q in self.quotes if q["id"] != quote_id]
        return len(self.quotes) != before


def _fake(monkeypatch):
    store = FakeStore()
    monkeypatch.setattr(main, "fp163_store_or_none", lambda: store)
    return store


# --- Pack 1: widget feed -------------------------------------------

def test_widget_key_hash_only_and_matching():
    key = "kv_example-secret"
    assert hash_widget_key(key) != key
    assert widget_key_matches(key, hash_widget_key(key))
    assert not widget_key_matches("kv_wrong", hash_widget_key(key))
    assert not widget_key_matches("", hash_widget_key(key))
    assert not widget_key_matches(key, "")


def test_widget_feed_requires_key_and_serves_real_shape(authed_client, monkeypatch):
    store = _fake(monkeypatch)
    monkeypatch.setattr(main, "_widget_feed_payload", lambda: {
        "success": True, "liverpool": {"label": "Liverpool v Arsenal"},
        "brief": {"headline": "Headline", "date": "2026-12-17"},
        "markets": {"Gold": 3719.3}, "sleep": {"duration_label": "6h 11m"}})
    # No key configured: feed refuses, leaks nothing personal.
    denied = authed_client.get("/api/widget/feed")
    assert denied.status_code == 401
    assert b"Headline" not in denied.data
    # Create via PIN-gated Settings route; key shown once.
    created = authed_client.post("/api/widget/key", json={}).get_json()
    assert created["success"] and created["key"].startswith("kv_")
    assert store.key_hash == hash_widget_key(created["key"])
    assert created["key"] not in store.key_hash
    # Wrong key refused; right key (query and header) works.
    assert authed_client.get("/api/widget/feed?key=kv_nope").status_code == 401
    ok = authed_client.get(created["feed_path"])
    assert ok.status_code == 200
    assert ok.get_json()["brief"]["headline"] == "Headline"
    assert "private" in ok.headers.get("Cache-Control", "")
    header_ok = authed_client.get(
        "/api/widget/feed", headers={"X-Kaivor-Key": created["key"]})
    assert header_ok.status_code == 200
    # Regenerate invalidates the old key; revoke switches feed off.
    newer = authed_client.post("/api/widget/key", json={}).get_json()
    assert authed_client.get(created["feed_path"]).status_code == 401
    assert authed_client.get(newer["feed_path"]).status_code == 200
    assert authed_client.delete("/api/widget/key").get_json()["revoked"]
    assert authed_client.get(newer["feed_path"]).status_code == 401


def test_brief_headline_extraction():
    md = ("# Daily Brief\n\n## Weather\n- Cloudy\n\n"
          "## UK News Headlines\n"
          "- **Big story** happens [Guardian](https://example.com/x)\n"
          "- Second story\n")
    assert main._brief_headline(md) == "Big story happens Guardian"
    assert main._brief_headline("") == ""
    assert main._brief_headline("- Only bullet\n") == "Only bullet"


# --- Pack 3: deal keywords ------------------------------------------

def test_keyword_matching_boundaries_and_plurals():
    assert keyword_matches("Kindle", "Kindle Paperwhite deal")
    assert not keyword_matches("kindle", "the fire kindled slowly")
    assert keyword_matches("charger", "Two USB chargers for £9")
    assert keyword_matches("45W charger", "Anker 45W charger £18.99")
    assert not keyword_matches("45W charger", "45W cable and a charger")
    assert not keyword_matches("", "anything")


def test_deal_matches_only_deals_with_stable_dedupe():
    articles = [
        {"category": "Deals", "title": "Seiko 5 watch £149",
         "description": "Automatic", "link": "https://example.com/a"},
        {"category": "World", "title": "Seiko factory news",
         "description": "", "link": "https://example.com/b"},
        {"category": "Deals", "title": "Seiko 5 watch £149",
         "description": "Automatic", "link": "https://example.com/a"},
    ]
    matches = find_deal_matches(articles, ["Seiko"])
    assert len(matches) == 1  # world excluded, duplicate deduped
    again = find_deal_matches(articles, ["seiko"])
    assert again[0]["dedupe_key"] == matches[0]["dedupe_key"]


def test_deal_keyword_routes_and_alert_dispatch(authed_client, monkeypatch):
    store = _fake(monkeypatch)
    monkeypatch.setattr(main, "_start_deal_keyword_check", lambda articles: None)
    assert authed_client.get("/api/deal-keywords").get_json()["keywords"] == []
    added = authed_client.post("/api/deal-keywords",
                               json={"keyword": "Seiko"}).get_json()
    assert added["success"]
    # Duplicate add is idempotent.
    authed_client.post("/api/deal-keywords", json={"keyword": "seiko"})
    assert len(store.keywords) == 1
    assert authed_client.post(
        "/api/deal-keywords", json={"keyword": "x"}).status_code == 400

    dispatched = []
    monkeypatch.setattr(main, "record_and_dispatch",
                        lambda *a, **k: dispatched.append((a, k)) or
                        {"recorded": True})
    result = main._run_deal_keyword_check([
        {"category": "Deals", "title": "Seiko deal",
         "description": "", "link": "https://example.com/a"}])
    assert result["fired"] == ["Seiko"]
    assert dispatched[0][0][0] == "deals"
    assert dispatched[0][1]["dedupe_key"].startswith("deal-kw-")

    removed = authed_client.delete(
        "/api/deal-keywords/%d" % added["keyword"]["id"])
    assert removed.get_json()["success"]


def test_deals_push_default_off():
    assert DEFAULT_PREFS["deals"] is False
    assert DEFAULT_PREFS["price"] is True
    noon = datetime(2026, 12, 17, 12, 0, tzinfo=ZoneInfo("Europe/London"))
    # Existing subscriptions without a deals pref: no buzz.
    assert not subscription_wants({"prefs": {}}, "deals", noon)
    assert subscription_wants({"prefs": {"deals": True}}, "deals", noon)
    assert subscription_wants({"prefs": {}}, "price", noon)


# --- Pack 4: tools ----------------------------------------------------

def test_tool_cleaning_and_summary():
    tool = clean_tool({"name": " Drill ", "location": "garage",
                       "cost": "129.999", "lent_out": True,
                       "lent_to": "Dave", "lent_since": "2026-12-01",
                       "purchase_date": "not-a-date"})
    assert tool["name"] == "Drill"
    assert tool["location"] == "garage"  # free text kept
    assert tool["cost"] == 130.0
    assert tool["purchase_date"] is None
    summary = tools_summary([tool, {"cost": None, "lent_out": False}])
    assert summary == {"count": 2, "lent_out": 1,
                       "total_value": 130.0, "costed_count": 1}


def test_tool_crud_routes(authed_client, monkeypatch):
    _fake(monkeypatch)
    assert authed_client.post("/api/tools", json={}).status_code == 400
    added = authed_client.post("/api/tools", json={
        "name": "Impact driver", "location": "van", "serial": "SN123",
        "cost": 99.99}).get_json()
    assert added["success"] and added["item"]["serial"] == "SN123"
    tool_id = added["item"]["id"]
    listed = authed_client.get("/api/tools").get_json()
    assert listed["summary"]["count"] == 1
    assert listed["summary"]["total_value"] == 99.99
    updated = authed_client.put("/api/tools/%d" % tool_id, json={
        "name": "Impact driver", "location": "site", "lent_out": True,
        "lent_to": "Dave"}).get_json()
    assert updated["item"]["lent_out"] is True
    assert authed_client.delete("/api/tools/%d" % tool_id).get_json()["success"]
    assert authed_client.delete("/api/tools/%d" % tool_id).status_code == 404


# --- Pack 5: quotes ---------------------------------------------------

def test_quote_maths_vat_toggle_and_text():
    data = {"customer": "Mrs Smith", "job": "Fence repair",
            "lines": [{"label": "Labour (days)", "qty": 2, "rate": 250},
                      {"label": "Materials", "qty": 1, "rate": 80.50},
                      {"label": "Mileage (miles)", "qty": 40, "rate": 0.45}],
            "vat_on": False, "vat_rate": 20, "validity": "30 days"}
    quote = compute_quote(data)
    assert quote["subtotal"] == 598.50
    assert quote["vat"] == 0 and quote["total"] == 598.50
    with_vat = compute_quote({**data, "vat_on": True})
    assert with_vat["vat"] == 119.70
    assert with_vat["total"] == 718.20
    text = quote_as_text(data)
    assert "Mrs Smith" in text and "Total: £598.50" in text
    assert "VAT" not in text
    assert "VAT (20%): £119.70" in quote_as_text({**data, "vat_on": True})


def test_quote_crud_and_preview(authed_client, monkeypatch):
    _fake(monkeypatch)
    monkeypatch.setattr(main, "_cis_quarter_miles_reference",
                        lambda: {"quarter_start": "2026-10-01", "miles": 123.4})
    payload = {"customer": "Dave", "job": "Gate",
               "lines": [{"label": "Labour (days)", "qty": 1, "rate": 200}]}
    saved = authed_client.post("/api/quotes", json=payload).get_json()
    assert saved["success"] and saved["quote"]["quote"]["total"] == 200
    assert "Total: £200.00" in saved["text"]
    listed = authed_client.get("/api/quotes").get_json()
    assert listed["cis_miles_reference"]["miles"] == 123.4
    quote_id = saved["quote"]["id"]
    updated = authed_client.put("/api/quotes/%d" % quote_id, json={
        **payload, "vat_on": True, "vat_rate": 20}).get_json()
    assert updated["quote"]["quote"]["total"] == 240
    preview = authed_client.post("/api/quotes/preview", json=payload).get_json()
    assert preview["quote"]["total"] == 200
    assert authed_client.delete("/api/quotes/%d" % quote_id).get_json()["success"]


# --- PIN gating + UI surfaces ----------------------------------------

def test_fp163_personal_routes_pin_gated(monkeypatch):
    _fake(monkeypatch)
    monkeypatch.setenv("KAIVOR_READING_PIN", "test-pin-1234")
    monkeypatch.setenv("KAIVOR_SESSION_SECRET", "x" * 40)
    client = main.app.test_client()
    for path in ("/api/widget/key", "/api/deal-keywords",
                 "/api/tools", "/api/quotes"):
        assert client.get(path).status_code == 401, path
    assert client.post("/api/quotes/preview", json={}).status_code == 401
    # Widget feed without a key: 401, no personal payload.
    feed = client.get("/api/widget/feed")
    assert feed.status_code == 401
    assert b"sleep" not in feed.data.lower()


def test_fp163_ui_surfaces_and_offline_store():
    html = _read("templates", "index.html")
    for marker in ('id="hub-tools"', 'id="hub-quotes"', 'id="hub-offline"',
                   "showTools", "showQuotes", "showOfflineQueue",
                   "saveOffline(this)", "indexedDB.open('kaivor-offline'",
                   "clearOfflineQueue", "fp163SettingsCardsHtml",
                   "createWidgetKey", "addDealKeyword",
                   "switchRow('deals'", "deals: false",
                   "loadMorningHubTools()", "loadMorningHubQuotes()",
                   "loadMorningHubOffline()"):
        assert marker in html, marker
    # Bottom-nav glyphs unchanged.
    for glyph in ("🌅", "📰", "🌤️", "💬", "★", "📚"):
        assert glyph in html
    sw = _read("static", "service-worker.js")
    assert "fp163-v1" in sw
    # SW still network-only for personal APIs; offline store is page-side.
    assert "url.pathname.startsWith('/api/')" in sw
    assert "/api/widget/feed" not in sw.split("SWR_PATHS")[1].split("]")[0]
