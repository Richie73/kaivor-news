"""Fresh, multi-source news collection for Kaivor News FP017.1.

Goals:
- broad but curated publisher coverage across every news category;
- parallel RSS retrieval so one slow source does not block the whole refresh;
- timestamp-aware filtering so old feed items do not reappear as "latest" news;
- deterministic newest-first ordering;
- enough reports per source for Kaivor's evidence/corroboration engine;
- custom RSS sources remain supported.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import threading
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import os
import re
from typing import Any
from urllib.parse import urlparse

import feedparser
import requests


DEFAULT_MAX_AGE_HOURS = max(1, int(os.environ.get("KAIVOR_NEWS_MAX_AGE_HOURS", "72")))
DEFAULT_ITEMS_PER_FEED = max(5, int(os.environ.get("KAIVOR_NEWS_ITEMS_PER_FEED", "15")))
# Washington Post feeds take ~11s to respond (FP068.1 live check), so the
# fetch timeout must clear that with margin; fetches run in parallel, so one
# slow feed does not block the refresh.
FEED_FETCH_TIMEOUT_SECONDS = 20
MAX_WORKERS = max(4, int(os.environ.get("KAIVOR_NEWS_MAX_WORKERS", "12")))
_DIAGNOSTICS_LOCK = threading.Lock()
_FEED_DIAGNOSTICS: dict[str, dict[str, Any]] = {}


def get_feed_diagnostics() -> dict[str, Any]:
    """Return safe, bounded publisher/feed status without URLs or article text."""
    with _DIAGNOSTICS_LOCK:
        feeds = [dict(value) for value in _FEED_DIAGNOSTICS.values()]
    feeds.sort(key=lambda item: (item.get("publisher", "").lower(), item.get("category", "")))
    counts: dict[str, int] = {}
    for item in feeds:
        status = str(item.get("status") or "unknown")
        counts[status] = counts.get(status, 0) + 1
    return {"feed_count": len(feeds), "status_counts": counts, "feeds": feeds}


# Shared classification rules for Sport stories across RSS and API feeds.
FOOTBALL_TERMS = (
    "football", "soccer", "premier league", "champions league",
    "europa league", "conference league", "fa cup", "efl cup",
    "carabao cup", "league cup", "football league", "world cup",
    "european championship", "euros", "nations league", "fifa", "uefa",
    "women's super league", "women’s super league", "ballon d'or",
    "goalkeeper", "striker", "midfielder", "defender", "forward",
    "transfer window", "footballer", "offside", "penalty shootout",
    "free kick", "corner kick", "red card", "yellow card",
    "championship play-off", "championship playoff",
    "arsenal", "liverpool", "manchester city", "manchester united",
    "manchester utd", "chelsea", "tottenham", "spurs", "newcastle united",
    "aston villa", "west ham", "everton", "nottingham forest",
    "brighton", "crystal palace", "fulham", "brentford", "bournemouth",
    "wolves", "wolverhampton", "leicester city", "leeds united",
    "sunderland", "real madrid", "barcelona", "bayern munich",
    "paris saint-germain", "psg", "inter milan", "ac milan", "juventus",
    "borussia dortmund", "atletico madrid",
)

def classify_sport_focus(title: Any, description: Any = "", feed_focus: Any = "", category: Any = "") -> str:
    """Return football only for explicitly football-focused feeds or matching stories.

    'american' for Sport stories about US leagues — the NFL, NBA, MLB,
    NHL or US college sport — even when they say "football" (American
    football contains the word football). Only Sport items can be
    'american'; a World or Business story that mentions the NBA keeps
    its ordinary classification.
    """
    if str(feed_focus or "").strip().lower() == "football":
        return "football"
    combined = f"{title or ''} {description or ''}".lower()
    if str(category or "").strip().lower() == "sport" and any(term in combined for term in AMERICAN_SPORT_TERMS):
        return "american"
    return "football" if any(term in combined for term in FOOTBALL_TERMS) else "other"


# American-league terms for classify_sport_focus, above.
AMERICAN_SPORT_TERMS = (
    "nfl", "national football league", "american football",
    "super bowl", "college football", "cfp", "ncaa",
    "nba", "national basketball association", "wnba",
    "mlb", "major league baseball", "world series",
    "nhl", "national hockey league", "stanley cup",
    "march madness", "nascar", "indycar",
    "concacaf", "uswnt", "usmnt",
    "mls", "major league soccer",
)


# Australian-domestic stories: the Guardian world feed carries
# Guardian Australia heavily, and Australian stories are freshest
# in the UK morning (their news day runs while the UK sleeps), so
# they pile up at the top of every tab. A story counts as
# Australian-domestic when it names Australia or an Australian
# place/team/airline and nothing in it touches the UK, Europe or a
# genuinely global event — so "England beat Australia in the Ashes"
# is kept and a Sydney council story is dropped.
_AUSTRALIAN_RE = re.compile(
    r"\b(australia|australian|sydney|melbourne|brisbane|perth|adelaide|"
    r"canberra|queensland|new south wales|tasmania|afl|wallabies|"
    r"kangaroos|qantas|nsw|qld|tas|nt)\b",
    re.IGNORECASE,
)
_AUSTRALIAN_EXEMPT_RE = re.compile(
    r"\b(england|english|uk|britain|british|london|wales|welsh|"
    r"scotland|scottish|ireland|irish|europe|european|eu|ashes|"
    r"world cup|olympic|commonwealth games)\b",
    re.IGNORECASE,
)


def is_australian_domestic(title: Any, description: Any = "") -> bool:
    """True when a story is only about Australia (see above)."""
    text = f"{title or ''} {description or ''}"
    if not _AUSTRALIAN_RE.search(text):
        return False
    return not _AUSTRALIAN_EXEMPT_RE.search(text)

# Curated defaults: several independent publishers per category without
# deliberately filling the feed with low-quality aggregators.
DEFAULT_FEEDS: dict[str, list[dict[str, str]]] = {
    "World": [
        {"name": "BBC News", "url": "https://feeds.bbci.co.uk/news/world/rss.xml", "tier": "primary"},
        {"name": "The Guardian", "url": "https://www.theguardian.com/world/rss", "tier": "primary"},
        {"name": "The New York Times", "url": "https://rss.nytimes.com/services/xml/rss/nyt/World.xml", "tier": "primary"},
        {"name": "The Independent", "url": "https://www.independent.co.uk/news/world/rss", "tier": "primary"},
        {"name": "CNN", "url": "http://rss.cnn.com/rss/edition_world.rss", "tier": "major"},
        {"name": "NPR", "url": "https://feeds.npr.org/1001/rss.xml", "tier": "major"},
        {"name": "The Washington Post", "url": "https://feeds.washingtonpost.com/rss/world", "tier": "major"},
        {"name": "Financial Times", "url": "https://www.ft.com/world?format=rss", "tier": "major"},
        {"name": "The Economist", "url": "https://www.economist.com/international/rss.xml", "tier": "major"},
        # FP159: The Moscow Times at Richie's request (17 Dec 2026).
        # Direct feed verified working 14 Dec 2026 (RSS 2.0, 50
        # items, ~8 posts/day); it 403s this VM's proxy, so a Google
        # News RSS fallback scoped to the publisher's domain is set
        # following the FP154 pattern — direct feed tried first on
        # every refresh, fallback only on a non-200.
        {"name": "The Moscow Times", "url": "https://www.themoscowtimes.com/rss/news", "tier": "major", "fallback_url": "https://news.google.com/rss/search?q=site:themoscowtimes.com&hl=en-GB&gl=GB&ceid=GB:en"},
    ],
    "Technology": [
        {"name": "BBC News", "url": "https://feeds.bbci.co.uk/news/technology/rss.xml", "tier": "primary"},
        {"name": "The Guardian", "url": "https://www.theguardian.com/uk/technology/rss", "tier": "primary"},
        {"name": "Financial Times", "url": "https://www.ft.com/technology?format=rss", "tier": "major"},
        {"name": "The Register", "url": "https://www.theregister.com/headlines.atom", "tier": "specialist"},
        {"name": "TechRadar", "url": "https://www.techradar.com/rss", "tier": "specialist"},
        {"name": "Trusted Reviews", "url": "https://www.trustedreviews.com/feed", "tier": "specialist", "fallback_url": "https://news.google.com/rss/search?q=site:trustedreviews.com&hl=en-GB&gl=GB&ceid=GB:en"},
        {"name": "Expert Reviews", "url": "https://www.expertreviews.co.uk/feed", "tier": "specialist"},
    ],
    "Android": [
        # FP144: seven more Android sources at Richie's request — the
        # big Android specialists, GSMArena for phone news/reviews,
        # Pocket-lint (UK), SammyFans for Samsung/One UI coverage to
        # sit beside SamMobile, and Google's official developer blog.
        # Every feed was verified live (HTTP 200, valid XML, current
        # items) on 15 Dec 2026 before being added. The general tech
        # feeds stay at the end; deduplicate_articles() in main.py
        # already collapses the same story reported by several of
        # these, and the tab pages 50 stories at a time, so the
        # bigger list does not flood the view.
        {"name": "SamMobile", "url": "https://www.sammobile.com/feed/", "tier": "specialist", "fallback_url": "https://news.google.com/rss/search?q=site:sammobile.com&hl=en-GB&gl=GB&ceid=GB:en"},
        {"name": "SammyFans", "url": "https://www.sammyfans.com/feed/", "tier": "specialist"},
        {"name": "9to5Google", "url": "https://9to5google.com/feed/", "tier": "specialist"},
        {"name": "Android Authority", "url": "https://www.androidauthority.com/feed/", "tier": "specialist"},
        {"name": "Android Central", "url": "https://www.androidcentral.com/feed", "tier": "specialist"},
        {"name": "XDA", "url": "https://www.xda-developers.com/feed/", "tier": "specialist"},
        {"name": "GSMArena", "url": "https://www.gsmarena.com/rss-news-reviews.php3", "tier": "specialist"},
        {"name": "Pocket-lint", "url": "https://www.pocket-lint.com/feed/", "tier": "specialist"},
        {"name": "Android Developers Blog", "url": "https://android-developers.googleblog.com/feeds/posts/default", "tier": "specialist"},
        {"name": "TechRadar", "url": "https://www.techradar.com/rss", "tier": "specialist"},
        {"name": "Trusted Reviews", "url": "https://www.trustedreviews.com/feed", "tier": "specialist", "fallback_url": "https://news.google.com/rss/search?q=site:trustedreviews.com&hl=en-GB&gl=GB&ceid=GB:en"},
        {"name": "Expert Reviews", "url": "https://www.expertreviews.co.uk/feed", "tier": "specialist"},
    ],
    "Deals": [
        {"name": "HotUKDeals", "url": "https://www.hotukdeals.com/rss", "tier": "specialist"},
        {"name": "HotUKDeals Kindle", "url": "https://www.hotukdeals.com/rss/tag/kindle", "tier": "specialist"},
        {"name": "HotUKDeals Audible", "url": "https://www.hotukdeals.com/rss/tag/audible", "tier": "specialist"},
        {"name": "Freebooksy", "url": "https://www.freebooksy.com/feed/", "tier": "specialist"},
    ],
    "Culture": [
        {"name": "BBC Culture", "url": "https://www.bbc.com/culture/feed.rss", "tier": "primary"},
        {"name": "BBC Entertainment & Arts", "url": "https://feeds.bbci.co.uk/news/entertainment_and_arts/rss.xml", "tier": "primary"},
        {"name": "The Guardian Culture", "url": "https://www.theguardian.com/uk/culture/rss", "tier": "primary"},
        {"name": "The Guardian Music", "url": "https://www.theguardian.com/music/rss", "tier": "primary"},
        {"name": "Louder", "url": "https://www.loudersound.com/feeds/all", "tier": "specialist"},
        {"name": "Kerrang!", "url": "https://kerrang.com/feed.rss", "tier": "specialist"},
        {"name": "BFI", "url": "https://www.bfi.org.uk/rss-feed", "tier": "specialist"},
        {"name": "France 24 Culture", "url": "https://www.france24.com/en/culture/rss", "tier": "major"},
    ],
    "Business": [
        {"name": "BBC News", "url": "https://feeds.bbci.co.uk/news/business/rss.xml", "tier": "primary"},
        {"name": "The Guardian", "url": "https://www.theguardian.com/uk/business/rss", "tier": "primary"},
        {"name": "The New York Times", "url": "https://rss.nytimes.com/services/xml/rss/nyt/Business.xml", "tier": "primary"},
        {"name": "The Independent", "url": "https://www.independent.co.uk/news/business/rss", "tier": "primary"},
        {"name": "CNBC", "url": "https://www.cnbc.com/id/10001147/device/rss/rss.html", "tier": "major"},
        {"name": "NPR", "url": "https://feeds.npr.org/1006/rss.xml", "tier": "major"},
        {"name": "Bloomberg", "url": "https://www.bloomberg.com/feeds/markets/news.rss", "tier": "major"},
        {"name": "The Washington Post", "url": "https://feeds.washingtonpost.com/rss/business", "tier": "major"},
        {"name": "Financial Times", "url": "https://www.ft.com/companies?format=rss", "tier": "major"},
        {"name": "The Economist", "url": "https://www.economist.com/finance-and-economics/rss.xml", "tier": "major"},
    ],
    "Science": [
        {"name": "BBC News", "url": "https://feeds.bbci.co.uk/news/science_and_environment/rss.xml", "tier": "primary"},
        {"name": "The Guardian", "url": "https://www.theguardian.com/science/rss", "tier": "primary"},
        {"name": "The New York Times", "url": "https://rss.nytimes.com/services/xml/rss/nyt/Science.xml", "tier": "primary"},
        {"name": "The Economist", "url": "https://www.economist.com/science-and-technology/rss.xml", "tier": "major"},
        {"name": "ScienceDaily", "url": "https://www.sciencedaily.com/rss/top/science.xml", "tier": "specialist"},
        {"name": "Ars Technica", "url": "https://feeds.arstechnica.com/arstechnica/science", "tier": "specialist"},
    ],
    "UK": [
        {"name": "BBC News", "url": "https://feeds.bbci.co.uk/news/uk/rss.xml", "tier": "primary"},
        {"name": "The Guardian", "url": "https://www.theguardian.com/uk/rss", "tier": "primary"},
        {"name": "The Independent", "url": "https://www.independent.co.uk/news/uk/rss", "tier": "primary"},
        {"name": "Sky News", "url": "https://feeds.skynews.com/feeds/rss/uk.xml", "tier": "major"},
        {"name": "The Economist", "url": "https://www.economist.com/britain/rss.xml", "tier": "major"},
    ],
    "Sport": [
        # Football-specific feeds are deliberately included ahead of general
        # sports feeds so the Sport section can be football-first without
        # excluding other major sports.
        {"name": "BBC Sport Football", "url": "https://feeds.bbci.co.uk/sport/football/rss.xml", "tier": "primary", "sport_focus": "football"},
        {"name": "The Guardian Football", "url": "https://www.theguardian.com/football/rss", "tier": "primary", "sport_focus": "football"},
        {"name": "The Athletic Football", "url": "https://theathletic.com/football/?rss=1", "tier": "primary", "sport_focus": "football"},
        {"name": "The Independent Football", "url": "https://www.independent.co.uk/sport/football/rss", "tier": "primary", "sport_focus": "football"},
        {"name": "BBC Sport", "url": "https://feeds.bbci.co.uk/sport/rss.xml", "tier": "primary"},
        {"name": "The Guardian", "url": "https://www.theguardian.com/uk/sport/rss", "tier": "primary"},
        {"name": "ESPN", "url": "https://www.espn.com/espn/rss/news", "tier": "major"},
        {"name": "Sky Sports", "url": "https://feeds.skynews.com/feeds/rss/sports.xml", "tier": "major"},
    ],
}


def _clean(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def clean_html(raw_html: str) -> str:
    text = re.sub(r"<.*?>", " ", raw_html or "")
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > 160:
        text = text[:157] + "..."
    return text


def parse_published(value: Any) -> datetime | None:
    """Parse common RSS/Atom publication formats into UTC."""
    if isinstance(value, datetime):
        dt = value
    else:
        text = _clean(value)
        if not text:
            return None
        dt = None
        for candidate in (text, text[:-1] + "+00:00" if text.endswith("Z") else text):
            try:
                dt = datetime.fromisoformat(candidate)
                break
            except ValueError:
                pass
        if dt is None:
            try:
                dt = parsedate_to_datetime(text)
            except (TypeError, ValueError, IndexError, OverflowError):
                return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def entry_datetime(entry: Any) -> datetime | None:
    """Prefer structured RSS timestamps, then textual published/updated values."""
    for key in ("published_parsed", "updated_parsed"):
        parsed = entry.get(key)
        if parsed:
            try:
                return datetime(*parsed[:6], tzinfo=timezone.utc)
            except (TypeError, ValueError, OverflowError):
                pass
    for key in ("published", "updated", "pubDate", "date"):
        dt = parse_published(entry.get(key))
        if dt:
            return dt
    return None


_IMG_SRC_RE = re.compile(r"<img[^>]+src=[\"']([^\"']+)[\"']", re.IGNORECASE)


def _http_image_url(value: Any) -> str:
    """Return value as a usable image URL, or "" when it is not one.

    Only http(s) URLs are accepted: the URL is rendered in the browser
    as an <img src>, so javascript:/data: URIs and relative paths are
    rejected rather than trusted.
    """
    url = str(value or "").strip()
    if len(url) > 2048:
        return ""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return ""
    # HotUKDeals only ever sends 150px thumbnails, which go blurry when
    # the app stretches them across the full card width (16:9 cover).
    # Its image server honours larger sizes in the same URL pattern
    # (verified: 768x768 returns a real 768px image), so ask for that.
    if "images.hotukdeals.com" in parsed.netloc and "/re/150x150/qt/55/" in url:
        url = url.replace("/re/150x150/qt/55/", "/re/768x768/qt/80/")
    return url


def entry_image_url(entry: Any) -> str:
    """Best lead image for an RSS entry, or "" when the feed has none.

    Publishers attach the story's own image in several places; try them
    in order: media:content (largest image wins), media:thumbnail, image
    enclosures, then the first <img> in the summary HTML.
    """
    media = entry.get("media_content") or []
    best = ""
    best_width = -1
    for candidate in media if isinstance(media, list) else []:
        if not isinstance(candidate, dict):
            continue
        medium = str(candidate.get("medium") or "").lower()
        mime = str(candidate.get("type") or "").lower()
        if medium and medium != "image":
            continue
        if mime and not mime.startswith("image/"):
            continue
        url = _http_image_url(candidate.get("url"))
        if not url:
            continue
        try:
            width = int(candidate.get("width") or 0)
        except (TypeError, ValueError):
            width = 0
        if width > best_width:
            best, best_width = url, width
    if best:
        return best
    for thumbnail in entry.get("media_thumbnail") or []:
        if isinstance(thumbnail, dict):
            url = _http_image_url(thumbnail.get("url"))
            if url:
                return url
    for enclosure in entry.get("enclosures") or []:
        if isinstance(enclosure, dict):
            mime = str(enclosure.get("type") or "").lower()
            if mime and not mime.startswith("image/"):
                continue
            url = _http_image_url(enclosure.get("href"))
            if url:
                return url
    summary = entry.get("summary", entry.get("description", "")) or ""
    match = _IMG_SRC_RE.search(str(summary))
    if match:
        return _http_image_url(match.group(1))
    return ""


def iso_datetime(dt: datetime | None) -> str:
    if not dt:
        return ""
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def source_name_from_url(url: str, fallback: str) -> str:
    try:
        host = (urlparse(url).hostname or "").lower().removeprefix("www.")
        return host.split(".")[0].title() or fallback
    except Exception:
        return fallback


def build_feed_registry(custom_sources=None) -> dict[str, list[dict[str, str]]]:
    """Return curated defaults plus user-configured feeds, without duplicates.

    FP162: custom_sources may be the legacy {category: [urls]} dict
    or a list of {name, url, category} dicts from the source
    manager, so Richie's chosen source name shows on cards.
    """
    registry = {category: [dict(feed) for feed in feeds] for category, feeds in DEFAULT_FEEDS.items()}
    entries = []
    if isinstance(custom_sources, dict):
        for category, urls in custom_sources.items():
            for url in urls or []:
                entries.append({"name": "", "url": url, "category": category})
    elif isinstance(custom_sources, (list, tuple)):
        entries = [e for e in custom_sources if isinstance(e, dict)]
    for entry in entries:
        category = _clean(entry.get("category")) or "World"
        clean_url = _clean(entry.get("url"))
        if not clean_url:
            continue
        registry.setdefault(category, [])
        if clean_url in {feed["url"] for feed in registry[category]}:
            continue
        registry[category].append({
            "name": _clean(entry.get("name")) or source_name_from_url(clean_url, category),
            "url": clean_url,
            "tier": "custom",
        })
    return registry


# UK-first: in the deal-led categories, drop US-priced stories so only
# £ deals show. A story counts as US-priced if its title or summary
# carries a dollar price ($299, $50) or names a US-only retailer or
# a US deal roundup. Business/World/UK are untouched — dollar amounts
# there are ordinary reporting, not deals.
_US_DEAL_RE = re.compile(r"\$\s?\d|walmart|best buy|amazon\.com|guardian us|us cyber monday|us deals")

def _is_us_priced_deal(text: str) -> bool:
    return bool(_US_DEAL_RE.search(text))


def _fetch_feed(feed: dict[str, str], category: str, now: datetime, max_age_hours: int, items_per_feed: int, diagnostic: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    url = feed["url"]
    started = time.time()
    def finish(status: str, article_count: int = 0, error: str = "") -> None:
        if diagnostic is None:
            return
        diagnostic.update({"status": status, "article_count": article_count,
                           "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                           "duration_ms": max(0, int((time.time() - started) * 1000)),
                           "error": error or None})
    try:
        if feed.get("tier") == "custom":
            # FP162: user-supplied feeds are fetched through the
            # SSRF-safe path every refresh too (redirects and DNS
            # re-validated), not just when added in Settings.
            from source_manager import FeedCheckError, fetch_feed_safely
            try:
                fetched = fetch_feed_safely(
                    url, timeout=FEED_FETCH_TIMEOUT_SECONDS)
            except FeedCheckError as exc:
                finish("blocked", error=str(exc)[:160])
                return []
            parsed = feedparser.parse(fetched["content"])
            return _feed_items(feed, category, url, parsed, now,
                               max_age_hours, items_per_feed, finish)
        response = requests.get(
            url,
            headers={"User-Agent": "Kaivor-News/FP017.1"},
            timeout=FEED_FETCH_TIMEOUT_SECONDS,
        )
        used_fallback = False
        if response.status_code != 200 and feed.get("fallback_url"):
            # FP154: SamMobile and Trusted Reviews return HTTP 403 to
            # Cloud Run's datacentre IPs (since 15 Dec 2026) while their
            # feeds work from ordinary connections. Fall back to Google
            # News' public RSS search for the publisher's own domain:
            # same stories, same attribution, no access-control bypass.
            fallback = requests.get(
                feed["fallback_url"],
                headers={"User-Agent": "Kaivor-News/FP017.1"},
                timeout=FEED_FETCH_TIMEOUT_SECONDS,
            )
            if fallback.status_code == 200:
                response = fallback
                used_fallback = True
        if response.status_code != 200:
            finish("http_error", error=f"HTTP {response.status_code}")
            return []
        parsed = feedparser.parse(response.content)
    except requests.RequestException as exc:
        finish("request_error", error=type(exc).__name__)
        return []
    except Exception as exc:
        finish("fetch_error", error=type(exc).__name__)
        return []
    return _feed_items(feed, category, url, parsed, now,
                       max_age_hours, items_per_feed, finish,
                       used_fallback=used_fallback)


def _feed_items(feed, category, url, parsed, now, max_age_hours,
                items_per_feed, finish, used_fallback=False):
    """Shared entry -> article conversion for default/custom feeds."""
    if getattr(parsed, "bozo", False) and not getattr(parsed, "entries", None):
        finish("parse_error", error="Invalid feed response")
        return []

    feed_title = _clean(parsed.feed.get("title")) or feed.get("name") or source_name_from_url(url, category)
    # Deals stay valid longer than news: a Kindle deal from 10 days
    # ago is usually still live, so Deals keeps items for 14 days
    # while every other category keeps the standard 72 hours.
    effective_max_age = 336 if category == "Deals" else max_age_hours
    items: list[dict[str, Any]] = []
    for entry in list(parsed.entries):
        published_dt = entry_datetime(entry)
        if published_dt:
            age_hours = (now - published_dt).total_seconds() / 3600
            if age_hours < -6:
                # Ignore obviously broken future-dated feed items.
                continue
            if age_hours > effective_max_age:
                continue
        elif not entry.get("title"):
            continue

        raw_desc = entry.get("summary", entry.get("description", ""))
        title = _clean(entry.get("title") or "No Title")
        if used_fallback:
            # Google News titles carry a " - Publisher" suffix; the card
            # already shows the source, so drop the duplicate.
            suffix = f" - {feed.get('name')}"
            if title.endswith(suffix):
                title = title[: -len(suffix)]
        link = _clean(entry.get("link") or "#")
        combined_text = f"{title} {clean_html(raw_desc)}".lower()
        # Freebooksy lists free books; a crossed-out $ list price in
        # its description is not a US deal, so it skips the $ filter.
        if category in {"Technology", "Android", "Deals"} and feed.get("name") != "Freebooksy" and _is_us_priced_deal(combined_text):
            continue
        if is_australian_domestic(title, clean_html(raw_desc)):
            continue
        sport_focus = classify_sport_focus(
            title,
            clean_html(raw_desc),
            feed.get("sport_focus", ""),
            category,
        )

        items.append({
            "title": title,
            "description": clean_html(raw_desc),
            "category": category,
            "source": _clean(feed.get("name")) or feed_title,
            "published": iso_datetime(published_dt) or "Recent",
            "published_ts": published_dt.timestamp() if published_dt else 0,
            "link": link,
            "image_url": entry_image_url(entry),
            "feed_tier": feed.get("tier", "custom"),
            "feed_url": url,
            "sport_focus": sport_focus,
        })
    items.sort(key=lambda item: float(item.get("published_ts") or 0), reverse=True)
    result = items[:items_per_feed]
    finish("ok" if result else "empty", len(result))
    return result



def fetch_multi_source_news(custom_sources: dict[str, list[str]] | None = None, *, now: datetime | None = None, max_age_hours: int = DEFAULT_MAX_AGE_HOURS, items_per_feed: int = DEFAULT_ITEMS_PER_FEED) -> list[dict[str, Any]]:
    """Fetch all configured feeds in parallel and return newest items first."""
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    registry = build_feed_registry(custom_sources)
    jobs: list[tuple[str, dict[str, str]]] = []
    for category, feeds in registry.items():
        for feed in feeds:
            jobs.append((category, feed))

    articles: list[dict[str, Any]] = []
    diagnostics: dict[str, dict[str, Any]] = {}
    future_metadata = {}
    with ThreadPoolExecutor(max_workers=min(MAX_WORKERS, max(1, len(jobs)))) as executor:
        for category, feed in jobs:
            key = f"{category}|{feed.get('name') or source_name_from_url(feed['url'], category)}"
            diag = {"key": key, "publisher": feed.get("name") or source_name_from_url(feed["url"], category),
                    "category": category, "status": "running", "article_count": 0,
                    "last_successful_at": None, "checked_at": None, "duration_ms": 0, "error": None}
            with _DIAGNOSTICS_LOCK:
                previous = _FEED_DIAGNOSTICS.get(key, {})
                diag["last_successful_at"] = previous.get("last_successful_at")
            diagnostics[key] = diag
            future = executor.submit(_fetch_feed, feed, category, now, max_age_hours, items_per_feed, diag)
            future_metadata[future] = (key, diag)
        for future in as_completed(future_metadata):
            key, diag = future_metadata[future]
            try:
                articles.extend(future.result())
            except Exception as exc:
                diag.update({"status": "fetch_error", "error": type(exc).__name__})
            if diag.get("status") in {"ok", "empty"}:
                diag["last_successful_at"] = diag.get("checked_at")
            with _DIAGNOSTICS_LOCK:
                previous = _FEED_DIAGNOSTICS.get(key, {})
                if not diag.get("last_successful_at"):
                    diag["last_successful_at"] = previous.get("last_successful_at")
                _FEED_DIAGNOSTICS[key] = dict(diag)

    # Sport is intentionally football-first while retaining other sports.
    # Within each group, newest publication time still wins.
    articles.sort(
        key=lambda item: (
            1 if item.get("category") == "Sport" and item.get("sport_focus") == "football" else 0,
            float(item.get("published_ts") or 0),
        ),
        reverse=True,
    )
    return articles
