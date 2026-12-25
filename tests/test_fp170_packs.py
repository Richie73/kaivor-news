"""FP170 packs 3+4: system-health Hub tile + selling tracker."""
import os
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import main
from fp170_packs import (
    build_system_health, clean_selling_item, selling_summary,
)

ROOT = os.path.join(os.path.dirname(__file__), "..")
NOW = datetime(2026, 12, 21, 18, 0, tzinfo=timezone.utc)


def _iso(hours_ago):
    return (NOW - timedelta(hours=hours_ago)).isoformat()


def _green_parts():
    return {
        "brief": {"count": 7, "clean": 7, "with_warnings": 0,
                  "latest_at": _iso(12), "latest_warnings": []},
        "gigs": {"synced_count": 2, "priced_count": 2,
                 "last_synced_at": _iso(8),
                 "prices_checked_at": _iso(8)},
        "reading": {"synced_at": _iso(1), "total_books": 3,
                    "pending": 0},
        "alerts": {"configured": True, "subscriptions": 1,
                   "alert_count": 2, "last_alert_at": _iso(3),
                   "last_alert_type": "brief"},
        "amazon": {"tracked": 1, "last_checked_at": _iso(10)},
    }


# ---- Pack 3 pure logic ----

def test_system_health_all_green():
    out = build_system_health(_green_parts(), now=NOW)
    assert out["overall"] == "green"
    assert out["attention"] == []
    assert [c["key"] for c in out["checks"]] == [
        "brief", "gigs", "reading", "alerts", "amazon"]
    assert all(c["state"] == "ok" for c in out["checks"])
    assert out["notifications"] == {"vapid_configured": True,
                                    "subscriptions": 1}


def test_system_health_amber_honest_unknowns():
    parts = _green_parts()
    parts["brief"] = None  # assistant did not answer
    parts["gigs"] = {"synced_count": 2, "priced_count": 0,
                     "last_synced_at": _iso(8),
                     "prices_checked_at": None}
    parts["reading"] = {"synced_at": None, "total_books": 0,
                        "pending": 0}
    parts["alerts"] = {"configured": True, "subscriptions": 0,
                       "alert_count": 0, "last_alert_at": None,
                       "last_alert_type": None}
    parts["amazon"] = {"tracked": 0, "last_checked_at": None}
    out = build_system_health(parts, now=NOW)
    assert out["overall"] == "amber"
    by_key = {c["key"]: c for c in out["checks"]}
    assert by_key["brief"]["state"] == "unknown"
    assert by_key["gigs"]["state"] == "warn"
    assert "not checked yet" in by_key["gigs"]["detail"]
    assert by_key["reading"]["state"] == "unknown"
    assert "unknown" in by_key["reading"]["detail"]
    assert by_key["alerts"]["state"] == "warn"
    assert "No phone is subscribed" in by_key["alerts"]["detail"]
    # Nothing tracked is not a fault, and credits are never invented.
    assert by_key["amazon"]["state"] == "ok"
    assert "not visible in Kaivor" in by_key["amazon"]["detail"]
    assert "credits" not in str(out.get("amazon_credits"))


def test_system_health_stale_and_warnings_warn():
    parts = _green_parts()
    parts["brief"] = {"count": 7, "clean": 6, "with_warnings": 1,
                      "latest_at": _iso(12),
                      "latest_warnings": ["No source links"]}
    parts["reading"] = {"synced_at": "2026-12-19 10:00:00",
                        "total_books": 3, "pending": 1}
    parts["amazon"] = {"tracked": 2, "last_checked_at": None}
    out = build_system_health(parts, now=NOW)
    by_key = {c["key"]: c for c in out["checks"]}
    assert out["overall"] == "amber"
    assert by_key["brief"]["state"] == "warn"
    assert "No source links" in by_key["brief"]["detail"]
    assert by_key["reading"]["state"] == "warn"  # naive ts parsed
    assert by_key["amazon"]["state"] == "warn"
    assert "none checked yet" in by_key["amazon"]["detail"]


# ---- Pack 4 pure logic ----

def test_selling_cleaning_and_summary():
    item = clean_selling_item({
        "item": "  Ghost card ", "platform": "eBay",
        "list_price": "149.99", "floor_price": 110,
        "expected_price": "130", "postage": 9.99,
        "status": "Listed", "listing_title": " Title ",
        "listing_text": " Body ", "notes": " Photos ",
    })
    assert item["item"] == "Ghost card"
    assert item["platform"] == "ebay" and item["status"] == "listed"
    assert item["list_price"] == 149.99 and item["floor_price"] == 110.0
    bad = clean_selling_item({"item": "x", "platform": "etsy",
                              "status": "pending", "list_price": -5,
                              "floor_price": "soon"})
    assert bad["platform"] == "other"
    assert bad["status"] == "not listed"
    assert bad["list_price"] is None and bad["floor_price"] is None

    summary = selling_summary([
        {"status": "listed", "list_price": 149.99,
         "expected_price": 130},
        {"status": "not listed", "list_price": 18,
         "expected_price": 15},
        {"status": "offer", "list_price": 54.99,
         "expected_price": None},
        {"status": "sold", "list_price": 10, "expected_price": 10},
    ])
    assert summary["count"] == 4
    assert summary["by_status"] == {"not listed": 1, "listed": 1,
                                    "offer": 1, "sold": 1}
    assert summary["expected_total"] == 199.99  # sold excluded
    assert summary["listed_value"] == 204.98
    assert selling_summary([])["expected_total"] == 0


