"""FP141: bound how long a stock-photo lookup can take.

8 Dec 2026 Cloud Run logs: /api/stock_image requests took 16-47s
each. One lookup could fetch up to 8 Openverse pages at a 10s
timeout each, so a slow photo held the page up for tens of
seconds. FP141 tightens the two constants: a 2s per-page timeout
and at most 3 pages per query pool, so one query pool costs at
most ~6s worst case and a lookup that times out on every one of
its (at most 4) candidate queries costs at most ~8s. A lookup
normally returns on the first page. Nothing about which stories
get photos changes — only the time a lookup is allowed to spend.
"""
from unittest.mock import patch

import pytest

import stock_images


@pytest.fixture(autouse=True)
def clear_stock_cache():
    stock_images._cache.clear()
    yield
    stock_images._cache.clear()


class FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}

    def json(self):
        return self._payload


def test_timeout_constant_is_two_seconds():
    # One page fetch may not hang for 10s any more.
    assert stock_images.OPENVERSE_TIMEOUT_SECONDS == 2


def test_max_pages_constant_is_three():
    # A query pool grows to at most 3 pages x 20 results.
    assert stock_images._STOCK_POOL_MAX_PAGES == 3


def test_fetch_passes_two_second_timeout_to_requests():
    seen = {}

    def fake_get(url, params=None, headers=None, timeout=None):
        seen["timeout"] = timeout
        return FakeResponse(200, {"results": []})

    with patch.object(stock_images.requests, "get",
                      side_effect=fake_get):
        stock_images._fetch_openverse_page("AI")
    assert seen["timeout"] == 2


def test_lookup_with_no_passing_candidates_is_fetch_bounded():
    # Every page returns a full 20 items, none of which pass the
    # relevance gate for the headline — the case that used to grow
    # a pool to 8 pages. The lookup must give up after at most
    # 3 pages per candidate query (4 queries max) and return None.
    calls = []

    def fake_page(query, page=1):
        calls.append((query, page))
        return [{"url": "https://images.example.com/zebra-{}.jpg".format(n),
                 "credit": "Photographer {} · CC BY 2.0".format(n),
                 "words": {"zebra", "piano"}}
                for n in range(20)]

    with patch.object(stock_images, "_fetch_openverse_page",
                      side_effect=fake_page):
        result = stock_images.get_stock_image(
            "Quantum computing breakthrough announced", "Technology")
    assert result is None
    # At most 4 candidate queries x 3 pages each.
    assert len(calls) <= 12
    # No query's pool ever grew past page 3.
    assert max(page for _, page in calls) <= 3


def test_lookup_still_returns_photo_on_first_page():
    # The tightening must not break the happy path: a pool with a
    # passing candidate on page 1 returns it with one fetch.
    pool = [{"url": "https://images.example.com/ai-{}.jpg".format(n),
             "credit": "Photographer {} · CC BY 2.0".format(n),
             "words": {"ai", "artificial", "intelligence", "computer",
                       "robot"}}
            for n in range(3)]
    calls = []

    def fake_page(query, page=1):
        calls.append((query, page))
        return list(pool)

    with patch.object(stock_images, "_fetch_openverse_page",
                      side_effect=fake_page):
        result = stock_images.get_stock_image(
            "AI beats humans at chess", "Technology")
    assert result is not None
    assert result["url"].startswith("https://images.example.com/ai-")
    assert len(calls) == 1
