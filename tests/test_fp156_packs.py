"""FP156: Reading pack + sleep trends + parcel honesty.

Richie chose packs 1, 3 and 4 on 16 Dec 2026. No invented data:
BorrowBox availability stays manual, Kindle prices are hand-entered,
pages-left is stated unknown (Hardcover syncs no progress), sleep
trends only average nights actually synced, and parcels flag stale
tracking instead of a blank status looking current.
"""
from datetime import datetime, timedelta, timezone
from pathlib import Path

from health_store import sleep_trends
from parcels_store import parcel_staleness

ROOT = Path(__file__).resolve().parents[1]


def read(path):
    return (ROOT / path).read_text(encoding="utf-8")


def nights(*minutes):
    return [{"duration_minutes": m} for m in minutes]


# --- Pack 3: sleep trends -------------------------------------------

def test_sleep_trends_empty_and_short_data():
    assert sleep_trends([])["nights"] == 0
    assert sleep_trends([])["average_minutes"] is None
    short = sleep_trends(nights(420, 400, 380))
    assert short["nights"] == 3
    assert short["average_minutes"] == 400
    assert short["best_minutes"] == 420
    assert short["worst_minutes"] == 380
    assert short["trend_minutes"] is None  # no previous week yet


def test_sleep_trends_week_vs_previous_week():
    data = sleep_trends(nights(420, 420, 420, 420, 420, 420, 420,
                               360, 360, 360))
    assert data["nights"] == 7
    assert data["average_minutes"] == 420
    assert data["trend_minutes"] == 60


def test_sleep_api_returns_nights_and_trends_pin_gated():
    main = read("main.py")
    route = main.split('"/api/hub/sleep"')[1].split("@app.route")[0]
    assert "check_mutation_access" in route
    assert "recent_sleep(14)" in route
    assert "sleep_trends(nights)" in route
    # Personal data stays out of the service-worker caches.
    sw = read("static/service-worker.js")
    assert "url.pathname.startsWith('/api/')" in sw
    assert "/api/hub/sleep" not in sw.split("SWR_PATHS")[1].split(";")[0]


def test_sleep_tile_renders_bars_and_honest_wording():
    html = read("templates/index.html")
    assert "fp156SleepTrends(data)" in html
    assert "fp156-sleep-bars" in html
    assert "nights') + ' so far" in html or "' so far" in html
    assert "vs the week before" in html


# --- Pack 4: parcel honesty ------------------------------------------

NOW = datetime(2026, 12, 16, 20, 0, tzinfo=timezone.utc)


def test_parcel_stale_when_never_checked_and_no_status():
    result = parcel_staleness({"status": "", "last_checked_at": None}, NOW)
    assert result["stale"] is True


def test_parcel_stale_when_check_over_48h_old():
    old = (NOW - timedelta(hours=49)).isoformat()
    result = parcel_staleness(
        {"status": "In transit", "last_checked_at": old}, NOW)
    assert result["stale"] is True


def test_parcel_fresh_check_blank_status_not_stale():
    recent = (NOW - timedelta(hours=2)).isoformat()
    result = parcel_staleness(
        {"status": "", "last_checked_at": recent}, NOW)
    assert result["stale"] is False


def test_parcel_store_tracks_last_checked():
    store = read("parcels_store.py")
    assert "ADD COLUMN IF NOT EXISTS last_checked_at" in store
    assert "def mark_checked" in store
    main = read("main.py")
    # Cron sync records a check even when 17TRACK found no scan.
    assert "store.mark_checked(parcel[\"id\"])" in main
    html = read("templates/index.html")
    assert "Last checked" in html
    assert "Tracking stale" in html


# --- Pack 1: reading --------------------------------------------------

def test_borrowbox_waiting_and_manual_check():
    html = read("templates/reading.html")
    assert "borrowWaiting(item)" in html
    assert "Check in BorrowBox" in html
    assert "Kaivor cannot see library availability" in html


def test_kindle_price_watch_uses_existing_tracker_manual_prices():
    html = read("templates/reading.html")
    assert "Watch Kindle price" in html
    assert "api('/api/shopping'" in html
    assert "checkable: false" in html
    assert "Amazon prices are manual" in html


def test_pages_left_honest_unknown():
    reading = read("templates/reading.html")
    index = read("templates/index.html")
    assert "pages left unknown" in reading
    assert "Pages left unknown" in index


def test_nav_glyphs_preserved():
    for path in ("templates/index.html", "templates/reading.html"):
        html = read(path)
        for glyph in ("🌅", "📰", "🌤️", "💬", "★", "📚"):
            assert glyph in html
