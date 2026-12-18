"""FP130: a huge stock library — no photo repeats on the page.

23 Nov 2026: Richie noticed the same jurvetson poster photo next
to several AI stories. 30 of the 196 photo-less cards in that
feed shared the bare "AI" fallback query, and the old code cached
one result per query — so every AI story got the identical photo.

FP130 keeps a POOL of raw Openverse results per query (up to 8
pages of 20), shared across headlines and categories. Each
headline filters the pool through the relevance gate with its own
keywords and picks by a stable hash of the headline, rotated by
the client's attempt number; when the attempt runs past the
passing candidates the pool grows by another page. The page
tracks shown URLs and retries on a duplicate, so no two cards
share a picture while the pool still has fresh photos.
"""
from pathlib import Path
from unittest.mock import patch

import pytest

import main
import stock_images

TEMPLATE = Path(__file__).resolve().parents[1] / "templates" / "index.html"


@pytest.fixture(autouse=True)
def clear_stock_cache():
    stock_images._cache.clear()
    yield
    stock_images._cache.clear()


def pool_item(n):
    """A pool item that passes the Technology gate for any AI
    headline: "artificial" is a topical category word."""
    return {"url": "https://images.example.com/ai-{}.jpg".format(n),
            "credit": "Photographer {} · CC BY 2.0".format(n),
            "words": {"ai", "artificial", "intelligence", "computer",
                      "robot"}}


def test_pool_shared_across_headlines():
    # Two headlines falling back to the same "AI" query cost one
    # Openverse fetch between them — the pool is cached per query.
    calls = []
    pool = [pool_item(n) for n in range(3)]

    def fake_page(query, page=1):
        calls.append((query, page))
        return list(pool) if query == "AI" else []

    with patch.object(stock_images, "_fetch_openverse_page",
                      side_effect=fake_page):
        first = stock_images.get_stock_image(
            "AI beats humans at chess", "Technology")
        second = stock_images.get_stock_image(
            "AI wins the prize", "Technology")
    assert first["query"] == "AI"
    assert second["query"] == "AI"
    assert calls.count(("AI", 1)) == 1


def test_headlines_spread_across_pool():
    # The 23 Nov feed's AI headlines, spread over a 20-photo pool:
    # they must not all land on the same photo.
    headlines = [
        "FirstFT: Wall Street set to rebound after AI stock sell-off",
        "Earnings Could Signal When to Buy the AI Dip",
        "Novartis rejects AI industry hopes to cure cancer in 5 to 10 years",
        "Consultants reap public sector boom thanks to AI and cyber security",
        "The problem with the circular AI economy",
        "Grant Thornton warns AI audits could trigger race to the bottom",
        "Investors flip the switch on the AI trade",
        "Asian regulators rush to support sagging markets as AI trade falters",
        "How to Find Value as the AI Trade Unravels",
        "Emerging-Market Stocks Set to Erase 2026 Gains on AI Selloff",
    ]
    pool = [pool_item(n) for n in range(20)]

    def fake_page(query, page=1):
        return list(pool) if query == "AI" else []

    with patch.object(stock_images, "_fetch_openverse_page",
                      side_effect=fake_page):
        urls = {stock_images.get_stock_image(h, "Technology")["url"]
                for h in headlines}
    assert len(urls) >= 5


def test_attempt_rotates_through_pool():
    # One query, three passing photos: attempts 0-2 give three
    # different photos; attempt 3 has nowhere left to go (page 1
    # returned fewer than a full page, so the pool is exhausted)
    # and returns None rather than repeating one.
    pool = [pool_item(n) for n in range(3)]

    def fake_page(query, page=1):
        return list(pool) if page == 1 else []

    with patch.object(stock_images, "_fetch_openverse_page",
                      side_effect=fake_page):
        urls = [stock_images.get_stock_image("AI", "Technology",
                                             attempt=n)["url"]
                for n in range(3)]
        assert stock_images.get_stock_image("AI", "Technology",
                                            attempt=3) is None
    assert len(set(urls)) == 3


def test_attempt_grows_pool_with_next_page():
    # When the attempt runs past page 1's passing photos, the
    # pool grows by another Openverse page instead of giving up.
    # Page 1 must be full (20 items) for the pool to count as
    # unfinished — a short page means there is nothing more.
    calls = []
    page_one = [pool_item(n) for n in range(20)]
    page_two = [pool_item(n) for n in range(20, 22)]

    def fake_page(query, page=1):
        calls.append((query, page))
        return list(page_one) if page == 1 else list(page_two)

    with patch.object(stock_images, "_fetch_openverse_page",
                      side_effect=fake_page):
        result = stock_images.get_stock_image("AI", "Technology",
                                              attempt=20)
    assert ("AI", 2) in calls
    assert result["url"] in {"https://images.example.com/ai-{}.jpg".format(n)
                             for n in range(22)}


