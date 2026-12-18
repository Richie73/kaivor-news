"""Publisher article images (FP165).

Richie, 18 Dec 2026: stock photos next to headlines are often only
loosely related. The most relevant picture for a story is the one
the publisher chose for that exact article — the Open Graph /
Twitter card image in the article page's <head> (the same image
WhatsApp/X show in a link preview). This module fetches the article
page server-side, extracts that image URL, and hands it back for
the browser to hotlink from the publisher's CDN, exactly as a link
preview does. Nothing is downloaded or rehosted.

Chain (main.py /api/article_image): feed image (already on the
card) -> publisher og:image (here) -> Openverse stock fallback
(stock_images.py, labelled "Illustrative photo").

Safety/speed:
- Fetching goes through source_manager.fetch_feed_safely, so the
  FP162 SSRF defences apply unchanged (public IPs only, validated
  IP connect, redirects re-validated, default ports, no embedded
  credentials). Only the first ~1MB is read (truncate_ok) — og
  tags live in <head>, and a huge article body must not fail the
  lookup or slow it down. 4s timeout.
- Results cached in-process per article URL: hits for the process
  life (bounded), misses for an hour so a publisher that was down
  gets retried later but a blocked one is not hammered per card.
- Google News redirect links (FP154 fallback feeds) are skipped:
  their og:image is a generic Google graphic, not the story photo
  (verified 18 Dec 2026 — SamMobile and Trusted Reviews cards
  returned the identical googleusercontent image).
- Generic site graphics (logos, default share images, favicons)
  are rejected so a publisher with no story photo falls through
  to the stock fallback instead of showing its logo big.
- Nothing here raises into a request: any failure returns None.
"""

import html as html_lib
import re
import time
from collections import OrderedDict
from urllib.parse import urljoin, urlparse

from source_manager import FeedCheckError, fetch_feed_safely

FETCH_TIMEOUT_SECONDS = 4
FETCH_MAX_BYTES = 1_000_000
USER_AGENT = "KaivorNews/1.0 (personal news reader; link preview)"
ACCEPT = "text/html,application/xhtml+xml,*/*;q=0.1"

_CACHE_MAX_ENTRIES = 600
_MISS_TTL_SECONDS = 3600

# Hosts whose og:image is never the story photo.
_SKIP_HOSTS = frozenset({"news.google.com"})

# Path fragments that mark a generic site graphic rather than a
# story photo. Deliberately narrow: a false reject costs a stock
# fallback, a false accept shows a logo as the story picture.
_GENERIC_FRAGMENTS = (
    "/logo", "logo.", "-logo", "_logo",
    "favicon", "apple-touch-icon",
    "default-image", "default_image", "default-share",
    "og-default", "og_default", "social-default",
    "share-default", "placeholder",
)

_META_TAG_RE = re.compile(r"<meta\b[^>]*>", re.IGNORECASE)
_LINK_TAG_RE = re.compile(r"<link\b[^>]*>", re.IGNORECASE)
_ATTR_RE = re.compile(
    r"""([a-zA-Z:-]+)\s*=\s*(?:"([^"]*)"|'([^']*)')""")

# Preference order: og:image is the publisher's chosen preview;
# secure_url variant next, then Twitter card, then image_src.
_WANTED_META = (
    "og:image", "og:image:url", "og:image:secure_url",
    "twitter:image", "twitter:image:src",
)

_cache = OrderedDict()  # url -> (expires_at_or_None, result_or_None)


def _attrs(tag):
    out = {}
    for name, dq, sq in _ATTR_RE.findall(tag):
        out[name.lower()] = html_lib.unescape(dq or sq or "")
    return out


def _clean_image_url(raw, base_url):
    """Absolute http(s) image URL or None. Rejects data:/blob:,
    embedded credentials, and generic site graphics."""
    if not raw:
        return None
    url = urljoin(base_url, raw.strip())
    try:
        parsed = urlparse(url)
    except ValueError:
        return None
    if parsed.scheme not in ("http", "https"):
        return None
    if not parsed.hostname or parsed.username or parsed.password:
        return None
    path = parsed.path.lower()
    if any(fragment in path for fragment in _GENERIC_FRAGMENTS):
        return None
    return url


def extract_publisher_image(page_html, base_url):
    """The publisher-chosen preview image from article HTML.

    Returns {"url", "alt"} or None. Pure function — unit-tested
    against fixture heads, no network.
    """
    if not page_html:
        return None
    # og tags live in <head>; scanning the whole fetched megabyte
    # is still cheap, but stop at </head> when present so body
    # meta (embeds, related stories) cannot win.
    head_end = page_html.lower().find("</head>")
    scope = page_html[:head_end] if head_end != -1 else page_html

    found = {}
    alt = ""
    for tag in _META_TAG_RE.findall(scope):
        attrs = _attrs(tag)
        key = (attrs.get("property") or attrs.get("name") or "").lower()
        content = attrs.get("content") or ""
        if key in _WANTED_META and content and key not in found:
            found[key] = content
        elif key in ("og:image:alt", "twitter:image:alt") and content:
            alt = alt or content.strip()
    for key in _WANTED_META:
        url = _clean_image_url(found.get(key), base_url)
        if url:
            return {"url": url, "alt": alt[:200]}
    for tag in _LINK_TAG_RE.findall(scope):
        attrs = _attrs(tag)
        if (attrs.get("rel") or "").lower() == "image_src":
            url = _clean_image_url(attrs.get("href"), base_url)
            if url:
                return {"url": url, "alt": alt[:200]}
    return None


def _cache_get(url):
    entry = _cache.get(url)
    if entry is None:
        return False, None
    expires, result = entry
    if expires is not None and time.time() > expires:
        del _cache[url]
        return False, None
    _cache.move_to_end(url)
    return True, result


def _cache_put(url, result):
    expires = None if result else time.time() + _MISS_TTL_SECONDS
    _cache[url] = (expires, result)
    _cache.move_to_end(url)
    while len(_cache) > _CACHE_MAX_ENTRIES:
        _cache.popitem(last=False)


def get_publisher_image(article_url, fetcher=None):
    """Publisher preview image for one article URL, or None.

    ``fetcher`` is a test seam with fetch_feed_safely's signature.
    Never raises.
    """
    url = (article_url or "").strip()
    if not url or len(url) > 2000:
        return None
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return None
    if host in _SKIP_HOSTS:
        return None
    hit, result = _cache_get(url)
    if hit:
        return result
    fetch = fetcher or fetch_feed_safely
    result = None
    try:
        page = fetch(
            url,
            timeout=FETCH_TIMEOUT_SECONDS,
            max_bytes=FETCH_MAX_BYTES,
            max_redirects=4,
            user_agent=USER_AGENT,
            accept=ACCEPT,
            truncate_ok=True,
        )
        text = page["content"].decode("utf-8", errors="replace")
        result = extract_publisher_image(text, page["final_url"])
    except Exception:
        result = None
    _cache_put(url, result)
    return result
