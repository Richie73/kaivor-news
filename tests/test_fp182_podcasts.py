import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import podcasts as pod  # noqa: E402
from podcast_store import clean_settings  # noqa: E402

MAIN = (ROOT / "main.py").read_text()
ENCORE = (ROOT / "templates/genretube.html").read_text()
INDEX = (ROOT / "templates/index.html").read_text()
SW = (ROOT / "static/service-worker.js").read_text()

FEED = b"""<?xml version="1.0"?>
<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"
 xmlns:podcast="https://podcastindex.org/namespace/1.0">
<channel><title>Test Show</title><itunes:author>Tester</itunes:author>
<description>A show</description>
<itunes:image href="https://example.com/art.jpg"/>
<item><title>Episode One</title><guid>ep1</guid>
<pubDate>Wed, 24 Dec 2026 06:00:00 GMT</pubDate>
<enclosure url="https://example.com/ep1.mp3" type="audio/mpeg"/>
<itunes:duration>1:02:03</itunes:duration>
<podcast:transcript url="https://example.com/ep1.srt"
 type="application/srt"/>
<podcast:chapters url="https://example.com/ep1.json"/>
</item></channel></rss>"""

SEGMENTS = [
    {"start": 0, "end": 20, "text": "Welcome back to the show everyone"},
    {"start": 20, "end": 45,
     "text": "This episode is brought to you by Acme Widgets"},
    {"start": 45, "end": 80,
     "text": "Use code KAIVOR for twenty percent off at acme.com"},
    {"start": 80, "end": 140, "text": "Now back to the football chat"},
    {"start": 140, "end": 170,
     "text": "Sign up to our Patreon for bonus episodes"},
]


def test_parse_feed_episodes_transcript_chapters():
    show, episodes = pod.parse_feed(FEED, "https://example.com/feed")
    assert show["title"] == "Test Show"
    assert len(episodes) == 1
    ep = episodes[0]
    assert ep["duration"] == 3723
    assert ep["audio_url"] == "https://example.com/ep1.mp3"
    assert ep["transcripts"][0]["url"].endswith("ep1.srt")
    assert ep["chapters_url"].endswith("ep1.json")
    assert ep["key"] == pod.episode_key(
        "https://example.com/feed", "ep1", ep["audio_url"])


def test_parse_opml_pocket_casts_shape():
    opml = b"""<opml><body><outline text="Football">
    <outline text="Ramble" xmlUrl="https://example.com/r.xml"/>
    <outline text="Dup" xmlUrl="https://example.com/r.xml"/>
    </outline></body></opml>"""
    entries = pod.parse_opml(opml)
    assert entries == [{"title": "Ramble",
                        "feed_url": "https://example.com/r.xml"}]


def test_transcript_parsers_srt_vtt_json_plain():
    srt = "1\n00:00:01,000 --> 00:00:04,500\nHello there\n"
    assert pod.parse_transcript(srt)[0] == {
        "start": 1.0, "end": 4.5, "text": "Hello there"}
    vtt = "WEBVTT\n\n00:02.000 --> 00:05.000\nHi again\n"
    assert pod.parse_transcript(vtt)[0]["start"] == 2.0
    js = '{"segments":[{"startTime":3,"endTime":6,"body":"Yo"}]}'
    assert pod.parse_transcript(js, "application/json")[0]["end"] == 6.0
    plain = pod.parse_transcript("no timings here")
    assert plain[0]["start"] is None  # never invent timings


def test_heuristic_detector_catches_sponsor_and_promo():
    spans = pod.heuristic_spans(SEGMENTS)
    kinds = [s["kind"] for s in spans]
    assert "ad" in kinds and "self_promo" in kinds
    ad = next(s for s in spans if s["kind"] == "ad")
    assert ad["start"] == 20 and ad["end"] >= 80  # extended over code


def test_model_span_mapping_by_quoted_words_and_drop_unfound():
    raw = [
        {"kind": "ad",
         "first_words": "This episode is brought to you",
         "last_words": "twenty percent off at acme",
         "confidence": 0.95, "label": "Acme"},
        {"kind": "ad", "first_words": "words that do not exist here",
         "last_words": "also missing entirely now"},
    ]
    spans = pod.map_model_spans(raw, SEGMENTS)
    assert len(spans) == 1
    assert spans[0]["start"] == 20 and spans[0]["end"] == 80