def test_same_headline_same_attempt_is_stable():
    pool = [pool_item(n) for n in range(5)]

    def fake_page(query, page=1):
        return list(pool) if query == "AI" else []

    with patch.object(stock_images, "_fetch_openverse_page",
                      side_effect=fake_page):
        first = stock_images.get_stock_image(
            "AI beats humans at chess", "Technology", attempt=1)
        second = stock_images.get_stock_image(
            "AI beats humans at chess", "Technology", attempt=1)
    assert first == second


def test_pool_shared_across_categories():
    # Raw results do not depend on the category — the gate does —
    # so one fetch serves the same query in two categories.
    calls = []
    item = {"url": "https://images.example.com/stadium.jpg",
            "credit": "Jane · CC BY 2.0",
            "words": {"football", "stadium"}}

    def fake_page(query, page=1):
        calls.append((query, page))
        return [item]

    with patch.object(stock_images, "_fetch_openverse_page",
                      side_effect=fake_page):
        sport = stock_images.get_stock_image("football stadium", "Sport")
        world = stock_images.get_stock_image("football stadium", "World")
    assert sport["url"] == world["url"]
    assert calls.count(("football stadium", 1)) == 1


def test_pick_index_covers_pool_without_repeating():
    # Attempts 0..count-1 hit every candidate exactly once, then
    # wrap — a retrying client never sees the same photo twice
    # from one pool until it has seen them all.
    indices = [stock_images._pick_index("AI beats humans at chess", n, 5)
               for n in range(5)]
    assert sorted(indices) == [0, 1, 2, 3, 4]
    assert stock_images._pick_index("AI beats humans at chess", 5, 5) == indices[0]
    # Case and punctuation do not change the pick: the same story
    # keeps the same photo across reloads.
    assert stock_images._pick_index("AI Beats Humans At Chess!", 0, 5) == indices[0]


def test_fetch_trims_items_and_pages():
    payload = {"result_count": 1, "results": [{
        "url": "https://images.example.com/stadium.jpg",
        "title": "A football stadium",
        "creator": "Jane Doe",
        "license": "by",
        "license_version": "2.0",
        "foreign_landing_url": "https://example.com/stadium",
        "tags": [{"name": "football"}, {"name": "stadium"}],
    }]}

    class FakeResponse:
        status_code = 200

        def json(self):
            return payload

    with patch.object(stock_images.requests, "get",
                      return_value=FakeResponse()) as get:
        items = stock_images._fetch_openverse_page("football", page=2)
    assert items == [{"url": "https://images.example.com/stadium.jpg",
                      "credit": "Jane Doe · CC BY 2.0",
                      "words": {"a", "football", "stadium"}}]
    _, kwargs = get.call_args
    assert kwargs["params"]["page"] == 2
    assert kwargs["params"]["page_size"] == 20


def test_route_passes_attempt():
    with patch.object(main, "get_stock_image",
                      return_value={"url": "https://images.example.com/x.jpg",
                                    "credit": "", "query": "q"}) as get_image:
        res = main.app.test_client().get(
            "/api/stock_image",
            query_string={"q": "Lions Patriots", "category": "Sport",
                          "attempt": "2"})
    assert res.status_code == 200
    get_image.assert_called_once_with("Lions Patriots", "Sport", 2, strong=True)  # FP166


def test_route_bad_attempt_defaults_to_zero():
    with patch.object(main, "get_stock_image",
                      return_value=None) as get_image:
        res = main.app.test_client().get(
            "/api/stock_image",
            query_string={"q": "Lions Patriots", "attempt": "abc"})
    assert res.status_code == 200
    get_image.assert_called_once_with("Lions Patriots", "", 0, strong=True)  # FP166
    with patch.object(main, "get_stock_image",
                      return_value=None) as get_image:
        main.app.test_client().get(
            "/api/stock_image",
            query_string={"q": "Lions Patriots", "attempt": "99"})
    get_image.assert_called_once_with("Lions Patriots", "", 64, strong=True)  # FP166


def test_template_dedupes_shown_stock_photos():
    html = TEMPLATE.read_text(encoding="utf-8")
    assert "const shownStockUrls = new Set();" in html
    assert "const STOCK_PHOTO_MAX_ATTEMPTS = 8;" in html
    assert "for (let attempt = 0; attempt < STOCK_PHOTO_MAX_ATTEMPTS; attempt++) {" in html
    assert "if (shownStockUrls.has(data.image_url)) {" in html  # FP165
    assert "shownStockUrls.add(data.image_url);" in html
