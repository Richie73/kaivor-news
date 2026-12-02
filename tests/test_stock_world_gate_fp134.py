"""FP134b: World and UK photos need two signals, like every other
gated category.

2 Dec 2026, the morning after FP133 went live: Richie sent two
screenshots from the World tab. A Spain politics story ("Business
hopes rise from Spain's political shift but there is a problem")
was illustrated by a bikini beach photo, and a Putin story
("Trump's diesel deal with Putin 'dead in the water' as last
tanker changes course") by a car roof under trees. Both passed
because World was ungated: one keyword hit was enough, and the
photos' tags contain "spain" and "putin" respectively.

One change, in the file's own idiom: World and UK join the gated
set in _CATEGORY_WORDS, with general-news words (politics,
parliament, summit, tanker, street, ...). A photo now needs a
headline keyword plus a second, different word — the FP132 bar —
so the beach photo ("spain" only) and the car roof ("putin"
only) fail, while a photo of the Spanish parliament or the
Kremlin passes. Culture stays ungated: its photos are usually of
performers and venues, and the one-word failure mode has not
shown up there.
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


# The misfiring beach photo for the Spain story: a holiday snap
# whose tags contain "spain" and nothing topical.
BEACH = trimmed(
    "https://live.staticflickr.com/3100/2663963982_146c41bd56_b.jpg",
    ["spain", "beach", "holiday", "woman", "bikini", "sea",
     "coast", "mallorca", "rocks"])
BEACH_URL = BEACH["url"]

# The misfiring car photo for the Putin story: a car roof under
# trees whose metadata contains "putin" and nothing topical.
CAR = trimmed(
    "https://live.staticflickr.com/2241/1967862845_2d3fdb5872_b.jpg",
    ["putin", "car", "roof", "trees", "sky", "clouds"])
CAR_URL = CAR["url"]

# Genuinely topical photos for the same two stories.
PARLIAMENT = trimmed(
    "https://example.com/spain-parliament.jpg",
    ["spain", "madrid", "parliament", "politics", "building"])
KREMLIN = trimmed(
    "https://example.com/kremlin.jpg",
    ["putin", "russia", "kremlin", "president", "moscow"])

SPAIN_HEADLINE = ("Business hopes rise from Spain’s political shift "
                  "but there is a problem")
PUTIN_HEADLINE = ("Trump's diesel deal with Putin 'dead in the water' "
                  "as last tanker changes course")


def keywords(headline):
    return stock_images._distinctive_words(
        stock_images.keywords_from_headline(headline))


def test_beach_photo_rejected_for_spain_politics_in_world():
    # One keyword hit ("spain") is no longer enough in World.
    assert not stock_images._words_pass(BEACH["words"],
                                        keywords(SPAIN_HEADLINE), "World")


def test_car_photo_rejected_for_putin_story_in_world():
    # One keyword hit ("putin") is no longer enough in World.
    assert not stock_images._words_pass(CAR["words"],
                                        keywords(PUTIN_HEADLINE), "World")


def test_two_signal_photos_pass_in_world():
    assert stock_images._words_pass(PARLIAMENT["words"],
                                    keywords(SPAIN_HEADLINE), "World")
    assert stock_images._words_pass(KREMLIN["words"],
                                    keywords(PUTIN_HEADLINE), "World")
    # ... but one word on its own still fails.
    assert not stock_images._words_pass(
        {"spain"}, keywords(SPAIN_HEADLINE), "World")


def test_no_photo_when_only_the_misfire_is_available():
    def fake_page(query, page=1):
        if query == "Spain":
            return [BEACH]
        if query == "Putin":
            return [CAR]
        return []

    with patch.object(stock_images, "_fetch_openverse_page",
                      side_effect=fake_page):
        assert stock_images.get_stock_image(SPAIN_HEADLINE, "World") is None
        assert stock_images.get_stock_image(PUTIN_HEADLINE, "World") is None


def test_topical_photo_picked_over_misfire():
    def fake_page(query, page=1):
        if query == "Spain":
            return [BEACH, PARLIAMENT]
        return []

    with patch.object(stock_images, "_fetch_openverse_page",
                      side_effect=fake_page):
        result = stock_images.get_stock_image(SPAIN_HEADLINE, "World")
    assert result is not None
    assert result["url"] == PARLIAMENT["url"]


def test_culture_stays_ungated():
    # One keyword hit is still enough in Culture.
    assert stock_images._words_pass(
        {"guitar"}, keywords("Guitar star announces new album"), "Culture")
