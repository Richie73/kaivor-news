"""FP166: designed monogram tiles for blocked publishers.

Richie chose monogram placeholders over preview-bot UA spoofing
(18 Dec 2026). Chain: feed image -> publisher og:image (honest
UA) -> strong-match stock only (strict for FT/WaPo/Bloomberg/
Economist) -> designed publisher tile. Never a blank box, never
a loosely-related stock photo, never a spoofed user-agent.
"""
from pathlib import Path
from unittest.mock import patch

import main
import stock_images
from stock_images import _words_pass

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "templates" / "index.html").read_text(encoding="utf-8")


def test_strong_gate_needs_real_evidence():
    kw = ["samsung", "galaxy", "launch"]
    # One keyword + one category word passed the old gate.
    assert _words_pass({"samsung", "phone"}, kw, "Android")
    assert not _words_pass({"samsung", "phone"}, kw, "Android",
                           strong=True)
    # Two keyword hits: strong.
    assert _words_pass({"samsung", "galaxy"}, kw, "Android",
                       strong=True)
    # One keyword + two further distinct signals: strong.
    assert _words_pass({"samsung", "phone", "android"}, kw,
                       "Android", strong=True)


def test_strict_gate_needs_two_keyword_hits():
    kw = ["markets", "inflation", "bank"]
    # Category corroboration is not enough for blocked publishers.
    assert not _words_pass({"markets", "stock", "shares", "banking"},
                           kw, "Business", strict=True)
    assert _words_pass({"markets", "inflation"}, kw, "Business",
                       strict=True)


def test_endpoint_bars_by_source_and_monogram_fallback():
    client = main.app.test_client()
    seen = {}

    def fake_stock(headline, category, attempt, **kwargs):
        seen.update(kwargs)
        return None

    with patch.object(main, "get_publisher_image", return_value=None), \
            patch.object(main, "get_stock_image", side_effect=fake_stock):
        data = client.get(
            "/api/article_image?q=Markets fall&category=Business"
            "&source=Financial%20Times"
            "&url=https://www.ft.com/content/x").get_json()
    assert seen == {"strict": True}
    assert data == {"success": False, "fallback": "monogram"}

    seen.clear()
    with patch.object(main, "get_publisher_image", return_value=None), \
            patch.object(main, "get_stock_image", side_effect=fake_stock):
        client.get(
            "/api/article_image?q=Galaxy launch&category=Android"
            "&source=SammyFans&url=https://sammyfans.example/x")
    assert seen == {"strong": True}


def test_tile_design_and_wiring():
    # Brand tiles + generic tonal tile, same 16/9 card box.
    for brand in ('data-brand="ft"', 'data-brand="economist"',
                  'data-brand="bloomberg"', 'data-brand="wapo"'):
        assert brand in HTML
    assert "#fff1e5" in HTML          # FT salmon
    assert "#e3120b" in HTML          # Economist red
    assert ".fp166-tile" in HTML
    assert "fp166DressTile" in HTML
    assert "fp166KeepTile" in HTML
    # Failure paths keep the tile; placeholder is never removed.
    assert "placeholder.remove()" not in HTML
    # Source travels to the endpoint for the strict bar, both fetches.
    assert HTML.count("&source=' + encodeURIComponent") == 2
    # Feed-image failures become tiles; swapped images keep FP165 handler.
    assert "fp166Swapped" in HTML
    # No preview-bot impersonation anywhere.
    for bot in ("Twitterbot", "facebookexternalhit", "Slackbot"):
        assert bot not in HTML
    sw = (ROOT / "static" / "service-worker.js").read_text(encoding="utf-8")
    assert "fp166-v1" in sw


def test_stock_module_has_no_spoofed_ua():
    src = (ROOT / "stock_images.py").read_text(encoding="utf-8")
    assert "KaivorNews/1.0" in src
    for bot in ("Twitterbot", "facebookexternalhit", "Slackbot"):
        assert bot not in src
    assert stock_images.get_stock_image.__defaults__ is not None
