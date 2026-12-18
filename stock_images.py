"""Stock photo fallback (FP089; pool library FP130).

For articles with no publisher picture, Kaivor takes keywords from
the headline and fetches matching free stock photos from the
Openverse API (api.openverse.org). Openverse needs no API key for
basic use.

FP130: each query keeps a POOL of raw results (up to 3 pages of 20
from FP141; was 8), cached for the life of the process. Every headline filters that
pool through the relevance gate with its own keywords and picks by
a stable hash of the headline, rotated by the client's attempt
number — so different headlines sharing one fallback query (30 AI
stories all falling back to "AI", 23 Nov 2026) get different
photos instead of the same one, and a headline that retries after
a duplicate on the page walks through the pool without repeating.
The caller (main.py's /api/stock_image route) is the only thing
that talks to this module. Nothing here ever raises into a
request: any failure returns None and the card stays text-only.
"""

import hashlib
import re
import time
from collections import OrderedDict
from urllib.parse import urlparse

import requests

OPENVERSE_API_URL = "https://api.openverse.org/v1/images/"
# FP141: was 10s. Openverse was taking 16-47s per stock-image lookup
# (8 Dec 2026 Cloud Run logs), so a slow photo held the page up for
# tens of seconds. 2s bounds one page fetch; a lookup that times out
# on every page now fails fast and the card stays text-only. A lookup
# tries up to 4 candidate queries, so the all-timeout worst case is
# ~8s (4 x 2s) — inside the 10s bound for a single lookup.
OPENVERSE_TIMEOUT_SECONDS = 2
OPENVERSE_USER_AGENT = "KaivorNews/1.0 (personal news app)"
# FP089.2: fetch several candidates per query and pick the best
# match — taking the first result is how a bulldog ended up on an
# NFL story (15 Nov 2026). FP130: fetch a whole page per query so
# the pool is big enough to give every headline its own photo.
# 20 is the largest page Openverse serves to anonymous requests —
# 50 returns 401 "page_size may not exceed 20 for anonymous
# requests" (verified live 23 Nov 2026, the day FP130 first
# deployed with 50 and every lookup failed).
OPENVERSE_PAGE_SIZE = 20
# FP130: how far a pool grows when headlines keep cycling through
# it (3 pages x 20 = 60 raw results per query, before the query
# is treated as exhausted). FP141: was 8 pages — with a 10s
# timeout one lookup could burn 80s on a single query. At 3 pages
# x 2s a query pool costs at most ~6s worst case, and a lookup
# normally returns on the first page.
_STOCK_POOL_MAX_PAGES = 3

_STOCK_CACHE_MAX_ENTRIES = 200
_STOCK_FAILURE_TTL_SECONDS = 60

_MISSING = object()

# Words that pass the stopword filter but are too generic to prove
# a photo matches its headline. The FP089.2 live check (15 Nov 2026)
# showed why each group is here: a boxer photo tagged "black",
# "friday" and "pro" matched a Black Friday screwdriver story, and
# a TV cartoon titled "What are you watching tonight: Sunday show,
# NFL or #Emmys?" matched an NHL story on "tonight" and "sunday".
_SCORING_EXCLUDE = frozenset({
    # Days of the week and time words.
    "monday", "tuesday", "wednesday", "thursday", "friday",
    "saturday", "sunday", "today", "tomorrow", "yesterday",
    "tonight", "weekend", "morning", "evening", "night",
    "daily", "weekly",
    # Colours: a black-and-white photo is not a photo about "black".
    "black", "white", "red", "blue", "green", "yellow", "orange",
    "purple", "pink", "brown", "grey", "gray",
    # Number words.
    "three", "four", "five", "six", "seven", "eight", "nine",
    "ten", "million", "millions", "billion", "billions",
    "thousand", "thousands", "hundred", "hundreds",
    # Weak verbs and fillers.
    "new", "news", "year", "years", "week", "time", "first", "last",
    "next", "back", "more", "way", "top", "find", "finding",
    "finds", "found", "make", "makes", "take", "takes", "get",
    "gets", "got", "set", "put", "say", "says", "said", "man",
    "woman", "people", "person", "pro", "off", "run", "run-up",
    "follow", "live", "face", "here", "there", "watch", "show",
    "shows", "look", "see", "sees", "come", "comes", "going",
    "goes",
})