# ---- Routes: PIN gate ----

def test_fp170_routes_pin_gated(monkeypatch):
    monkeypatch.setenv("KAIVOR_READING_PIN", "test-pin-1234")
    monkeypatch.setenv("KAIVOR_SESSION_SECRET", "s" * 40)
    client = main.app.test_client()
    assert client.get("/api/hub/system-health").status_code == 401
    assert client.get("/api/selling").status_code == 401
    assert client.post("/api/selling", json={"item": "x"}).status_code == 401
    assert client.put("/api/selling/1",
                      json={"status": "listed"}).status_code == 401
    assert client.delete("/api/selling/1").status_code == 401


class _FakeStore:
    def __init__(self, **methods):
        self.__dict__.update(methods)


def test_system_health_route_aggregates_real_sources(
        authed_client, monkeypatch):
    recent = (datetime.now(timezone.utc)
              - timedelta(hours=2)).isoformat()
    briefs = [{"id": "1", "title": "Daily Brief",
               "created_at": recent,
               "content_markdown": "## Weather\nDry\n## UK News\n"
               "* S. [BBC](https://www.bbc.co.uk/1)\n## Football\n* M.\n"}]
    monkeypatch.setattr(main, "_fetch_assistant_briefs",
                        lambda limit, q="": briefs)
    monkeypatch.setattr(main, "gig_prices_store_or_none", lambda: _FakeStore(
        list_gigs=lambda: [{"artist": "Trivium", "price_min": None,
                            "synced_at": recent}]))
    monkeypatch.setattr(main, "hardcover_store_or_none", lambda: _FakeStore(
        list_shelves=lambda: {"synced_at": recent,
                              "counts": {"currently-reading": 1},
                              "pending_adds": []}))
    monkeypatch.setattr(main, "push_store_or_none", lambda: _FakeStore(
        list_alerts=lambda limit=30: [],
        list_subscriptions=lambda: [{"endpoint": "https://push.example/x"}]))
    monkeypatch.setattr(main, "vapid_config",
                        lambda: {"configured": True, "public": "x"})
    monkeypatch.setattr(main, "shopping_store_or_none", lambda: _FakeStore(
        list_items=lambda: []))
    data = authed_client.get("/api/hub/system-health").get_json()
    assert data["success"] is True
    by_key = {c["key"]: c for c in data["checks"]}
    assert by_key["brief"]["state"] == "ok"
    assert by_key["gigs"]["state"] == "warn"  # prices not checked yet
    assert by_key["reading"]["state"] == "ok"
    assert by_key["alerts"]["state"] == "ok"
    assert by_key["amazon"]["state"] == "ok"
    assert data["overall"] == "amber"
    assert data["attention"] == ["Gig sync"]
    # Subscription endpoints are counted, never returned.
    assert b"push.example" not in authed_client.get(
        "/api/hub/system-health").data


