"""Wikipedia entity lead images (FP167).

Richie, 19 Dec 2026: the FP166 publisher-branding tiles "don't
look good". For cards with no publisher picture (FT / WaPo /
Bloomberg / Economist block the honest-UA og:image fetch, and
the strict stock gate passed only 1 of 16 sampled headlines),
the next most relevant honest picture is the Wikipedia lead
image of the headline's main named entity — the person, place,
organisation or work the story is about (Gabriel Attal, House
of Lords, The Nutcracker). Real photo, actually related, free
API, no key, hotlinked from Wikimedia's CDN, nothing rehosted.

Confidence is everything: a wrong-entity photo is worse than
the category illustration tile that now sits at the end of the
chain. So candidates are extracted conservatively (quoted
titles, capitalised name sequences and their sub-sequences,
mid-headline proper nouns, "X and Y Surname") and a candidate
is accepted only when a Wikipedia page with that exact title
(redirects followed, parenthetical disambiguation allowed)
exists, is not a disambiguation page, and has a lead image.
No search-result guessing: "First Brands' Trustee Objects"
must not become a photo about brand management.

Attribution: the file's extmetadata (artist + licence) is
fetched and returned as the credit line, as CC licences
require. Results cached per headline in-process (hits for the
process life, misses an hour). Nothing here raises into a
request: any failure returns None and the chain moves on.
"""

import html as html_lib
import re
import time
from collections import OrderedDict

import requests

WIKIPEDIA_API_URL = "https://en.wikipedia.org/w/api.php"
TIMEOUT_SECONDS = 3
USER_AGENT = "KaivorNews/1.0 (personal news app)"
THUMB_SIZE = 800
_MAX_CANDIDATES = 12

_CACHE_MAX_ENTRIES = 400
_MISS_TTL_SECONDS = 3600

# Capitalised words that are not entities worth a photo: headline
# furniture, seasons, generic roles. A candidate made only of
# these (or a single one of these) is never tried.
_NOT_ENTITIES = frozenset({
    "christmas", "santa", "new", "year", "years", "today",
    "tomorrow", "yesterday", "monday", "tuesday", "wednesday",
    "thursday", "friday", "saturday", "sunday", "week", "month",
    "people", "person", "man", "woman", "men", "women", "chief",
    "ceo", "boss", "minister", "president", "secretary",
    "government", "court", "judge", "police", "army", "navy",
    "city", "town", "street", "road", "house", "home", "world",
    "life", "death", "war", "peace", "market", "markets",
    "stock", "stocks", "shares", "bank", "banks", "company",
    "business", "money", "price", "prices", "sales", "growth",
    "ai", "us", "uk", "eu", "un", "ft", "ipo", "tv",
    "the", "a", "an", "how", "why", "what", "when", "where",
    "who", "will", "can", "could", "should", "would", "inside",
    "after", "before", "over", "under", "first", "last", "next",
    "great", "big", "top", "best", "worst", "real", "true",
    "trustee", "leadership", "analyst", "analysts", "objects",
    "summons", "expect", "expected", "lower", "higher",
    "inflation", "scandal", "fees", "payment", "plan", "plans",
    "commitment", "authorities", "regulator", "hearing",
    "trial", "impeachment", "officer", "officers", "official",
    "officials", "members", "member", "cabinet", "feuding",
    "users", "controls", "human", "brief", "moment", "town",
    "checking", "twice", "coming", "promised", "wholesome",
    "fragile", "deadly", "record", "breaking", "newly",
    "discovered", "material", "winter", "summer", "spring",
    "autumn", "seasonal", "holiday", "holidays", "gift",
    "gifts", "toys", "game", "games", "win", "wins", "loss",
    "losses", "profit", "profits", "debt", "loan", "loans",
    "tax", "taxes", "budget", "defense", "defence", "energy",
    "electricity", "climate", "lifestyle", "bonus", "fund",
    "account", "checking", "emergency", "relief", "farmers",
    "congress", "senators", "senator", "judge", "charges",
    "prosecution", "immunity", "pressure", "violent",
    "protests", "protest", "rally", "photo", "intern",
    "striking", "watching", "press", "model", "week",
    "return", "office", "struggles", "boundaries", "companies",
    "borrowing", "family", "gold", "consumer", "spending",
    "stole", "grinch", "licence", "license", "fee", "fund",
    "abandons", "inventor", "blackouts", "butcher", "great",
    "success", "improbable", "hall", "digestion", "digestifs", "speculation", "aircraft",
    "prison", "influencer", "wire", "box", "delivery",
    "dispute", "legal", "trust", "mortgage", "soldier",
    "killing", "healthcare", "seasonal", "crafts", "analog",
    "experiences", "equities", "rule", "outlook", "partnership",
    "fraud", "betting", "case", "capture", "convicted",
    "trading", "paths", "enlightenment", "analysts", "warn",
    "economists", "investment", "deter", "further", "rises",
})

