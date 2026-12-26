"""FP171: personal-data GETs PIN-gated; brief card via PIN proxy.

Before FP171 these reads were world-readable. Public news/weather/
markets/football reads stay open. The shared cron token also passes
the personal gate so scheduled syncs keep working.
"""
import os

import main

ROOT = os.path.join(os.path.dirname(__file__), "..")

PERSONAL_GETS = [
    "/api/prompts",
    "/api/todoist/tasks",
    "/api/shopping",
    "/api/shopping/1/history",
    "/api/gigs",
    "/api/relevance_profile",
    "/api/parcels",
    "/api/parcels/live",
    "/api/saved",
    "/api/receipts",
    "/api/hub/travel",
    "/api/sources",
    "/api/publisher-feeds",
    "/api/news-quality",
    "/api/hub/latest-brief",
]


def _locked_client(monkeypatch):
    monkeypatch.setenv("KAIVOR_READING_PIN", "test-pin-1234")
    monkeypatch.setenv("KAIVOR_SESSION_SECRET", "s" * 40)
    return main.app.test_client()


def test_personal_gets_locked_without_pin(monkeypatch):
    client = _locked_client(monkeypatch)
    for path in PERSONAL_GETS:
        response = client.get(path)
        assert response.status_code == 401, path
        assert "Unlock" in response.get_json()["error"], path


def test_personal_gets_pass_with_cron_token(monkeypatch):
    monkeypatch.setenv("KAIVOR_CRON_TOKEN", "cron-test-token")
    client = _locked_client(monkeypatch)
    headers = {"Authorization": "Bearer cron-test-token"}
    # Gate passes; downstream may 503 (no store configured in tests)
    # but must never 401 with the cron token.
    for path in ("/api/parcels", "/api/gigs", "/api/todoist/tasks"):
        assert client.get(path, headers=headers).status_code != 401, path
    bad = {"Authorization": "Bearer wrong"}
    assert client.get("/api/parcels", headers=bad).status_code == 401


def test_personal_gets_open_when_unlocked(authed_client, monkeypatch):
    monkeypatch.setattr(main, "load_saved_articles", lambda: [])
    monkeypatch.setattr(main, "load_receipts", lambda: [])
    monkeypatch.setattr(main, "load_profile", lambda: {"categories": {}})
    assert authed_client.get("/api/saved").status_code == 200
    assert authed_client.get("/api/receipts").status_code == 200
    data = authed_client.get("/api/relevance_profile").get_json()
    assert data["success"] is True


def test_latest_brief_proxy(authed_client, monkeypatch):
    seen = {}

    class _Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"success": True,
                    "brief": {"title": "Daily Brief",
                              "content_markdown": "## Weather\nDry",
                              "created_at": "2026-12-22T06:00:00Z"}}

    def fake_get(url, headers=None, timeout=None):
        seen["url"] = url
        seen["headers"] = headers or {}
        return _Response()

    monkeypatch.setenv("KAIVOR_CRON_TOKEN", "cron-test-token")
    monkeypatch.setattr(main.requests, "get", fake_get)
    data = authed_client.get("/api/hub/latest-brief").get_json()
    assert data["brief"]["title"] == "Daily Brief"
    assert seen["url"].endswith("/latest-brief")
    # Token rides server-to-server only.
    assert seen["headers"].get("X-Kaivor-Cron-Token") == "cron-test-token"


def test_public_reads_stay_open(monkeypatch):
    client = _locked_client(monkeypatch)
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/ticker").status_code == 200
    assert client.get("/api/football/scores").status_code == 200
    assert client.get("/api/weather/warnings").status_code == 200


def test_homepage_hides_personal_markers_when_locked(monkeypatch):
    client = _locked_client(monkeypatch)
    monkeypatch.setattr(main, "_ensure_news_refresh_started", lambda: None)
    with main._news_lock:
        old = list(main._news_cache.get("articles", []))
        main._news_cache["articles"] = [{
            "id": "a1", "title": "Story", "link": "https://example.com/1",
            "category": "UK", "source": "BBC", "published": "",
            "source_count": 1, "report_count": 1, "cluster_id": "c1",
            "published_ts": 0, "image_url": "", "description": "", "story_sources": ["BBC"],
            "importance_score": 5, "importance_label": "Medium",
            "confidence_score": 5, "confidence_label": "Medium",
            "evidence_status": "Single-source",
            "relevance_score": 9, "relevance_label": "High",
        }, {
            "id": "a2", "title": "CustomSourceSecretStory",
            "link": "https://example.com/2", "category": "UK",
            "source": "My Custom Feed", "published": "",
            "source_count": 1, "report_count": 1, "cluster_id": "c2",
            "published_ts": 0, "image_url": "", "description": "",
            "story_sources": ["My Custom Feed"], "feed_tier": "custom",
            "importance_score": 5, "importance_label": "Medium",
            "confidence_score": 5, "confidence_label": "Medium",
            "evidence_status": "Single-source",
            "relevance_score": 9, "relevance_label": "High",
        }]
    try:
        html = client.get("/").get_data(as_text=True)
    finally:
        with main._news_lock:
            main._news_cache["articles"] = old
    assert 'data-relevance-score="9"' not in html
    assert "CustomSourceSecretStory" not in html
    assert "🌅" in html and "📰" in html and "📚" in html


def test_template_and_sw_use_gated_paths():
    template = open(os.path.join(
        ROOT, "templates", "index.html"), encoding="utf-8").read()
    assert template.count("fetch('/api/hub/latest-brief'") == 3
    assert "kaivor-assistant-394400160142" not in template
    sw = open(os.path.join(
        ROOT, "static", "service-worker.js"), encoding="utf-8").read()
    assert "fp182g-v1" in sw
    assert "'/api/gigs'" not in sw.split("SWR_PATHS")[1].split("]")[0]
