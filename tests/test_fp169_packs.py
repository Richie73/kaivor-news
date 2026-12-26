"""FP169: Amazon auto-prices, brief quality + PIN archive, gig
price-change alerts, Hands card proxy, Christmas tile."""
import os
from datetime import date, datetime, timedelta, timezone

import main
from fp169_packs import (
    analyse_brief, brief_quality_summary, christmas_tile_state,
    extract_asin, gig_price_changes, is_amazon_item,
    normalise_hands_status, validate_amazon_sync,
)

ROOT = os.path.join(os.path.dirname(__file__), "..")
NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)


# ---- Pack 1 pure logic ----

def test_asin_extraction_and_amazon_detection():
    assert extract_asin("https://www.amazon.co.uk/dp/B0CXYZ1234?tag=x") == "B0CXYZ1234"
    assert extract_asin("https://www.amazon.co.uk/gp/product/B0CXYZ1234") == "B0CXYZ1234"
    assert extract_asin("https://www.amazon.co.uk/s?k=rammstein+zeit+vinyl") is None
    assert is_amazon_item({"store": "Amazon", "url": ""})
    assert is_amazon_item({"store": "", "url": "https://www.amazon.co.uk/dp/B0CXYZ1234"})
    assert not is_amazon_item({"store": "Argos", "url": "https://www.argos.co.uk/product/1"})


def test_amazon_sync_validation_failures_never_accepted():
    accepted, rejected = validate_amazon_sync({"results": [
        {"item_id": 1, "asin": "B0CXYZ1234", "price": 19.99,
         "currency": "GBP", "checked_at": "2026-12-20T10:00:00Z",
         "source": "serpapi-amazon"},
        {"item_id": 2, "price": 5, "status": "not_found"},
        {"item_id": 3, "price": None},
        {"item_id": 4, "price": 10, "currency": "USD"},
        {"item_id": 5, "price": -1},
        {"item_id": 6, "price": 10, "checked_at": "2999-01-01T00:00:00Z"},
        {"price": 10},
    ]}, now=NOW)
    assert len(accepted) == 1
    assert accepted[0]["price"] == 19.99
    assert accepted[0]["source"] == "serpapi-amazon"
    assert len(rejected) == 6


# ---- Pack 2 pure logic ----

def test_brief_quality_links_sections_warnings():
    good = {"title": "Daily Brief", "created_at": "2026-12-20T06:00:00Z",
            "content_markdown": "# Brief\n## Weather\nDry.\n## UK News\n"
            "* Story. [BBC](https://www.bbc.co.uk/news/1)\n"
            "## Football\n* Match. [Sky](https://www.skysports.com/2)\n"}
    bad = {"title": "Daily Brief", "created_at": "2026-12-19T06:00:00Z",
           "content_markdown": "# Brief\n## UK News\n* No links here.\n"
           "* Dup. [A](https://example.com/x) [B](https://example.com/x)\n"}
    row = analyse_brief(good)
    assert row["ok"] and row["unique_links"] == 2 and row["section_count"] == 3
    summary = brief_quality_summary([good, bad])
    assert summary["clean"] == 1 and summary["with_warnings"] == 1
    assert any("duplicate" in w for w in summary["briefs"][1]["warnings"])


# ---- Pack 3 pure logic ----

def test_gig_price_changes_only_real_moves():
    previous = [
        {"artist": "Trivium", "event": "Trivium", "date": "2027-04-02",
         "price_min": 45.0},
        {"artist": "Bruce Dickinson", "event": "Bruce", "date": "2027-11-30",
         "price_min": None},
        {"artist": "Ghost", "event": "Ghost", "date": "2027-05-01",
         "price_min": 60.0},
    ]
    incoming = [
        {"artist": "Trivium", "event": "Trivium", "date": "2027-04-02",
         "price_min": 39.5, "venue": "Co-op Live"},
        {"artist": "Bruce Dickinson", "event": "Bruce", "date": "2027-11-30",
         "price_min": 55.0},
        {"artist": "Ghost", "event": "Ghost", "date": "2027-05-01",
         "price_min": 60.0},
    ]
    changes = gig_price_changes(previous, incoming)
    assert len(changes) == 1  # first pricing + unchanged never alert
    assert changes[0]["direction"] == "drop"
    assert changes[0]["dedupe_key"] == "gig-price-trivium-2027-04-02-45.00-39.50"


# ---- Pack 4/5 pure logic ----