# Connectors allowed inside a name sequence ("House of Lords",
# "Bank of England"). Lowercase in headlines, capitalised in
# title-case headlines — handled case-insensitively.
_CONNECTORS = frozenset({"of", "the", "de", "van", "von", "and", "&"})

_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'’\-]*")
_QUOTED_RE = re.compile(r"[‘'\"“]([^‘’'\"”]{3,60})[’'\"”]")

_cache = OrderedDict()  # headline -> (expires_at_or_None, result)


def _clean_word(word):
    return word.strip("'’-").removesuffix("'s").removesuffix("’s")


def _is_capitalised(word):
    return bool(word) and word[0].isupper()


def _candidate_ok(candidate):
    words = [_clean_word(w) for w in candidate.split()]
    words = [w for w in words if w]
    if not words:
        return False
    meaningful = [w for w in words
                  if w.lower() not in _NOT_ENTITIES
                  and w.lower() not in _CONNECTORS]
    if not meaningful:
        return False
    if len(words) == 1 and len(words[0]) < 4:
        return False
    return True


# Words that break a capitalised sequence: headline furniture
# and verbs. Deliberately narrower than _NOT_ENTITIES — "House"
# and "Christmas" are generic alone but belong in "House of
# Lords" / "Christmas Carol".
_SEQ_STOP = frozenset({
    "the", "a", "an", "how", "why", "what", "when", "where",
    "who", "will", "can", "could", "should", "would", "inside",
    "after", "before", "over", "under", "today", "tomorrow",
    "yesterday", "summons", "objects", "expect", "expected",
    "takes", "take", "holds", "hold", "seeks", "seek", "urges",
    "calls", "call", "says", "said", "warn", "warns", "files",
    "file", "gets", "get", "sets", "set", "puts", "put",
    "makes", "make", "shows", "show", "reveals", "uncover",
    "help", "helps", "beat", "become", "became", "becomes",
    "looms", "blame", "lays", "demand", "demands", "convicted",
    "sentenced", "charged", "accused", "approves", "passes",
    "scraps", "foreclosing", "objects", "poised", "urged",
})


def entity_candidates(headline):
    """Ordered candidate entity names from a headline, most
    confident first. Pure function — unit-tested, no network."""
    text = str(headline or "").strip()
    if not text:
        return []
    candidates = []

    def add(candidate):
        candidate = " ".join(str(candidate or "").split()).strip(" ,:;—-")
        candidate = candidate.removesuffix("'s").removesuffix("’s")
        if candidate and _candidate_ok(candidate) \
                and candidate.lower() not in [c.lower() for c in candidates]:
            candidates.append(candidate)

    # 1. Quoted titles with a capitalised word: ‘A Christmas
    #    Carol’, ‘The Nutcracker’. Lowercase quoted phrases
    #    (‘core week’) are slogans, not entities.
    for quoted in _QUOTED_RE.findall(text):
        if any(_is_capitalised(w) for w in _WORD_RE.findall(quoted)):
            add(quoted)

    words = _WORD_RE.findall(text)
    # 2. Capitalised sequences. Title-case headlines
    #    (Bloomberg) capitalise almost every word, so long
    #    sequences there are mostly verbs and furniture; pairs
    #    and singles carry the signal, longer forms go last.
    sequences = []
    current = []
    for i, word in enumerate(words):
        clean = _clean_word(word)
        if _is_capitalised(word) and clean.lower() not in _SEQ_STOP:
            current.append(clean)
        elif clean.lower() in _CONNECTORS and current \
                and i + 1 < len(words) and _is_capitalised(words[i + 1]):
            current.append(clean.lower())
        else:
            if len(current) >= 2:
                sequences.append(current)
            current = []
    if len(current) >= 2:
        sequences.append(current)
    pairs, longer = [], []
    for seq in sequences:
        while seq and seq[-1].lower() in _CONNECTORS:
            seq = seq[:-1]
        for length in range(len(seq), 1, -1):
            for start in range(0, len(seq) - length + 1):
                sub = seq[start:start + length]
                if sub[0].lower() in _CONNECTORS \
                        or sub[-1].lower() in _CONNECTORS:
                    continue
                (pairs if length == 2 else longer).append(" ".join(sub))
    for pair in pairs:
        add(pair)

    # 3. "Dario and Daniela Amodei" -> both full names.
    match = re.search(
        r"\b([A-Z][a-z]+) and ([A-Z][a-z]+) ([A-Z][a-z]+)\b", text)
    if match:
        add("{} {}".format(match.group(1), match.group(3)))
        add("{} {}".format(match.group(2), match.group(3)))

    # 4. Single proper nouns (headline-start word last: it is
    #    capitalised by convention). Surname redirects to a
    #    full name are accepted in _lookup.
    ordered = ([words[0]] + words[1:]) if words else []
    for word in ordered:
        clean = _clean_word(word)
        if _is_capitalised(word) and len(clean) >= 4 \
                and clean.lower() not in _NOT_ENTITIES:
            add(clean)

    # 5. Longer sequences last.
    for candidate in longer:
        add(candidate)

    return candidates[:_MAX_CANDIDATES]


