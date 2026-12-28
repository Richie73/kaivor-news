"""FP162: source manager, RAMS generator, watch tracker, reading
progress, continuous markets ticker.

Richie (17 Dec 2026, 21:17): "Add all but No.4, also can you make
the market data scroll continuously" — packs 1, 2, 3, 5 from the
21:16 list (Ren travel pack 4 explicitly not built).
"""
import os

import main
from news_freshness import build_feed_registry

ROOT = os.path.join(os.path.dirname(__file__), "..")


def _read(*parts):
    with open(os.path.join(ROOT, *parts)) as fh:
        return fh.read()


class FakeStore:
    def __init__(self):
        self.sources = []
        self.rams = []
        self.projects = []
        self.progress = []
        self._next = 1

    def _id(self):
        self._next += 1
        return self._next

    def list_custom_sources(self):
        return list(self.sources)

    def add_custom_source(self, name, url, category):
        row = {"id": self._id(), "name": name, "url": url, "category": category}
        self.sources.append(row)
        return row

    def delete_custom_source(self, source_id):
        before = len(self.sources)
        self.sources = [s for s in self.sources if s["id"] != source_id]
        return len(self.sources) != before

    def list_rams(self):
        return list(self.rams)

    def save_rams(self, doc):
        doc = {**doc, "id": "rams-test1", "created": "t", "updated": "t"}
        self.rams.append(doc)
        return doc

    def get_rams(self, rams_id):
        return next((r for r in self.rams if r["id"] == rams_id), None)

    def update_rams(self, rams_id, doc):
        if not self.get_rams(rams_id):
            return None
        return {**doc, "id": rams_id}

    def delete_rams(self, rams_id):
        before = len(self.rams)
        self.rams = [r for r in self.rams if r["id"] != rams_id]
        return len(self.rams) != before

    def list_watch_projects(self):
        return list(self.projects)

    def add_watch_project(self, data):
        project = {"id": self._id(), "parts": [], "parts_count": 0,
                   "total_cost": 0.0, **data}
        self.projects.append(project)
        return project

    def update_watch_project(self, project_id, data):
        for project in self.projects:
            if project["id"] == project_id:
                project.update(data)
                return project
        return None

    def delete_watch_project(self, project_id):
        before = len(self.projects)
        self.projects = [p for p in self.projects if p["id"] != project_id]
        return len(self.projects) != before

    def add_watch_part(self, project_id, data):
        for project in self.projects:
            if project["id"] == project_id:
                part = {"id": self._id(), "project_id": project_id, **data}
                project["parts"].append(part)
                project["parts_count"] = len(project["parts"])
                project["total_cost"] = round(sum(
                    p.get("cost") or 0 for p in project["parts"]), 2)
                return part
        return None

    def update_watch_part(self, part_id, data):
        for project in self.projects:
            for part in project["parts"]:
                if part["id"] == part_id:
                    part.update(data)
                    return part
        return None

    def delete_watch_part(self, part_id):
        for project in self.projects:
            before = len(project["parts"])
            project["parts"] = [p for p in project["parts"] if p["id"] != part_id]
            if len(project["parts"]) != before:
                return True
        return False

    def list_reading_progress(self, book_key=None):
        return [e for e in self.progress
                if book_key is None or e["book_key"] == book_key]

    def add_reading_progress(self, book_key, title, total_pages,
                             current_page, entry_date):
        self.progress = [e for e in self.progress if not (
            e["book_key"] == book_key and e["entry_date"] == entry_date)]
        entry = {"id": self._id(), "book_key": book_key, "title": title,
                 "total_pages": total_pages, "current_page": current_page,
                 "entry_date": entry_date}
        self.progress.append(entry)
        self.progress.sort(key=lambda e: e["entry_date"])
        return entry


def _fake(monkeypatch):
    store = FakeStore()
    monkeypatch.setattr(main, "hub_tools_store_or_none", lambda: store)
    monkeypatch.setattr(main, "_start_background_refresh",
                        lambda name: ({"success": True}, 202))
    return store


def test_registry_keeps_custom_source_names():
    registry = build_feed_registry([
        {"name": "My Source", "url": "https://example.com/feed.xml",
         "category": "World"},
        {"name": "Dup", "url": "https://example.com/feed.xml",
         "category": "World"},
    ])
    names = [f["name"] for f in registry["World"]]
    assert "My Source" in names and "Dup" not in names
    assert "The Moscow Times" in names  # defaults untouched


def test_source_manager_add_check_delete(authed_client, monkeypatch):
    store = _fake(monkeypatch)
    monkeypatch.setattr(main, "check_feed", lambda url: {
        "ok": True, "final_url": url, "item_count": 12,
        "sample_headline": "Hello", "feed_title": "Example"})
    bad = authed_client.post("/api/custom-sources", json={
        "name": "X", "url": "https://example.com/f", "category": "Nope"})
    assert bad.status_code == 400
    ok = authed_client.post("/api/custom-sources", json={
        "name": "Example", "url": "https://example.com/f", "category": "World"})
    assert ok.status_code == 200
    assert ok.get_json()["check"]["item_count"] == 12
    source_id = ok.get_json()["source"]["id"]
    listed = authed_client.get("/api/custom-sources").get_json()
    assert listed["custom"][0]["name"] == "Example"
    assert any(d["name"] == "The Moscow Times" for d in listed["defaults"])
    assert authed_client.delete(
        f"/api/custom-sources/{source_id}").status_code == 200
    assert store.sources == []