def test_hands_status_normalisation_defensive():
    assert normalise_hands_status(
        {"enabled": True, "last_task": "Opened Spotify"})["enabled"] is True
    assert normalise_hands_status({"kill_switch": True})["enabled"] is False
    assert normalise_hands_status({})["enabled"] is None
    assert normalise_hands_status(
        {"hands": {"paused": True, "last_task": {"summary": "Typed text"}}}
    )["last_task"] == "Typed text"


def test_hands_status_exact_assistant_contract():
    out = normalise_hands_status({
        "success": True, "enabled": False, "configured": True,
        "storage": "supabase",
        "last_task": {"summary": "Opened Spotify",
                      "at": "2026-12-20T17:00:00Z"},
        "log": [{"at": "2026-12-20T17:00:00Z", "status": "done",
                 "summary": "Opened Spotify"}, "kill switch off"],
    })
    assert out["success"] is True and out["enabled"] is False
    assert out["configured"] is True and out["storage"] == "supabase"
    assert out["last_task"] == "Opened Spotify"
    assert out["last_task_at"] == "2026-12-20T17:00:00Z"
    assert out["log"][0]["summary"] == "Opened Spotify"
    assert out["log"][1] == "kill switch off"
    empty = normalise_hands_status({})
    assert empty["configured"] is None and empty["storage"] is None
    assert empty["log"] == []


def test_christmas_tile_gate_expires_27_dec():
    assert christmas_tile_state(date(2026, 12, 20))["days_to_christmas"] == 5
    assert christmas_tile_state(date(2026, 12, 25))["is_christmas_day"]
    assert christmas_tile_state(date(2026, 12, 26))["visible"]
    assert not christmas_tile_state(date(2026, 12, 27))["visible"]
    assert not christmas_tile_state(date(2027, 12, 20))["visible"]


# ---- Routes ----

class FakeShoppingStore:
    def __init__(self):
        self.items = [
            {"id": 1, "name": "Kindle book", "store": "Amazon",
             "url": "https://www.amazon.co.uk/dp/B0CXYZ1234",
             "price": 24.99, "target_price": 20.0, "bought": False,
             "checkable": False, "last_checked": "2026-12-19 10:00:00"},
            {"id": 2, "name": "Pad", "store": "Argos",
             "url": "https://www.argos.co.uk/product/1",
             "price": 39.99, "target_price": None, "bought": False,
             "checkable": True, "last_checked": None},
        ]

    def list_items(self):
        return [dict(i) for i in self.items]

    def update_item(self, item_id, **fields):
        for item in self.items:
            if item["id"] == item_id:
                item.update(fields)
                return dict(item)
        return None


class FakeHistoryStore:
    def __init__(self):
        self.points = []

    def record(self, item_id, price, checked_at=None, source="", currency="GBP"):
        self.points.append((item_id, price, source, currency))
        return True

    def latest_sources(self):
        return {}


def _cron(monkeypatch):
    monkeypatch.setenv("KAIVOR_CRON_TOKEN", "test-cron-token")
    return {"Authorization": "Bearer test-cron-token"}


def test_amazon_cron_routes_require_token(monkeypatch):
    monkeypatch.setenv("KAIVOR_CRON_TOKEN", "test-cron-token")
    client = main.app.test_client()
    assert client.get("/api/cron/amazon-tracked").status_code == 401
    assert client.post("/api/cron/amazon-prices-sync", json={}).status_code == 401


def test_amazon_tracked_and_sync_updates_never_on_failure(monkeypatch):
    store, history, alerts = FakeShoppingStore(), FakeHistoryStore(), []
    monkeypatch.setattr(main, "shopping_store_or_none", lambda: store)
    monkeypatch.setattr(main, "price_history_store_or_none", lambda: history)
    monkeypatch.setattr(main, "_notify_price_drop", lambda *a: None)
    monkeypatch.setattr(main, "record_and_dispatch",
                        lambda *a, **k: alerts.append((a, k)) or {"recorded": True})
    client = main.app.test_client()
    headers = _cron(monkeypatch)
    tracked = client.get("/api/cron/amazon-tracked", headers=headers).get_json()
    assert tracked["count"] == 1
    assert tracked["items"][0]["asin"] == "B0CXYZ1234"

    checked = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    res = client.post("/api/cron/amazon-prices-sync", headers=headers, json={
        "results": [
            {"asin": "B0CXYZ1234", "price": 19.99, "currency": "GBP",
             "checked_at": checked, "source": "serpapi-amazon"},
            {"item_id": 1, "price": 1.0, "status": "error"},
            {"item_id": 2, "price": 1.0, "currency": "GBP",
             "checked_at": checked},
        ]}).get_json()
    assert res["updated_count"] == 1
    assert store.items[0]["price"] == 19.99  # failure did not overwrite
    assert store.items[1]["price"] == 39.99  # non-Amazon untouched
    assert history.points == [(1, 19.99, "serpapi-amazon", "GBP")]
    assert res["hits"] and alerts  # target crossing alerted

    # A stale result never overwrites the newer check.
    stale = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
    res = client.post("/api/cron/amazon-prices-sync", headers=headers, json={
        "results": [{"item_id": 1, "price": 9.99, "checked_at": stale}]})
    assert res.get_json()["updated_count"] == 0
    assert store.items[0]["price"] == 19.99