def test_system_health_route_source_failure_is_unknown_not_500(
        authed_client, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("down")
    monkeypatch.setattr(main, "_fetch_assistant_briefs", boom)
    monkeypatch.setattr(main, "gig_prices_store_or_none", lambda: None)
    monkeypatch.setattr(main, "hardcover_store_or_none", lambda: None)
    monkeypatch.setattr(main, "push_store_or_none", lambda: None)
    monkeypatch.setattr(main, "shopping_store_or_none", lambda: None)
    res = authed_client.get("/api/hub/system-health")
    assert res.status_code == 200
    data = res.get_json()
    assert data["overall"] == "amber"
    assert all(c["state"] == "unknown" for c in data["checks"])


class FakeSellingStore:
    """In-memory stand-in with the real store's merge semantics."""

    def __init__(self):
        self.items = []
        self.next_id = 1

    def list_items(self):
        return [dict(i) for i in self.items]

    def add_item(self, data):
        item = {"id": self.next_id, **clean_selling_item(data)}
        self.next_id += 1
        self.items.append(item)
        return dict(item)

    def update_item(self, item_id, data):
        for item in self.items:
            if item["id"] == item_id:
                merged = dict(item)
                merged.update(data)
                item.update(clean_selling_item(merged))
                return dict(item)
        return None

    def delete_item(self, item_id):
        before = len(self.items)
        self.items = [i for i in self.items if i["id"] != item_id]
        return len(self.items) < before


def test_selling_crud_and_status_change(authed_client, monkeypatch):
    store = FakeSellingStore()
    monkeypatch.setattr(main, "fp170_store_or_none", lambda: store)
    empty = authed_client.get("/api/selling").get_json()
    assert empty["items"] == [] and empty["summary"]["count"] == 0
    assert empty["statuses"] == ["not listed", "listed", "offer", "sold"]

    assert authed_client.post(
        "/api/selling", json={"item": "  "}).status_code == 400
    created = authed_client.post("/api/selling", json={
        "item": "Ghost signed card", "platform": "ebay",
        "list_price": 149.99, "floor_price": 110,
        "expected_price": 130, "postage": 9.99,
        "status": "not listed", "listing_title": "Ghost Title",
        "listing_text": "Listing body", "notes": "Back photo",
    }).get_json()["item"]
    assert created["id"] == 1 and created["floor_price"] == 110.0

    # Status-only PUT keeps the listing copy (merge update).
    updated = authed_client.put(
        "/api/selling/1", json={"status": "listed"}).get_json()["item"]
    assert updated["status"] == "listed"
    assert updated["listing_text"] == "Listing body"
    assert authed_client.put(
        "/api/selling/1", json={"item": ""}).status_code == 400
    assert authed_client.put(
        "/api/selling/99", json={"status": "sold"}).status_code == 404

    listing = authed_client.get("/api/selling").get_json()
    assert listing["summary"]["by_status"]["listed"] == 1
    assert listing["summary"]["expected_total"] == 130

    assert authed_client.delete("/api/selling/1").status_code == 200
    assert authed_client.delete("/api/selling/1").status_code == 404
    assert authed_client.get("/api/selling").get_json()["items"] == []


def test_selling_store_sql_is_rls_create_on_first_use():
    source = open(os.path.join(ROOT, "fp170_store.py"),
                  encoding="utf-8").read()
    assert "CREATE TABLE IF NOT EXISTS public.selling_items" in source
    assert "ENABLE ROW LEVEL SECURITY" in source
    assert "CREATE POLICY" not in source
    # Starts empty: no seed rows in code.
    assert "INSERT INTO public.selling_items" in source
    assert source.count("INSERT INTO") == 1


# ---- Template / render ----

def test_template_markers_hub_only_glyphs_freedium_sw():
    html = open(os.path.join(ROOT, "templates", "index.html"),
                encoding="utf-8").read()
    for marker in ('id="hub-system-health-card"', 'id="hub-selling-card"',
                   "/api/hub/system-health", "/api/selling",
                   "loadMorningHubSystemHealth", "loadMorningHubSelling",
                   "showSelling", "copySellingText", "Copy listing",
                   "Copy title", "Notification.permission",
                   "pushManager.getSubscription",
                   "Tap for detail", "fp170-dot"):
        assert marker in html, marker
    # Both tiles live inside the Hub section, once each.
    hub_start = html.index('id="morning-hub-section"')
    hub_end = html.index('id="status"', hub_start)
    for card in ('id="hub-system-health-card"', 'id="hub-selling-card"'):
        assert html.count(card) == 1
        assert hub_start < html.index(card) < hub_end
    for glyph in ("🌅", "📰", "🌤️", "💬", "★", "📚"):
        assert glyph in html
    assert "Freedium" in html
    assert "SERPAPI" not in html
    sw = open(os.path.join(ROOT, "static", "service-worker.js"),
              encoding="utf-8").read()
    assert "fp182f-v1" in sw


def test_homepage_renders_hub_tiles_once():
    article = {
        "id": "fp170-home-1", "title": "Health tile test",
        "source": "Example Publisher", "category": "World",
        "cluster_id": "cluster-1", "source_count": 1,
        "report_count": 1, "repeated_same_source_reports": 0,
        "story_sources": [], "importance_score": 50,
        "importance_label": "Medium", "confidence_score": 50,
        "confidence_label": "Low", "relevance_score": 50,
        "relevance_label": "Medium", "sport_focus": "other",
        "published_ts": 0, "published": "Recent",
        "link": "https://example.com/story",
        "feed_tier": "supplemental", "feed_url": "https://example.com/feed",
        "evidence_status": "Single-source",
    }
    with patch.object(main, "_ensure_news_refresh_started"):
        with patch.object(main, "_news_cache",
                          {"articles": [article],
                           "last_updated": 1794546000}):
            with patch.object(main, "_finance_cache", {"data": {}}):
                with patch.object(main, "load_saved_articles",
                                  return_value=[]):
                    response = main.app.test_client().get("/")
    assert response.status_code == 200
    body = response.data.decode("utf-8", "replace")
    assert body.count('id="hub-system-health-card"') == 1
    assert body.count('id="hub-selling-card"') == 1
    assert body.count('id="hub-system-health"') == 1
    assert body.count('id="hub-selling"') == 1
    hub = body[body.index('id="morning-hub-section"'):]
    hub = hub[:hub.index('id="status"')]
    assert "System Health" in hub and "Selling" in hub
    for glyph in ("🌅", "📰", "🌤️", "💬", "★", "📚"):
        assert glyph in body
