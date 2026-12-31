"""FP182 Encore Podcasts: search, RSS, transcripts, ad detection.

Cost design (Richie 25 Dec 2026: free or very, very cheap):
- Podcast search: iTunes Search API, free and keyless.
- Episodes: the show's own RSS feed (SSRF-safe fetch).
- Transcript, in priority order:
  1. the show's published transcript from the feed (free);
  2. Gemini Transcribe 1 on a FREE-tier key
     (KAIVOR_PODCAST_GEMINI_FREE_KEY);
  3. FP183: only if free transcription ultimately fails, or the
     episode is over 2 hours, a paid-tier key Richie pasted as
     fallback (his AI Pro Developer Program credits cover the
     ~$0.19/hour; in-app £5/month estimated hard stop);
  4. otherwise the job waits with a plain "needs free key" status.
- Ad detection: one cheap text-model call over the timestamped
  transcript (existing OpenRouter route, fractions of a penny,
  cached per episode copy forever) merged with a free keyword
  heuristic so recall does not depend on one model alone.
Skip ranges are never invented: no transcript, no ranges.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html import unescape

import requests

from source_manager import FeedCheckError, fetch_feed_safely

ITUNES_SEARCH = "https://itunes.apple.com/search"
_UA = ("Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/120.0 Mobile Safari/537.36 "
       "AppleCoreMedia/1.0")  # FP182f: some hosts 403/415 bot UAs
NS = {
    "itunes": "http://www.itunes.com/dtds/podcast-1.0.dtd",
    "podcast": "https://podcastindex.org/namespace/1.0",
    "content": "http://purl.org/rss/1.0/modules/content/",
    "media": "http://search.yahoo.com/mrss/",
}


# FP227: artwork is never blank. Some feeds (BBC's Infinite
# Monkey Cage, 30 Dec screenshot) carry no itunes:image at
# channel level, and stored rows can predate a backfill. Every
# show/episode leaving this module gets real artwork where the
# feed offers any (channel image, episode image, media
# thumbnail) and a generated monogram tile otherwise.
def monogram_artwork(title):
    """Deterministic SVG tile: initials on a hashed colour."""
    from urllib.parse import quote
    words = [w for w in re.findall(r"[A-Za-z0-9]+", title or "")
             if w.lower() not in ("the", "a", "an", "of", "and")]
    initials = "".join(w[0] for w in words[:2]).upper() or "🎧"
    hue = int(hashlib.sha256(
        (title or "podcast").encode()).hexdigest()[:4], 16) % 360
    svg = (
        "<svg xmlns='http://www.w3.org/2000/svg' "
        "width='600' height='600'>"
        f"<rect width='600' height='600' fill='hsl({hue},45%,26%)'/>"
        "<text x='300' y='360' font-family='sans-serif' "
        "font-size='240' font-weight='700' fill='#ffffff' "
        f"text-anchor='middle'>{initials}</text></svg>")
    return "data:image/svg+xml," + quote(svg)


def valid_artwork(url):
    return isinstance(url, str) and (
        url.startswith("https://") or url.startswith("http://")
        or url.startswith("data:image/"))


def real_artwork(url):
    """FP230: artwork the phone browser will actually show.
    http:// on the https PWA is mixed content and gets blocked
    (Dan Carlin / Grounded monograms, 30 Dec screenshot), and a
    data: monogram is a placeholder, not real artwork."""
    return isinstance(url, str) and url.startswith("https://")


def upgrade_artwork(url):
    """http -> https (most podcast art hosts serve both)."""
    if isinstance(url, str) and url.startswith("http://"):
        return "https://" + url[len("http://"):]
    return url or ""


def ensure_artwork(item, fallback_title=""):
    """Fill item['artwork'] with a monogram when missing/broken.
    Returns True when a real URL was already present."""
    if not isinstance(item, dict):
        return False
    if valid_artwork(item.get("artwork")):
        # FP230: stored http artwork is blocked as mixed
        # content on the phone; upgrade in the payload.
        item["artwork"] = upgrade_artwork(item["artwork"])
        return True
    item["artwork"] = monogram_artwork(
        item.get("show_title") or item.get("title")
        or fallback_title)
    item["artwork_generated"] = True
    return False


def _channel_artwork(channel):
    img = channel.find("itunes:image", NS)
    if img is not None and img.get("href"):
        return img.get("href")
    url = _text(channel, "image/url")
    if url:
        return url
    for tag in ("media:thumbnail", "media:content"):
        node = channel.find(tag, NS)
        if node is not None and node.get("url"):
            return node.get("url")
    return ""

SPAN_KINDS = ("ad", "self_promo", "intro", "outro")

# FP182h: pipeline stage logging. Stage, sizes, durations and HTTP
# statuses only — never the free key, never audio/feed URLs (a paid
# feed URL carries credentials).
log = logging.getLogger("kaivor.podcasts")


def episode_key(feed_url, guid, audio_url):
    raw = f"{feed_url}|{guid or audio_url}"
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


def search_podcasts(term, limit=25, getter=None):
    term = str(term or "").strip()[:120]
    if not term:
        return []
    get = getter or (lambda url, params: requests.get(
        url, params=params, timeout=10,
        headers={"User-Agent": _UA}))
    resp = get(ITUNES_SEARCH, {
        "term": term, "media": "podcast", "entity": "podcast",
        "limit": max(1, min(int(limit or 25), 50)), "country": "GB"})
    resp.raise_for_status()
    out = []
    for r in (resp.json() or {}).get("results", []):
        feed = r.get("feedUrl") or ""
        if not feed:
            continue
        out.append({
            "title": r.get("collectionName") or r.get("trackName") or "",
            "author": r.get("artistName") or "",
            "feed_url": feed,
            "artwork": (r.get("artworkUrl600") or r.get("artworkUrl100")
                        or ""),
            "genres": r.get("genres") or [],
            "episode_count": r.get("trackCount"),
        })
    return out


_ITUNES_ART_CACHE = {}


def _norm_title(t):
    return re.sub(r"[^a-z0-9]+", " ", str(t or "").lower()).strip()


def _norm_feed(u):
    return re.sub(r"^https?://", "", str(u or "").strip().lower()).rstrip("/")


def itunes_artwork(title, feed_url="", getter=None):
    """FP230: Apple artwork backfill. Match by feed URL first,
    then exact normalised title — never a fuzzy guess, so a
    same-named different show cannot steal the tile."""
    key = (_norm_title(title), _norm_feed(feed_url))
    if key in _ITUNES_ART_CACHE:
        return _ITUNES_ART_CACHE[key]
    art = ""
    try:
        for r in search_podcasts(title, limit=10, getter=getter):
            if feed_url and _norm_feed(r.get("feed_url")) == _norm_feed(feed_url):
                art = r.get("artwork") or ""
                break
            if _norm_title(r.get("title")) == _norm_title(title) and r.get("artwork"):
                art = r["artwork"]
                # keep scanning for an exact feed match
    except Exception:
        art = ""
    art = upgrade_artwork(art)
    if not real_artwork(art):
        art = ""
    _ITUNES_ART_CACHE[key] = art
    return art


def backfill_artwork(show, episodes, getter=None):
    """FP230 chain: feed https art -> iTunes art (feed art
    missing/monogram or plain http) -> https-upgraded feed art
    -> monogram. Episodes inheriting the show tile follow."""
    art = show.get("artwork") or ""
    if real_artwork(art):
        return show
    itunes = itunes_artwork(show.get("title"), show.get("feed_url"),
                            getter=getter)
    chosen = itunes or upgrade_artwork(art)
    if real_artwork(chosen):
        old = art
        show["artwork"] = chosen
        show.pop("artwork_generated", None)
        show["artwork_source"] = "itunes" if itunes else "feed-https"
        for ep in episodes or []:
            if not real_artwork(ep.get("artwork")) or ep.get("artwork") == old:
                ep["artwork"] = chosen
    else:
        ensure_artwork(show)
    return show


def _text(el, path):
    node = el.find(path, NS)
    return (node.text or "").strip() if node is not None and node.text else ""


def _duration_seconds(value):
    value = str(value or "").strip()
    if not value:
        return None
    if value.isdigit():
        return int(value)
    parts = value.split(":")
    try:
        nums = [int(float(p)) for p in parts]
    except ValueError:
        return None
    total = 0
    for n in nums:
        total = total * 60 + n
    return total or None


def _enclosure_bytes(value):
    """FP238: enclosure length in bytes, or 0 when the feed
    does not state it (trip-download totals stay honest)."""
    try:
        size = int(float(str(value or "").strip()))
    except (TypeError, ValueError):
        return 0
    return size if 0 < size < 5_000_000_000 else 0


def _strip_html(text):
    text = re.sub(r"<[^>]+>", " ", str(text or ""))
    return re.sub(r"\s+", " ", unescape(text)).strip()


def _tolerant_xml(xml_bytes):
    """FP182e: real feeds ship BOMs, stray control bytes and the
    odd bare ampersand; strict ET rejects the whole show for one
    bad byte. Clean, retry, then fall back to feedparser."""
    data = bytes(xml_bytes or b"")
    attempts = [data, data.lstrip(b"\xef\xbb\xbf \t\r\n")]
    cleaned = re.sub(rb"[\x00-\x08\x0b\x0c\x0e-\x1f]", b"", attempts[1])
    attempts.append(cleaned)
    attempts.append(re.sub(
        rb"&(?!amp;|lt;|gt;|quot;|apos;|#\d+;|#x[0-9a-fA-F]+;)",
        b"&amp;", cleaned))
    last = None
    for attempt in attempts:
        try:
            return ET.fromstring(attempt)
        except ET.ParseError as exc:
            last = exc
    raise last


def parse_feed(xml_bytes, feed_url, limit=60):
    """Parse a podcast RSS feed into show + episodes (newest first)."""
    try:
        root = _tolerant_xml(xml_bytes)
    except ET.ParseError:
        return _parse_feed_feedparser(xml_bytes, feed_url, limit)
    channel = root.find("channel")
    if channel is None:
        # Atom feed: <feed><entry>… enclosure is a link rel.
        return _parse_atom(root, feed_url, limit)
    artwork = _channel_artwork(channel)
    if not artwork:
        # FP227: episode-level image beats a blank tile.
        for item in channel.findall("item"):
            img = item.find("itunes:image", NS)
            if img is not None and img.get("href"):
                artwork = img.get("href")
                break
    show = {
        "title": _text(channel, "title"),
        "author": _text(channel, "itunes:author"),
        "description": _strip_html(_text(channel, "description"))[:600],
        "artwork": artwork,
        "feed_url": feed_url,
    }
    episodes = []
    for item in channel.findall("item")[:limit]:
        enc = item.find("enclosure")
        audio = enc.get("url") if enc is not None else ""
        if not audio:
            continue
        guid = _text(item, "guid") or audio
        ep_art = artwork
        img = item.find("itunes:image", NS)
        if img is not None and img.get("href"):
            ep_art = img.get("href")
        else:
            thumb = item.find("media:thumbnail", NS)
            if thumb is not None and thumb.get("url"):
                ep_art = thumb.get("url")
        published = ""
        raw_date = _text(item, "pubDate")
        if raw_date:
            try:
                dt = parsedate_to_datetime(raw_date)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                published = dt.astimezone(timezone.utc).isoformat()
            except (TypeError, ValueError):
                published = raw_date
        transcripts = []
        for tr in item.findall("podcast:transcript", NS):
            if tr.get("url"):
                transcripts.append({
                    "url": tr.get("url"),
                    "type": (tr.get("type") or "").lower()})
        chapters_url = ""
        ch = item.find("podcast:chapters", NS)
        if ch is not None:
            chapters_url = ch.get("url") or ""
        episodes.append({
            "key": episode_key(feed_url, guid, audio),
            "guid": guid,
            "title": _text(item, "title") or "Untitled episode",
            # FP208: prefer the long show notes, cleaned at
            # serve time; 1200 chars cut most descriptions off.
            "description": (
                _text(item, "content:encoded")
                or _text(item, "description")
                or _text(item, "itunes:summary"))[:20000],
            "audio_url": audio,
            "audio_bytes": _enclosure_bytes(
                enc.get("length") if enc is not None else ""),
            "artwork": ep_art,
            "published": published,
            "duration": _duration_seconds(_text(item, "itunes:duration")),
            "transcripts": transcripts,
            "chapters_url": chapters_url,
            "show_title": show["title"],
            "feed_url": feed_url,
        })
    ensure_artwork(show)
    for ep in episodes:
        if not valid_artwork(ep.get("artwork")):
            ep["artwork"] = show["artwork"]
    return show, episodes


def _parse_atom(root, feed_url, limit):
    ns = {"a": "http://www.w3.org/2005/Atom"}
    def atext(el, path):
        node = el.find(path, ns)
        return (node.text or "").strip() if node is not None and node.text else ""
    artwork = ""
    img = root.find("itunes:image", NS)
    if img is not None:
        artwork = img.get("href") or ""
    if not artwork:
        logo = root.find("a:logo", ns)
        if logo is not None and logo.text:
            artwork = logo.text.strip()
    show = {"title": atext(root, "a:title"),
            "author": atext(root, "a:author/a:name"),
            "description": _strip_html(atext(root, "a:subtitle"))[:600],
            "artwork": artwork, "feed_url": feed_url}
    episodes = []
    for entry in root.findall("a:entry", ns)[:limit]:
        audio = ""
        audio_bytes = 0
        for link in entry.findall("a:link", ns):
            if link.get("rel") == "enclosure" and link.get("href"):
                audio = link.get("href")
                audio_bytes = _enclosure_bytes(link.get("length"))
                break
        if not audio:
            continue
        guid = atext(entry, "a:id") or audio
        episodes.append({
            "key": episode_key(feed_url, guid, audio), "guid": guid,
            "title": atext(entry, "a:title") or "Untitled episode",
            "description": atext(entry, "a:summary")[:20000],
            "audio_url": audio, "audio_bytes": audio_bytes,
            "artwork": artwork,
            "published": atext(entry, "a:published") or atext(entry, "a:updated"),
            "duration": _duration_seconds(_text(entry, "itunes:duration")),
            "transcripts": [], "chapters_url": "",
            "show_title": show["title"], "feed_url": feed_url})
    if not episodes:
        raise ValueError("That feed has no episodes.")
    ensure_artwork(show)
    for ep in episodes:
        if not valid_artwork(ep.get("artwork")):
            ep["artwork"] = show["artwork"]
    return show, episodes


def _parse_feed_feedparser(xml_bytes, feed_url, limit):
    try:
        import feedparser
    except ImportError:
        raise ValueError("That feed could not be read as RSS.")
    parsed = feedparser.parse(xml_bytes)
    feed = getattr(parsed, "feed", {}) or {}
    artwork = ""
    image = feed.get("image") or {}
    if isinstance(image, dict):
        artwork = image.get("href") or image.get("url") or ""
    if not artwork:
        artwork = feed.get("logo") or feed.get("icon") or ""
    show = {"title": feed.get("title") or "",
            "author": feed.get("author") or "",
            "description": _strip_html(feed.get("subtitle") or "")[:600],
            "artwork": artwork, "feed_url": feed_url}
    episodes = []
    for entry in (parsed.entries or [])[:limit]:
        audio = ""
        audio_bytes = 0
        for enc in entry.get("enclosures") or []:
            if enc.get("href"):
                audio = enc["href"]
                audio_bytes = _enclosure_bytes(enc.get("length"))
                break
        if not audio:
            for link in entry.get("links") or []:
                if link.get("rel") == "enclosure" and link.get("href"):
                    audio = link["href"]
                    audio_bytes = _enclosure_bytes(
                        link.get("length"))
                    break
        if not audio:
            continue
        guid = entry.get("id") or audio
        published = ""
        if entry.get("published_parsed"):
            published = datetime(
                *entry["published_parsed"][:6],
                tzinfo=timezone.utc).isoformat()
        episodes.append({
            "key": episode_key(feed_url, guid, audio), "guid": guid,
            "title": entry.get("title") or "Untitled episode",
            "description": (entry.get("summary") or "")[:20000],
            "audio_url": audio, "audio_bytes": audio_bytes,
            "artwork": artwork,
            "published": published,
            "duration": _duration_seconds(entry.get("itunes_duration")),
            "transcripts": [], "chapters_url": "",
            "show_title": show["title"], "feed_url": feed_url})
    if not episodes:
        raise ValueError("That feed has no episodes.")
    ensure_artwork(show)
    for ep in episodes:
        if not valid_artwork(ep.get("artwork")):
            ep["artwork"] = show["artwork"]
    return show, episodes


def fetch_feed(feed_url, limit=60):
    # FP182e: bigger cap (some back-catalogue feeds are >5MB
    # uncompressed), more redirects (feedburner/megaphone chains),
    # basic-auth paid feeds, one retry on transient failure.
    # FP221: compressed attempt, one transient retry, then an
    # identity-encoding fallback — some CDNs (Megaphone/Rogan,
    # 30 Dec) serve a compressed body our decoder cannot unpack
    # from Cloud Run while the plain body is fine.
    attempts = [None, None, "identity"]
    for attempt, encoding in enumerate(attempts):
        try:
            result = fetch_feed_safely(
                feed_url, timeout=20, max_bytes=48_000_000,  # FP182f huge back catalogues
                max_redirects=8, user_agent=_UA, allow_userinfo=True,
                accept_encoding=encoding,
                accept=("application/rss+xml, application/atom+xml, "
                        "application/xml, text/xml, */*"))
            break
        except FeedCheckError as exc:
            msg = str(exc)
            unpack = "could not be unpacked" in msg
            transient = unpack or any(s in msg for s in (
                "too long", "Could not connect", "HTTP 5",
                "HTTP 429"))
            if not transient or attempt == len(attempts) - 1:
                raise
            if attempt == 1 and not unpack:
                raise
            time.sleep(1.5)
    show, episodes = parse_feed(result["content"], feed_url, limit)
    # FP230: http/missing feed art -> iTunes backfill so the
    # stored row and grid get artwork the browser will show.
    backfill_artwork(show, episodes)
    return show, episodes


def parse_opml(xml_bytes):
    """OPML (Pocket Casts export) -> [{title, feed_url}]."""
    root = ET.fromstring(xml_bytes)
    out, seen = [], set()
    for outline in root.iter("outline"):
        url = outline.get("xmlUrl") or outline.get("xmlurl") or ""
        if not url or url in seen:
            continue
        seen.add(url)
        out.append({
            "title": outline.get("title") or outline.get("text") or url,
            "feed_url": url})
    return out


# ---- transcripts -------------------------------------------------

def _ts_to_seconds(value):
    value = str(value).strip().replace(",", ".")
    parts = value.split(":")
    try:
        nums = [float(p) for p in parts]
    except ValueError:
        return None
    total = 0.0
    for n in nums:
        total = total * 60 + n
    return total


def parse_transcript(content, mime=""):
    """SRT/VTT/JSON/plain transcript -> [{start,end,text}] segments.

    Plain text without timings returns one segment with start None;
    ad detection then cannot map ranges and must not invent them.
    """
    if isinstance(content, bytes):
        content = content.decode("utf-8", "replace")
    text = str(content or "").strip()
    if not text:
        return []
    if text.startswith("{") or text.startswith("[") or "json" in mime:
        try:
            data = json.loads(text)
        except ValueError:
            data = None
        if data is not None:
            segments = []
            items = data.get("segments") if isinstance(data, dict) else data
            for seg in items or []:
                if not isinstance(seg, dict):
                    continue
                body = (seg.get("body") or seg.get("text") or "").strip()
                if not body:
                    continue
                start = seg.get("startTime", seg.get("start"))
                end = seg.get("endTime", seg.get("end"))
                segments.append({
                    "start": float(start) if start is not None else None,
                    "end": float(end) if end is not None else None,
                    "text": _strip_html(body)})
            if segments:
                return segments
    # SRT / VTT cue blocks.
    segments = []
    cue = re.compile(
        r"(\d{1,2}:\d{2}(?::\d{2})?[.,]\d{1,3})\s*-->\s*"
        r"(\d{1,2}:\d{2}(?::\d{2})?[.,]\d{1,3})")
    blocks = re.split(r"\n\s*\n", text.replace("\r\n", "\n"))
    for block in blocks:
        m = cue.search(block)
        if not m:
            continue
        body = cue.sub("", block)
        body = re.sub(r"^\s*\d+\s*$", "", body, flags=re.M)
        body = _strip_html(body)
        if body:
            segments.append({
                "start": _ts_to_seconds(m.group(1)),
                "end": _ts_to_seconds(m.group(2)),
                "text": body})
    if segments:
        return segments
    plain = _strip_html(text)
    return [{"start": None, "end": None, "text": plain}] if plain else []


def fetch_feed_transcript(transcripts):
    """Best published transcript: timed formats first. Free."""
    order = ("srt", "vtt", "json", "text", "html")
    ranked = sorted(
        transcripts or [],
        key=lambda t: next(
            (i for i, k in enumerate(order) if k in (t.get("type") or "")),
            len(order)))
    for tr in ranked:
        try:
            result = fetch_feed_safely(
                tr["url"], timeout=15, max_bytes=3_000_000,
                max_redirects=5, user_agent=_UA, accept="*/*")
        except FeedCheckError:
            continue
        segments = parse_transcript(result["content"], tr.get("type", ""))
        if segments and segments[0].get("start") is not None:
            return segments, "feed"
    return None, None


def group_segments(segments, max_chars=420):
    """Merge word/short cues into readable, seekable lines."""
    out = []
    for seg in segments or []:
        if (out and seg.get("start") is not None
                and out[-1].get("end") is not None
                and seg["start"] - out[-1]["end"] < 1.2
                and len(out[-1]["text"]) + len(seg["text"]) < max_chars):
            out[-1]["text"] += " " + seg["text"]
            out[-1]["end"] = seg.get("end")
        else:
            out.append(dict(seg))
    return out


# ---- ad detection ------------------------------------------------

_HEURISTIC = [
    (r"\b(this episode|today'?s episode|the show) is (brought to you|sponsored) by\b", "ad"),
    (r"\bour sponsor\b|\bsponsored by\b|\bbrought to you by\b", "ad"),
    (r"\b(use|enter) (the |our )?code\b|\bour promo code\b", "ad"),
    (r"\b(head|go) to [a-z0-9.-]+\.(com|co\.uk|io|net)\b.*\b(code|offer|discount|free trial|% off)\b", "ad"),
    (r"\bfree trial\b.*\b(sign up|visit|head to|go to)\b", "ad"),
    (r"\b(sign up|subscribe) (to|for) (our|the) (patreon|newsletter|premium|membership)\b", "self_promo"),
    (r"\bcheck out our (other|new) (podcast|show)\b|\bour (other|new) podcast\b", "self_promo"),
    (r"\b(rate|review) (us|the show)\b.*\b(apple podcasts|spotify|five stars)\b", "self_promo"),
    (r"\bcheck out our (shop|store|merch)\b|\bour (shop|store) at\b", "self_promo"),
    (r"\bthanks to .{2,40} for (sponsoring|supporting) (the|this) (show|episode)\b", "ad"),
    (r"\ba word from our sponsors?\b|\bnow a (quick )?word from\b", "ad"),
]


def heuristic_spans(segments):
    """Free keyword detector: expands a hit to its segment block.

    Conservative by design — it only fires on explicit sponsor
    language, so it supplements the model rather than guessing.
    """
    spans = []
    for i, seg in enumerate(segments or []):
        if seg.get("start") is None:
            continue
        low = seg["text"].lower()
        for pattern, kind in _HEURISTIC:
            if re.search(pattern, low):
                start = seg["start"]
                end = seg.get("end") or seg["start"] + 30
                # Extend over following segments that still sound
                # like the same read (code/URL/offer language),
                # capped at ~3 minutes.
                j = i + 1
                while j < len(segments) and end - start < 180:
                    nxt = segments[j]
                    if nxt.get("start") is None:
                        break
                    nlow = nxt["text"].lower()
                    if re.search(
                            r"\b(code|offer|discount|% off|free trial|"
                            r"sign up|visit|head to|terms|"
                            r"[a-z0-9.-]+\.(com|co\.uk|io))\b", nlow):
                        end = nxt.get("end") or end
                        j += 1
                    else:
                        break
                spans.append({
                    "kind": kind, "start": round(start, 1),
                    "end": round(end, 1), "confidence": 0.7,
                    "label": seg["text"][:90], "source": "heuristic",
                    "status": "pending"})
                break
    return merge_spans(spans)


def merge_spans(spans):
    """Sort, drop invalid, merge overlaps (model wins on kind)."""
    clean = []
    for s in spans or []:
        try:
            start, end = float(s["start"]), float(s["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if end <= start or start < 0 or end - start > 900:
            continue
        clean.append({**s, "start": round(start, 1),
                      "end": round(end, 1),
                      "kind": s.get("kind") if s.get("kind") in SPAN_KINDS
                      else "ad"})
    clean.sort(key=lambda s: s["start"])
    merged = []
    for s in clean:
        if merged and s["start"] <= merged[-1]["end"] + 2:
            prev = merged[-1]
            prev["end"] = max(prev["end"], s["end"])
            if s.get("source") == "model":
                prev["kind"] = s["kind"]
                prev["label"] = s.get("label") or prev.get("label", "")
            prev["confidence"] = max(
                float(prev.get("confidence") or 0),
                float(s.get("confidence") or 0))
        else:
            merged.append(dict(s))
    return merged


def _find_quote_time(segments, quote, from_index=0):
    """Map a quoted phrase to the segment time where it starts."""
    needle = re.sub(r"[^a-z0-9 ]", "", str(quote or "").lower()).split()
    if len(needle) < 3:
        return None
    needle = needle[:8]
    for i in range(from_index, len(segments)):
        hay = re.sub(r"[^a-z0-9 ]", "",
                     segments[i]["text"].lower()).split()
        joined = " ".join(hay)
        if " ".join(needle[:4]) in joined:
            return i, segments[i].get("start")
    return None


def map_model_spans(raw_spans, segments):
    """Model spans carry quoted first/last words; map to times.

    A span whose quotes cannot be found in the transcript is
    dropped — never guessed.
    """
    out = []
    for raw in raw_spans or []:
        if not isinstance(raw, dict):
            continue
        kind = raw.get("kind") if raw.get("kind") in SPAN_KINDS else "ad"
        start_hit = _find_quote_time(segments, raw.get("first_words"))
        if not start_hit or start_hit[1] is None:
            # Fall back to model-supplied seconds only if sane and
            # inside the transcript span.
            try:
                start = float(raw.get("start_seconds"))
                end = float(raw.get("end_seconds"))
            except (TypeError, ValueError):
                continue
            last = segments[-1].get("end") if segments else None
            if start < 0 or end <= start or (last and end > last + 30):
                continue
        else:
            idx, start = start_hit
            end_hit = _find_quote_time(
                segments, raw.get("last_words"), from_index=idx)
            if end_hit and segments[end_hit[0]].get("end") is not None:
                end = segments[end_hit[0]]["end"]
            else:
                try:
                    end = float(raw.get("end_seconds"))
                except (TypeError, ValueError):
                    continue
                if end <= start:
                    continue
        try:
            conf = float(raw.get("confidence") or 0.8)
        except (TypeError, ValueError):
            conf = 0.8
        out.append({
            "kind": kind, "start": round(start, 1),
            "end": round(end, 1),
            "confidence": max(0.0, min(1.0, conf)),
            "label": str(raw.get("label") or "")[:90],
            "source": "model", "status": "pending"})
    return merge_spans(out)




def transcript_for_model(segments, limit_chars=90000):
    lines, total = [], 0
    for seg in segments or []:
        if seg.get("start") is None:
            continue
        line = f"[{int(seg['start'])}s] {seg['text']}"
        total += len(line) + 1
        if total > limit_chars:
            break
        lines.append(line)
    return "\n".join(lines)


AD_DETECT_SYSTEM = (
    "You find advert segments in a podcast transcript. The "
    "transcript lines start with [seconds]. Return ONLY JSON: "
    '{"spans":[{"kind":"ad|self_promo|intro|outro",'
    '"first_words":"exact first 6-10 words of the segment",'
    '"last_words":"exact last 6-10 words of the segment",'
    '"start_seconds":0,"end_seconds":0,"confidence":0.0,'
    '"label":"short name, e.g. sponsor name"}]}. '
    "kind ad = paid sponsor read or inserted advert, including "
    "host-read ads that drift in from conversation. self_promo = "
    "the show promoting itself, Patreon, newsletter, other shows, "
    "rate-and-review asks. intro/outro = theme/credits/housekeeping "
    "at the very start or end only. Be thorough: missing an ad is "
    "worse than flagging a borderline promo, but never flag normal "
    "episode content, guests, or discussion of products that is "
    "part of the show. Quote words exactly as they appear.")


def detect_ads_with_model(segments, show_title, episode_title,
                          llm=None, key=None):
    """Cheap text call(s); returns mapped spans or raises.

    FP182h: long episodes (a 5-hour show is ~270k transcript
    chars) are detected in windows instead of silently truncating
    at the first 90k chars, which would have left most of the
    episode unmapped. One window failing keeps the others; only
    all windows failing raises.
    """
    # FP182m: free Gemini key first (the OpenRouter key in env
    # is dead — every window HTTPErrored on S09E04, 26 Dec).
    call = llm or (lambda system, user: gemini_chat(
        system, user, key=key)) if key else (llm or openrouter_chat)
    windows, current, chars = [], [], 0
    for seg in segments or []:
        if seg.get("start") is None:
            continue
        size = len(seg.get("text") or "") + 16
        if current and chars + size > 80000:
            windows.append(current)
            current, chars = [], 0
        current.append(seg)
        chars += size
    if current:
        windows.append(current)
    if not windows:
        raise ValueError("Ad detection returned no usable answer.")
    spans, failures = [], 0
    for index, window in enumerate(windows[:10]):
        try:
            user = (f"Show: {show_title}\nEpisode: {episode_title}\n"
                    f"(transcript part {index + 1} of "
                    f"{min(len(windows), 10)})\n\n"
                    + transcript_for_model(window, limit_chars=90000))
            content = call(AD_DETECT_SYSTEM, user)
            match = re.search(r"\{.*\}", content or "", re.S)
            if not match:
                raise ValueError(
                    "Ad detection returned no usable answer.")
            data = json.loads(match.group(0))
            spans.extend(map_model_spans(data.get("spans"), window))
        except Exception as exc:
            failures += 1
            log.warning("podcast detect window %d/%d failed: %s "
                        "status=%s", index + 1, len(windows),
                        type(exc).__name__,
                        getattr(getattr(exc, "response", None),
                                "status_code", None))
    if failures >= min(len(windows), 10):
        raise ValueError("Ad detection returned no usable answer.")
    return merge_spans(spans)


def summarise_episode(segments, show_title, episode_title,
                      llm=None, key=None):
    call = llm or (lambda system, user: gemini_chat(
        system, user, key=key)) if key else (llm or openrouter_chat)
    text = "\n".join(s["text"] for s in (segments or []))[:60000]
    if not text.strip():
        return ""
    return call(
        "Summarise this podcast episode for the listener in British "
        "English: 2-3 sentence summary, then up to 6 short key-point "
        "bullets. Only what is actually in the transcript.",
        f"Show: {show_title}\nEpisode: {episode_title}\n\n{text}"
    ).strip()[:4000]


CHAPTERS_SYSTEM = (
    "You split a podcast transcript into chapters. Transcript "
    "lines start with [seconds]. Return ONLY JSON: "
    '{"chapters":[{"start_seconds":0,"title":"short chapter '
    'title"}]}. 6-14 chapters, first at 0, starts strictly '
    "increasing and taken from the transcript timings, titles "
    "under 8 words, only topics actually discussed. Skip advert "
    "segments — never make a chapter out of an advert.")


def parse_chapters(content, max_seconds=0):
    """Validate model chapters; never invent timings."""
    match = re.search(r"\{.*\}", content or "", re.S)
    if not match:
        return []
    try:
        data = json.loads(match.group(0))
    except ValueError:
        return []
    out, last = [], -1.0
    for ch in (data.get("chapters") or [])[:20]:
        try:
            start = float(ch.get("start_seconds"))
        except (TypeError, ValueError, AttributeError):
            continue
        title = str(ch.get("title") or "").strip()[:90]
        if not title or start < 0 or start <= last:
            continue
        if max_seconds and start > max_seconds:
            continue
        out.append({"start": start, "title": title})
        last = start
    if out and out[0]["start"] > 60:
        out.insert(0, {"start": 0.0, "title": "Start"})
    return out if len(out) >= 3 else []


def generate_chapters(segments, show_title, episode_title,
                      llm=None, key=None):
    """FP193: AI chapters from the stored transcript (cached by
    the caller). Free key text call; raises on failure so the
    caller can apply the paid-fallback rules."""
    call = llm or (lambda system, user: gemini_chat(
        system, user, key=key)) if key else (llm or openrouter_chat)
    timed = [s for s in (segments or []) if s.get("start") is not None]
    if len(timed) < 10:
        return []
    max_seconds = max((s.get("end") or s.get("start") or 0)
                      for s in timed)
    # Sample evenly so a 5-hour transcript fits one call honestly.
    step = max(1, len(timed) // 500)
    sampled = timed[::step]
    content = call(
        CHAPTERS_SYSTEM,
        f"Show: {show_title}\nEpisode: {episode_title}\n\n"
        + transcript_for_model(sampled, limit_chars=90000))
    return parse_chapters(content, max_seconds=max_seconds)



# FP248: chapter-aware skipping. Publisher chapters sometimes
# label the advert break outright ("Ads", "Sponsors"…); AI
# chapters are told never to make one from an advert, but the
# same check applies to both. Explicit titles only — a chapter
# merely mentioning a sponsor in a longer title is content.
_AD_CHAPTER_RE = re.compile(
    r"^\s*(?:\d+[.):\-]?\s*)?"
    r"(?:ads?|adverts?|advertisements?|ad\s*breaks?|"
    r"commercials?|commercial\s*breaks?|sponsors?|"
    r"sponsored(?:\s+(?:segment|break|message))?|"
    r"promo|promotions?|house\s*ads?)"
    r"(?:\s*(?:break|segment|message|spot))?"
    r"\s*[!.:\-–—]*\s*$", re.I)
# A mislabelled chapter must never swallow half an episode.
CHAPTER_AD_MAX_SECONDS = 1800


def is_ad_chapter_title(title):
    """True only for a chapter titled as an advert break."""
    return bool(_AD_CHAPTER_RE.match(str(title or "")))


def chapter_ad_spans(chapters, duration=0):
    """Skip spans for ad-titled chapters.

    chapters: [{start, title}] (publisher or AI, same shape).
    A span runs to the next chapter, or to duration for the
    last chapter; with no known end it is dropped rather than
    guessed. Spans are capped and returned in start order with
    kind 'ad' so the existing skip-ads toggle governs them.
    """
    try:
        dur = max(0.0, float(duration or 0))
    except (TypeError, ValueError):
        dur = 0.0
    clean = []
    for ch in chapters or []:
        if not isinstance(ch, dict):
            continue
        try:
            start = float(ch.get("start"))
        except (TypeError, ValueError):
            continue
        title = str(ch.get("title") or "").strip()
        if start < 0 or not title:
            continue
        clean.append({"start": start, "title": title})
    clean.sort(key=lambda c: c["start"])
    spans = []
    for i, ch in enumerate(clean):
        if not is_ad_chapter_title(ch["title"]):
            continue
        end = (clean[i + 1]["start"] if i + 1 < len(clean)
               else dur)
        if not end or end <= ch["start"]:
            continue
        end = min(end, ch["start"] + CHAPTER_AD_MAX_SECONDS)
        if dur:
            end = min(end, dur)
        if end - ch["start"] < 3:
            continue
        spans.append({
            "start": round(ch["start"], 1),
            "end": round(end, 1),
            "kind": "ad",
            "label": "Chapter: " + ch["title"][:80],
            "source": "chapter",
            "chapter_title": ch["title"][:80],
        })
    return spans


def gemini_chat(system, user, key=None,
                model="gemini-3.8-flash", timeout=180):
    """FP182m: text call on Richie's free-tier Gemini key.

    Same key as transcription (free tier only, never paid).
    Raises on HTTP error or empty/blocked response.
    """
    key = (key or gemini_free_key() or "").strip()
    if not key:
        raise RuntimeError("No free Gemini key configured.")
    resp = requests.post(
        "https://generativelanguage.googleapis.com/v1beta/"
        f"models/{model}:generateContent",
        headers={"x-goog-api-key": key,
                 "Content-Type": "application/json"},
        json={"systemInstruction": {"parts": [{"text": system}]},
              "contents": [{"role": "user",
                            "parts": [{"text": user}]}],
              "generationConfig": {"temperature": 0.1}},
        timeout=timeout)
    if resp.status_code >= 400:
        log.warning("gemini_chat HTTP %s model=%s body=%s",
                    resp.status_code, model, resp.text[:300])
    resp.raise_for_status()
    data = resp.json() or {}
    parts = (((data.get("candidates") or [{}])[0]
              .get("content") or {}).get("parts") or [])
    text = "".join(part.get("text") or "" for part in parts)
    if not text.strip():
        raise ValueError("Gemini returned no usable answer.")
    return text


def openrouter_chat(system, user, model="google/gemini-2.5-flash",
                    timeout=120):
    key = (os.environ.get("OPENROUTER_API_KEY") or "").strip()
    if not key:
        raise RuntimeError("No AI provider is configured.")
    resp = requests.post(
        "https://openrouter.ai/api/v1/chat/completions",
        headers={"Authorization": f"Bearer {key}",
                 "Content-Type": "application/json"},
        json={"model": model, "temperature": 0.1,
              "messages": [{"role": "system", "content": system},
                           {"role": "user", "content": user}]},
        timeout=timeout)
    resp.raise_for_status()
    data = resp.json()
    return data["choices"][0]["message"]["content"]


# ---- Gemini free-tier transcription ------------------------------

def gemini_free_key():
    return (os.environ.get("KAIVOR_PODCAST_GEMINI_FREE_KEY")
            or "").strip()


# FP183: episodes longer than this go straight to the paid
# fallback key (when saved) instead of a long free-tier retry
# saga; shorter ones always try free first.
PAID_FALLBACK_MIN_SECONDS = 2 * 3600


def test_gemini_free_key(key, getter=None):
    return _test_gemini_key(key, getter=getter, paid=False)


def test_gemini_paid_key(key, getter=None):
    return _test_gemini_key(key, getter=getter, paid=True)


def _test_gemini_key(key, getter=None, paid=False):
    """One tiny call. Returns (ok, plain_message).

    Never logs or echoes the key. A models-list read costs no
    transcription quota on either tier.
    """
    key = str(key or "").strip()
    if not key:
        return False, ("No paid key saved yet — paste your paid "
                       "key first." if paid else
                       "No key saved yet — paste your free key "
                       "first.")
    get = getter or (lambda url, headers: requests.get(
        url, headers=headers, timeout=20))
    try:
        resp = get(
            "https://generativelanguage.googleapis.com/v1beta/"
            "models/gemini-transcribe-1",
            {"x-goog-api-key": key})
    except Exception:
        return False, ("Could not reach Google to test the key. "
                       "Check the connection and try again.")
    if resp.status_code == 200:
        return True, ("Paid key works ✓ It will only be used as "
                      "a fallback (free key first, or episodes "
                      "over 2 hours)." if paid else
                      "Key works ✓ Free transcription is ready — "
                      "tap ✂ Ads on an episode.")
    if resp.status_code in (400, 401, 403):
        return False, ("Google rejected that key. Check you copied "
                       "the whole key from the "
                       + ("paid Gemini Project" if paid
                          else "free-tier project")
                       + " and paste it again.")
    if resp.status_code == 429:
        return False, ("Key is valid but the "
                       + ("paid" if paid else "free")
                       + " limit is hit for now — try again later.")
    return False, ("Google answered unexpectedly "
                   f"({resp.status_code}). Try Test key again "
                   "in a minute.")



class TranscriptionError(RuntimeError):
    """Plain, user-safe transcription failure with a stage tag.

    FP182h: the first real attempt (Those Conspiracy Guys S09E04,
    5h03 / 567MB) died on the 220MB download cap as a bare
    FeedCheckError, which the pipeline could only report as a
    generic dead-end. Every stage now raises this with a specific
    plain message; stage/status go to the server log, never the
    key or any URL.
    """

    def __init__(self, message, stage="", status=None, detail=""):
        super().__init__(message)
        self.detail = str(detail or "")[:300]
        self.stage = stage
        self.status = status


def _http_status(exc):
    resp = getattr(exc, "response", None)
    return getattr(resp, "status_code", None)


def _gemini_upload_audio(key, audio_bytes, mime="audio/mpeg",
                         sleep=time.sleep):
    """Files API resumable upload; returns file URI."""
    try:
        start = requests.post(
            "https://generativelanguage.googleapis.com/upload/v1beta/files",
            headers={
                "x-goog-api-key": key,
                "X-Goog-Upload-Protocol": "resumable",
                "X-Goog-Upload-Command": "start",
                "X-Goog-Upload-Header-Content-Length":
                    str(len(audio_bytes)),
                "X-Goog-Upload-Header-Content-Type": mime,
                "Content-Type": "application/json"},
            json={"file": {"display_name": "kaivor-episode"}},
            timeout=60)
        start.raise_for_status()
    except requests.RequestException as exc:
        status = _http_status(exc)
        raise TranscriptionError(
            "Google refused the audio upload"
            + (f" (HTTP {status})" if status else "")
            + ". Tap Skip ads to try again.",
            stage="upload_start", status=status) from exc
    upload_url = start.headers.get("x-goog-upload-url")
    if not upload_url:
        raise TranscriptionError(
            "Google refused the audio upload. "
            "Tap Skip ads to try again.", stage="upload_start")
    try:
        done = requests.post(
            upload_url,
            headers={"Content-Length": str(len(audio_bytes)),
                     "X-Goog-Upload-Offset": "0",
                     "X-Goog-Upload-Command": "upload, finalize"},
            data=audio_bytes, timeout=600)
        done.raise_for_status()
    except requests.RequestException as exc:
        status = _http_status(exc)
        raise TranscriptionError(
            "The audio upload to Google did not finish"
            + (f" (HTTP {status})" if status else "")
            + ". Tap Skip ads to try again.",
            stage="upload", status=status) from exc
    file_info = (done.json() or {}).get("file") or {}
    uri = file_info.get("uri")
    if not uri:
        raise TranscriptionError(
            "Google's upload returned no file. "
            "Tap Skip ads to try again.", stage="upload")
    # FP182i: a freshly uploaded file is PROCESSING and cannot be
    # referenced by a model request until ACTIVE (Google Files API
    # docs). FP182h's first chunked run uploaded fine, started the
    # interaction immediately, and Google failed it ~40s later.
    # Wait for ACTIVE (audio usually seconds; cap ~5 minutes).
    name = file_info.get("name") or ""
    state = str(file_info.get("state") or "").upper()
    polls = 0
    while state == "PROCESSING" and name and polls < 60:
        sleep(5)
        polls += 1
        try:
            got = requests.get(
                "https://generativelanguage.googleapis.com/"
                f"v1beta/{name}",
                headers={"x-goog-api-key": key}, timeout=30)
            got.raise_for_status()
        except requests.RequestException as exc:
            raise TranscriptionError(
                "Google lost track of the uploaded audio. "
                "Tap Skip ads to try again.",
                stage="upload_wait", status=_http_status(exc)) from exc
        info = got.json() or {}
        state = str(info.get("state") or "").upper()
        uri = info.get("uri") or uri
    if state == "FAILED":
        raise TranscriptionError(
            "Google could not process the uploaded audio. "
            "Tap Skip ads to try again.", stage="upload_wait")
    if state == "PROCESSING":
        raise TranscriptionError(
            "Google is still preparing the audio. "
            "Tap Skip ads to try again in a few minutes.",
            stage="upload_wait")
    log.info("podcast upload: file state=%s after %d polls",
             state or "unspecified", polls)
    return uri, name


def _offset_seconds(value):
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    m = re.match(r"([\d.]+)s?$", str(value).strip())
    return float(m.group(1)) if m else None


def _words_from_interaction(data):
    words = []

    def walk(node):
        if isinstance(node, dict):
            if node.get("type") == "word_info" or (
                    "start_offset" in node and "text" in node):
                words.append(node)
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(data)
    return words


# ---- MP3 frame parsing (FP182h chunking) -------------------------
# Long episodes cannot be downloaded whole (512Mi container) nor
# sent in one free-tier request (100k tokens/min ≈ 66 min of audio
# at 25 tokens/sec). They are fetched in byte ranges and cut on
# MP3 frame boundaries so each chunk is a valid MP3 and its exact
# duration is known for timestamp offsets.

_MP3_BITRATES = {
    # (version_group, layer) -> kbps by bitrate index 1..14
    ("1", 1): [32, 64, 96, 128, 160, 192, 224, 256, 288, 320, 352,
               384, 416, 448],
    ("1", 2): [32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224,
               256, 320, 384],
    ("1", 3): [32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192,
               224, 256, 320],
    ("2", 1): [32, 48, 56, 64, 80, 96, 112, 128, 144, 160, 176,
               192, 224, 256],
    ("2", 2): [8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128,
               144, 160],
    ("2", 3): [8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128,
               144, 160],
}
_MP3_SAMPLE_RATES = {
    "1": [44100, 48000, 32000],
    "2": [22050, 24000, 16000],
    "2.5": [11025, 12000, 8000],
}


def _mp3_frame_at(data, offset):
    """(frame_length, duration_seconds) if a valid MPEG audio
    frame starts at offset, else None."""
    if offset + 4 > len(data):
        return None
    b0, b1, b2 = data[offset], data[offset + 1], data[offset + 2]
    if b0 != 0xFF or (b1 & 0xE0) != 0xE0:
        return None
    version_bits = (b1 >> 3) & 0x3
    layer_bits = (b1 >> 1) & 0x3
    if version_bits == 1 or layer_bits == 0:
        return None
    version = {3: "1", 2: "2", 0: "2.5"}[version_bits]
    layer = {3: 1, 2: 2, 1: 3}[layer_bits]
    bitrate_index = (b2 >> 4) & 0xF
    rate_index = (b2 >> 2) & 0x3
    padding = (b2 >> 1) & 0x1
    if bitrate_index in (0, 15) or rate_index == 3:
        return None
    group = "1" if version == "1" else "2"
    bitrate = _MP3_BITRATES[(group, layer)][bitrate_index - 1] * 1000
    sample_rate = _MP3_SAMPLE_RATES[version][rate_index]
    if layer == 1:
        frame_length = ((12 * bitrate // sample_rate) + padding) * 4
        samples = 384
    elif layer == 2:
        frame_length = 144 * bitrate // sample_rate + padding
        samples = 1152
    else:
        coefficient = 144 if version == "1" else 72
        frame_length = coefficient * bitrate // sample_rate + padding
        samples = 1152 if version == "1" else 576
    if frame_length < 4:
        return None
    return frame_length, samples / sample_rate


def _mp3_chunk(data, max_seconds):
    """Cut data on a frame boundary at/before max_seconds.

    Returns (chunk_bytes, duration_seconds, bytes_consumed) or
    None if no MP3 frames are found. Leading ID3v2 tag / junk
    before the first frame is skipped (counted in consumed, not
    in the chunk). A following frame header must confirm sync so
    random 0xFF bytes in junk are not mistaken for frames.
    """
    start = None
    scan_limit = min(len(data) - 4, 2_000_000)
    for offset in range(max(0, scan_limit)):
        frame = _mp3_frame_at(data, offset)
        if not frame:
            continue
        nxt = offset + frame[0]
        if nxt + 4 <= len(data) and _mp3_frame_at(data, nxt):
            start = offset
            break
        if nxt >= len(data):
            start = offset
            break
    if start is None:
        return None
    offset, duration = start, 0.0
    while offset + 4 <= len(data):
        frame = _mp3_frame_at(data, offset)
        if not frame or offset + frame[0] > len(data):
            break
        if duration and duration + frame[1] > max_seconds:
            break
        duration += frame[1]
        offset += frame[0]
    if offset == start:
        return None
    return data[start:offset], duration, offset


def _mp3_duration(data):
    """Total seconds of MP3 frames in data (0 if none found)."""
    cut = _mp3_chunk(data, float("inf"))
    return cut[1] if cut else 0.0


def _transcribe_chunk(key, audio, mime, poll_seconds, max_polls,
                      sleep=time.sleep):
    """FP182k: retry Google-side UNAVAILABLE failures.

    The FP182j matrix proved Google marks longer interactions
    failed with errors[0].code=UNAVAILABLE (high demand) — a
    transient capacity error, not a bad request. Re-create the
    interaction with backoff instead of failing the episode.
    """
    delays = (15, 30, 60, 120)
    for attempt in range(len(delays) + 1):
        try:
            return _transcribe_chunk_once(
                key, audio, mime, poll_seconds, max_polls,
                sleep=sleep)
        except TranscriptionError as exc:
            if exc.stage == "poll" and "safety" in (
                    exc.detail or "").lower():
                # FP182l: Google's safety filter refuses some
                # chunks outright (S09E04 part 2, 26 Dec 2026:
                # code=safety, "sensitive words"). Retrying the
                # same audio cannot help; split it in half and
                # transcribe each half — smaller context usually
                # passes, and a still-blocked sliver becomes an
                # honest placeholder instead of failing the
                # whole episode. Timestamps stay exact.
                return _transcribe_safety_split(
                    key, audio, mime, poll_seconds, max_polls,
                    sleep)
            if (exc.stage != "poll"
                    or attempt >= len(delays)):
                raise
            log.info("podcast transcribe: Google-side failure "
                     "(%s), retry %d in %ds",
                     exc.detail or exc, attempt + 1,
                     delays[attempt])
            sleep(delays[attempt])


def _transcribe_safety_split(key, audio, mime, poll_seconds,
                             max_polls, sleep):
    duration = _mp3_duration(audio)
    if duration < 60:
        log.warning("podcast transcribe: %.0fs section blocked "
                    "by Google safety filter; placeholder used",
                    duration)
        return [{"start": 0.0, "end": duration,
                 "text": "[section could not be transcribed]"}]
    cut = _mp3_chunk(audio, duration / 2)
    if not cut:
        return [{"start": 0.0, "end": duration,
                 "text": "[section could not be transcribed]"}]
    first, first_dur, consumed = cut
    log.info("podcast transcribe: safety split %.0fs chunk "
             "into %.0fs + rest", duration, first_dur)
    segments = _transcribe_chunk(
        key, first, mime, poll_seconds, max_polls, sleep=sleep)
    rest = _transcribe_chunk(
        key, audio[consumed:], mime, poll_seconds, max_polls,
        sleep=sleep)
    for seg in rest:
        if seg.get("start") is not None:
            seg["start"] += first_dur
            seg["end"] += first_dur
    return segments + rest


def _transcribe_chunk_once(key, audio, mime, poll_seconds,
                           max_polls, sleep=time.sleep):
    """Upload one chunk and run one background interaction.
    Returns word segments with chunk-local timestamps."""
    uri, _name = _gemini_upload_audio(key, audio, mime=mime)
    data = None
    for attempt in range(4):
        try:
            resp = requests.post(
                "https://generativelanguage.googleapis.com/"
                "v1beta/interactions",
                headers={"x-goog-api-key": key,
                         "Content-Type": "application/json"},
                json={
                    "model": "gemini-transcribe-1",
                    "background": True,
                    "input": [{"type": "audio", "uri": uri,
                               "mime_type": mime}],
                    "generation_config": {"transcription_config": {
                        "language_codes": ["en-GB"],
                        "mode": {"type": "verbatim",
                                 "timestamp_granularities":
                                     ["word"]}}}},
                timeout=120)
        except requests.RequestException as exc:
            raise TranscriptionError(
                "Could not reach Google's transcription service. "
                "Tap Skip ads to try again.",
                stage="interact", status=_http_status(exc)) from exc
        if resp.status_code == 429 and attempt < 3:
            # Free tier is 100k tokens/min; back-to-back chunks
            # can trip it. Wait the
            # window out instead of failing the episode.
            log.info("podcast transcribe: 429, backing off "
                     "(attempt %d)", attempt + 1)
            sleep(65)
            continue
        if resp.status_code == 429:
            raise TranscriptionError(
                "Free transcription limit hit for now — "
                "try again later.", stage="interact", status=429)
        if resp.status_code >= 400:
            raise TranscriptionError(
                "Google rejected the transcription request "
                f"(HTTP {resp.status_code}). "
                "Tap Skip ads to try again.",
                stage="interact", status=resp.status_code)
        data = resp.json() or {}
        break
    interaction_id = data.get("id")
    polls = 0
    while (str(data.get("status") or "").lower()
           not in ("completed", "failed", "error", "cancelled")
           and interaction_id and polls < max_polls):
        sleep(poll_seconds)
        polls += 1
        try:
            poll = requests.get(
                "https://generativelanguage.googleapis.com/v1beta/"
                f"interactions/{interaction_id}",
                headers={"x-goog-api-key": key}, timeout=60)
            poll.raise_for_status()
        except requests.RequestException as exc:
            raise TranscriptionError(
                "Lost track of the transcription job at Google. "
                "Tap Skip ads to try again.",
                stage="poll", status=_http_status(exc)) from exc
        data = poll.json() or {}
    status = str(data.get("status") or "").lower()
    if status in ("failed", "error", "cancelled"):
        # FP182i: keep Google's own error detail for the server
        # log (code/message only, truncated; never key/URL) so a
        # failure is diagnosable instead of a generic dead-end.
        err = data.get("error") or {}
        if not err and isinstance(data.get("errors"), list) \
                and data["errors"]:
            # FP182k: Google nests the reason here, e.g.
            # {"code": "UNAVAILABLE", "message": "high demand"}.
            err = data["errors"][0] or {}
        if isinstance(err, dict):
            detail = " ".join(str(err.get(k) or "") for k in
                              ("code", "status", "message")).strip()
        else:
            detail = str(err)
        # FP182j: log the full sanitised response structure —
        # FP182i only looked at top-level data["error"], which was
        # absent; Google's reason may nest under steps/outputs.
        log.warning("podcast transcribe: interaction failed, "
                    "structure=%s",
                    json.dumps(sanitise_interaction(data))[:4000])
        raise TranscriptionError(
            "Transcription failed on Google's side. "
            "Tap Skip ads to try again.", stage="poll",
            detail=detail or f"interaction status={status}")
    if status != "completed" and interaction_id:
        raise TranscriptionError(
            "Transcription is taking too long at Google. "
            "Tap Skip ads to try again in a few minutes.",
            stage="poll")
    segments = []
    for w in _words_from_interaction(data):
        start = _offset_seconds(w.get("start_offset"))
        end = _offset_seconds(w.get("end_offset"))
        text = str(w.get("text") or "").strip()
        if start is None or not text:
            continue
        segments.append({"start": start,
                         "end": end if end is not None else start,
                         "text": text})
    if not segments:
        text = str(data.get("output_text") or "").strip()
        if text:
            return [{"start": None, "end": None, "text": text}]
    return segments


_SENSITIVE_KEYS = ("uri", "url", "key", "token", "authorization")


def sanitise_interaction(data, _depth=0):
    """Structure-only view of an Interactions response for logs.

    Keeps keys, status/error/code/message/state/type values
    (truncated); drops URIs/URLs/keys and transcript text
    (length only). FP182j diagnostic.
    """
    if _depth > 6:
        return "…"
    if isinstance(data, dict):
        out = {}
        for k, v in list(data.items())[:40]:
            lk = str(k).lower()
            if any(s in lk for s in _SENSITIVE_KEYS):
                out[k] = "<redacted>"
            elif lk in ("output_text", "text", "transcript"):
                out[k] = f"<{len(str(v or ''))} chars>"
            elif isinstance(v, (dict, list)):
                out[k] = sanitise_interaction(v, _depth + 1)
            elif lk in ("status", "state", "type", "code",
                        "message", "error", "id", "model",
                        "mime_type", "finish_reason", "role"):
                out[k] = str(v)[:300]
            else:
                out[k] = f"<{type(v).__name__}>"
        return out
    if isinstance(data, list):
        return [sanitise_interaction(v, _depth + 1)
                for v in data[:10]] + (
                    [f"<+{len(data) - 10} more>"]
                    if len(data) > 10 else [])
    return f"<{type(data).__name__}>"


_MIME_BY_EXT = {".mp3": "audio/mpeg", ".m4a": "audio/mp4",
                ".aac": "audio/aac", ".ogg": "audio/ogg",
                ".opus": "audio/opus", ".wav": "audio/wav",
                ".flac": "audio/flac"}


def _audio_mime(audio_url):
    path = re.split(r"[?#]", str(audio_url or ""))[0].lower()
    for ext, mime in _MIME_BY_EXT.items():
        if path.endswith(ext):
            return mime
    return "audio/mpeg"


# FP182k: 7-minute chunks. The FP182j diagnostic matrix (26 Dec
# 2026) showed Google failing longer interactions with
# errors[0].code=UNAVAILABLE ("model experiencing high demand"):
# 120/180/300/450/480s samples completed, 540/600s failed
# repeatedly, and the original 30-min parts never completed.
# Shorter jobs plus retry-with-backoff on UNAVAILABLE is the fix.
_CHUNK_SECONDS = 420
_CHUNK_FETCH_MAX = 24_000_000
_SINGLE_MAX = 180_000_000


def resolve_audio_copy(audio_url, fetcher=None):
    """FP182o: resolve an enclosure to the exact stitched copy.

    Dynamic-ad hosts (Megaphone etc.) stitch a different file per
    request: S09E04 returned 567,433,464 bytes on one request and
    568,398,112 (+~30s pre-roll) on the next, so the copy Richie
    played contained a McDonald's advert the transcribed copy
    never had. Pinning playback (and every transcription range
    fetch) to the one resolved copy keeps spans aligned with the
    audio actually heard. Returns {playback_url, copy_bytes} or
    {} when the host will not range-serve. Never log the URL: it
    may carry a signed query."""
    fetch = fetcher or fetch_feed_safely
    try:
        result = fetch(audio_url, timeout=60, max_bytes=1024,
                       max_redirects=8, user_agent=_UA,
                       accept="audio/*,*/*", byte_range=(0, 0))
    except Exception:
        return {}
    final = result.get("final_url") or ""
    if not final:
        return {}
    return {"playback_url": final,
            "copy_bytes": result.get("total_bytes")}


def transcribe_with_gemini_free(audio_url, key=None, poll_seconds=8,
                                max_polls=90, progress=None,
                                fetcher=None, chunk_transcriber=None,
                                sleep=time.sleep, copy_out=None):
    """Transcribe the exact episode copy on the free tier.

    FP182h: fetched in byte ranges and transcribed in
    frame-accurate MP3 chunks (see _mp3_chunk), so multi-hour /
    hundreds-of-MB episodes work within container memory and
    free-tier token limits. Falls back to a single download when
    the host ignores Range or the audio is not MP3, capped at
    _SINGLE_MAX with a plain message beyond it. Raises
    TranscriptionError (a RuntimeError) with a plain reason.
    """
    key = key or gemini_free_key()
    if not key:
        raise RuntimeError("needs_free_key")
    fetch = fetcher or fetch_feed_safely
    transcribe_chunk = chunk_transcriber or (
        lambda audio, mime: _transcribe_chunk(
            key, audio, mime, poll_seconds, max_polls, sleep=sleep))
    mime = _audio_mime(audio_url)
    # FP182o: after the first fetch resolves redirects, pin every
    # later range fetch to that exact stitched copy (see
    # resolve_audio_copy) and report it via copy_out so playback
    # uses the same copy the spans were mapped on.
    pinned = {"url": audio_url}

    def ranged(start, end):
        try:
            return fetch(pinned["url"], timeout=180,
                         max_bytes=max(_CHUNK_FETCH_MAX,
                                       end - start + 1),
                         max_redirects=8, user_agent=_UA,
                         accept="audio/*,*/*",
                         byte_range=(start, end))
        except FeedCheckError as exc:
            match = re.search(r"HTTP (\d+)", str(exc))
            status = int(match.group(1)) if match else None
            if "too large" in str(exc):
                message = ("That episode's audio is too large to "
                           "download in one piece and its host "
                           "would not serve it in parts.")
            elif status:
                message = (f"The episode's audio host refused the "
                           f"download (HTTP {status}). "
                           "Tap Skip ads to try again.")
            else:
                message = ("Could not download the episode audio. "
                           "Tap Skip ads to try again.")
            raise TranscriptionError(message, stage="download",
                                     status=status) from exc

    first = ranged(0, _CHUNK_FETCH_MAX - 1)
    if first.get("final_url"):
        pinned["url"] = first["final_url"]
    if copy_out is not None:
        copy_out["playback_url"] = pinned["url"]
        copy_out["copy_bytes"] = first.get("total_bytes")
    if not first.get("range_honored"):
        # Host ignored Range: content is the whole file, already
        # capped by max_bytes in the fetcher. If it filled the
        # cap exactly it may be truncated — refuse rather than
        # transcribe a partial copy with wrong timings.
        audio = first["content"]
        if len(audio) >= _CHUNK_FETCH_MAX:
            raise TranscriptionError(
                "That episode is too large to transcribe in one "
                "piece and its host would not serve it in parts. "
                "Try a shorter episode from this show.",
                stage="download")
        log.info("podcast transcribe: single download %d bytes",
                 len(audio))
        segments = transcribe_chunk(audio, mime)
        if not segments:
            raise TranscriptionError(
                "Transcription came back empty. "
                "Tap Skip ads to try again.", stage="empty")
        return group_segments(segments)

    total = first.get("total_bytes")
    log.info("podcast transcribe: ranged download, total=%s bytes",
             total)
    all_segments = []
    offset, time_offset, part = 0, 0.0, 0
    pending = first
    fetch_size = _CHUNK_FETCH_MAX
    while True:
        result = pending or ranged(offset, offset + fetch_size - 1)
        pending = None
        data = result["content"]
        if total is None:
            total = result.get("total_bytes")
        if not data:
            break
        cut = _mp3_chunk(data, _CHUNK_SECONDS)
        if cut is None:
            if offset == 0 and (total is None
                                or total <= _SINGLE_MAX):
                # Not MP3 (m4a/aac/…): one whole download if it
                # fits safely, else an honest refusal.
                whole = ranged(0, _SINGLE_MAX - 1)
                audio = whole["content"]
                if whole.get("range_honored") and total \
                        and len(audio) < total:
                    raise TranscriptionError(
                        "That episode is too large to transcribe "
                        "in one piece. Try a shorter episode "
                        "from this show.", stage="download")
                segments = transcribe_chunk(audio, mime)
                if not segments:
                    raise TranscriptionError(
                        "Transcription came back empty. "
                        "Tap Skip ads to try again.", stage="empty")
                return group_segments(segments)
            raise TranscriptionError(
                "That episode's audio format cannot be split for "
                "transcription. Try another episode.",
                stage="download")
        chunk, duration, consumed = cut
        part += 1
        estimated_parts = ""
        if total and consumed:
            estimated_parts = f" of about {max(part, round(total / max(1, offset + consumed) * part))}"
        if progress:
            try:
                progress(f"Transcribing part {part}"
                         f"{estimated_parts}…")
            except Exception:
                pass
        log.info("podcast transcribe: part %d, %d bytes, "
                 "%.0fs audio at offset %.0fs",
                 part, len(chunk), duration, time_offset)
        segments = transcribe_chunk(chunk, "audio/mpeg")
        if not segments:
            raise TranscriptionError(
                f"Transcription came back empty on part {part}. "
                "Tap Skip ads to try again.", stage="empty")
        if segments[0].get("start") is None:
            # No word timings: ad skips cannot be mapped safely.
            return segments
        for seg in segments:
            seg["start"] += time_offset
            seg["end"] += time_offset
        all_segments.extend(segments)
        offset += consumed
        time_offset += duration
        if total is not None and offset >= total:
            break
        if len(data) < fetch_size and consumed >= len(data):
            break
        # Size the next fetch to one chunk at the observed bitrate
        # (plus slack for the frame cut), capped for memory.
        if duration > 0:
            fetch_size = int(min(
                _CHUNK_FETCH_MAX,
                max(8_000_000, consumed / duration
                    * _CHUNK_SECONDS * 1.08)))
        if part >= 160:  # ~18 hours at 7 min/part; wrong
            raise TranscriptionError(
                "That episode is too long to transcribe. "
                "Try a shorter episode.", stage="download")
    if not all_segments:
        raise TranscriptionError(
            "Transcription came back empty. "
            "Tap Skip ads to try again.", stage="empty")
    log.info("podcast transcribe: done, %d parts, %.0fs audio, "
             "%d word segments", part, time_offset,
             len(all_segments))
    return group_segments(all_segments)


def transcribe_with_gemini(audio_url, key=None, **kwargs):
    """FP183: same chunked/pinned pipeline, any tier's key.
    The caller decides free vs paid; this never picks a key
    beyond the free env slot when none is passed."""
    return transcribe_with_gemini_free(audio_url, key=key, **kwargs)


# FP208-FP212 (29 Dec 2026): episode information packs — detail
# sheet data, guest extraction, AI brief, choose filters,
# start-here + more-like-this. Metadata only: guests/topics come
# from the feed's own words, never invented.

_DESC_JUNK = re.compile(
    r"(patreon|subscribe|follow us|follow [A-Z]|rate and review|"
    r"leave a review|support the show|support us|merch|discord|"
    r"instagram|twitter|facebook|tiktok|youtube\.com|linktr\.ee|"
    r"sponsors?|advertis|promo code|use code|check out our|"
    r"produced by|edited by|theme music|\u00a9|copyright|"
    r"join .*\b(circle|community|newsletter)\b|buy .*\bhere\b|"
    r"shop .*\bhere\b|get email updates|pre-?order|"
    r"previous guests mentioned|independent fact check|"
    r"take .*\bquiz\b|linkedin marketing|"
    r"learn more about your ad choices|privacy policy|"
    r"terms (of|and) (use|service))",
    re.I)
# FP231: chapter timestamps duplicated in show notes, and
# short footer headings ("Follow X:", "The Diary Of A CEO:")
_DESC_TS = re.compile(r"^\d{1,2}:\d{2}(:\d{2})?\s+\S")
_DESC_FOOTER_HEAD = re.compile(r"^.{2,50}:$")


def clean_description(text, limit=4000):
    """Feed description -> readable paragraphs (FP208).

    HTML becomes paragraph breaks, bare URLs and the usual
    support/social/sponsor footer lines are dropped, duplicate
    lines removed. What remains is the show's own words.
    """
    raw = str(text or "")
    raw = re.sub(r"(?i)<\s*br\s*/?>", "\n", raw)
    raw = re.sub(r"(?i)</\s*(p|div|li|h[1-6])\s*>", "\n", raw)
    raw = re.sub(r"<[^>]+>", " ", raw)
    raw = unescape(raw)
    lines, seen = [], set()
    footer = False
    for line in raw.split("\n"):
        line = re.sub(r"https?://\S+", "", line)
        line = re.sub(r"\s+", " ", line).strip(" -–—·|")
        if len(line) < 3 or line.lower() == "ads":
            continue
        if _DESC_TS.match(line):
            continue  # chapters are shown separately
        if _DESC_JUNK.search(line) and len(line) < 200:
            # Strong footer marker: the tail after it is links
            # and credits, so short lines from here are dropped.
            if len(lines) >= 2:
                footer = True
            continue
        if _DESC_FOOTER_HEAD.match(line) and len(lines) >= 2:
            continue
        if footer and len(line) < 80:
            continue
        key = line.lower()
        if key in seen:
            continue
        seen.add(key)
        lines.append(line)
    return "\n\n".join(lines)[:limit].strip()


_GUEST_STOP = {
    "the", "a", "an", "part", "episode", "special", "live",
    "new", "best", "top", "how", "why", "what", "when", "our",
    "your", "this", "that", "with", "from", "into", "about",
    "true", "crime", "history", "story", "stories", "show",
    "podcast", "radio", "news", "daily", "weekly", "series",
    "season", "chapter", "book", "film", "movie", "music",
    "world", "great", "little", "big", "dark", "light",
}
_NAME_WORD = r"[A-Z][a-zA-Z'’.-]+"
_TITLE_PREFIX = r"(?:Dr|Professor|Prof|Sir|Dame|Lord|Lady)\.?\s+"
_NAME = r"(?:" + _TITLE_PREFIX + r")?" + _NAME_WORD + r"(?:\s+(?:de|van|von|der|di|le)\s+" + \
    _NAME_WORD + r"|\s+" + _NAME_WORD + r"){1,3}"
_GUEST_PATTERNS = (
    # (pattern, confidence) — explicit guest wording only.
    (re.compile(r"\b(?i:interview|conversation|chat|talk|"
                r"discussion)\s+(?i:with)\s+(" + _NAME + r")"), "high"),
    (re.compile(r"\b(?i:guest)\s*[:\-–]\s*(" + _NAME + r")"), "high"),
    (re.compile(r"\b(?i:joined by)\s+(" + _NAME + r")"), "high"),
    (re.compile(r"\b(?i:featuring)\s+(" + _NAME + r")"), "high"),
    (re.compile(r"\bfeat\.?\s+(" + _NAME + r")"), "high"),
    (re.compile(r"\bft\.?\s+(" + _NAME + r")"), "high"),
    (re.compile(r"\b(?i:with guest)\s+(" + _NAME + r")"), "high"),
    (re.compile(r"\b(?i:with)\s+(" + _NAME + r")\s*$"), "high"),
    (re.compile(r"\b(?i:with)\s+(" + _NAME + r")\s*[|(\[]"), "high"),
    (re.compile(r"\b(" + _NAME + r")\s+joins\b"), "medium"),
    (re.compile(r"\b(?i:speaks?|talks?|chats?)\s+(?i:to|with)\s+("
                + _NAME + r")"), "medium"),
    (re.compile(r"\b(?i:our guest)(?:\s+(?i:today))?\s+(?:(?i:is)\s+)?("
                + _NAME + r")"), "high"),
)


def _valid_guest_name(name, show_title=""):
    name = re.sub(r"^(?:Dr|Professor|Prof|Sir|Dame|Lord|Lady)\.?\s+", "", name)
    words = [w.strip(".,;:!?()[]\"'") for w in name.split()]
    words = [w for w in words if w]
    if not 2 <= len(words) <= 4:
        return ""
    if any(w.lower() in _GUEST_STOP for w in words):
        return ""
    if any(not w[0].isupper() for w in words
           if w.lower() not in ("de", "van", "von", "der", "di",
                                "le")):
        return ""
    cleaned = " ".join(words)
    if show_title and cleaned.lower() in show_title.lower():
        return ""
    return cleaned


def extract_guests(title, description="", show_title=""):
    """Guests named in the feed's own words (FP209).

    Explicit patterns only (with/featuring/guest/interview…);
    a name must look like a person's name. Returns
    [{name, confidence, source}] — empty when nothing is named,
    never a guess.
    """
    found = {}
    for text, source in ((str(title or ""), "title"),
                         (str(description or "")[:1500],
                          "description")):
        for pattern, confidence in _GUEST_PATTERNS:
            for match in pattern.finditer(text):
                name = _valid_guest_name(match.group(1),
                                         show_title)
                if not name:
                    continue
                prev = found.get(name.lower())
                if prev and prev["confidence"] == "high":
                    continue
                found[name.lower()] = {
                    "name": name, "confidence": confidence,
                    "source": source}
    return sorted(found.values(),
                  key=lambda g: (g["confidence"] != "high",
                                 g["name"]))[:4]


def annotate_episode(episode):
    """Add cleaned description + extracted guests in place."""
    if not isinstance(episode, dict):
        return episode
    episode["description"] = clean_description(
        episode.get("description") or "")
    episode["guests"] = extract_guests(
        episode.get("title"), episode["description"],
        episode.get("show_title"))
    ensure_artwork(episode)
    return episode



def new_episode_alert(prev_published, prev_title, episode,
                      show_title=""):
    """FP245: decide a new-episode alert from stored metadata.

    prev_* is what the subscription row held BEFORE this feed
    check (capture it before update_feed_meta). Returns
    {title, body, dedupe_key} or None. No alert on the
    first-ever meta fill (both prev fields empty), and none
    when the latest episode is unchanged. The guest is named
    only when the feed's own words name one (extract_guests).
    """
    ep = episode or {}
    published = str(ep.get("published") or "").strip()
    ep_title = str(ep.get("title") or "").strip()
    if not ep_title and not published:
        return None
    prev_at = str(prev_published or "").strip()
    prev_t = str(prev_title or "").strip()
    if not prev_at and not prev_t:
        return None  # first-ever fill: baseline, not news
    if published and prev_at and published == prev_at \
            and ep_title == prev_t:
        return None
    if not published and ep_title and ep_title == prev_t:
        return None
    if published and prev_at and published < prev_at:
        return None  # feed went backwards; not a new episode
    show = str(show_title or ep.get("show_title") or "").strip()
    guests = extract_guests(ep_title, ep.get("description") or "",
                            show)
    body = ep_title or "New episode"
    if guests and guests[0]["name"].lower() not in body.lower():
        body += " · with " + guests[0]["name"]
    slug = re.sub(r"[^a-z0-9]+", "-",
                  show.lower()).strip("-")[:40] or "show"
    stamp = (published[:10] if published else
             hashlib.sha1(ep_title.encode()).hexdigest()[:10])
    return {
        "title": "🎧 " + (show or "Encore Podcasts"),
        "body": body[:300],
        "dedupe_key": "encore-new-episode-{}-{}-{}".format(
            slug, stamp,
            hashlib.sha1(
                (show + "|" + published + "|" + ep_title)
                .encode()).hexdigest()[:10]),
    }


BRIEF_SYSTEM = (
    "You brief a listener choosing a podcast episode. Return "
    "ONLY JSON: {\"brief\":\"three short sentences on what the "
    "episode is actually about\",\"topics\":[\"up to 5 short "
    "topic labels\"]}. British English. Only what is in the "
    "material given — never invent guests, claims or events. "
    "If the material is thin, say so in the brief.")


def parse_episode_brief(content):
    match = re.search(r"\{.*\}", content or "", re.S)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except ValueError:
        return None
    brief = str(data.get("brief") or "").strip()[:900]
    topics = [str(t).strip()[:40] for t in
              (data.get("topics") or []) if str(t).strip()][:5]
    if len(brief) < 30:
        return None
    return {"brief": brief, "topics": topics}


def generate_episode_brief(episode, transcript=None, llm=None,
                           key=None):
    """FP210: 3-line brief + topics. Transcript basis when the
    episode is processed, description basis otherwise; the
    caller labels which and caches the result."""
    call = llm or (lambda system, user: gemini_chat(
        system, user, key=key)) if key else (llm or openrouter_chat)
    if transcript:
        material = "\n".join(
            s.get("text") or "" for s in transcript)[:60000]
        basis = "transcript"
    else:
        material = clean_description(
            episode.get("description") or "")
        basis = "description"
    if len(material.strip()) < 80:
        return None
    content = call(
        BRIEF_SYSTEM,
        f"Show: {episode.get('show_title') or ''}\n"
        f"Episode: {episode.get('title') or ''}\n"
        f"Basis: {basis}\n\n{material}")
    parsed = parse_episode_brief(content)
    if not parsed:
        return None
    parsed["basis"] = basis
    return parsed


def filter_episodes(episodes, length="", ad_ready=False,
                    unplayed=False, guest_only=False,
                    newest_first=True):
    """FP211 choose-for-me filters over episode dicts."""
    out = []
    for ep in episodes or []:
        dur = ep.get("duration") or 0
        if length == "short" and not (0 < dur <= 1800):
            continue
        if length == "hour" and not (0 < dur <= 3600):
            continue
        if length == "long" and not dur > 3600:
            continue
        if ad_ready and not ep.get("ad_ready"):
            continue
        if unplayed and ep.get("played"):
            continue
        if guest_only and not (ep.get("guests") or
                               extract_guests(
                                   ep.get("title"),
                                   ep.get("description"),
                                   ep.get("show_title"))):
            continue
        out.append(ep)
    if newest_first:
        out.sort(key=lambda e: e.get("published") or "",
                 reverse=True)
    return out


def start_here(episodes):
    """FP212: one start-here pick per show, honest basis.

    Scores recent, unplayed, substantial-but-not-marathon
    episodes with a real description and a named guest. The
    basis strings say exactly why; no taste model is claimed.
    """
    best, best_score, best_basis = None, -1, []
    total = len(episodes or [])
    for index, ep in enumerate(episodes or []):
        score, basis = 0, []
        dur = ep.get("duration") or 0
        if 1200 <= dur <= 5400:
            score += 3
            basis.append("a manageable length")
        elif dur:
            score += 1
        if len(ep.get("description") or "") >= 300:
            score += 2
            basis.append("a proper episode description")
        guests = ep.get("guests") or extract_guests(
            ep.get("title"), ep.get("description"),
            ep.get("show_title"))
        if guests:
            score += 2
            basis.append("guest: " + guests[0]["name"])
        if not ep.get("played"):
            score += 2
            basis.append("unplayed")
        if index < 5:
            score += 2
            basis.append("recent")
        elif index < 15:
            score += 1
        if ep.get("ad_ready"):
            score += 1
            basis.append("adverts already mapped")
        if score > best_score:
            best, best_score, best_basis = ep, score, basis
    if not best:
        return None
    return {"key": best.get("key"), "title": best.get("title"),
            "basis": best_basis,
            "of_episodes": total}


_TOPIC_STOP = _GUEST_STOP | {
    "episode", "part", "with", "from", "this", "that", "have",
    "been", "were", "will", "about", "their", "there", "which",
    "when", "what", "into", "over", "after", "before", "more",
    "than", "then", "them", "they", "your", "ours", "also",
    "just", "like", "some", "very", "much", "many", "well",
    "back", "down", "away", "even", "still", "being", "does",
}


def _topic_words(episode):
    text = ((episode.get("title") or "") + " "
            + (episode.get("description") or "")[:600]).lower()
    return {w for w in re.findall(r"[a-z][a-z'-]{3,}", text)
            if w not in _TOPIC_STOP}


def similar_episodes(target, pool, limit=6):
    """FP212 more-like-this by guest + topic-word overlap.

    Basis is stated per result; same-show episodes rank below
    cross-show matches with the same overlap so it actually
    surfaces other shows.
    """
    if not target:
        return []
    t_guests = {g["name"].lower() for g in
                (target.get("guests") or extract_guests(
                    target.get("title"),
                    target.get("description"),
                    target.get("show_title")))}
    t_words = _topic_words(target)
    scored = []
    for ep in pool or []:
        if not ep or ep.get("key") == target.get("key"):
            continue
        guests = {g["name"].lower() for g in
                  (ep.get("guests") or extract_guests(
                      ep.get("title"), ep.get("description"),
                      ep.get("show_title")))}
        shared_guests = t_guests & guests
        shared_words = t_words & _topic_words(ep)
        score = len(shared_guests) * 10 + len(shared_words)
        if ep.get("show_title") == target.get("show_title"):
            score -= 2
        if score <= 0 or (not shared_guests
                          and len(shared_words) < 2):
            continue
        basis = []
        if shared_guests:
            basis.append("same guest: "
                         + ", ".join(sorted(
                             g.title() for g in shared_guests)))
        if shared_words:
            basis.append("shared topics: "
                         + ", ".join(sorted(shared_words)[:4]))
        scored.append((score, ep, basis))
    scored.sort(key=lambda x: (-x[0],
                               x[1].get("published") or ""))
    return [dict(ep, similar_basis=basis)
            for _score, ep, basis in scored[:limit]]


def recommend_episodes(pool, history, limit=8):
    """FP228 honest recommendations from Richie's own library.

    Basis, stated per pick: guests/topics from episodes he
    finished or got well into, more from shows he finishes,
    and fresh episodes from subscribed shows he has not
    started. No faked taste model: when history is thin the
    result says so and leans on freshness/metadata only.
    Played, archived and in-progress (Continue) episodes are
    excluded so the shelf never repeats another shelf.
    """
    history = history or []
    strong = [h for h in history
              if h.get("played") or (h.get("position") or 0) > 600]
    thin = len(strong) < 3
    guests, words, shows = {}, {}, {}
    for h in strong:
        ep = h.get("episode") or {}
        show = ep.get("show_title") or ""
        if show:
            shows[show] = shows.get(show, 0) + 1
        for g in ep.get("guests") or extract_guests(
                ep.get("title"), ep.get("description"), show):
            guests[g["name"].lower()] = g["name"]
        for w in _topic_words(ep):
            words[w] = words.get(w, 0) + 1
    started_shows = {(h.get("episode") or {}).get("show_title")
                     for h in history}
    exclude = {h.get("key") for h in history
               if h.get("played") or h.get("archived")
               or (h.get("position") or 0) > 30}
    scored = []
    for ep in pool or []:
        if not ep or ep.get("key") in exclude \
                or ep.get("played") or ep.get("archived"):
            continue
        ep_guests = {g["name"].lower(): g["name"]
                     for g in ep.get("guests") or []}
        shared_g = [guests[k] for k in ep_guests if k in guests]
        shared_w = sorted(
            (w for w in _topic_words(ep) if words.get(w, 0) >= 2),
            key=lambda w: -words[w])[:3]
        show = ep.get("show_title") or ""
        basis, score = [], 0
        if shared_g:
            score += 30 + 5 * len(shared_g)
            basis.append("guest you have listened to: "
                         + ", ".join(shared_g[:2]))
        if shared_w:
            score += 4 * len(shared_w)
            basis.append("topics from episodes you finished: "
                         + ", ".join(shared_w))
        if shows.get(show):
            score += 10 + 2 * shows[show]
            basis.append(f"more {show} — you finish this show")
        elif show and show not in started_shows:
            score += 6
            basis.append("fresh from a show you have not "
                         "started yet")
        if ep.get("ad_ready"):
            score += 2
            basis.append("adverts already mapped")
        if not basis:
            continue
        scored.append((score, ep, basis))
    scored.sort(key=lambda x: (-x[0],
                               x[1].get("published") or ""))
    # One pick per show first pass, then fill, so one show
    # cannot fill the shelf.
    picks, seen_shows = [], set()
    for score, ep, basis in scored:
        if ep.get("show_title") in seen_shows:
            continue
        seen_shows.add(ep.get("show_title"))
        picks.append(dict(ep, recommend_basis=basis))
        if len(picks) >= limit:
            break
    if len(picks) < limit:
        have = {p["key"] for p in picks}
        for score, ep, basis in scored:
            if ep["key"] in have:
                continue
            picks.append(dict(ep, recommend_basis=basis))
            if len(picks) >= limit:
                break
    return {"results": picks, "history_thin": thin,
            "based_on": len(strong)}
