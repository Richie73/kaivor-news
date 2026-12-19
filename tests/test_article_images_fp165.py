"""FP165: publisher article images before stock fallback.

Richie 18 Dec 2026: stock pictures are often only loosely related
to the headline. Cards without a feed image now ask
/api/article_image, which tries the publisher's own og:image for
that exact article first and only falls back to Openverse stock
(labelled illustrative) when the publisher has none usable.
"""
from pathlib import Path
from unittest.mock import patch

import article_images
import main
from article_images import extract_publisher_image, get_publisher_image

ROOT = Path(__file__).resolve().parents[1]

HEAD = """<html><head>
<meta property="og:title" content="Story">
<meta property="og:image" content="https://cdn.example.com/story-photo.jpg">
<meta property="og:image:alt" content="The actual event">
<meta name="twitter:image" content="https://cdn.example.com/twitter.jpg">
</head><body><meta property="og:image" content="https://cdn.example.com/body-embed.jpg"></body></html>"""


def setup_function():
    article_images._cache.clear()


def test_extract_prefers_og_image_and_alt():
    result = extract_publisher_image(HEAD, "https://example.com/story")
    assert result == {"url": "https://cdn.example.com/story-photo.jpg",
                      "alt": "The actual event"}


def test_extract_twitter_and_relative_and_image_src():
    page = ('<head><meta name="twitter:image" '
            'content="/img/rel.jpg"></head>')
    assert extract_publisher_image(
        page, "https://example.com/a/b")["url"] == \
        "https://example.com/img/rel.jpg"
    page = '<head><link rel="image_src" href="https://x.example/i.png"></head>'
    assert extract_publisher_image(page, "https://x.example/")["url"] == \
        "https://x.example/i.png"


def test_extract_rejects_generic_and_unsafe():
    for bad in ("https://example.com/assets/logo.png",
                "https://example.com/og-default.jpg",
                "data:image/png;base64,AAAA",
                "https://user:pass@example.com/photo.jpg"):
        page = f'<head><meta property="og:image" content="{bad}"></head>'
        assert extract_publisher_image(page, "https://example.com/") is None


def test_google_news_links_skipped_without_fetch():
    def boom(*a, **k):
        raise AssertionError("must not fetch")
    assert get_publisher_image(
        "https://news.google.com/rss/articles/xyz", fetcher=boom) is None


def test_get_publisher_image_caches_hit_and_miss():
    calls = []

    def fake_fetch(url, **kwargs):
        calls.append((url, kwargs))
        assert kwargs["truncate_ok"] is True
        assert kwargs["timeout"] == article_images.FETCH_TIMEOUT_SECONDS
        return {"final_url": url, "status": 200,
                "content": HEAD.encode()}

    first = get_publisher_image("https://example.com/story",
                                fetcher=fake_fetch)
    second = get_publisher_image("https://example.com/story",
                                 fetcher=fake_fetch)
    assert first == second
    assert len(calls) == 1

    def failing(url, **kwargs):
        calls.append((url, kwargs))
        raise RuntimeError("blocked")

    assert get_publisher_image("https://blocked.example/x",
                               fetcher=failing) is None
    assert get_publisher_image("https://blocked.example/x",
                               fetcher=failing) is None
    assert len(calls) == 2  # miss cached, publisher not hammered


def test_endpoint_chain_publisher_then_stock():
    client = main.app.test_client()
    with patch.object(main, "get_publisher_image",
                      return_value={"url": "https://cdn.example/p.jpg",
                                    "alt": "event"}):
        data = client.get(
            "/api/article_image?q=Headline&category=UK"
            "&url=https://example.com/story").get_json()
    assert data["source"] == "publisher"
    assert data["illustrative"] is False

    with patch.object(main, "get_publisher_image", return_value=None), \
            patch.object(main, "get_entity_image", return_value=None), \
            patch.object(main, "get_stock_image",
                         return_value={"url": "https://stock.example/s.jpg",
                                       "credit": "A. Photog",
                                       "query": "headline"}):
        data = client.get(
            "/api/article_image?q=Headline&category=UK"
            "&url=https://example.com/story").get_json()
    assert data["source"] == "stock"
    assert data["illustrative"] is True

    # stock_only never touches the publisher fetch.
    with patch.object(main, "get_publisher_image",
                      side_effect=AssertionError("must not fetch")), \
            patch.object(main, "get_stock_image", return_value=None):
        data = client.get(
            "/api/article_image?q=Headline&stock_only=1").get_json()
    assert data == {"success": False, "fallback": "category"}  # FP167


def test_template_wiring_both_render_paths():
    html = (ROOT / "templates" / "index.html").read_text(encoding="utf-8")
    assert html.count("data-article-url") == 2
    assert "/api/article_image?q=" in html
    # Caption only for illustrative; FP153 reveal handler kept.
    assert "if (data.illustrative)" in html
    assert "img.addEventListener('load'" in html
    sw = (ROOT / "static" / "service-worker.js").read_text(encoding="utf-8")
    assert "fp167-v1" in sw
