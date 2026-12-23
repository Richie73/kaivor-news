"""FP176 Encore hub shelves: pure data + helpers.

Everything here is either verified fact (Ren's Wembley date/ticket
link, radio app packages + web players, LibriVox catalogue pages —
all checked 23 Dec 2026) or a pure function over Richie's own
Encore activity. No invented gigs, prices, links or history.
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import date, timedelta

# --- Feature 1: gig shelf -------------------------------------------
# Ren, OVO Arena Wembley, Sat 27 Mar 2027, doors 18:30. Richie
# already holds tickets (AXS), so this is pinned as "you're going",
# never as something to buy. AXS event page verified 23 Dec 2026.
PINNED_GIG = {
    "artist": "Ren",
    "event": "Ren — OVO Arena Wembley",
    "venue": "OVO Arena Wembley",
    "town": "London",
    "date": "2027-03-27",
    "doors": "18:30",
    "link": "https://www.axs.com/uk/events/1664604/ren-tickets",
    "pinned": True,
    "note": "You've got tickets · in your AXS account",
}


def gig_shelf(synced_gigs, today=None):
    """Pinned Ren first, then the real synced gig list.

    A synced listing for the same artist+date as the pinned gig is
    dropped (the pinned card already covers it). Prices are only
    ever what the sync retrieved; anything else is labelled
    "Price not checked yet" — never an invented figure.
    """
    today = today or date.today()
    out = []
    if PINNED_GIG["date"] >= today.isoformat():
        out.append(dict(PINNED_GIG))
    for gig in synced_gigs or []:
        if not isinstance(gig, dict):
            continue
        gig_date = str(gig.get("date") or "")
        if gig_date < today.isoformat():
            continue
        if (str(gig.get("artist") or "").lower() == "ren"
                and gig_date == PINNED_GIG["date"]):
            continue
        price_min, price_max = gig.get("price_min"), gig.get("price_max")
        if price_min is not None:
            price_text = "£{:.2f}".format(float(price_min))
            if price_max is not None and float(price_max) > float(price_min):
                price_text += "–£{:.2f}".format(float(price_max))
        else:
            price_text = "Price not checked yet"
        out.append({
            "artist": str(gig.get("artist") or ""),
            "event": str(gig.get("event") or gig.get("artist") or ""),
            "venue": str(gig.get("venue") or ""),
            "town": str(gig.get("town") or ""),
            "date": gig_date,
            "link": str(gig.get("link") or ""),
            "price_text": price_text,
            "pinned": False,
        })
    return out


# --- Feature 3: radio shelf -----------------------------------------
# Packages verified from the official Play listings 23 Dec 2026
# (Planet Rock com.bauermedia.planetrock, Kerrang!
# com.bauermedia.kerrangradio, Global Player com.global.player,
# BBC Sounds com.bbc.sounds). The client builds https intents
# pinned to these packages with the station web player as
# S.browser_fallback_url, so a missing app lands on the web
# player, never the Play Store.
RADIO = [
    {"name": "Planet Rock", "sub": "Where rock lives",
     "package": "com.bauermedia.planetrock",
     "web": "https://www.planetrock.com/", "color": "#f97316", "icon": "🪐"},
    {"name": "Kerrang! Radio", "sub": "Everything that rocks",
     "package": "com.bauermedia.kerrangradio",
     "web": "https://www.kerrangradio.co.uk/", "color": "#eab308", "icon": "K!"},
    {"name": "Radio X", "sub": "Indie & alternative · Global Player",
     "package": "com.global.player",
     "web": "https://www.globalplayer.com/live/radiox/uk/",
     "color": "#38bdf8", "icon": "X"},
    {"name": "BBC Radio 6 Music", "sub": "Music beyond the mainstream · BBC Sounds",
     "package": "com.bbc.sounds",
     "web": "https://www.bbc.co.uk/sounds/play/live:bbc_6music",
     "color": "#f43f5e", "icon": "6"},
]

# --- Feature 4: LibriVox shelf --------------------------------------
# Curated for Richie's shelves (gothic, horror, storyteller).
# Every catalogue URL verified on librivox.org 23 Dec 2026;
# durations only where the catalogue/search result stated them.
LIBRIVOX = [
    {"title": "Dracula", "author": "Bram Stoker",
     "note": "Solo reading · 15h 59m · free",
     "url": "https://librivox.org/dracula-by-bram-stoker-2/"},
    {"title": "Frankenstein", "author": "Mary Shelley",
     "note": "Dramatic reading, full cast · 9h 07m · free",
     "url": "https://librivox.org/frankenstein-dramatic-reading-by-mary-shelley/"},
    {"title": "The Picture of Dorian Gray", "author": "Oscar Wilde",
     "note": "Dramatic reading · 9h 27m · free",
     "url": "https://librivox.org/the-picture-of-dorian-gray-by-oscar-wilde-2/"},
    {"title": "Dr Jekyll and Mr Hyde", "author": "Robert Louis Stevenson",
     "note": "Dramatic reading, full cast · free",
     "url": "https://librivox.org/the-strange-case-of-jekyll-and-hyde-by-robert-louis-stevenson/"},
    {"title": "The Adventures of Sherlock Holmes", "author": "Arthur Conan Doyle",
     "note": "Twelve cases · 10h 17m · free",
     "url": "https://librivox.org/the-adventures-of-sherlock-holmes/"},
    {"title": "The War of the Worlds", "author": "H. G. Wells",
     "note": "Solo reading · free",
     "url": "https://librivox.org/the-war-of-the-worlds-version-4-by-h-g-wells/"},
    {"title": "The Bells and Other Poems", "author": "Edgar Allan Poe",
     "note": "Includes The Raven · 2h 12m · free",
     "url": "https://librivox.org/the-bells-and-other-poems-by-edgar-allan-poe/"},
]

# --- Feature 6: mood shelves ----------------------------------------
# Genre recipes only; the client picks from Richie's actual
# library (favourites weighted), so a mood never invents a video.
MOODS = [
    {"name": "Site drive", "sub": "Big riffs for the road",
     "genres": ["Theatrical Metal", "Classic Rock", "Live Gigs"]},
    {"name": "Sunday morning", "sub": "Storytellers & slow starts",
     "genres": ["Storyteller Folk", "Classic Rock"]},
    {"name": "Headphones on", "sub": "Dark, theatrical, close-up",
     "genres": ["Goth & Darkwave", "Theatrical Metal", "Music Documentaries"]},
]

# --- Feature 2: new this week ---------------------------------------
# Seed = the real 18 Dec 2026 New Music Friday playlist until the
# Friday refresh syncs a newer one. No tracks are listed until a
# sync actually supplies them.
DEFAULT_NEW_WEEK = {
    "playlist_title": "New Music Friday – 18 Dec",
    "playlist_url": "https://open.spotify.com/playlist/1IcdIabdknVlZr4WI8Lc8Q",
    "date": "2026-12-18",
    "tracks": [],
}


def validate_new_week(data):
    """Validate a Friday-refresh sync payload. Pure; ValueError."""
    if not isinstance(data, dict):
        raise ValueError("Send an object with playlist_url and tracks.")
    url = str(data.get("playlist_url") or "").strip()[:500]
    if not url.startswith("https://open.spotify.com/"):
        raise ValueError("playlist_url must be an open.spotify.com link.")
    tracks = []
    for raw in (data.get("tracks") or [])[:30]:
        if not isinstance(raw, dict):
            continue
        title = str(raw.get("title") or "").strip()[:200]
        artist = str(raw.get("artist") or "").strip()[:160]
        track_url = str(raw.get("url") or "").strip()[:500]
        if track_url and not track_url.startswith("https://open.spotify.com/"):
            track_url = ""
        if title:
            tracks.append({"title": title, "artist": artist, "url": track_url})
    day = str(data.get("date") or "").strip()[:10]
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        day = date.today().isoformat()
    return {
        "playlist_title": str(data.get("playlist_title")
                              or "New Music Friday").strip()[:160],
        "playlist_url": url,
        "date": day,
        "tracks": tracks,
    }


# --- Feature 7: add-flow --------------------------------------------
_YT_ID_RE = re.compile(
    r"(?:youtube\.com/(?:watch\?[^#\s]*v=|shorts/|live/|embed/)"
    r"|youtu\.be/)([A-Za-z0-9_-]{11})")


def extract_youtube_id(value):
    """Pull a video id out of a shared URL or share-sheet text."""
    text = str(value or "").strip()
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", text):
        return text
    match = _YT_ID_RE.search(text)
    return match.group(1) if match else None


# Channel/title hints for filing a shared video when no genre is
# picked. Only Richie's known shelf artists; anything unknown
# falls back to the caller's default rather than a wild guess.
_GENRE_HINTS = [
    ("Goth & Darkwave", ("opeth", "type o negative", "sisters of mercy",
                         "bauhaus", "the cure", "depeche mode")),
    ("Storyteller Folk", ("ren", "amigo the devil", "levellers",
                          "frank turner", "billy bragg", "chinchilla")),
    ("Theatrical Metal", ("ghost", "iron maiden", "rammstein",
                          "behemoth", "wolfheart", "eluveitie",
                          "the pretty reckless", "pain")),
    ("Classic Rock", ("metallica", "billy joel", "barenaked ladies",
                      "ac/dc", "led zeppelin", "pink floyd",
                      "bruce springsteen", "the who")),
    ("Tech & Science", ("veritasium", "kurzgesagt", "tom scott",
                        "numberphile", "computerphile")),
    ("History", ("oversimplified", "fall of civilizations",
                 "kings and generals", "history matters")),
]


def guess_genre(title, channel, genres):
    haystack = "{} {}".format(channel or "", title or "").lower()
    for genre, hints in _GENRE_HINTS:
        if genre in genres and any(h in haystack for h in hints):
            return genre
    return None


# --- Feature 5: your stats ------------------------------------------
def summarise_stats(activity, today=None):
    """Wrapped-style summary from server-tracked Encore activity.

    `activity` rows: {action, genre, channel, day (date or ISO)}.
    Honest empty state: zero plays means no top genre/artist and
    no streak — nothing is back-filled from anywhere else.
    """
    today = today or date.today()
    plays = [a for a in activity if a.get("action") == "play"]
    saves = [a for a in activity if a.get("action") in ("save", "watch_later")]
    days = sorted({str(a.get("day"))[:10] for a in activity if a.get("day")})

    def top(rows, key):
        counts = Counter(str(r.get(key) or "").strip()
                         for r in rows if str(r.get(key) or "").strip())
        if not counts:
            return None
        name, count = counts.most_common(1)[0]
        return {"name": name, "count": count}

    # Streaks over active days (any Encore activity counts).
    day_set = set()
    for text in days:
        try:
            day_set.add(date.fromisoformat(text))
        except ValueError:
            continue
    best = run = 0
    previous = None
    for day in sorted(day_set):
        run = run + 1 if previous and day - previous == timedelta(days=1) else 1
        best = max(best, run)
        previous = day
    current = 0
    cursor = today if today in day_set else today - timedelta(days=1)
    while cursor in day_set:
        current += 1
        cursor -= timedelta(days=1)

    top_genre = top(plays, "genre")
    top_artist = top(plays, "channel")
    if not plays:
        wrapped = ("Nothing played yet — your Wrapped starts with "
                   "the first tap on Play.")
    else:
        wrapped = "You've pressed play {} time{} in Encore".format(
            len(plays), "" if len(plays) == 1 else "s")
        if top_genre:
            wrapped += ", mostly {}".format(top_genre["name"])
        if top_artist:
            wrapped += ", and {} is your most-played".format(top_artist["name"])
        wrapped += "."
    return {
        "plays": len(plays),
        "saves": len(saves),
        "active_days": len(day_set),
        "top_genre": top_genre,
        "top_artist": top_artist,
        "current_streak": current,
        "best_streak": best,
        "wrapped": wrapped,
    }