# Words that are fine to SEARCH on but prove nothing when they
# match. "series" is the only one so far: a TV series, a doll
# series, an art series — a photo matching on "series" alone
# says nothing about the story (23 Nov 2026: Ai Weiwei's
# Sunflower Seeds photos matched a "$70 Million Series A"
# headline on "million" + "series"). "cfb" and "cpo" are
# ambiguous acronyms: on Flickr "CFB" is a Canadian Forces
# Base, not college football, and "CPO" is old telephone
# equipment, not crude palm oil (23 Nov 2026: an Antonov at
# CFB Trenton illustrated a college football story, and an
# "Old telephone CPO" illustrated a palm oil story). The
# criterion for adding an acronym here is a common unrelated
# meaning on Flickr. Deliberately separate from
# _SCORING_EXCLUDE, which also drops words from the queries —
# "series" stays a usable query word ("World Series"), and
# "cfb"/"cpo" stay usable query words too.
_SCORING_ONLY_EXCLUDE = frozenset({"series", "cfb", "cpo"})

# Words dropped from the SEARCH queries as well as the scoring.
# "new" is the exception: it is too weak to score on (any photo of
# New York would match), but dropping it from queries would break
# "New Zealand" and "New York" — "Wales Zealand" is a worse query
# than "Wales New Zealand".
_QUERY_EXCLUDE = _SCORING_EXCLUDE - {"new"}

# FP089.2: topical words per news category. For a gated category a
# photo must match at least one of these words, or match two or more
# headline keywords — one keyword alone is not enough (a lion in
# Egypt is not the Detroit Lions). Culture is too broad to gate, so
# it needs one keyword match only. World and UK were ungated too
# until 2 Dec 2026, when a Spain politics story got a bikini beach
# photo (its tags contain "spain") and a Putin story got a car roof
# (its tags contain "putin") — one keyword is not enough there
# either, so both join the gated set.
_GENERAL_NEWS_WORDS = {
    "politics", "political", "election", "president", "prime",
    "minister", "government", "parliament", "congress", "senate",
    "war", "military", "army", "soldier", "troops", "conflict",
    "protest", "protesters", "crowd", "summit", "treaty",
    "diplomacy", "diplomat", "embassy", "trade", "tariff",
    "sanctions", "border", "immigration", "migrant", "court",
    "trial", "judge", "police", "prison", "hospital", "school",
    "university", "church", "mosque", "city", "capital", "flag",
    "map", "street", "building", "bridge", "port", "harbour",
    "ship", "tanker", "plane", "airport", "train", "station",
    "market", "factory", "farm", "field", "drought", "flood",
    "fire", "earthquake", "storm", "snow", "rain", "economy",
    "economic", "energy", "oil", "gas",
}
# FP089.3: words that are common in unrelated photo tags are pruned
# ("digital" is on half of Flickr, "cloud" is on sky photos, "game"
# is on video games and board games, "cup"/"belt"/"ring" are on
# kitchenware and jewellery, "star" is on celebrities).
_CATEGORY_WORDS = {
    "Sport": {
        "football", "soccer", "rugby", "cricket", "tennis", "golf",
        "hockey", "baseball", "basketball", "boxing", "ufc", "mma",
        "wrestling", "stadium", "match", "player", "team",
        "ball", "sport", "athlete", "championship", "league",
        "goal", "race", "racing", "olympic", "medal", "coach",
        "club", "pitch", "court", "trophy",
        "score", "season", "draft", "quarterback", "touchdown",
        "nfl", "nba", "mlb", "nhl", "fifa", "uefa", "tournament",
    },
    "Technology": {
        "computer", "phone", "smartphone", "software", "hardware",
        "robot", "artificial", "intelligence", "tech",
        "screen", "code", "app", "internet", "data", "cyber",
        "chip", "device", "gadget", "laptop", "tablet", "network",
        "algorithm", "learning", "electric",
        "battery", "drone", "satellite", "ai", "computing",
        "server", "servers",
    },
    "Android": {
        "computer", "phone", "smartphone", "software", "hardware",
        "robot", "artificial", "intelligence", "tech",
        "screen", "code", "app", "internet", "data", "cyber",
        "chip", "device", "gadget", "laptop", "tablet", "network",
        "algorithm", "learning", "electric",
        "battery", "drone", "satellite", "ai", "android",
        "computing", "server", "servers",
    },
    "Science": {
        "science", "space", "planet", "research", "lab",
        "laboratory", "experiment", "scientist", "nature",
        "animal", "bird", "fish", "plant", "tree", "forest",
        "ocean", "sea", "climate", "weather", "earth", "moon",
        "mars", "nasa", "telescope", "microscope", "dna", "gene",
        "virus", "vaccine", "medicine", "medical", "health",
        "doctor", "hospital",
    },
    "Business": {
        "money", "finance", "market", "stock", "shares", "bank",
        "banking", "business", "trade", "economy", "economic",
        "price", "prices", "cost", "tax", "company", "corporate",
        "investor", "investment", "profit", "loss", "jobs",
        "employment", "worker", "factory", "shop", "store",
        "retail", "oil", "gas", "energy",
    },
    # FP133: Deals joins the gated set — a one-word pass put a macro
    # eye close-up on a cozy mystery book (1 Dec 2026). Free-book
    # and product-deal stories need the same two-signal bar as the
    # other gated categories: a headline keyword plus a book, deal
    # or shopping word.
    "Deals": {
        "book", "books", "ebook", "ebooks", "novel", "novels",
        "author", "reading", "library", "kindle", "audible",
        "audiobook", "audiobooks",
        "free", "deal", "deals", "discount", "discounts", "sale",
        "sales", "price", "prices", "shop", "shopping", "store",
        "offer", "offers", "bargain", "bargains", "voucher",
        "vouchers", "coupon", "coupons", "gift", "gifts", "cheap",
    },
    # FP134b: World and UK join the gated set — a one-word pass put
    # a bikini beach photo on a Spain politics story ("spain") and
    # a car roof on a Putin story ("putin") on 2 Dec 2026.
    "World": _GENERAL_NEWS_WORDS,
    "UK": _GENERAL_NEWS_WORDS,
}