def test_archive_and_brief_quality_pin_gated(monkeypatch):
    monkeypatch.setenv("KAIVOR_READING_PIN", "test-pin-1234")
    monkeypatch.setenv("KAIVOR_SESSION_SECRET", "s" * 40)
    client = main.app.test_client()
    assert client.get("/api/hub/briefs-archive").status_code == 401
    assert client.get("/api/hub/brief-quality").status_code == 401
    assert client.get("/api/hub/hands").status_code == 401
    assert client.post("/api/hub/hands/control",
                       json={"enabled": False}).status_code == 401


def test_brief_quality_and_archive_authed(authed_client, monkeypatch):
    briefs = [{"id": "1", "title": "Daily Brief",
               "created_at": "2026-12-20T06:00:00Z",
               "content_markdown": "## Weather\nDry\n## UK News\n"
               "* S. [BBC](https://www.bbc.co.uk/1)\n## Football\n* M.\n"}]
    monkeypatch.setattr(main, "_fetch_assistant_briefs",
                        lambda limit, q="": briefs)
    quality = authed_client.get("/api/hub/brief-quality").get_json()
    assert quality["count"] == 1 and quality["clean"] == 1
    archive = authed_client.get("/api/hub/briefs-archive?limit=30").get_json()
    assert archive["count"] == 1


def test_hands_unavailable_honestly_without_token(authed_client, monkeypatch):
    monkeypatch.delenv("KAIVOR_CRON_TOKEN", raising=False)
    monkeypatch.delenv("HANDS_TOKEN", raising=False)
    monkeypatch.delenv("CRON_SECRET", raising=False)
    data = authed_client.get("/api/hub/hands").get_json()
    assert data["available"] is False and "KAIVOR_CRON_TOKEN" in data["reason"]
    assert data["configured"] is None and data["log"] == []
    res = authed_client.post("/api/hub/hands/control", json={"enabled": False})
    assert res.status_code == 503


class FakeAssistantResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def test_assistant_proxies_send_cron_token_server_side(
        authed_client, monkeypatch):
    monkeypatch.setenv("KAIVOR_CRON_TOKEN", "test-cron-token")
    calls = []

    def fake_get(url, params=None, headers=None, timeout=None):
        calls.append(("GET", url, params, headers, None))
        if url.endswith("/hands/status"):
            return FakeAssistantResponse({
                "success": True, "enabled": True, "configured": True,
                "storage": "supabase", "last_task": "Opened Spotify",
                "log": ["enabled"]})
        return FakeAssistantResponse({"success": True, "briefs": [{
            "id": "1", "title": "Daily Brief",
            "created_at": "2026-12-20T06:00:00Z",
            "content_markdown": "## Weather\nDry\n## UK News\n"
            "* S. [BBC](https://www.bbc.co.uk/1)\n## Football\n* M.\n"}]})

    def fake_post(url, headers=None, json=None, timeout=None):
        calls.append(("POST", url, None, headers, json))
        return FakeAssistantResponse({
            "success": True, "enabled": False, "configured": True,
            "storage": "supabase", "last_task": None, "log": []})

    monkeypatch.setattr(main.requests, "get", fake_get)
    monkeypatch.setattr(main.requests, "post", fake_post)

    hands = authed_client.get("/api/hub/hands")
    assert hands.get_json()["enabled"] is True
    assert hands.get_json()["configured"] is True
    assert hands.get_json()["log"] == ["enabled"]
    control = authed_client.post("/api/hub/hands/control",
                                 json={"enabled": False})
    assert control.get_json()["enabled"] is False
    quality = authed_client.get("/api/hub/brief-quality")
    assert quality.get_json()["count"] == 1
    archive = authed_client.get("/api/hub/briefs-archive?limit=30")
    assert archive.get_json()["count"] == 1

    # Every assistant call carries exactly the cron-token header;
    # the token itself never reaches the browser responses.
    assert [c[1].rsplit("/", 1)[-1] for c in calls] == [
        "status", "control", "briefs", "briefs"]
    for _method, _url, _params, headers, _json in calls:
        assert headers == {"X-Kaivor-Cron-Token": "test-cron-token"}
    # Hands control body is exactly {"enabled": bool}.
    assert calls[1][4] == {"enabled": False}
    for res in (hands, control, quality, archive):
        assert b"test-cron-token" not in res.data


