"""FP227-229 artwork, recommendations, home tidy (30 Dec 2026)."""
import pathlib

import podcasts as pod

ROOT = pathlib.Path(__file__).resolve().parents[1]
GT = (ROOT / "templates/genretube.html").read_text()
MAIN = (ROOT / "main.py").read_text()

NO_ART = b"""<?xml version="1.0"?><rss version="2.0"
 xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd">
<channel><title>The Infinite Monkey Cage</title>
<item><title>Black Holes</title><guid>g1</guid>
<enclosure url="https://example.com/a.mp3" type="audio/mpeg"/>
<pubDate>Mon, 28 Dec 2026 10:00:00 GMT</pubDate></item>
</channel></rss>"""

EP_ART = NO_ART.replace(
    b"<item>", b'<item><itunes:image '
    b'href="https://example.com/ep.jpg"/>')


def test_missing_artwork_becomes_monogram_never_blank():
    show, eps = pod.parse_feed(NO_ART, "https://example.com/f")
    assert show["artwork"].startswith("data:image/svg+xml,")
    assert eps[0]["artwork"] == show["artwork"]


def test_episode_artwork_backfills_channel():
    show, eps = pod.parse_feed(EP_ART, "https://example.com/f")
    assert show["artwork"] == "https://example.com/ep.jpg"
    assert eps[0]["artwork"] == "https://example.com/ep.jpg"


def test_ensure_artwork_and_monogram_stable():
    item = {"title": "The Joe Rogan Experience", "artwork": ""}
    assert pod.ensure_artwork(item) is False
    assert item["artwork"].startswith("data:image/svg+xml,")
    assert pod.monogram_artwork("X Y") == pod.monogram_artwork("X Y")
    ok = {"title": "T", "artwork": "https://example.com/a.jpg"}
    assert pod.ensure_artwork(ok) is True


def _ep(key, show, title, desc="", guests=None, **kw):
    ep = {"key": key, "show_title": show, "title": title,
          "description": desc, "guests": guests or [],
          "published": "2026-12-29T00:00:00+00:00",
          "artwork": "https://example.com/a.jpg"}
    ep.update(kw)
    return ep


def test_recommendations_basis_and_exclusions():
    guest = [{"name": "Jane Doe", "confidence": "high",
              "source": "title"}]
    history = [
        {"key": "h1", "played": True, "position": 3600,
         "episode": _ep("h1", "Show A", "Ep with Jane Doe",
                        "quantum physics cosmos", guest)},
        {"key": "h2", "played": True, "position": 3600,
         "episode": _ep("h2", "Show A", "More quantum",
                        "quantum physics cosmos")},
        {"key": "h3", "played": False, "position": 900,
         "episode": _ep("h3", "Show B", "Started",
                        "history empire")},
        {"key": "cont", "played": False, "position": 500,
         "episode": _ep("cont", "Show A", "In progress")},
    ]
    pool = [
        _ep("p1", "Show C", "Jane Doe returns",
            "quantum cosmos", guest),
        _ep("p2", "Show A", "Fresh A", "gardening"),
        _ep("p3", "Show D", "Brand new show ep", "cooking"),
        _ep("cont", "Show A", "In progress"),
        _ep("p4", "Show E", "Archived", archived=True),
        _ep("p5", "Show F", "Played", played=True),
    ]
    out = pod.recommend_episodes(pool, history)
    keys = [r["key"] for r in out["results"]]
    assert keys[0] == "p1"
    assert "cont" not in keys and "p4" not in keys
    assert "p5" not in keys
    assert all(r["recommend_basis"] for r in out["results"])
    assert any("Jane Doe" in b for b in
               out["results"][0]["recommend_basis"])
    assert out["history_thin"] is False


def test_recommendations_thin_history_admitted():
    out = pod.recommend_episodes(
        [_ep("p1", "Show D", "Fresh", "cooking")], [])
    assert out["history_thin"] is True
    assert out["results"] and "not started" in \
        out["results"][0]["recommend_basis"][0]


def test_home_tidy_wiring():
    assert "You might like" not in GT
    assert "⭐ For you" in GT
    assert "seenKeys" in GT
    assert GT.count("podfold") >= 8
    assert "podArtErr" in GT
    assert "visibility='hidden'" not in GT
    assert "{#" not in GT
    assert "/api/podcasts/recommendations" in MAIN
    assert "artwork_broken" in MAIN
    sw = (ROOT / "static/service-worker.js").read_text()
    assert "fp230-v1" in sw
    # Preserved features.
    for marker in ("data-pod-mark-played", "data-pod-archive",
                   "Cut ads", "podResumeAt"):
        assert marker in GT, marker