# Words that corroborate an "ai" tag. "ai" on its own proves
# nothing — it is a doll line ("Customhouse Jr. Ai"), a
# photographer's title ("ai" by A S Morton, a shorebirds photo),
# a surname (Ai Weiwei) — but it is also the main true signal on
# genuine AI photos (23 Nov 2026: both FP130 misfires matched on
# "ai" alone, and dropping "ai" from scoring outright also killed
# real AI-art photos). So "ai" counts as a keyword/category hit
# only when the photo has one of these alongside it. "ai" itself
# is excluded: it must not corroborate itself.
_AI_CONTEXT_WORDS = (
    _CATEGORY_WORDS["Technology"] | _CATEGORY_WORDS["Android"]
    | {"generated", "computergenerated", "stablediffusion",
       "midjourney", "dalle", "chatgpt", "openai", "neural",
       "machine", "art", "artwork", "digital"}
) - {"ai"}
# Words that carry no picture meaning in a headline. "new" is
# deliberately NOT here: dropping it would break "New Zealand",
# "New York" and other proper names, and the FP089.1 fallback chain
# makes a weak word harmless.
_STOPWORDS = frozenset({
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "for",
    "with", "after", "as", "at", "by", "from", "into", "over",
    "under", "about", "is", "are", "was", "were", "be", "been",
    "it", "its", "he", "she", "they", "his", "her", "their",
    "this", "that", "these", "those", "what", "when", "where",
    "who", "why", "how", "not", "but", "says", "said",
    "one", "two", "first", "go", "up", "do", "so", "no",
})

# Two-letter words that are safe to search and score on. Most
# two-letter words are ambiguous ("AD" is an Athletic Director in a
# headline and an advertisement in a photo tag — a Levi's mural
# titled "Levi's Ad, Utah" matched a Utah football story on "ad"
# plus "utah" in FP089.3's live check; "PM" is a Prime Minister
# or an afternoon, "MP" is a Member of Parliament or megapixels).
# Only these six are unambiguous enough to keep.
_TWO_LETTER_KEYWORDS = frozenset({"ai", "uk", "us", "tv", "eu", "un"})

