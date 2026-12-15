"""FP145: signature pack — live pill, Daily Kaivor masthead, bento
Hub, full themes, image tint, peek/swipe, deals stack, brief audio,
bedside mode, streaks, sleep ring + sync endpoint, Liverpool
next-fixture/form data.

Richie said "Just build all" to the signature/dynamic list after
FP143/FP144. Frontend is CSS/JS progressive enhancement in the two
templates; the only backend additions are the Liverpool fixture/
form data in football_scores.py and the sleep store + cron/PIN
routes. No libraries, no web fonts; reduced-motion respected.
"""
from datetime import datetime, timezone
from pathlib import Path

import football_scores
from health_store import validate_sleep_payload

ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "templates" / "index.html"
READING = ROOT / "templates" / "reading.html"


def index():
    return INDEX.read_text(encoding="utf-8")


def reading():
    return READING.read_text(encoding="utf-8")


def test_full_themes_present_and_persisted():
    html = index()
    for theme in ("anfield", "led", "newspaper"):
        assert f'html[data-theme="{theme}"]' in html
    assert "kaivor-theme" in html
    assert "kaivorSetTheme" in html
    # FP143 accent behaviour kept working inside themes.
    assert "kaivor-accent" in html
    assert 'html[data-accent="sage"]' in html
    # Reading page follows the theme.
    assert 'data-theme' in reading()
    assert "kaivor-theme" in reading()


def test_live_pill_masthead_bento():
    html = index()
    assert "fp145-live-pill" in html
    assert "The Daily Kaivor" in html
    assert "Edition" in html
    assert "fp145-bento" in html
    assert "Ren" in html and "2027-03-27" in html
    assert "fp145-disc" in html  # spinning vinyl
    assert "fp145-sleep-card" in html
    assert "/api/hub/sleep" in html
    assert "No sleep data yet" in html  # honest empty state


def test_interactions_present():
    html = index()
    assert "fp145-peek" in html
    assert "kaivor-dismissed-ids" in html
    assert "fp145-deals-bar" in html
    assert "Stack view" in html
    assert "kaivor-deals-kept" in html
    assert "speechSynthesis" in html
    assert "Listen to the brief" in html
    assert "fp145-bedside" in html
    assert "Usual alarm" in html
    assert "kaivor-brief-days" in html
    assert "fp145-tinted" in html
    assert "crossOrigin" in html  # canvas tint with CORS fallback


def test_reading_tilt_and_streak():
    html = reading()
    assert "fp145-tilt" in html
    assert "kaivor-reading-days" in html
    assert "Kaivor reading streak" in html


def test_reduced_motion_respected():
    assert "prefers-reduced-motion" in index()
    assert "prefers-reduced-motion" in reading()


def test_no_new_external_assets():
    for html in (index(), reading()):
        fp145 = html.split("FP145", 1)[1]
        assert "fonts.googleapis" not in fp145
        assert "cdn." not in fp145.split("</style>")[0]


def _fixture_event(date, home_id, home, away_id, away):
    return {
        "date": date,
        "competitions": [{
            "date": date,
            "competitors": [
                {"homeAway": "home", "team": {"id": home_id, "displayName": home, "shortDisplayName": home}},
                {"homeAway": "away", "team": {"id": away_id, "displayName": away, "shortDisplayName": away}},
            ],
        }],
    }


def test_liverpool_next_fixture_picks_earliest_future():
    fixtures = [
        football_scores.parse_liverpool_fixture(
            _fixture_event("2026-12-19T17:30Z", "367", "Tottenham Hotspur", "364", "Liverpool"), "eng.1"),
        football_scores.parse_liverpool_fixture(
            _fixture_event("2026-12-16T20:00Z", "364", "Liverpool", "349", "AFC Bournemouth"),
            "eng.league_cup"),
        football_scores.parse_liverpool_fixture(
            _fixture_event("2026-12-12T15:00Z", "364", "Liverpool", "371", "Leeds United"), "eng.1"),
    ]
    nxt = football_scores.pick_next_fixture(
        fixtures, datetime(2026, 12, 15, 14, 0, tzinfo=timezone.utc))
    assert nxt["competition"] == "Carabao Cup"
    assert nxt["liverpool_home"] is True
    assert nxt["away"] == "AFC Bournemouth"


def test_liverpool_form_oldest_first():
    def result(date, mine, theirs):
        return {
            "date": date,
            "competitions": [{
                "competitors": [
                    {"homeAway": "home", "team": {"id": "364"}, "score": {"value": mine}},
                    {"homeAway": "away", "team": {"id": "371"}, "score": {"value": theirs}},
                ],
            }],
        }

    events = [  # newest first, as ESPN returns them
        result("2026-12-12", 0, 0),   # D
        result("2026-12-05", 0, 3),   # L
        result("2026-12-02", 2, 1),   # W
        result("2026-11-29", 1, 1),   # D
        result("2026-11-22", 3, 1),   # W
        result("2026-11-08", 0, 2),   # older than the limit
    ]
    assert football_scores.parse_liverpool_form(events) == ["W", "D", "W", "L", "D"]


def test_sleep_payload_validation():
    ok = validate_sleep_payload({
        "sleep_date": "2026-12-15",
        "duration_minutes": 409,
        "in_bed_minutes": 453,
        "start_at": "2026-12-14 21:30:01",
        "end_at": "2026-12-15 05:03:01",
    })
    assert ok["duration_minutes"] == 409
    for bad in (
        {"sleep_date": "15/12/2026", "duration_minutes": 400},
        {"sleep_date": "2026-12-15"},
        {"sleep_date": "2026-12-15", "duration_minutes": 9999},
        {"sleep_date": "2999-01-01", "duration_minutes": 400},
        "not-a-dict",
    ):
        try:
            validate_sleep_payload(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"accepted bad payload: {bad!r}")


def test_sleep_routes_auth():
    import main

    client = main.app.test_client()
    # Cron route rejects unauthenticated posts.
    res = client.post("/api/cron/sleep-sync", json={
        "sleep_date": "2026-12-15", "duration_minutes": 409})
    assert res.status_code == 401
    # Hub read is PIN-gated like calendar/memories.
    res = client.get("/api/hub/sleep")
    assert res.status_code in (401, 403, 503)
    if res.status_code == 503:
        # No PIN configured in the test env: still not an open read
        # of sleep data.
        assert b"duration_minutes" not in res.data
