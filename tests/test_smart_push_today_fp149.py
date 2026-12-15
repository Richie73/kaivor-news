"""FP149: smart, push alerts, today, fast/offline, fun.

Server tests drive push_store's pure functions (VAPID signing,
validation, quiet hours) and the Flask routes' auth behaviour.
Front-end tests assert the FP149 markers and honest-data guards are
present in the templates and service worker.
"""
import os
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from push_store import (  # noqa: E402
    _self_check,
    generate_vapid_keypair,
    in_quiet_hours,
    public_from_private,
    subscription_wants,
    validate_subscription,
    vapid_jwt,
)

ROOT = Path(__file__).resolve().parents[1]
INDEX = (ROOT / "templates" / "index.html").read_text(encoding="utf-8")
READING = (ROOT / "templates" / "reading.html").read_text(encoding="utf-8")
SW = (ROOT / "static" / "service-worker.js").read_text(encoding="utf-8")
MAIN = (ROOT / "main.py").read_text(encoding="utf-8")
LONDON = ZoneInfo("Europe/London")


# --- VAPID / push transport ---------------------------------------

def test_vapid_keypair_and_signing_round_trip():
    assert _self_check() is True
    private, public = generate_vapid_keypair()
    assert public_from_private(private) == public
    token = vapid_jwt("https://push.example.com/send/x", private,
                      "mailto:test@example.com", now=1700000000)
    assert token.count(".") == 2


def test_validate_subscription_defaults_and_rejects_bad_endpoint():
    sub = validate_subscription({
        "subscription": {"endpoint": "https://push.example.com/x",
                         "keys": {"p256dh": "a", "auth": "b"}},
        "prefs": {"price": False},
    })
    assert sub["prefs"]["price"] is False
    assert sub["prefs"]["lfc"] is True
    assert sub["quiet_start"] == "21:30" and sub["quiet_end"] == "05:00"
    for bad in ({"subscription": {"endpoint": "http://insecure.example/x"}},
                {"subscription": {"endpoint": ""}}, "nope"):
        try:
            validate_subscription(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"accepted bad subscription: {bad!r}")


def test_quiet_hours_wrap_midnight():
    late = datetime(2026, 12, 15, 22, 30, tzinfo=LONDON)
    early = datetime(2026, 12, 16, 4, 59, tzinfo=LONDON)
    noon = datetime(2026, 12, 15, 12, 0, tzinfo=LONDON)
    assert in_quiet_hours(late, "21:30", "05:00") is True
    assert in_quiet_hours(early, "21:30", "05:00") is True
    assert in_quiet_hours(noon, "21:30", "05:00") is False
    assert in_quiet_hours(late, "21:30", "21:30") is False  # off


def test_subscription_wants_respects_prefs_and_quiet():
    sub = {"prefs": {"price": False, "lfc": True},
           "quiet_start": "21:30", "quiet_end": "05:00"}
    noon = datetime(2026, 12, 15, 12, 0, tzinfo=LONDON)
    night = datetime(2026, 12, 15, 23, 0, tzinfo=LONDON)
    assert subscription_wants(sub, "price", noon) is False
    assert subscription_wants(sub, "lfc", noon) is True
    assert subscription_wants(sub, "lfc", night) is False
    assert subscription_wants(sub, "test", night, bypass_quiet=True) is True


# --- Routes ---------------------------------------------------------

def _client(monkeypatch):
    monkeypatch.setenv("KAIVOR_READING_PIN", "test-pin-1234")
    monkeypatch.setenv("KAIVOR_SESSION_SECRET", "x" * 40)
    monkeypatch.delenv("KAIVOR_READING_DATABASE_URL", raising=False)
    monkeypatch.delenv("KAIVOR_VAPID_PRIVATE_KEY", raising=False)
    monkeypatch.delenv("KAIVOR_VAPID_PUBLIC_KEY", raising=False)
    import main
    main.app.config["TESTING"] = True
    return main.app.test_client()


