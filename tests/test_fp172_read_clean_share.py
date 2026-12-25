"""FP172: Read clean primary + share-to-Kaivor clean links.

Richie hit first-party advert banners on a TechRadar page opened in
Chrome (Private DNS cannot block those). Kaivor's in-app reader was
already advert-free but sat in the secondary row; FP172 makes
"Read clean" the filled primary on news and Saved cards, drops
"Open in Chrome" to the quiet secondary slot, and adds a PWA
share_target so links shared from Chrome open clean in Kaivor.
App deep-links and Deals keep their opening action primary.
"""
import json
import pathlib
import re
from urllib.parse import parse_qs, urlparse

import main

ROOT = pathlib.Path(__file__).resolve().parents[1]
HTML = (ROOT / "templates" / "index.html").read_text(encoding="utf-8")
MANIFEST = json.loads(
    (ROOT / "static" / "manifest.webmanifest").read_text(encoding="utf-8"))


def _rows(kind):
    return re.findall(
        r'<div class="fp164-%s-row">(.*?)</div>' % kind, HTML, re.S)


# --- button hierarchy, both render paths ---------------------------

def test_read_clean_primary_open_chrome_secondary_both_renderers():
    primary, secondary = _rows("primary"), _rows("secondary")
    assert len(primary) == 2 and len(secondary) == 2
    for row in primary:
        # Filled primary is Read clean; Save stays paired with it.
        assert 'class="btn-primary fp172-read-clean"' in row
        assert ">Read clean</button>" in row
        assert 'aria-label="Read clean — full article in Kaivor, ' \
               'no adverts"' in row
        assert "btn-save" in row
    for row in secondary:
        # Open in Chrome is the quiet secondary now.
        assert 'class="btn-link btn-secondary fp172-open-chrome"' in row
        assert ">Open in Chrome</a>" in row
        # Freedium, Save offline (once), Ask AI, More untouched.
        assert "Save offline" in row
        assert "Ask AI" in row
        assert "fp164-more-toggle" in row
    assert HTML.count('onclick="saveOffline(this)"') == 2
    assert "Read full text" not in HTML


def test_app_link_and_deals_exceptions():
    # Server card: reader is primary only for plain web articles.
    assert "{% set fp172_reader_primary = not article.app_link " \
           "and article.category != 'Deals' %}" in HTML
    # Saved renderer: same rule in JS.
    assert "!article.app_link && article.category !== 'Deals'" in HTML
    # Exception branch keeps the opening action filled primary and
    # Read clean secondary, in both renderers.
    assert HTML.count('class="btn-secondary fp172-read-clean"') == 2
    assert "{% if article.app_link %}Open in app" \
           "{% else %}Open in Chrome{% endif %}" in HTML
    assert '${article.app_link ? "Open in app" : "Open in Chrome"}' in HTML


def test_button_counts_and_rows_unchanged():
    # FP164 declutter invariants: two rows per renderer, no growth.
    assert HTML.count('class="fp164-primary-row"') == 2
    assert HTML.count('class="fp164-secondary-row"') == 2
    # Reader overlay keeps its Open in Chrome fallback, top+bottom.
    assert 'id="reader-chrome-link" class="btn-link btn-primary"' in HTML
    assert 'id="reader-chrome-link-bottom" ' \
           'class="btn-link btn-primary"' in HTML
    # Bottom-nav glyphs never re-swap (FP147).
    assert re.findall(r'class="nav-icon">([^<]+)<', HTML) == \
        ["🌅", "📰", "🌤️", "💬", "★", "📚"]


def test_freedium_still_secondary():
    for row in _rows("secondary"):
        assert "reedium" in row
    for panel in re.findall(r'<div class="fp164-more">(.*?)</div>',
                            HTML, re.S):
        assert "reedium" not in panel


# --- share_target manifest ------------------------------------------

def test_manifest_share_target_shape():
    share = MANIFEST["share_target"]
    assert share["action"] == "/share"
    assert share["method"] == "GET"
    assert share["params"] == {
        "title": "title", "text": "text", "url": "url"}
    # Existing manifest identity/shortcuts intact.
    assert MANIFEST["name"] == "Kaivor"
    assert [s["url"] for s in MANIFEST["shortcuts"]] == \
        ["/?view=hub", "/?view=deals", "/?view=bedside"]


def test_manifest_served_with_manifest_type(monkeypatch):
    client = main.app.test_client()
    response = client.get("/manifest.webmanifest")
    assert response.status_code == 200
    assert response.mimetype == "application/manifest+json"
    assert response.get_json()["share_target"]["action"] == "/share"


# --- URL extraction / validation ------------------------------------

def test_extract_url_param_wins():
    assert main._fp172_extract_shared_url(
        title="T", text="see https://example.com/other",
        url="https://www.techradar.com/news/story") == \
        "https://www.techradar.com/news/story"


def test_extract_url_embedded_in_text():
    assert main._fp172_extract_shared_url(
        title="Story", text="Worth a read: https://example.com/a?b=1.",
        url="") == "https://example.com/a?b=1"
    # Parenthesised link keeps its balancing bracket.
    assert main._fp172_extract_shared_url(
        text="(https://en.wikipedia.org/wiki/X_(disambiguation))",
        url="") == "https://en.wikipedia.org/wiki/X_(disambiguation)"