_LICENSE_LABELS = {
    "by": "CC BY",
    "by-sa": "CC BY-SA",
    "by-nc": "CC BY-NC",
    "by-nd": "CC BY-ND",
    "by-nc-sa": "CC BY-NC-SA",
    "by-nc-nd": "CC BY-NC-ND",
    "cc0": "CC0",
    "pdm": "Public Domain",
}

# Categories that never get a stock photo (FP128): puzzle cards are
# links to puzzle apps, not stories — a guessed photo can only
# misfire (20 Nov 2026: a water-park "challenge" photo on the
# Wordle card, matched on the word "Challenge" alone, because
# "Puzzles" is ungated and one keyword hit passes).
_NO_STOCK_CATEGORIES = frozenset({"puzzles"})

# Normalised query -> (pool dict, timestamp). A pool is
# {"items": [trimmed Openverse results], "pages": int,
# "exhausted": bool}. Raw results are shared across headlines and
# categories — the relevance gate is applied per headline at pick
# time, so one pool serves every story that falls back to the same
# query. Pools with no items are retried after
# _STOCK_FAILURE_TTL_SECONDS; pools with items live for the life
# of the process.
_cache: "OrderedDict[str, tuple]" = OrderedDict()


def keywords_from_headline(title):
    """Picture-worthy words from a headline, in headline order.

    Leading/trailing quote marks are stripped ("here'" from a quoted
    headline becomes "here"); internal apostrophes stay ("We've").
    Two-letter words count only when they are in
    _TWO_LETTER_KEYWORDS (FP089.4): most are ambiguous ("AD" is an
    Athletic Director in a headline and an advertisement in a photo
    tag), so only AI, UK, US, TV, EU and UN survive.
    """
    words = re.findall(r"[A-Za-z][A-Za-z\-']+", str(title or ""))
    cleaned = [w.strip("'") for w in words]
    return [w for w in cleaned
            if len(w) >= 2
            and w.lower() not in _STOPWORDS
            and (len(w) > 2 or w.lower() in _TWO_LETTER_KEYWORDS)]


def _distinctive_words(words):
    """Words worth searching for and scoring on: everything the
    query exclusion list drops is too generic to prove a photo
    matches (a photo tagged "friday" is not a photo about the
    story). Possessives are normalised first ("Sunday's" is the
    day "sunday", not a distinctive word)."""
    distinctive = []
    for word in words:
        base = word.lower().rstrip("'").removesuffix("'s")
        if base not in _QUERY_EXCLUDE:
            distinctive.append(word)
    return distinctive


def _candidate_queries(words):
    """Query attempts for a headline's keywords, most specific first.

    Openverse matches all terms, so a five-word query usually returns
    nothing for a news headline (verified live 15 Nov 2026: "We've
    waited years here Wales" -> 0 results, "Wales New Zealand" ->
    240). Try the full set first (best match when it works), then
    the proper nouns, then the two longest distinctive words
    (FP133 — a two-word query returns a far more topical pool than
    the single word: "Mystery" alone returned a macro eye close-up
    for a cozy mystery book, while "Mystery Cozy" returns book
    events and fireplace reading), then the single most distinctive
    word: an all-caps acronym (NHL, NFL) if there is one, else the
    longest word (FP089.3 — an acronym is the most distinctive word
    in a headline, and the longest word beats a niche brand name:
    "screwdriver" beats "Fanttik").
    """
    if not words:
        return []
    candidates = [" ".join(words[:5])]
    # Proper nouns: capitalised words other than the first, which is
    # capitalised by headline convention ("We've waited..." — "We've"
    # is not a place). If the first word is the only capitalised one,
    # it is the best guess available ("Wales win the cup").
    proper = [w for w in words[1:] if w and w[0].isupper()]
    if not proper and words[0] and words[0][0].isupper():
        proper = [words[0]]
    if proper:
        joined = " ".join(proper)
        if joined.lower() != candidates[0].lower():
            candidates.append(joined)
    # Two-word fallback (FP133): the two longest distinctive words
    # that prove something. Words in _SCORING_ONLY_EXCLUDE
    # ("series", "cfb", "cpo") add no specificity, so they are left
    # out. Skipped when it would only repeat an earlier query with
    # the words in a different order ("showdowns NHL" is the same
    # search as "NHL showdowns").
    eligible = [w for w in dict.fromkeys(words)
                if w.lower() not in _SCORING_ONLY_EXCLUDE]
    if len(eligible) >= 2:
        pair = sorted(eligible, key=len, reverse=True)[:2]
        joined = " ".join(pair)
        earlier_sets = [set(c.lower().split()) for c in candidates]
        if set(joined.lower().split()) not in earlier_sets:
            candidates.append(joined)
    acronyms = [w for w in words if w.isupper() and len(w) >= 2]
    if acronyms:
        best = max(acronyms, key=len)
    else:
        best = max(words, key=len)
    if best.lower() not in [c.lower() for c in candidates]:
        candidates.append(best)
    return candidates