def test_push_routes_are_pin_gated(monkeypatch):
    client = _client(monkeypatch)
    assert client.post("/api/push/subscribe", json={}).status_code == 401
    assert client.post("/api/push/unsubscribe", json={}).status_code == 401
    assert client.post("/api/push/test", json={}).status_code == 401
    assert client.get("/api/alerts").status_code == 401


def test_push_config_never_leaks_private_key(monkeypatch):
    private, public = generate_vapid_keypair()
    client = _client(monkeypatch)
    monkeypatch.setenv("KAIVOR_VAPID_PRIVATE_KEY", private)
    monkeypatch.setenv("KAIVOR_VAPID_PUBLIC_KEY", public)
    response = client.get("/api/push/config")
    assert response.status_code == 200
    body = response.get_data(as_text=True)
    assert public in body
    assert private not in body


def test_alerts_check_requires_cron_token(monkeypatch):
    client = _client(monkeypatch)
    assert client.post("/api/cron/alerts-check", json={}).status_code == 401


def test_triggers_wired_in_main():
    assert 'record_and_dispatch(\n                "price"' in MAIN
    assert '"parcel", f"📦' in MAIN
    assert "lfc-kickoff-" in MAIN and "brief-" in MAIN and "gig-" in MAIN
    assert "_opportunistic_alerts_check()" in MAIN


# --- Service worker -------------------------------------------------

def test_service_worker_push_and_conservative_caching():
    assert "addEventListener('push'" in SW
    assert "addEventListener('notificationclick'" in SW
    assert "fp149-v1" in SW
    # Personal APIs are never cached; only the public SWR allowlist is.
    assert "SWR_PATHS" in SW
    for personal in ("/api/hub/sleep", "/api/rams", "/api/receipts",
                     "/api/memories", "/api/alerts"):
        assert personal not in SW.split("SWR_PATHS")[1].split("]")[0]
    assert "url.pathname.startsWith('/api/')) return" in SW


# --- Front end markers ----------------------------------------------

def test_smart_pack_markers():
    for marker in ("fp149-foryou-chip", "kaivor-affinity", "kaivor-followed",
                   "fp149-catch-card", "fp149-pick-card", "fp149-following-card",
                   "fp149-unread", "kaivor-reader-progress", "Resumed where you left off",
                   "Because you save"):
        assert marker in INDEX, marker


def test_push_and_alert_centre_markers():
    for marker in ("fp149-bell", "fp149-alerts", "fp149EnablePush",
                   "fp149TestPush", "quiet hours", "Enable notifications",
                   "/api/push/subscribe", "Send test notification"):
        assert marker in INDEX, marker


def test_today_money_reading_markers():
    for marker in ("fp149-today-card", "fp149-money-card", "fp149-reading-card",
                   "kaivor-subscriptions", "NYT Games", "FluidCast Pro",
                   "no invented finish dates"):
        assert marker in INDEX, marker


def test_customise_and_display_markers():
    for marker in ("fp149ToggleHubEdit", "kaivor-hub-layout", "data-density",
                   "data-textsize", "data-fab-side", "Reset Hub layout"):
        assert marker in INDEX, marker


def test_fun_markers_and_ghost_theme():
    assert 'data-theme="ghost"' in INDEX
    assert "'ghost'" in INDEX and "Ghost-dark" in INDEX
    assert 'data-theme="ghost"' in READING
    for marker in ("fp149-snow", "fp149-eddie", "December snow", "🧣"):
        assert marker in INDEX, marker


def test_deals_code_and_sort_markers():
    assert "fp149-code" in INDEX
    assert "Biggest drop first" in INDEX
    assert "tap to copy" in INDEX


def test_fp147_nav_glyphs_preserved():
    for glyph in ("🌅", "📰", "🌤️", "💬", "★", "📚"):
        assert glyph in INDEX