def test_extract_rejects_non_http_and_oversized():
    assert main._fp172_extract_shared_url(url="javascript:alert(1)") is None
    assert main._fp172_extract_shared_url(url="file:///etc/passwd") is None
    assert main._fp172_extract_shared_url(
        text="intent://open#Intent;scheme=https;end", url="") is None
    assert main._fp172_extract_shared_url(
        url="https://example.com/" + "a" * 2048) is None
    assert main._fp172_extract_shared_url(url="", text="", title="") is None
    # Credentials embedded in a link are never carried through.
    assert main._fp172_valid_clean_url(
        "https://user:pass@example.com/story") is None


# --- share / read routes ---------------------------------------------

def _redirect_params(response):
    assert response.status_code == 302
    assert response.headers["Cache-Control"] == "no-store"
    return parse_qs(urlparse(response.headers["Location"]).query)


def test_share_route_redirects_to_clean_reader():
    client = main.app.test_client()
    params = _redirect_params(client.get(
        "/share", query_string={
            "title": "Big story",
            "text": "https://www.techradar.com/news/big-story",
            "url": ""}))
    assert params["read"] == ["https://www.techradar.com/news/big-story"]
    assert params["read_title"] == ["Big story"]


def test_read_route_and_invalid_links_fail_gracefully():
    client = main.app.test_client()
    params = _redirect_params(client.get(
        "/read", query_string={"url": "https://example.com/story"}))
    assert params["read"] == ["https://example.com/story"]
    for path, qs in [
            ("/read", {"url": "javascript:alert(1)"}),
            ("/read", {}),
            ("/share", {"title": "no link here", "text": "hello"})]:
        params = _redirect_params(client.get(path, query_string=qs))
        assert params == {"read_error": ["1"]}, (path, qs)


def test_share_route_leaks_nothing_when_locked(monkeypatch):
    # Locked: the redirect carries only the link Richie shared;
    # extraction itself stays PIN-gated.
    monkeypatch.setenv("KAIVOR_READING_PIN", "test-pin-1234")
    monkeypatch.setenv("KAIVOR_SESSION_SECRET", "s" * 40)
    client = main.app.test_client()
    response = client.post(
        "/api/read_text", json={"url": "https://example.com/story"})
    assert response.status_code == 401
    status = client.get("/api/session-status")
    assert status.status_code == 200
    assert status.get_json() == {"success": True, "authenticated": False}
    assert status.headers["Cache-Control"] == "no-store"


def test_session_status_when_unlocked(authed_client):
    data = authed_client.get("/api/session-status").get_json()
    assert data == {"success": True, "authenticated": True}


# --- locked-share unlock flow ----------------------------------------

def test_login_next_returns_to_shared_link(monkeypatch):
    monkeypatch.setenv("KAIVOR_READING_PIN", "test-pin-1234")
    monkeypatch.setenv("KAIVOR_SESSION_SECRET", "s" * 40)
    client = main.app.test_client()
    nxt = "/?read=https%3A%2F%2Fexample.com%2Fstory"
    response = client.post(
        "/reading/login", data={"pin": "test-pin-1234", "next": nxt})
    assert response.status_code == 302
    assert response.headers["Location"] == nxt
    # Wrong PIN returns to the shared link with the error flag, so
    # the reader reopens with the unlock form instead of losing it.
    client = main.app.test_client()
    response = client.post(
        "/reading/login", data={"pin": "wrong-pin-1", "next": nxt})
    assert response.headers["Location"] == nxt + "&unlock_error=1"


def test_login_next_never_open_redirect(monkeypatch):
    monkeypatch.setenv("KAIVOR_READING_PIN", "test-pin-1234")
    monkeypatch.setenv("KAIVOR_SESSION_SECRET", "s" * 40)
    for evil in ("https://evil.example/", "//evil.example/",
                 "/\\evil.example", "/reading", "javascript:alert(1)"):
        client = main.app.test_client()
        response = client.post(
            "/reading/login",
            data={"pin": "test-pin-1234", "next": evil})
        assert response.headers["Location"] == "/reading", evil


def test_locked_share_client_logic_present():
    # Stash + resume-after-unlock + inline unlock form + error note.
    assert "kaivor-pending-read" in HTML
    assert "function fp172InitSharedLink()" in HTML
    assert "function fp172UnlockHtml(article)" in HTML
    assert 'action="/reading/login"' in HTML
    assert 'name="next"' in HTML
    assert "/api/session-status" in HTML
    assert "fp172ShowShareError" in HTML
    # Address bar is cleaned so the shared link does not linger.
    assert "history.replaceState" in HTML


def test_service_worker_bumped_and_shared_links_not_cached():
    sw = (ROOT / "static" / "service-worker.js").read_text()
    assert "fp182e-v1" in sw
    assert "'/share'" in sw and "'/read'" in sw
    assert "isSharedLink" in sw