def _normalise_query(query):
    return " ".join(str(query or "").lower().split())


def _clean_url(value):
    url = str(value or "").strip()
    if len(url) > 2048:
        return ""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return ""
    return url


def _credit_for(item):
    """Attribution line, e.g. "Jane Doe · CC BY 2.0"."""
    creator = str(item.get("creator") or "").strip()
    slug = str(item.get("license") or "").strip().lower()
    label = _LICENSE_LABELS.get(slug, slug.upper() if slug else "")
    version = str(item.get("license_version") or "").strip()
    if label and version:
        label = "{} {}".format(label, version)
    if creator and label:
        return "{} · {}".format(creator, label)
    return creator or label or ""


def _cache_get(key):
    entry = _cache.get(key)
    if entry is None:
        return _MISSING
    value, stored_at = entry
    if not value.get("items") and time.time() - stored_at > _STOCK_FAILURE_TTL_SECONDS:
        del _cache[key]
        return _MISSING
    return value


def _cache_put(key, value):
    _cache[key] = (value, time.time())
    _cache.move_to_end(key)
    while len(_cache) > _STOCK_CACHE_MAX_ENTRIES:
        _cache.popitem(last=False)


def _item_words(item):
    """Lowercase word set from an Openverse result's title, tags and
    description. Tags arrive as [{"name": ...}] or plain strings."""
    text = str(item.get("title") or "") + " " + str(item.get("description") or "")
    for tag in item.get("tags") or []:
        if isinstance(tag, dict):
            text += " " + str(tag.get("name") or "")
        else:
            text += " " + str(tag or "")
    return set(re.findall(r"[a-z]+", text.lower()))


def _keyword_matches(words, keywords):
    """Distinct headline keywords present as whole words. A trailing
    's' is forgiven either way, so 'lions' matches a photo titled
    'lion' and 'lion' matches one tagged 'lions'. Matching is on
    whole words, not substrings — 'patriots' must not match a photo
    titled 'patriotic' (that is how the bulldog got through)."""
    hits = set()
    ai_counts = "ai" in words and bool(words & _AI_CONTEXT_WORDS)
    for keyword in keywords:
        word = keyword.lower().rstrip("'").removesuffix("'s")
        if (word in _SCORING_EXCLUDE
                or word in _SCORING_ONLY_EXCLUDE or len(word) < 2):
            continue
        if word == "ai" and not ai_counts:
            continue
        forms = {word, word + "s"}
        if word.endswith("s"):
            forms.add(word[:-1])
        if forms & words:
            hits.add(word)
    return hits


def _score_words(words, keywords, category):
    """(keyword_hits, category_hits) for a word set. The scorer
    reads words only — _score_image derives them from a raw
    Openverse result, the FP130 pool stores them precomputed.
    An "ai" category hit counts only with an AI-context word
    alongside it (see _AI_CONTEXT_WORDS)."""
    keyword_hits = _keyword_matches(words, keywords)
    category_hits = set()
    allowed = _CATEGORY_WORDS.get(category or "")
    if allowed:
        category_hits = {w for w in allowed if w in words}
        if ("ai" in category_hits
                and not (words & _AI_CONTEXT_WORDS)):
            category_hits.discard("ai")
    return keyword_hits, category_hits


def _score_image(item, keywords, category):
    """(keyword_hits, category_hits) for one Openverse result."""
    return _score_words(_item_words(item), keywords, category)


