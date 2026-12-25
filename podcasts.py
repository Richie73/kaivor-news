"""FP182 Encore Podcasts: search, RSS, transcripts, ad detection.

Cost design (Richie 25 Dec 2026: free or very, very cheap):
- Podcast search: iTunes Search API, free and keyless.
- Episodes: the show's own RSS feed (SSRF-safe fetch).
- Transcript, in priority order:
  1. the show's published transcript from the feed (free);
  2. Gemini Transcribe 1 on a FREE-tier key
     (KAIVOR_PODCAST_GEMINI_FREE_KEY) — never the paid project key,
     so no silent transcription bills;
  3. otherwise the job waits with a plain "needs free key" status.
- Ad detection: one cheap text-model call over the timestamped
  transcript (existing OpenRouter route, fractions of a penny,
  cached per episode copy forever) merged with a free keyword
  heuristic so recall does not depend on one model alone.
Skip ranges are never invented: no transcript, no ranges.
"""
from __future__ import annotations

import hashlib
import json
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
}
SPAN_KINDS = ("ad", "self_promo", "intro", "outro")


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
    artwork = ""
    img = channel.find("itunes:image", NS)
    if img is not None:
        artwork = img.get("href") or ""
    if not artwork:
        artwork = _text(channel, "image/url")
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
            "description": _strip_html(
                _text(item, "description")
                or _text(item, "itunes:summary"))[:1200],
            "audio_url": audio,
            "artwork": ep_art,
            "published": published,
            "duration": _duration_seconds(_text(item, "itunes:duration")),
            "transcripts": transcripts,
            "chapters_url": chapters_url,
            "show_title": show["title"],
            "feed_url": feed_url,
        })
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
    show = {"title": atext(root, "a:title"),
            "author": atext(root, "a:author/a:name"),
            "description": _strip_html(atext(root, "a:subtitle"))[:600],
            "artwork": artwork, "feed_url": feed_url}
    episodes = []
    for entry in root.findall("a:entry", ns)[:limit]:
        audio = ""
        for link in entry.findall("a:link", ns):
            if link.get("rel") == "enclosure" and link.get("href"):
                audio = link.get("href"); break
        if not audio:
            continue
        guid = atext(entry, "a:id") or audio
        episodes.append({
            "key": episode_key(feed_url, guid, audio), "guid": guid,
            "title": atext(entry, "a:title") or "Untitled episode",
            "description": _strip_html(atext(entry, "a:summary"))[:1200],
            "audio_url": audio, "artwork": artwork,
            "published": atext(entry, "a:published") or atext(entry, "a:updated"),
            "duration": _duration_seconds(_text(entry, "itunes:duration")),
            "transcripts": [], "chapters_url": "",
            "show_title": show["title"], "feed_url": feed_url})
    if not episodes:
        raise ValueError("That feed has no episodes.")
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
    show = {"title": feed.get("title") or "",
            "author": feed.get("author") or "",
            "description": _strip_html(feed.get("subtitle") or "")[:600],
            "artwork": artwork, "feed_url": feed_url}
    episodes = []
    for entry in (parsed.entries or [])[:limit]:
        audio = ""
        for enc in entry.get("enclosures") or []:
            if enc.get("href"):
                audio = enc["href"]; break
        if not audio:
            for link in entry.get("links") or []:
                if link.get("rel") == "enclosure" and link.get("href"):
                    audio = link["href"]; break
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
            "description": _strip_html(entry.get("summary") or "")[:1200],
            "audio_url": audio, "artwork": artwork,
            "published": published,
            "duration": _duration_seconds(entry.get("itunes_duration")),
            "transcripts": [], "chapters_url": "",
            "show_title": show["title"], "feed_url": feed_url})
    if not episodes:
        raise ValueError("That feed has no episodes.")
    return show, episodes


def fetch_feed(feed_url, limit=60):
    # FP182e: bigger cap (some back-catalogue feeds are >5MB
    # uncompressed), more redirects (feedburner/megaphone chains),
    # basic-auth paid feeds, one retry on transient failure.
    last = None
    for attempt in range(2):
        try:
            result = fetch_feed_safely(
                feed_url, timeout=20, max_bytes=48_000_000,  # FP182f huge back catalogues
                max_redirects=8, user_agent=_UA, allow_userinfo=True,
                accept=("application/rss+xml, application/atom+xml, "
                        "application/xml, text/xml, */*"))
            break
        except FeedCheckError as exc:
            last = exc
            msg = str(exc)
            transient = any(s in msg for s in (
                "too long", "Could not connect", "HTTP 5",
                "HTTP 429", "could not be unpacked"))
            if not transient or attempt == 1:
                raise
            time.sleep(1.5)
    return parse_feed(result["content"], feed_url, limit)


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
                          llm=None):
    """One cheap text call; returns mapped spans or raises."""
    call = llm or openrouter_chat
    user = (f"Show: {show_title}\nEpisode: {episode_title}\n\n"
            + transcript_for_model(segments))
    content = call(AD_DETECT_SYSTEM, user)
    match = re.search(r"\{.*\}", content or "", re.S)
    if not match:
        raise ValueError("Ad detection returned no usable answer.")
    data = json.loads(match.group(0))
    return map_model_spans(data.get("spans"), segments)