def test_merge_spans_drops_invalid_and_merges_overlap():
    spans = pod.merge_spans([
        {"kind": "ad", "start": 10, "end": 40, "confidence": 0.7},
        {"kind": "ad", "start": 38, "end": 60, "confidence": 0.9,
         "source": "model"},
        {"kind": "ad", "start": 100, "end": 90},
        {"kind": "bogus", "start": 200, "end": 220},
    ])
    assert len(spans) == 2
    assert spans[0]["end"] == 60 and spans[1]["kind"] == "ad"


def test_detect_ads_with_fake_model():
    def fake_llm(system, user):
        assert "brought to you by Acme" in user
        return ('{"spans":[{"kind":"ad","first_words":'
                '"This episode is brought to you","last_words":'
                '"twenty percent off at acme","confidence":0.9,'
                '"label":"Acme"}]}')
    spans = pod.detect_ads_with_model(SEGMENTS, "Show", "Ep",
                                      llm=fake_llm)
    assert spans[0]["label"] == "Acme"


def test_settings_cleaner():
    out = clean_settings({"speed": 9, "skip_ads": False})
    assert out["speed"] == 3.0 and out["skip_ads"] is False
    assert out["skip_self_promo"] is True


def test_encore_listen_integration_and_declutter():
    # Podcast panel is on the Listen tab, tabs unchanged.
    assert 'HOME_TABS=["For you","Music","Watch","Listen","Gigs"]' in ENCORE
    assert "podPanelHTML()" in ENCORE
    assert "Open Podcasts" in ENCORE
    assert "podOpen" in ENCORE
    # Swipe must not fight the podcast sub-view.
    assert "podOpen||e.touches" in ENCORE
    # App buttons remain.
    assert 'appRowHTML(["Pocket Casts","Audible","Kindle","Amazon Music"])' in ENCORE
    # Hub entry point visible.
    assert "/media?podcasts=1" in INDEX
    assert "ad-skipping player in Encore" in INDEX
    # Bottom-nav glyphs untouched.
    for glyph in ("🌅", "📰", "🌤️", "💬", "★", "📚"):
        assert glyph in INDEX
    assert "fp182d-v1" in SW


def test_player_features_present():
    for needle in ("mediaSession", "podSleep", "podBookmark",
                   "Undo skip", "kaivor-podcasts", "podPlayNext",
                   "skip_self_promo", "span-verdict", "OPML",
                   "transcript-search"):
        assert needle in ENCORE, needle


def test_routes_pin_gated_and_no_paid_transcription():
    for name in ("api_podcasts_subscribe", "api_podcasts_process",
                 "api_podcasts_queue_add", "api_podcasts_settings"):
        assert f'"{name}"' in MAIN  # guarded mutations
    # Free-tier key slot only; no paid Gemini key use in podcasts.
    src = (ROOT / "podcasts.py").read_text()
    assert "KAIVOR_PODCAST_GEMINI_FREE_KEY" in src
    assert "GEMINI_API_KEY" not in src
    assert "gemini-transcribe-1" in src
    # No raw DB errors to UI: friendly message pattern.
    assert "Podcasts are unavailable right now." in MAIN


def test_podcast_endpoints_401_unauthenticated(monkeypatch):
    import main
    monkeypatch.setenv("KAIVOR_READING_PIN", "test-pin-1234")
    monkeypatch.setenv("KAIVOR_SESSION_SECRET", "s" * 40)
    client = main.app.test_client()
    for path in ("/api/podcasts/state", "/api/podcasts/search?q=x",
                 "/api/podcasts/feed?url=https://example.com/f",
                 "/api/podcasts/processing?key=abc",
                 "/api/podcasts/transcript-search?q=abc"):
        assert client.get(path).status_code in (401, 403), path
    assert client.post("/api/podcasts/process",
                       json={"episode": {}}).status_code in (401, 403)
    assert client.post("/api/podcasts/subscribe",
                       json={}).status_code in (401, 403)
