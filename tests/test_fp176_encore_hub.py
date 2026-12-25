import pathlib
import sys
from datetime import date

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from encore_hub import (  # noqa: E402
    DEFAULT_NEW_WEEK, LIBRIVOX, MOODS, PINNED_GIG, RADIO,
    extract_youtube_id, gig_shelf, guess_genre, summarise_stats,
    validate_new_week,
)

TPL = (ROOT / "templates/genretube.html").read_text()
MAIN = (ROOT / "main.py").read_text()
STORE = (ROOT / "genretube_store.py").read_text()
SW = (ROOT / "static/service-worker.js").read_text()
INDEX = (ROOT / "templates/index.html").read_text()
PUSH = (ROOT / "push_store.py").read_text()


# Feature 1: gig shelf
def test_pinned_ren():
    assert PINNED_GIG["date"] == "2027-03-27"
    assert PINNED_GIG["venue"] == "OVO Arena Wembley"
    assert PINNED_GIG["link"].startswith("https://www.axs.com/uk/events/")
    shelf = gig_shelf([], today=date(2026, 12, 23))
    assert shelf[0]["pinned"] is True


def test_gig_shelf_no_invented_prices():
    synced = [
        {"artist": "Ren", "event": "Ren", "date": "2027-03-27",
         "venue": "OVO Arena Wembley", "town": "London", "link": "x",
         "price_min": None, "price_max": None},
        {"artist": "Seb Lowe", "event": "Neighbourhood Weekender",
         "date": "2027-05-29", "venue": "Victoria Park",
         "town": "Warrington", "link": "", "price_min": None,
         "price_max": None},
        {"artist": "Trivium", "event": "Trivium", "date": "2027-04-02",
         "venue": "Co-op Live", "town": "Manchester", "link": "https://t",
         "price_min": 45.0, "price_max": 65.5},
        {"artist": "Past Act", "event": "Old", "date": "2026-01-01",
         "venue": "", "town": "", "link": "", "price_min": 10,
         "price_max": None},
    ]
    shelf = gig_shelf(synced, today=date(2026, 12, 23))
    artists = [g["artist"] for g in shelf]
    assert artists == ["Ren", "Seb Lowe", "Trivium"]  # dedupe + past out
    assert shelf[1]["price_text"] == "Price not checked yet"
    assert shelf[2]["price_text"] == "£45.00–£65.50"


# Feature 2: new this week + push
def test_new_week_validation():
    ok = validate_new_week({
        "playlist_title": "New Music Friday – 25 Dec",
        "playlist_url": "https://open.spotify.com/playlist/abc",
        "date": "2026-12-25",
        "tracks": [{"title": "Song", "artist": "Ghost",
                    "url": "https://open.spotify.com/track/x"},
                   {"title": "Bad link", "artist": "X",
                    "url": "https://evil.example/x"},
                   {"title": "", "artist": "nobody"}],
    })
    assert len(ok["tracks"]) == 2
    assert ok["tracks"][1]["url"] == ""  # non-Spotify link dropped
    for bad in ({}, {"playlist_url": "https://example.com/x"}, None):
        try:
            validate_new_week(bad)
            raise AssertionError("should have raised")
        except ValueError:
            pass
    assert DEFAULT_NEW_WEEK["playlist_url"].startswith(
        "https://open.spotify.com/playlist/")


def test_new_week_push_wiring():
    assert '"/api/cron/genretube-new-week"' in MAIN
    assert 'record_and_dispatch(\n        "encore"' in MAIN
    assert "dedupe_key=\"encore-new-week-" in MAIN
    assert '"encore"' in PUSH.split("ALERT_TYPES")[1][:120]
    assert "switchRow('encore'" in INDEX
    assert "encore: true" in INDEX
    # quiet hours stay the push store defaults, never bypassed here
    assert "bypass_quiet" not in MAIN.split("genretube-new-week")[1][:2000]


# Feature 3: radio
def test_radio_shelf():
    names = [r["name"] for r in RADIO]
    assert names == ["Planet Rock", "Kerrang! Radio", "Radio X",
                     "BBC Radio 6 Music"]
    pkgs = {r["name"]: r["package"] for r in RADIO}
    assert pkgs["Planet Rock"] == "com.bauermedia.planetrock"
    assert pkgs["Kerrang! Radio"] == "com.bauermedia.kerrangradio"
    assert pkgs["Radio X"] == "com.global.player"
    assert pkgs["BBC Radio 6 Music"] == "com.bbc.sounds"
    for r in RADIO:
        assert r["web"].startswith("https://")
        assert "play.google.com" not in r["web"]
    assert "function radioHTML()" in TPL
    assert "I(host,'https',r.package,r.web)" in TPL  # web fallback