def _words_pass(words, keywords, category, strong=False, strict=False):
    """The relevance gate, on a word set — see _image_passes.

    FP166: strong/strict are the monogram-tile era bars. Stock now
    competes with a designed publisher tile, not a blank box, so a
    merely-passing photo is no longer good enough: strong needs
    two headline-keyword hits, or one keyword corroborated by two
    further distinct signals; strict (publishers whose own image
    fetch is blocked — FT, WaPo, Bloomberg, Economist) needs two
    headline-keyword hits outright, no category corroboration."""
    keyword_hits, category_hits = _score_words(words, keywords, category)
    if strict:
        return len(keyword_hits) >= 2
    if strong:
        return (len(keyword_hits) >= 2
                or (len(keyword_hits) >= 1
                    and len(keyword_hits | category_hits) >= 3))
    if category not in _CATEGORY_WORDS:
        return len(keyword_hits) >= 1
    # FP132: one word doing all the work is never enough. A
    # photo passes when it matches the story on at least two
    # INDEPENDENT signals — at least one headline keyword, and
    # at least two distinct words across the keyword and
    # category hits. That kills the single-word passes: an
    # Antonov at CFB Trenton matched a college football story
    # on "cfb" + a junk "soccer" tag, and an "Old telephone
    # CPO" matched a palm oil story on "cpo" + "industry" —
    # in both cases the evidence was one real word plus a
    # tag that proved nothing. It also retires the FP089.2
    # acronym branch: a photo tagged only "nfl" for a story
    # that says "NFL" is one word of evidence, so it fails
    # unless another word matches too.
    if not keyword_hits:
        return False
    return len(keyword_hits | category_hits) >= 2


def _image_passes(item, keywords, category, strong=False, strict=False):
    """Does this photo belong with its headline? For a gated
    category (Sport, Technology, Android, Science, Business, Deals,
    World, UK) it passes when it matches on at least two INDEPENDENT
    signals: at least one headline keyword, and at least two
    distinct words across the keyword and category hits (a
    photo tagged "football" for a Lions story matches on
    "lions" + "football"). One word doing all the work is
    never enough — a photo tagged only "nfl" for a story that
    says "NFL" fails unless another word matches too. The one
    ungated category (Culture) needs one keyword match. A
    photo that passes nothing is worse than no photo at all.
    """
    return _words_pass(_item_words(item), keywords, category,
                       strong=strong, strict=strict)


def _trim_item(item):
    """An Openverse result trimmed to what the picker needs: the
    URL, the credit line, and the word set the scorer reads. The
    raw title/tags/description are not kept — a pool holds up to
    160 items and the words are all the gate ever looks at."""
    url = _clean_url(item.get("url"))
    if not url:
        return None
    return {"url": url, "credit": _credit_for(item),
            "words": _item_words(item)}


def _fetch_openverse_page(query, page=1):
    """One page of raw Openverse results for a query, trimmed.
    [] on any failure — the caller treats an empty page as the
    end of the results, never as an error worth raising."""
    try:
        res = requests.get(
            OPENVERSE_API_URL,
            params={"q": query, "page": page,
                    "page_size": OPENVERSE_PAGE_SIZE,
                    "license_type": "commercial"},
            headers={"User-Agent": OPENVERSE_USER_AGENT},
            timeout=OPENVERSE_TIMEOUT_SECONDS,
        )
        if res.status_code != 200:
            return []
        items = []
        for item in (res.json() or {}).get("results") or []:
            trimmed = _trim_item(item)
            if trimmed is not None:
                items.append(trimmed)
        return items
    except Exception:
        return []


def _pool_for_query(query):
    """The cached raw pool for one query, fetching page 1 on a
    miss. The pool is keyed by the query alone — raw results do
    not depend on the category, and the gate is applied per
    headline at pick time, so one fetch serves every headline
    that falls back to the same query."""
    key = _normalise_query(query)
    pool = _cache_get(key)
    if pool is not _MISSING:
        return pool
    items = _fetch_openverse_page(query, 1)
    pool = {"items": items, "pages": 1,
            "exhausted": len(items) < OPENVERSE_PAGE_SIZE}
    _cache_put(key, pool)
    return pool


