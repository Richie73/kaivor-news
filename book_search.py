"""
Kaivor book search (FP142).

Server-side catalogue search for the Reading tab's "Find a book"
box. Google Books supplies the rating and cover; Open Library is
the fallback for covers and ISBNs when Google Books is unavailable
or rate-limited. Both are called keyless (Google Books keyless
quota is shared per IP, which is fine for one reader; no key is
stored anywhere). A failed provider never invents a result: the
other provider's real results are returned, and if both fail the
caller gets an empty list with an error note.
"""
from __future__ import annotations

import re

import requests

GOOGLE_BOOKS_URL = "https://www.googleapis.com/books/v1/volumes"
OPEN_LIBRARY_URL = "https://openlibrary.org/search.json"
USER_AGENT = "Kaivor/1.0 (personal reading tab)"
TIMEOUT_SECONDS = 8
MAX_RESULTS = 12


def _clean_isbn(value):
    return re.sub(r"[^0-9Xx]", "", str(value or ""))[:13].upper()


def _rating(value):
    try:
        rating = float(value)
    except (TypeError, ValueError):
        return None
    if rating <= 0 or rating > 5:
        return None
    return round(rating, 2)


def _count(value):
    try:
        count = int(value)
    except (TypeError, ValueError):
        return None
    return count if count > 0 else None


def parse_google_books(payload):
    """Normalise a Google Books volumes response into result dicts."""
    results = []
    for item in (payload or {}).get("items") or []:
        info = item.get("volumeInfo") or {}
        title = str(info.get("title") or "").strip()
        if not title:
            continue
        authors = [str(a).strip() for a in info.get("authors") or [] if str(a).strip()]
        isbn = ""
        for identifier in info.get("industryIdentifiers") or []:
            candidate = _clean_isbn(identifier.get("identifier"))
            if identifier.get("type") == "ISBN_13" and candidate:
                isbn = candidate
                break
            if candidate and not isbn:
                isbn = candidate
        image = info.get("imageLinks") or {}
        cover = str(image.get("thumbnail") or image.get("smallThumbnail") or "").strip()
        if cover.startswith("http://"):
            cover = "https://" + cover[len("http://"):]
        results.append({
            "title": title[:500],
            "author": ", ".join(authors)[:300],
            "isbn": isbn,
            "cover_url": cover[:1000],
            "rating": _rating(info.get("averageRating")),
            "ratings_count": _count(info.get("ratingsCount")),
            "source": "google_books",
        })
    return results


def parse_open_library(payload):
    """Normalise an Open Library search response into result dicts."""
    results = []
    for doc in (payload or {}).get("docs") or []:
        title = str(doc.get("title") or "").strip()
        if not title:
            continue
        authors = [str(a).strip() for a in doc.get("author_name") or [] if str(a).strip()]
        isbn = ""
        for candidate in doc.get("isbn") or []:
            cleaned = _clean_isbn(candidate)
            if len(cleaned) == 13:
                isbn = cleaned
                break
            if cleaned and not isbn:
                isbn = cleaned
        cover = ""
        if doc.get("cover_i"):
            cover = f"https://covers.openlibrary.org/b/id/{int(doc['cover_i'])}-M.jpg"
        results.append({
            "title": title[:500],
            "author": ", ".join(authors)[:300],
            "isbn": isbn,
            "cover_url": cover,
            "rating": _rating(doc.get("ratings_average")),
            "ratings_count": _count(doc.get("ratings_count")),
            "source": "open_library",
        })
    return results


def _dedupe_key(result):
    if result.get("isbn"):
        return ("isbn", result["isbn"])
    return (
        "title",
        re.sub(r"[^a-z0-9]+", " ", result["title"].lower()).strip(),
        re.sub(r"[^a-z0-9]+", " ", result["author"].lower()).strip(),
    )


def merge_results(primary, secondary, limit=MAX_RESULTS):
    """Merge two result lists, preferring primary fields, filling gaps."""
    merged = []
    by_key = {}
    for result in list(primary or []) + list(secondary or []):
        key = _dedupe_key(result)
        if key in by_key:
            existing = by_key[key]
            for field in ("author", "isbn", "cover_url", "rating", "ratings_count"):
                if not existing.get(field) and result.get(field):
                    existing[field] = result[field]
            continue
        entry = dict(result)
        by_key[key] = entry
        merged.append(entry)
        if len(merged) >= limit:
            break
    return merged


def _fetch_json(url, params):
    response = requests.get(
        url,
        params=params,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        timeout=TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    return response.json()


def search_books(query, limit=MAX_RESULTS, fetch_json=None):
    """Search Google Books and Open Library; return (results, errors).

    Either provider failing is recorded in errors and the other
    provider's results are still returned.
    """
    query = str(query or "").strip()[:200]
    if not query:
        return [], []
    fetch = fetch_json or _fetch_json
    limit = max(1, min(int(limit or MAX_RESULTS), MAX_RESULTS))
    errors = []
    google_results = []
    open_results = []
    try:
        google_results = parse_google_books(fetch(GOOGLE_BOOKS_URL, {
            "q": query,
            "maxResults": limit,
            "printType": "books",
        }))
    except Exception as exc:
        errors.append(f"Google Books unavailable: {exc}")
    try:
        open_results = parse_open_library(fetch(OPEN_LIBRARY_URL, {
            "q": query,
            "limit": limit,
            "fields": "title,author_name,cover_i,isbn,ratings_average,ratings_count",
        }))
    except Exception as exc:
        errors.append(f"Open Library unavailable: {exc}")
    return merge_results(google_results, open_results, limit=limit), errors