def _normalise_title(title):
    title = re.sub(r"\s*\([^)]*\)\s*$", "", str(title or ""))
    return " ".join(title.lower().split())


def _api_get(params, session_get=None):
    get = session_get or requests.get
    res = get(WIKIPEDIA_API_URL, params=params,
              headers={"User-Agent": USER_AGENT},
              timeout=TIMEOUT_SECONDS)
    if res.status_code != 200:
        return None
    return res.json()


def _credit_for_file(filename, session_get=None):
    """Artist + licence from Commons extmetadata, or a plain
    Wikimedia Commons credit. Never raises."""
    fallback = "Wikimedia Commons"
    if not filename:
        return fallback
    try:
        data = _api_get({
            "action": "query", "titles": "File:" + filename,
            "prop": "imageinfo", "iiprop": "extmetadata",
            "format": "json",
        }, session_get)
        pages = ((data or {}).get("query") or {}).get("pages") or {}
        for page in pages.values():
            info = (page.get("imageinfo") or [{}])[0]
            meta = info.get("extmetadata") or {}

            def clean(key):
                raw = str((meta.get(key) or {}).get("value") or "")
                raw = re.sub(r"<[^>]+>", " ", raw)
                return " ".join(html_lib.unescape(raw).split())[:80]

            artist = clean("Artist")
            licence = clean("LicenseShortName")
            parts = [p for p in (artist, licence) if p]
            if parts:
                return "Wikimedia Commons · " + " · ".join(parts)
    except Exception:
        pass
    return fallback


def _lookup(candidates, session_get=None):
    """First candidate with an exact-title Wikipedia page that
    has a lead image. One batched API request for all titles."""
    if not candidates:
        return None
    data = _api_get({
        "action": "query",
        "titles": "|".join(candidates),
        "prop": "pageimages|pageprops",
        "pithumbsize": THUMB_SIZE,
        "ppprop": "disambiguation",
        "redirects": "1",
        "format": "json",
    }, session_get)
    if not data:
        return None
    query = data.get("query") or {}
    # Map each requested title through normalisation + redirects
    # to the final page title.
    resolved = {}
    for entry in query.get("normalized") or []:
        resolved[entry.get("from")] = entry.get("to")
    for entry in query.get("redirects") or []:
        resolved[entry.get("from")] = entry.get("to")
    pages_by_title = {}
    for page in (query.get("pages") or {}).values():
        pages_by_title[page.get("title")] = page
    for candidate in candidates:
        title = candidate
        seen = set()
        while title in resolved and title not in seen:
            seen.add(title)
            title = resolved[title]
        page = pages_by_title.get(title)
        if not page or page.get("missing") is not None:
            continue
        if (page.get("pageprops") or {}).get("disambiguation") is not None:
            continue
        # Exactness: final title must be the candidate itself
        # (parenthetical disambiguation aside), or — for a
        # single-word surname candidate — a full name ending in
        # it ("Lutnick" -> "Howard Lutnick", "Trump" ->
        # "Donald Trump"). Any other redirect is a different
        # entity.
        final = _normalise_title(page.get("title"))
        wanted = _normalise_title(candidate)
        if final != wanted and not (
                " " not in wanted and final.endswith(" " + wanted)):
            continue
        thumb = (page.get("thumbnail") or {}).get("source") or ""
        if not thumb.startswith("https://"):
            continue
        # Flags, coats of arms, logos and locator maps look like
        # branding, not photography — the tile beats them.
        filename = str(page.get("pageimage") or "").lower()
        if filename.endswith(".svg") or any(
                frag in filename for frag in
                ("flag_of", "coat_of_arms", "logo", "locator",
                 "map_of", "_map.", "seal_of", "emblem")):
            continue
        return {
            "url": thumb,
            "entity": page.get("title"),
            "credit": _credit_for_file(page.get("pageimage"),
                                       session_get),
        }
    return None


def get_entity_image(headline, session_get=None):
    """Wikipedia lead image for the headline's main entity, or
    None. Returns {"url", "entity", "credit"}. Never raises."""
    key = " ".join(str(headline or "").lower().split())
    if not key:
        return None
    entry = _cache.get(key)
    if entry is not None:
        expires, result = entry
        if expires is None or time.time() <= expires:
            _cache.move_to_end(key)
            return result
        del _cache[key]
    result = None
    try:
        result = _lookup(entity_candidates(headline), session_get)
    except Exception:
        result = None
    expires = None if result else time.time() + _MISS_TTL_SECONDS
    _cache[key] = (expires, result)
    _cache.move_to_end(key)
    while len(_cache) > _CACHE_MAX_ENTRIES:
        _cache.popitem(last=False)
    return result