def test_hands_control_rejects_non_bool_enabled(authed_client, monkeypatch):
    monkeypatch.setenv("KAIVOR_CRON_TOKEN", "test-cron-token")
    res = authed_client.post("/api/hub/hands/control",
                             json={"kill_switch": True})
    assert res.status_code == 400


class FakeGigStore:
    def __init__(self, gigs):
        self.gigs = gigs

    def list_gigs(self):
        return [dict(g) for g in self.gigs]

    def replace_gigs(self, gigs):
        self.gigs = gigs
        return len(gigs)


def test_gigs_sync_price_change_alerts_and_checked_at(monkeypatch):
    future = (date.today() + timedelta(days=90)).isoformat()
    store = FakeGigStore([{
        "artist": "Trivium", "event": "Trivium", "venue": "Co-op Live",
        "town": "Manchester", "date": future, "link": "", "image": "",
        "price_min": 45.0, "price_max": 60.0, "currency": "GBP",
        "price_note": "", "source": "ticketmaster",
        "synced_at": "2026-12-20T09:47:00+00:00"}])
    alerts = []
    monkeypatch.setattr(main, "gig_prices_store_or_none", lambda: store)
    monkeypatch.setattr(main, "record_and_dispatch",
                        lambda *a, **k: alerts.append((a, k)) or {"recorded": True})
    monkeypatch.setattr(main, "get_gigs",
                        lambda key: {"status": "not_configured", "gigs": []})
    client = main.app.test_client()
    headers = _cron(monkeypatch)
    payload = {"gigs": [{
        "artist": "Trivium", "event": "Trivium", "venue": "Co-op Live",
        "town": "Manchester", "date": future,
        "price_min": 39.5, "price_max": 60.0}]}
    res = client.post("/api/cron/gigs-sync", headers=headers,
                      json=payload).get_json()
    assert len(res["price_changes"]) == 1
    assert alerts and alerts[0][1]["dedupe_key"].startswith("gig-price-trivium-")
    # Re-syncing the same price alerts no second time.
    alerts.clear()
    client.post("/api/cron/gigs-sync", headers=headers, json=payload)
    assert not alerts
    # Prices-checked timestamp surfaces; unpriced store stays honest.
    store.gigs[0]["synced_at"] = "2026-12-21T09:47:00+00:00"
    data = client.get("/api/gigs", headers=headers).get_json()
    assert data["prices_checked_at"] == "2026-12-21T09:47:00+00:00"
    store.gigs[0]["price_min"] = None
    data = client.get("/api/gigs", headers=headers).get_json()
    assert data["prices_checked_at"] is None


def test_template_markers_glyphs_freedium_sw():
    html = open(os.path.join(ROOT, "templates", "index.html"),
                encoding="utf-8").read()
    for marker in ("fp169-brief-quality-card", "fp169-hands-card",
                   "fp169-christmas-card", "/api/hub/briefs-archive",
                   "Ticket prices not checked yet", "Auto-checked",
                   "Jobs run as normal on Christmas Day",
                   "removes itself on 27 Dec", "Freedium"):
        assert marker in html, marker
    assert "ASSISTANT + '/briefs" not in html  # archive no longer public-direct
    # Cron token is server-side only: never in browser code.
    assert "KAIVOR_CRON_TOKEN" not in html
    assert "X-Kaivor-Cron-Token" not in html
    assert "data.configured" in html and "data.log" in html
    for glyph in ("🌅", "📰", "🌤️", "💬", "★", "📚"):
        assert glyph in html
    sw = open(os.path.join(ROOT, "static", "service-worker.js"),
              encoding="utf-8").read()
    assert "fp182h-v1" in sw
    # SerpApi key must never enter Kaivor.
    assert "SERPAPI" not in html
    assert "SERPAPI_API_KEY" not in open(
        os.path.join(ROOT, "main.py"), encoding="utf-8").read()
