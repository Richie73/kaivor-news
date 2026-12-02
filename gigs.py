"""FP136: gig alerts for Richie's saved artists (Skiddle).

Skiddle's free API (read-only, non-commercial) lists live-music
events near a point. One geo search around Puddington (60 miles,
live music only, next 180 days, artist info included) is cached
for 6 hours; events whose artist list contains one of Richie's
saved artists are the gig alerts. The artist list lives in
gig_artists.json next to this module (his followed artists plus
the headliners from his New Music Friday playlists) and can grow
without a code change. The API key is config
(KAIVOR_SKIDDLE_API_KEY) — never in chat.
"""

from __future__ import annotations

import json
import os
import re
import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import requests

LONDON = ZoneInfo("Europe/London")

PUDDINGTON_LAT = 53.25332
PUDDINGTON_LON = -3.00877
GIGS_RADIUS_MILES = 60
GIGS_DAYS_AHEAD = 180
GIGS_TTL = 6 * 3600  # 6 hours for good results
GIGS_ERROR_TTL = 300  # 5 minutes for errors / not configured

SKIDDLE_SEARCH_URL = "https://www.skiddle.com/api/v1/events/search/"

# Arena-level acts, checked by name as well as by the geo search:
# the geo search returns only the nearest 100 events, so a big
# show 40 miles away can fall outside it. A keyword search per
# headliner (same geo bounds) closes that gap.
HEADLINERS = (
    "Ghost",
    "Iron Maiden",
    "Rammstein",
    "Muse",
    "Billy Joel",
    "Placebo",
    "The Rolling Stones",
    "Bruce Dickinson",
    "Trivium",
    "The Pretty Reckless",
)

_GIGS_CACHE = {"data": None, "fetched_at": 0}
_ARTISTS_CACHE = None


def _normalize_name(name):
    """Lowercase, no leading 'the', no punctuation — for matching."""
    text = re.sub(r"[^a-z0-9 ]", " ", str(name or "").lower())
    text = re.sub(r"\s+", " ", text).strip()
    if text.startswith("the "):
        text = text[4:]
    return text


def _load_artists():
    """Saved-artist names, normalized, from gig_artists.json."""
    global _ARTISTS_CACHE
    if _ARTISTS_CACHE is not None:
        return _ARTISTS_CACHE
    wanted = set()
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gig_artists.json")
    try:
        with open(path, encoding="utf-8") as handle:
            names = json.load(handle)
        for name in names or []:
            normalized = _normalize_name(name)
            if normalized:
                wanted.add(normalized)
    except (OSError, ValueError):
        wanted = set()
    _ARTISTS_CACHE = wanted
    return wanted


def _event_artist_names(event):
    """Artist names on an event, whatever shape Skiddle returns."""
    artists = event.get("artists")
    if isinstance(artists, list):
        names = []
        for artist in artists:
            if isinstance(artist, dict) and artist.get("name"):
                names.append(str(artist["name"]))
            elif isinstance(artist, str):
                names.append(artist)
        return names
    if isinstance(artists, dict) and artists.get("name"):
        return [str(artists["name"])]
    if isinstance(event.get("artist"), str):
        return [event["artist"]]
    return []


def _parse_date(event):
    """Event date as YYYY-MM-DD, from startdate or date."""
    raw = str(event.get("startdate") or event.get("date") or "").strip()
    if not raw:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw[: len(fmt)], fmt).date().isoformat()
        except ValueError:
            continue
    return raw[:10] or None


def _parse_gig(event, matched_artist):
    """One gig dict in the shape the Hub card renders."""
    venue = event.get("venue") or {}
    if not isinstance(venue, dict):
        venue = {}
    event_id = event.get("id")
    link = event.get("link") or event.get("url") or ""
    if not link and event_id:
        link = f"https://www.skiddle.com/e/{event_id}"
    return {
        "artist": matched_artist,
        "event": str(event.get("eventname") or event.get("name") or matched_artist),
        "venue": str(venue.get("name") or ""),
        "town": str(venue.get("town") or event.get("town") or ""),
        "date": _parse_date(event),
        "link": str(link),
        "image": str(event.get("largeimageurl") or event.get("imageurl") or ""),
    }


def _search_skiddle(api_key, params):
    """One Skiddle search call; returns a list of events (or [])."""
    try:
        response = requests.get(SKIDDLE_SEARCH_URL, params=params, timeout=20)
    except requests.RequestException:
        return None
    if response.status_code in (401, 403):
        return "bad_key"
    if response.status_code != 200:
        return None
    try:
        payload = response.json()
    except ValueError:
        return None
    if isinstance(payload, dict) and payload.get("error"):
        return None
    results = payload.get("results") if isinstance(payload, dict) else None
    return results if isinstance(results, list) else None


def fetch_gigs(api_key):
    """Live-music events near Puddington, filtered to saved artists."""
    if not api_key:
        return {"status": "not_configured"}
    wanted = _load_artists()
    if not wanted:
        return {"status": "error", "error": "No saved artists to match gigs against."}
    today = datetime.now(LONDON).date()
    base_params = {
        "api_key": api_key,
        "latitude": PUDDINGTON_LAT,
        "longitude": PUDDINGTON_LON,
        "radius": GIGS_RADIUS_MILES,
        "eventcode": "LIVE",
        "order": "distance",
        "description": 1,
        "minDate": today.isoformat(),
        "maxDate": (today + timedelta(days=GIGS_DAYS_AHEAD)).isoformat(),
        "limit": 100,
    }
    events = _search_skiddle(api_key, base_params)
    if events == "bad_key":
        return {"status": "error", "error": "Skiddle refused the API key."}
    if events is None:
        return {"status": "error", "error": "Could not reach Skiddle."}
    by_id = {}
    for event in events:
        if isinstance(event, dict) and event.get("id") is not None:
            by_id[event["id"]] = event
    for headliner in HEADLINERS:
        keyword_params = dict(base_params)
        keyword_params["keyword"] = headliner
        found = _search_skiddle(api_key, keyword_params)
        if found == "bad_key":
            return {"status": "error", "error": "Skiddle refused the API key."}
        if not found:
            continue
        for event in found:
            if isinstance(event, dict) and event.get("id") is not None:
                by_id.setdefault(event["id"], event)
    gigs = []
    seen = set()
    for event in by_id.values():
        matched = None
        for name in _event_artist_names(event):
            if _normalize_name(name) in wanted:
                matched = name
                break
        if not matched:
            continue
        # Tribute acts list the original artist as the performer, so
        # "Billy Joel Tribute Show" would otherwise pass as Billy Joel.
        if "tribute" in (event.get("eventname") or "").lower():
            continue
        gig = _parse_gig(event, matched)
        key = (gig["artist"].lower(), gig["event"].lower(), gig["date"])
        if key in seen:
            continue
        seen.add(key)
        gigs.append(gig)
    gigs.sort(key=lambda g: (g["date"] or "9999", g["artist"].lower()))
    return {"status": "ok", "gigs": gigs}


def get_gigs(api_key):
    """Cached fetch: 6 hours for good results, 5 minutes otherwise."""
    now = time.time()
    cached = _GIGS_CACHE["data"]
    if cached is not None:
        ttl = GIGS_TTL if cached.get("status") == "ok" else GIGS_ERROR_TTL
        if now - _GIGS_CACHE["fetched_at"] < ttl:
            return cached
    result = fetch_gigs(api_key)
    _GIGS_CACHE["data"] = result
    _GIGS_CACHE["fetched_at"] = now
    return result