def _extend_pool(query, pool):
    """Fetch the next Openverse page for a query and add its new
    items to the cached pool (mutated in place — the cache holds
    the same dict). Called only when headlines have cycled through
    every passing candidate the pool already holds."""
    page = pool["pages"] + 1
    items = _fetch_openverse_page(query, page)
    known = {item["url"] for item in pool["items"]}
    pool["items"].extend(item for item in items
                         if item["url"] not in known)
    pool["pages"] = page
    if len(items) < OPENVERSE_PAGE_SIZE:
        pool["exhausted"] = True
    _cache.move_to_end(_normalise_query(query))
    return pool


def _passing_candidates(items, keywords, category,
                        strong=False, strict=False):
    """Pool items that pass the relevance gate for this headline,
    as (score, item) pairs, best first (score desc, then URL for
    a stable order). The score is keyword hits plus category
    hits, as in FP089.2."""
    scored = []
    for item in items:
        if not _words_pass(item["words"], keywords, category,
                           strong=strong, strict=strict):
            continue
        keyword_hits, category_hits = _score_words(
            item["words"], keywords, category)
        scored.append((len(keyword_hits) + len(category_hits), item))
    scored.sort(key=lambda pair: (-pair[0], pair[1]["url"]))
    return scored


def _band_for_attempt(scored, attempt):
    """The candidates one attempt may pick from: the 10 best
    matches, widening by 10 whenever the attempt runs past the
    band. Variety lives among the best matches — a weak pass
    only gets picked when a retrying client has worked through
    the stronger ones (FP131: the FP130 hash spread over every
    passing photo let score-2 misfires through). Rank-based,
    not score-gap-based: one photo outscoring the rest must not
    collapse the band to a single photo and bring repeats back."""
    if not scored:
        return []
    size = 10
    while True:
        band = [item for _, item in scored[:size]]
        if attempt < len(band) or len(band) == len(scored):
            return band
        size += 10


def _pick_index(headline, attempt, count):
    """Where one headline starts in a candidate list: a stable
    md5 hash of the headline (lowercased, whitespace collapsed —
    the same story keeps the same photo across reloads), rotated
    by the attempt. Attempts 0..count-1 cover every candidate
    exactly once, so a client retrying on a duplicate never sees
    the same photo twice from one pool."""
    normalised = " ".join(str(headline or "").lower().split())
    digest = hashlib.md5(normalised.encode("utf-8")).hexdigest()
    base = int(digest[:8], 16) % count
    return (base + attempt) % count


def get_stock_image(headline, category=None, attempt=0,
                    strong=False, strict=False):
    """Best Openverse image for a headline, or None.

    Returns {"url", "credit", "query"} on a hit. Tries the
    candidate queries in order. For each query the headline
    filters the query's cached pool through the relevance gate
    and picks by _pick_index from the top 10 matches (FP131) —
    so headlines sharing one fallback query spread across the
    pool's best matches instead of all taking the top result,
    and weak passes only get picked when a retrying client has
    worked through the stronger ones. When the attempt runs
    past the band the pool grows by another Openverse page (up
    to _STOCK_POOL_MAX_PAGES); only when the pool is exhausted
    does the next query get tried, and only when every query is
    exhausted is None returned — no photo still beats a
    repeated or wrong photo. FP166: strong/strict raise the
    relevance bar (see _words_pass) because the fallback is now
    a designed monogram tile, not an empty space.
    """
    if (category or "").strip().lower() in _NO_STOCK_CATEGORIES:
        return None
    words = keywords_from_headline(headline)
    distinctive = _distinctive_words(words)
    if not distinctive:
        return None
    category = category or ""
    try:
        attempt = int(attempt or 0)
    except (TypeError, ValueError):
        attempt = 0
    attempt = max(0, attempt)
    for query in _candidate_queries(distinctive):
        pool = _pool_for_query(query)
        while True:
            scored = _passing_candidates(pool["items"], distinctive,
                                         category, strong=strong,
                                         strict=strict)
            band = _band_for_attempt(scored, attempt)
            if attempt < len(band):
                pick = band[_pick_index(headline, attempt, len(band))]
                return {"url": pick["url"], "credit": pick["credit"],
                        "query": query}
            if pool["exhausted"] or pool["pages"] >= _STOCK_POOL_MAX_PAGES:
                break
            pool = _extend_pool(query, pool)
    return None