def summarise_episode(segments, show_title, episode_title, llm=None):
    call = llm or openrouter_chat
    text = "\n".join(s["text"] for s in (segments or []))[:60000]
    if not text.strip():
        return ""
    return call(
        "Summarise this podcast episode for the listener in British "
        "English: 2-3 sentence summary, then up to 6 short key-point "
        "bullets. Only what is actually in the transcript.",
        f"Show: {show_title}\nEpisode: {episode_title}\n\n{text}"
    ).strip()[:4000]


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


def test_gemini_free_key(key, getter=None):
    """One tiny free-tier call. Returns (ok, plain_message).

    Never logs or echoes the key. A models-list read costs no
    transcription quota.
    """
    key = str(key or "").strip()
    if not key:
        return False, "No key saved yet — paste your free key first."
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
        return True, ("Key works ✓ Free transcription is ready — "
                      "tap ✂ Ads on an episode.")
    if resp.status_code in (400, 401, 403):
        return False, ("Google rejected that key. Check you copied "
                       "the whole key from the free-tier project "
                       "and paste it again.")
    if resp.status_code == 429:
        return False, ("Key is valid but the free limit is hit "
                       "for now — try again later.")
    return False, ("Google answered unexpectedly "
                   f"({resp.status_code}). Try Test key again "
                   "in a minute.")


def _gemini_upload_audio(key, audio_bytes, mime="audio/mpeg"):
    """Files API resumable upload; returns file URI."""
    start = requests.post(
        "https://generativelanguage.googleapis.com/upload/v1beta/files",
        headers={
            "x-goog-api-key": key,
            "X-Goog-Upload-Protocol": "resumable",
            "X-Goog-Upload-Command": "start",
            "X-Goog-Upload-Header-Content-Length": str(len(audio_bytes)),
            "X-Goog-Upload-Header-Content-Type": mime,
            "Content-Type": "application/json"},
        json={"file": {"display_name": "kaivor-episode"}},
        timeout=60)
    start.raise_for_status()
    upload_url = start.headers.get("x-goog-upload-url")
    if not upload_url:
        raise RuntimeError("Transcription upload was refused.")
    done = requests.post(
        upload_url,
        headers={"Content-Length": str(len(audio_bytes)),
                 "X-Goog-Upload-Offset": "0",
                 "X-Goog-Upload-Command": "upload, finalize"},
        data=audio_bytes, timeout=600)
    done.raise_for_status()
    file_info = (done.json() or {}).get("file") or {}
    uri = file_info.get("uri")
    if not uri:
        raise RuntimeError("Transcription upload returned no file.")
    return uri, file_info.get("name") or ""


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


def transcribe_with_gemini_free(audio_url, key=None, poll_seconds=8,
                                max_polls=90):
    """Download the exact episode copy, transcribe on free tier.

    Returns grouped segments with word-level timing. Raises
    RuntimeError with a plain reason on any failure.
    """
    key = key or gemini_free_key()
    if not key:
        raise RuntimeError("needs_free_key")
    result = fetch_feed_safely(
        audio_url, timeout=120, max_bytes=220_000_000,
        max_redirects=8, user_agent=_UA, accept="audio/*,*/*")
    audio = result["content"]
    uri, _name = _gemini_upload_audio(key, audio)
    resp = requests.post(
        "https://generativelanguage.googleapis.com/v1beta/interactions",
        headers={"x-goog-api-key": key,
                 "Content-Type": "application/json"},
        json={
            "model": "gemini-transcribe-1",
            "background": True,
            "input": [{"type": "audio", "uri": uri,
                       "mime_type": "audio/mpeg"}],
            "generation_config": {"transcription_config": {
                "language_codes": ["en-GB"],
                "mode": {"type": "verbatim",
                         "timestamp_granularities": ["word"]}}}},
        timeout=120)
    if resp.status_code == 429:
        raise RuntimeError(
            "Free transcription limit hit for now — try again later.")
    resp.raise_for_status()
    data = resp.json() or {}
    interaction_id = data.get("id")
    polls = 0
    while (str(data.get("status") or "").lower()
           not in ("completed", "failed", "error")
           and interaction_id and polls < max_polls):
        time.sleep(poll_seconds)
        polls += 1
        poll = requests.get(
            "https://generativelanguage.googleapis.com/v1beta/"
            f"interactions/{interaction_id}",
            headers={"x-goog-api-key": key}, timeout=60)
        poll.raise_for_status()
        data = poll.json() or {}
    if str(data.get("status") or "").lower() in ("failed", "error"):
        raise RuntimeError("Transcription failed on Google's side.")
    words = _words_from_interaction(data)
    segments = []
    for w in words:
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
        if not text:
            raise RuntimeError("Transcription came back empty.")
        return [{"start": None, "end": None, "text": text}]
    return group_segments(segments)
