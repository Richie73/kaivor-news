"""FP144: more Android sources + Material polish round 2.

Richie asked for more Android sources in the Android category and
for Kaivor to be improved further after the FP143 Material refresh.
Seven feeds were verified live (HTTP 200, valid XML, current items)
on 15 Dec 2026 before being added; the existing sources stay. The
polish layer is CSS/JS progressive enhancement in index.html only:
hero top story, source dots, relative-time/NEW pills, image
fade-in, scroll progress, read-state dimming, save snackbar,
animated Hub weather icon and category-rail icons. No libraries,
no web fonts, no backend changes; Reading PIN, reader and app
deep links untouched; reduced-motion respected.
"""
from pathlib import Path

from news_freshness import build_feed_registry

ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "templates" / "index.html"

NEW_SOURCES = {
    "Android Authority": "https://www.androidauthority.com/feed/",
    "Android Central": "https://www.androidcentral.com/feed",
    "XDA": "https://www.xda-developers.com/feed/",
    "GSMArena": "https://www.gsmarena.com/rss-news-reviews.php3",
    "Pocket-lint": "https://www.pocket-lint.com/feed/",
    "SammyFans": "https://www.sammyfans.com/feed/",
    "Android Developers Blog": "https://android-developers.googleblog.com/feeds/posts/default",
}
EXISTING_SOURCES = {"SamMobile", "9to5Google", "TechRadar",
                    "Trusted Reviews", "Expert Reviews"}


def index():
    return INDEX.read_text(encoding="utf-8")


def test_new_android_sources_added():
    android = {feed["name"]: feed for feed in build_feed_registry()["Android"]}
    for name, url in NEW_SOURCES.items():
        assert name in android, name
        assert android[name]["url"] == url, name
        assert android[name]["tier"] == "specialist", name


def test_existing_android_sources_kept():
    android = {feed["name"] for feed in build_feed_registry()["Android"]}
    assert EXISTING_SOURCES.issubset(android)
    assert len(android) == len(EXISTING_SOURCES) + len(NEW_SOURCES)


def test_android_feed_urls_unique_and_https():
    feeds = build_feed_registry()["Android"]
    urls = [feed["url"] for feed in feeds]
    assert len(urls) == len(set(urls))
    assert all(url.startswith("https://") for url in urls)


def test_polish_layer_present():
    html = index()
    for marker in (
        "FP144: Material polish round 2",
        "#fp144-progress",
        ".fp144-hero",
        ".fp144-hero-tag",
        ".fp144-source-dot",
        ".fp144-pill",
        ".fp144-new",
        ".fp144-read",
        "#fp144-snackbar",
        ".fp144-chip-icon",
        ".fp144-wx",
        "kaivor-read-ids",
        "kaivorSnackbar",
    ):
        assert marker in html, marker


def test_polish_behaviour_hooks():
    html = index()
    for marker in (
        "function markHero()",
        "function enhanceCards()",
        "function relativeTime(",
        "function weatherIcon(",
        "function enhanceChips()",
        "function scrollProgress()",
        "NEW_WINDOW_MS",
        "'Android': '🤖'",
    ):
        assert marker in html, marker


def test_polish_respects_reduced_motion():
    html = index()
    fp144 = html.split("FP144: Material polish round 2", 1)[1]
    assert "@media (prefers-reduced-motion: reduce)" in fp144
    assert ".fp144-wx .wx-rays" in fp144.split(
        "@media (prefers-reduced-motion: reduce)", 1)[1]


def test_no_new_external_assets():
    html = index()
    fp144_css = html.split("FP144: Material polish round 2", 1)[1].split("</style>", 1)[0]
    assert "http://" not in fp144_css and "https://" not in fp144_css
    assert "@import" not in fp144_css
    fp144_js = html.split("FP144: Material polish round 2 behaviour", 1)[1].split("FP145:", 1)[0]
    assert "fetch(" not in fp144_js


def test_existing_flows_preserved():
    html = index()
    for marker in (
        "filterCategory('Android',this)",
        "openReaderFromCard",
        "toggleSave(this)",
        "kaivor-accent",
        "fp143-nav-indicator",
    ):
        assert marker in html, marker
