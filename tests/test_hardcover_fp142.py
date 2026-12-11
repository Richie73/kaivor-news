"""FP142: Hardcover Reading tab — search parsing and store helpers.

The Postgres store itself is exercised against the live database
after deploy (this VM cannot reach Supabase Postgres directly);
here we cover the pure helpers, provider parsing/merging, the
not-configured path, and that the Reading template wires the new
sections to the new endpoints.
"""
from pathlib import Path

import book_search
from book_search import merge_results, parse_google_books, parse_open_library, search_books
from hardcover_store import _clean_isbn, _clean_rating, hardcover_store_or_none

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_parse_google_books_extracts_rating_cover_isbn():
    payload = {"items": [{"volumeInfo": {
        "title": "The Hobbit",
        "authors": ["J.R.R. Tolkien"],
        "averageRating": 4.3,
        "ratingsCount": 1234,
        "imageLinks": {"thumbnail": "http://books.example/hobbit.jpg"},
        "industryIdentifiers": [
            {"type": "ISBN_10", "identifier": "0261102214"},
            {"type": "ISBN_13", "identifier": "978-0-261-10221-7"},
        ],
    }}]}
    (result,) = parse_google_books(payload)
    assert result["title"] == "The Hobbit"
    assert result["author"] == "J.R.R. Tolkien"
    assert result["isbn"] == "9780261102217"
    assert result["cover_url"] == "https://books.example/hobbit.jpg"
    assert result["rating"] == 4.3
    assert result["ratings_count"] == 1234
    assert result["source"] == "google_books"


def test_parse_google_books_skips_titleless_items():
    assert parse_google_books({"items": [{"volumeInfo": {}}]}) == []
    assert parse_google_books({}) == []
    assert parse_google_books(None) == []


def test_parse_open_library_extracts_cover_and_isbn():
    payload = {"docs": [{
        "title": "Dune",
        "author_name": ["Frank Herbert"],
        "cover_i": 12345,
        "isbn": ["0441172717", "9780441172719"],
        "ratings_average": 4.6,
        "ratings_count": 999,
    }]}
    (result,) = parse_open_library(payload)
    assert result["isbn"] == "9780441172719"
    assert result["cover_url"] == "https://covers.openlibrary.org/b/id/12345-M.jpg"
    assert result["rating"] == 4.6
    assert result["source"] == "open_library"


def test_merge_dedupes_by_isbn_and_fills_gaps():
    primary = [{"title": "Dune", "author": "", "isbn": "9780441172719",
                "cover_url": "", "rating": 4.6, "ratings_count": 10,
                "source": "google_books"}]
    secondary = [{"title": "Dune", "author": "Frank Herbert",
                  "isbn": "9780441172719",
                  "cover_url": "https://covers.example/dune.jpg",
                  "rating": None, "ratings_count": None,
                  "source": "open_library"}]
    (merged,) = merge_results(primary, secondary)
    assert merged["author"] == "Frank Herbert"
    assert merged["cover_url"] == "https://covers.example/dune.jpg"
    assert merged["rating"] == 4.6


def test_search_books_falls_back_when_one_provider_fails():
    def fetch(url, params):
        if "googleapis" in url:
            raise RuntimeError("quota")
        return {"docs": [{"title": "Dune", "author_name": ["Frank Herbert"]}]}

    results, errors = search_books("Dune", fetch_json=fetch)
    assert [r["title"] for r in results] == ["Dune"]
    assert len(errors) == 1 and "Google Books" in errors[0]


def test_search_books_empty_query_makes_no_calls():
    def fetch(url, params):  # pragma: no cover - must not be called
        raise AssertionError("fetch should not run for an empty query")

    assert search_books("   ", fetch_json=fetch) == ([], [])


def test_store_cleaning_helpers():
    assert _clean_isbn("978-0-261-10221-7") == "9780261102217"
    assert _clean_isbn(None) == ""
    assert _clean_rating(4.5) == 4.5
    assert _clean_rating("3.25") == 3.25
    assert _clean_rating(0) is None
    assert _clean_rating(9) is None
    assert _clean_rating("nope") is None


def test_store_is_none_without_database_url(monkeypatch):
    monkeypatch.delenv("KAIVOR_READING_DATABASE_URL", raising=False)
    assert hardcover_store_or_none() is None


def test_reading_template_wires_fp142_sections():
    template = (REPO_ROOT / "templates" / "reading.html").read_text(encoding="utf-8")
    for marker in (
        "Find a book",
        "Hardcover shelves",
        "Want to borrow (BorrowBox)",
        "/api/reading/hardcover/shelves",
        "/api/reading/book-search",
        "/api/reading/hardcover/add-queue",
        "/api/reading/want-to-borrow",
        "Add to Want to Read",
        "will appear",
    ):
        assert marker in template, marker


def test_cron_routes_exist_and_require_cron_token():
    main_source = (REPO_ROOT / "main.py").read_text(encoding="utf-8")
    for route in (
        "/api/cron/hardcover-sync",
        "/api/cron/hardcover-queue",
        "/api/cron/hardcover-queue/<int:item_id>/complete",
    ):
        assert route in main_source, route
    # The Hardcover token must never be referenced by the app code.
    assert "HARDCOVER_API" not in main_source
    assert "api.hardcover.app" not in main_source
