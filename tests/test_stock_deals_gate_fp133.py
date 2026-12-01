"""FP133: Deals photos need two signals, and the fallback query
tries two words before one.

1 Dec 2026, the day after FP132 went live: Richie sent a
screenshot of a Deals card for "The Cozy Café Cozy Mystery
Series" (a Freebooksy free book) illustrated by a macro close-up
of a closed eye. The stock search had fallen back to the single
word "Mystery", and Deals was ungated, so one keyword hit was
enough to pass — the eye photo's tags contain "mystery".

Two changes, both in the file's own idiom:
- Deals joins the gated categories in _CATEGORY_WORDS (book /
  deal / shopping words). A photo now needs a headline keyword
  plus a second, different word — the FP132 bar — so the eye
  (mystery only) fails and a mystery-book photo passes.
- _candidate_queries tries the two longest distinctive words
  before the single word. Openverse matches all terms, so the
  two-word pool is far more topical: "Mystery" alone returned
  the eye close-up, while "Mystery Cozy" returns book events,
  an Agatha Christie cover and fireplace reading. Words in
  _SCORING_ONLY_EXCLUDE ("series", "cfb", "cpo") prove nothing,
  so they are left out of the pair.
"""
from unittest.mock import patch

import pytest

import stock_images


@pytest.fixture(autouse=True)
def clear_stock_cache():
    stock_images._cache.clear()
    yield
    stock_images._cache.clear()


def trimmed(url, words):
    return {"url": url, "credit": "Someone · CC BY 2.0",
            "words": set(words)}


# The misfiring photo, with its real Openverse words (title
# "Please to be diagnosing mysterious red dots", tags dots /
# eyes / malady / me / mystery / red).
EYE = trimmed(
    "https://live.staticflickr.com/3259/2600483193_e669e23d78_b.jpg",
    ["please", "to", "be", "diagnosing", "mysterious", "red",
     "dots", "eyes", "malady", "me", "mystery"])
EYE_URL = EYE["url"]

# A photo from the "Mystery Cozy" pool: "Enjoying a nice mystery
# by the cozy fireplace" (Darien Library). Two keyword hits.
FIREPLACE = trimmed(
    "https://live.staticflickr.com/7159/6549836585_8cf9fd328b_b.jpg",
    ["enjoying", "nice", "mystery", "cozy", "fireplace"])
FIREPLACE_URL = FIREPLACE["url"]

HEADLINE = "The Cozy Café Cozy Mystery Series"


def keywords():
    return stock_images._distinctive_words(
        stock_images.keywords_from_headline(HEADLINE))


def test_candidate_queries_try_two_words_before_one():
    assert stock_images._candidate_queries(keywords()) == [
        "Cozy Caf Cozy Mystery Series",
        "Caf Cozy Mystery Series",
        "Mystery Cozy",
        "Mystery",
    ]


def test_eye_photo_rejected_for_cozy_mystery_in_deals():
    # One keyword hit ("mystery") is no longer enough in Deals.
    assert not stock_images._words_pass(EYE["words"], keywords(),
                                        "Deals")


def test_two_signal_photo_passes_in_deals():
    # A headline keyword plus a book/deal word passes.
    assert stock_images._words_pass(
        {"mystery", "book"}, keywords(), "Deals")
    assert stock_images._words_pass(
        {"mystery", "free"}, keywords(), "Deals")
    # ... but one word on its own still fails.
    assert not stock_images._words_pass(
        {"mystery"}, keywords(), "Deals")


def test_eye_not_picked_for_cozy_mystery_headline():
    def fake_page(query, page=1):
        if query == "Mystery Cozy":
            return [EYE, FIREPLACE]
        return []

    with patch.object(stock_images, "_fetch_openverse_page",
                      side_effect=fake_page):
        result = stock_images.get_stock_image(HEADLINE, "Deals")
    assert result is not None
    assert result["url"] == FIREPLACE_URL
    assert result["query"] == "Mystery Cozy"


def test_pair_skipped_when_it_repeats_an_earlier_query():
    # "showdowns NHL" is the same search as "NHL showdowns", so
    # the pair step must not add a duplicate trip to Openverse.
    words = stock_images._distinctive_words(
        stock_images.keywords_from_headline(
            "NHL Tonight: What to watch in Sunday's five showdowns"))
    assert stock_images._candidate_queries(words) == [
        "NHL showdowns",
        "NHL",
    ]
