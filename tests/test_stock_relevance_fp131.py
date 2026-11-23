"""FP131: stock photos must actually match the story.

23 Nov 2026, minutes after FP130 went live: Richie sent two
screenshots. A defence-AI story carried a photo of three nude
dolls ("Asleep Eidolons vs. Customhouse Jr. Ai" — "Ai" is the
doll line's name), and an AI-audits story carried a photo of
birds on a mudflat (titled "ai" by its photographer, shot at
Stanah, Thornton). Both passed the gate on the word "ai" alone,
and FP130's hash spread over every passing photo gave those
weak passes an equal chance of being picked.

FP131 fixes it in three places:

1. "ai" counts as a keyword/category hit only when the photo
   has an AI-context word alongside it (see
   _AI_CONTEXT_WORDS): a doll line, a surname or a
   photographer's title no longer matches, while genuine AI
   art (tagged "ai" + "stablediffusion"/"art") still does.
2. Number words ("million", "billion", "thousand", "hundred"
   and plurals) no longer score, and "series" scores nothing
   either — Ai Weiwei's Sunflower Seeds photos matched a
   "$70 Million Series A" headline on "million" + "series".
3. Picks come from the 10 best matches, widening by 10 per
   retry — variety lives among the best matches, not across
   the whole pool. Rank-based, not score-gap-based: one photo
   outscoring the rest must not collapse the band to a single
   photo and bring repeats back.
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


# The two misfiring photos, with their real Openverse words.
DOLL = trimmed(
    "https://live.staticflickr.com/2642/4117811909_fca09941f4_b.jpg",
    ["ai", "asleep", "asleepeidolons", "bjd", "blueberry", "cherry",
     "customhouse", "eidolon", "jr", "msd", "yeondu"])
BIRDS = trimmed(
    "https://live.staticflickr.com/3069/4019218989_078ce792ed_b.jpg",
    ["ai", "lancahsire", "stanah", "thornton"])
SUNFLOWERS = trimmed(
    "https://live.staticflickr.com/5042/5343838319_2447dd086c_b.jpg",
    ["ai", "weiwei", "sunflower", "seeds", "million", "series",
     "tate"])
AI_ART = trimmed(
    "https://live.staticflickr.com/65535/52511394877_3332ccd5fe_b.jpg",
    ["ai", "art", "artwork", "computergenerated", "sebilden",
     "stablediffusion"])

AGON = ("Defense AI Startup Agon Raises $70 Million Series A "
        "From VCs, ex-Sequoia Boss")
THORNTON = ("Grant Thornton warns AI audits could trigger "
            "'race to the bottom'")


def test_ai_alone_does_not_pass_the_gate():
    # "ai" with no AI-context word alongside it scores nothing.
    assert not stock_images._words_pass(
        {"ai", "bjd"}, ["AI", "Startup"], "Technology")
    # ... but with a context word it counts as before.
    assert stock_images._words_pass(
        {"ai", "robot"}, ["AI", "robot"], "Technology")


def test_doll_photo_rejected_for_defense_headline():
    def fake_page(query, page=1):
        return [DOLL] if query == "AI" else []

    with patch.object(stock_images, "_fetch_openverse_page",
                      side_effect=fake_page):
        assert stock_images.get_stock_image(AGON, "Technology") is None


def test_birds_photo_rejected_for_grant_thornton_headline():
    def fake_page(query, page=1):
        return [BIRDS] if query == "Thornton AI" else []

    with patch.object(stock_images, "_fetch_openverse_page",
                      side_effect=fake_page):
        assert stock_images.get_stock_image(THORNTON,
                                            "Technology") is None


def test_ai_weiwei_photo_rejected_for_series_a_headline():
    # "million" and "series" no longer score, and "ai" has no
    # context word here — so the Sunflower Seeds photo fails.
    def fake_page(query, page=1):
        return [SUNFLOWERS] if query == "AI" else []

    with patch.object(stock_images, "_fetch_openverse_page",
                      side_effect=fake_page):
        assert stock_images.get_stock_image(AGON, "Technology") is None


def test_genuine_ai_art_still_passes():
    # "ai" + "stablediffusion"/"art" is a real AI photo.
    def fake_page(query, page=1):
        return [AI_ART] if query == "AI" else []

    with patch.object(stock_images, "_fetch_openverse_page",
                      side_effect=fake_page):
        result = stock_images.get_stock_image(
            "AI artwork wins the prize", "Technology")
    assert result is not None
    assert result["url"] == AI_ART["url"]


def test_million_and_series_do_not_score():
    assert stock_images._keyword_matches(
        {"million", "series"}, ["Million", "Series"]) == set()
    assert stock_images._keyword_matches(
        {"million"}, ["Millions"]) == set()


def test_pick_stays_in_top_ten():
    # 10 strong matches and 2 weak ones: the first 10 attempts
    # must all come from the strong ten, never the weak two.
    def high(n):
        return trimmed("https://images.example.com/high-{}.jpg".format(n),
                       ["football", "stadium", "match"])

    def low(n):
        # FP132: a weak-but-passing item needs two distinct
        # words of evidence — "football" alone no longer
        # passes, so the low items carry "goal" as well.
        return trimmed("https://images.example.com/low-{}.jpg".format(n),
                       ["football", "goal"])

    pool = [high(n) for n in range(10)] + [low(n) for n in range(2)]
    high_urls = {item["url"] for item in pool[:10]}
    all_urls = {item["url"] for item in pool}

    def fake_page(query, page=1):
        return list(pool) if query == "football stadium opens" else []

    with patch.object(stock_images, "_fetch_openverse_page",
                      side_effect=fake_page):
        picks = [stock_images.get_stock_image(
            "football stadium opens", "Sport", attempt=n)
            for n in range(10)]
        widened = stock_images.get_stock_image(
            "football stadium opens", "Sport", attempt=10)
    assert {p["url"] for p in picks} == high_urls
    assert widened is not None
    assert widened["url"] in all_urls