def test_source_check_rejects_bad_feed(authed_client, monkeypatch):
    _fake(monkeypatch)

    def boom(url):
        raise main.FeedCheckError("That address is not allowed.")
    monkeypatch.setattr(main, "check_feed", boom)
    res = authed_client.post("/api/custom-sources/check",
                             json={"url": "http://127.0.0.1/feed"})
    assert res.status_code == 400
    assert "not allowed" in res.get_json()["error"]


def test_watch_tracker_crud(authed_client, monkeypatch):
    _fake(monkeypatch)
    assert authed_client.get("/api/watch/projects").get_json()["projects"] == []
    project = authed_client.post("/api/watch/projects", json={
        "name": "SKX mod", "base_watch": "SKX007", "movement": "NH36",
        "status": "planning", "notes": ""}).get_json()["project"]
    part = authed_client.post(
        f"/api/watch/projects/{project['id']}/parts", json={
            "name": "NH36 movement", "status": "ordered", "cost": 42.5,
            "supplier": "Example", "genuine": True}).get_json()["part"]
    listed = authed_client.get("/api/watch/projects").get_json()["projects"]
    assert listed[0]["total_cost"] == 42.5
    updated = authed_client.put(f"/api/watch/parts/{part['id']}", json={
        **part, "status": "fitted"})
    assert updated.get_json()["part"]["status"] == "fitted"
    assert authed_client.delete(
        f"/api/watch/projects/{project['id']}").status_code == 200


def test_reading_progress_pace_only_from_real_entries(authed_client, monkeypatch):
    _fake(monkeypatch)
    first = authed_client.post("/api/reading/progress", json={
        "book_key": "123", "title": "Pines", "total_pages": 300,
        "current_page": 60, "entry_date": "2026-12-15"}).get_json()
    assert first["summary"]["percent"] == 20
    assert first["summary"]["pace_pages_per_day"] is None
    second = authed_client.post("/api/reading/progress", json={
        "book_key": "123", "title": "Pines", "total_pages": 300,
        "current_page": 90, "entry_date": "2026-12-17"}).get_json()
    assert second["summary"]["pace_pages_per_day"] == 15
    assert second["summary"]["pages_left"] == 210
    assert second["summary"]["finish_date"]
    too_far = authed_client.post("/api/reading/progress", json={
        "book_key": "123", "total_pages": 300, "current_page": 301})
    assert too_far.status_code == 400


def test_rams_manual_draft_and_persistence(authed_client, monkeypatch):
    store = _fake(monkeypatch)
    draft = authed_client.post("/api/rams/manual-draft", json={
        "task": "Lay drainage", "site": "Plot 1",
        "hazard_ids": ["electrical", "coshh", "manual-handling"],
        "date": "2026-12-18", "end_date": "2026-12-19"}).get_json()["draft"]
    hazards = [r["hazard"] for r in draft["risks"]]
    assert any("Electrical" in h for h in hazards)
    assert any("COSHH" in h for h in hazards)
    assert draft["emergency"]
    saved = authed_client.post("/api/rams", json={"rams": draft})
    assert saved.status_code == 200
    assert store.rams and store.rams[0]["end_date"] == "2026-12-19"
    listed = authed_client.get("/api/rams").get_json()
    assert listed["count"] == 1


def test_personal_routes_pin_gated(monkeypatch):
    _fake(monkeypatch)
    monkeypatch.setenv("KAIVOR_READING_PIN", "test-pin-1234")
    monkeypatch.setenv("KAIVOR_SESSION_SECRET", "x" * 40)
    client = main.app.test_client()
    assert client.get("/api/watch/projects").status_code == 401
    assert client.get("/api/custom-sources").status_code == 401
    assert client.get("/api/reading/progress").status_code == 401
    assert client.get("/api/rams").status_code == 401


def test_continuous_ticker_markup_and_motion_rules():
    html = _read("templates", "index.html")
    assert html.count('class="fp161-markets-group"') == 2
    assert "@keyframes fp162-ticker-scroll" in html
    assert "animation:fp162-ticker-scroll 110s linear infinite" in html
    assert "animation-play-state:paused" in html
    assert 'html[data-reduce-motion="1"] #fp161-markets-track' in html
    # Updated label outside the scrolling viewport.
    assert html.index('id="fp161-markets-viewport"') < html.index(
        'id="fp161-markets-updated"')
    # Drag does not trigger tap-to-open.
    assert "Math.abs(e.clientX - startX) > 12" in html


def test_pack_ui_surfaces_present():
    html = _read("templates", "index.html")
    for marker in ('id="feed-category"', 'id="custom-sources-list"',
                   "checkCustomFeed", 'id="hub-watch"',
                   "showWatchProjects", "generateManualRamsDraft",
                   "copyRamsText", "loadHubReadingProgress"):
        assert marker in html, marker
    reading = _read("templates", "reading.html")
    assert "fp162-progress-slot" in reading
    assert "loadReadingProgressSlots" in reading
    assert "fp164-v1" in _read("static", "service-worker.js")


def test_custom_feed_refresh_uses_ssrf_safe_fetch(monkeypatch):
    import source_manager
    from datetime import datetime, timezone
    from news_freshness import _fetch_feed
    rss = (b'<?xml version="1.0"?><rss version="2.0"><channel>'
           b'<title>Example</title><item><title>Story one</title>'
           b'<link>https://example.com/1</link></item></channel></rss>')
    monkeypatch.setattr(source_manager, "fetch_feed_safely",
                        lambda url, timeout=8: {"final_url": url,
                                                "status": 200,
                                                "content": rss})
    diag = {}
    items = _fetch_feed(
        {"name": "Example", "url": "https://example.com/feed",
         "tier": "custom"},
        "World", datetime.now(timezone.utc), 72, 15, diag)
    assert [i["title"] for i in items] == ["Story one"]
    assert items[0]["source"] == "Example"
    assert diag["status"] == "ok"