# Feature 4: LibriVox
def test_librivox_shelf():
    assert len(LIBRIVOX) >= 6
    for book in LIBRIVOX:
        assert book["url"].startswith("https://librivox.org/")
        assert book["title"] and book["author"]
    assert "function librivoxHTML()" in TPL


# Feature 5: stats
def test_stats_empty_honest():
    s = summarise_stats([], today=date(2026, 12, 23))
    assert s["plays"] == 0 and s["top_genre"] is None
    assert s["top_artist"] is None and s["current_streak"] == 0
    assert "Nothing played yet" in s["wrapped"]


def test_stats_counts_and_streaks():
    rows = [
        {"action": "play", "genre": "Theatrical Metal",
         "channel": "Ghost", "day": "2026-12-21"},
        {"action": "play", "genre": "Theatrical Metal",
         "channel": "Ghost", "day": "2026-12-22"},
        {"action": "play", "genre": "Storyteller Folk",
         "channel": "Ren", "day": "2026-12-23"},
        {"action": "save", "genre": "Classic Rock",
         "channel": "Metallica", "day": "2026-12-23"},
        {"action": "watch_later", "genre": "History",
         "channel": "OverSimplified", "day": "2026-12-19"},
    ]
    s = summarise_stats(rows, today=date(2026, 12, 23))
    assert s["plays"] == 3 and s["saves"] == 2
    assert s["top_genre"] == {"name": "Theatrical Metal", "count": 2}
    assert s["top_artist"] == {"name": "Ghost", "count": 2}
    assert s["current_streak"] == 3 and s["best_streak"] == 3
    assert "Ghost is your most-played" in s["wrapped"]


def test_activity_endpoint_and_recording():
    assert '"/api/genretube/activity"' in MAIN
    assert "genretube_activity" in STORE
    assert "/api/genretube/activity" in TPL
    assert '"api_genretube_activity"' in MAIN  # PIN-guarded mutation


# Feature 6: moods
def test_mood_shelves():
    assert [m["name"] for m in MOODS] == [
        "Site drive", "Sunday morning", "Headphones on"]
    assert "function moodsHTML()" in TPL and "data-mood-play" in TPL


# Feature 7: watch later + add-flow
def test_extract_youtube_id():
    assert extract_youtube_id(
        "https://www.youtube.com/watch?v=VqoyKzgkqR4") == "VqoyKzgkqR4"
    assert extract_youtube_id(
        "check this https://youtu.be/C_ijc7A5oAc?si=x") == "C_ijc7A5oAc"
    assert extract_youtube_id(
        "https://www.youtube.com/shorts/35yALr_opeg") == "35yALr_opeg"
    assert extract_youtube_id("https://example.com/nope") is None
    assert extract_youtube_id("") is None


def test_guess_genre():
    genres = ["Theatrical Metal", "Goth & Darkwave", "Storyteller Folk",
              "Classic Rock", "Live Gigs", "Music Documentaries",
              "Tech & Science", "History"]
    assert guess_genre("Square Hammer", "Ghost", genres) == "Theatrical Metal"
    assert guess_genre("Hi Ren", "Ren", genres) == "Storyteller Folk"
    assert guess_genre("Random", "Nobody Known", genres) is None


def test_watch_later_wiring():
    assert "watch_later" in STORE
    assert '"/api/genretube/watch-later"' in MAIN
    assert '"/api/genretube/add-url"' in MAIN
    assert "needs_genre" in MAIN
    assert "oembed" in MAIN.split("add-url")[1][:1500]
    assert "◷ Watch Later" in TPL
    assert "data-wl" in TPL
    # deep link: /media?add=<url> opens dialog, Watch Later ticked
    assert "get('add')" in TPL and "openAdd(add,true)" in TPL
    assert 'id="watchLater"' in TPL
    # locked add-flow: inline PIN form carries next=/media?add=…
    assert 'next_target = "/media?add="' in MAIN
    reading = (ROOT / "reading_web.py").read_text()
    assert '"/media?"' in reading  # _safe_login_next allows Encore


# Invariants: glyphs, intents, PIN, SW
def test_invariants():
    for glyph in ("🌅", "📰", "🌤️", "💬", "📚"):
        assert glyph in INDEX
    for frag in ['I("open","pktc","au.com.shiftyjelly.pocketcasts"',
                 'I("home","tidal","com.aspiro.tidal"',
                 '"spotify","com.spotify.music"',
                 '"audible","com.audible.application"',
                 '"kindle","com.amazon.kindle"',
                 '"https","app.morphe.android.youtube"',
                 "S.browser_fallback_url="]:
        assert frag in TPL, frag
    assert "play.google.com" not in TPL
    assert "fp182d-v1" in SW
    for endpoint in ("api_genretube_add_url", "api_genretube_watch_later"):
        assert '"%s"' % endpoint in MAIN
