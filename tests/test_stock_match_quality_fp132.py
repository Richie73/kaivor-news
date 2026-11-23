"""FP132: one word of evidence is never enough.

23 Nov 2026, an hour after FP131 went live: two more
screenshots from Richie. A college football story carried a
photo of a Russian cargo plane at CFB Trenton ("CFB" is a
Canadian Forces Base on Flickr, not college football — and
the photo carries a junk "soccer" tag), and a palm oil story
carried a photo of old telephone equipment ("Old telephone
CPO" — CPO is a telephone term on Flickr, not crude palm
oil — tagged "industry").

FP132 tightens the gate itself instead of patching one more
word. For a gated category a photo now passes only when it
matches on at least two INDEPENDENT signals: at least one
headline keyword, and at least two distinct words across the
keyword and category hits. One word doing all the work —
"cfb" + a junk tag, "cpo" + the generic word "industry", a
lone "nfl" tag — is never enough. "cfb" and "cpo" also join
_SCORING_ONLY_EXCLUDE: both are ambiguous acronyms with a
common unrelated meaning on Flickr.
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
PLANE = trimmed(
    "https://live.staticflickr.com/3546/3868499749_45dca409fb_b.jpg",
    ["antonov", "a124", "cfb", "trenton", "cfbtrenton", "ontario",
     "volgadneprairlines", "aircraft", "airplane", "airport",
     "competition", "military", "outdoors", "sky", "soccer",
     "travel", "vehicle", "water"])
TELEPHONE = trimmed(
    "https://live.staticflickr.com/2181/2143544336_0ebf11cbff_b.jpg",
    ["old", "telephone", "cpo", "california", "desert",
     "mojavedesert", "southern", "air", "broadcast", "analogue",
     "connection", "cord", "data", "electronics", "equipment",
     "ethernet", "firewall", "industry", "network", "patch",
     "rack", "router", "server", "stopper", "switch",
     "technology", "wire"])

CFB = "What CFB Week 12's unexpected results mean for rivalry week"
PALM_OIL = ("Malaysia Palm Oil Industry Says CPO Tax-Waiver "
            "Window Has Passed")


def test_plane_rejected_for_college_football_headline():
    def fake_page(query, page=1):
        return [PLANE] if query == "CFB" else []

    with patch.object(stock_images, "_fetch_openverse_page",
                      side_effect=fake_page):
        assert stock_images.get_stock_image(CFB, "Sport") is None


def test_telephone_rejected_for_palm_oil_headline():
    def fake_page(query, page=1):
        return [TELEPHONE] if query == "CPO" else []

    with patch.object(stock_images, "_fetch_openverse_page",
                      side_effect=fake_page):
        assert stock_images.get_stock_image(PALM_OIL,
                                            "Business") is None


def test_cfb_and_cpo_do_not_score():
    assert stock_images._keyword_matches({"cfb"}, ["CFB"]) == set()
    assert stock_images._keyword_matches({"cpo"}, ["CPO"]) == set()


def test_one_word_of_evidence_is_never_enough():
    # One distinct word across the keyword and category hits.
    assert not stock_images._words_pass(
        {"football"}, ["football"], "Sport")
    # Two distinct words pass.
    assert stock_images._words_pass(
        {"football", "stadium"}, ["football"], "Sport")
    # A lone acronym tag fails even when the headline says it.
    assert not stock_images._words_pass(
        {"nfl"}, ["NFL"], "Sport")
    # ... but with a second word it passes.
    assert stock_images._words_pass(
        {"nfl", "patriots"}, ["NFL", "Patriots"], "Sport")


def test_genuine_football_photo_still_passes():
    def fake_page(query, page=1):
        return [trimmed("https://images.example.com/game.jpg",
                        ["lions", "football", "stadium"])] \
            if query == "Lions win" else []

    with patch.object(stock_images, "_fetch_openverse_page",
                      side_effect=fake_page):
        result = stock_images.get_stock_image("Lions win", "Sport")
    assert result is not None
    assert result["url"] == "https://images.example.com/game.jpg"
