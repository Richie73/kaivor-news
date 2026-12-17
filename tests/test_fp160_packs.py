"""FP160: five packs + live brief strip — pure-logic tests.

Gig prices validation/merge (never invented prices), health
aggregates validation/trends (honest gaps), market auto-refresh
TTL decision, and template markers for the visual/brief/money/
health UI (monograms, source chips, archive, Money sheet, snow
Hub-only, bottom-nav glyphs unchanged).
"""
import os
import sys
from datetime import date, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from gig_prices_store import merge_gigs, validate_gig_sync
from health_store import health_trends, validate_health_payload

ROOT = os.path.join(os.path.dirname(__file__), "..")
FUTURE = (date.today() + timedelta(days=30)).isoformat()
PAST = (date.today() - timedelta(days=1)).isoformat()


def test_gig_sync_keeps_retrieved_prices_and_honest_nulls():
    gigs = validate_gig_sync({"gigs": [
        {"artist": "Ghost", "event": "Ghost live", "venue": "Arena",
         "town": "Manchester", "date": FUTURE,
         "link": "https://www.ticketmaster.co.uk/event/x",
         "price_min": 55, "price_max": 85, "currency": "GBP"},
        {"artist": "Ren", "event": "Ren", "date": FUTURE,
         "price_min": None, "price_max": None,
         "price_note": "prices not checked"},
        {"artist": "Old", "event": "Past gig", "date": PAST},
        {"artist": "", "event": "No artist", "date": FUTURE},
        {"artist": "Bad link", "event": "x", "date": FUTURE,
         "link": "javascript:alert(1)"},
    ]})
    assert [g["artist"] for g in gigs] == ["Bad link", "Ghost", "Ren"]
    ghost = next(g for g in gigs if g["artist"] == "Ghost")
    assert ghost["price_min"] == 55.0 and ghost["price_max"] == 85.0
    ren = next(g for g in gigs if g["artist"] == "Ren")
    assert ren["price_min"] is None
    assert ren["price_note"] == "prices not checked"
    bad = next(g for g in gigs if g["artist"] == "Bad link")
    assert bad["link"] == ""


def test_merge_gigs_synced_wins_skiddle_honest():
    synced = [{"artist": "Ghost", "event": "Ghost", "date": FUTURE,
               "price_min": 55.0, "price_max": 85.0, "source": "ticketmaster"}]
    skiddle = [
        {"artist": "Ghost", "event": "Ghost (Skiddle)", "date": FUTURE},
        {"artist": "Muse", "event": "Muse", "date": FUTURE},
    ]
    merged = merge_gigs(skiddle, synced)
    assert len(merged) == 2
    ghost = next(g for g in merged if g["artist"] == "Ghost")
    assert ghost["source"] == "ticketmaster" and ghost["price_min"] == 55.0
    muse = next(g for g in merged if g["artist"] == "Muse")
    assert muse["price_min"] is None
    assert muse["price_note"] == "prices not checked"


def test_health_payload_drops_bad_days_keeps_gaps_null():
    days = validate_health_payload({"days": [
        {"date": "2026-12-16", "steps": 25282, "heart_rate_avg": 83.1,
         "distance_m": 5224.3},
        {"date": "2026-12-15", "steps": 26595, "heart_rate_avg": None,
         "distance_m": 5985.3},
        {"date": "2999-01-01", "steps": 10},
        {"date": "not-a-date", "steps": 10},
        {"date": "2026-12-14", "steps": None, "heart_rate_avg": None,
         "distance_m": None},
        {"date": "2026-12-16", "steps": 1},
    ]})
    assert [d["date"] for d in days] == ["2026-12-15", "2026-12-16"]
    assert days[0]["heart_rate_avg"] is None
    assert days[1]["steps"] == 25282


def test_health_trends_honest_averages_and_no_fake_trend():
    days = [{"date": f"2026-12-{16 - i:02d}", "steps": 10000 + i * 100,
             "heart_rate_avg": 80.0, "distance_m": 5000.0}
            for i in range(7)]
    trends = health_trends(days)
    assert trends["steps"]["days"] == 7
    assert trends["steps"]["average"] == 10300.0
    assert trends["steps"]["trend"] is None  # no previous week
    assert health_trends([])["steps"]["average"] is None


def test_template_fp160_markers_and_glyphs_unchanged():
    html = open(os.path.join(ROOT, "templates", "index.html"),
                encoding="utf-8").read()
    for marker in ("fp160-mono", "the moscow times': 'MT'", "fp160-src-chip",
                   "fp160-archive", "Past briefs", "fp160-money-sheet",
                   "fp160-health", "fp160-brief-live",
                   "snow is Hub-only", "gig.price_min"):
        assert marker in html, marker
    for glyph in ("🌅", "📰", "🌤️", "💬", "★", "📚"):
        assert glyph in html


def test_service_worker_cache_bumped_and_personal_apis_uncached():
    sw = open(os.path.join(ROOT, "static", "service-worker.js"),
              encoding="utf-8").read()
    assert "fp163-v1" in sw  # bumped again by FP163
    assert "/api/hub/health" not in sw.split("SWR_PATHS")[1].split("]")[0]
