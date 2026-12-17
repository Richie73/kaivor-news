"""FP159: The Moscow Times added to World news sources.

Richie asked on 17 Dec 2026 to add The Moscow Times to the news
sources. Its direct RSS feed (https://www.themoscowtimes.com/rss/news)
was verified working on 14 Dec 2026 (RSS 2.0, 50 items, ~8 posts a
day, summaries linking to full articles). The feed 403s this VM's
proxy, so following the FP154 pattern the entry carries a Google
News RSS fallback scoped to the publisher's own domain; _fetch_feed
tries the direct feed first on every refresh and only falls back on
a non-200, so a working direct feed is always preferred.
"""
from news_freshness import build_feed_registry

EXISTING_WORLD = {
    "BBC News", "The Guardian", "The New York Times", "The Independent",
    "CNN", "NPR", "The Washington Post", "Financial Times",
    "The Economist",
}


def test_moscow_times_in_world():
    world = {feed["name"]: feed for feed in build_feed_registry()["World"]}
    assert "The Moscow Times" in world
    feed = world["The Moscow Times"]
    assert feed["url"] == "https://www.themoscowtimes.com/rss/news"
    assert feed["tier"] == "major"
    assert feed["fallback_url"] == (
        "https://news.google.com/rss/search?"
        "q=site:themoscowtimes.com&hl=en-GB&gl=GB&ceid=GB:en"
    )


def test_existing_world_sources_kept():
    world = {feed["name"] for feed in build_feed_registry()["World"]}
    assert EXISTING_WORLD.issubset(world)
    assert len(world) == len(EXISTING_WORLD) + 1


def test_world_feed_urls_unique():
    feeds = build_feed_registry()["World"]
    urls = [feed["url"] for feed in feeds]
    assert len(urls) == len(set(urls))
