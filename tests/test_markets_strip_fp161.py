"""FP161: markets back at the top of the home screen, auto-updating.

Richie (17 Dec 2026, 18:57): "I also need the markets back at the
top of the home screen but I need them to auto update as well as
the figures in the hub."

Template-marker tests: slim strip markup with the same instruments
as Market Watch, 5-minute visibility-aware poll, Hub figures
rendered from the same /api/ticker payload, brief strip refreshed
by the same poll, bottom-nav glyphs and snow scope untouched.
"""
import os

ROOT = os.path.join(os.path.dirname(__file__), "..")


def _index():
    with open(os.path.join(ROOT, "templates", "index.html")) as fh:
        return fh.read()


def test_slim_strip_at_top_with_market_watch_instruments():
    html = _index()
    assert 'id="fp161-markets-strip"' in html
    assert 'id="fp161-markets-track"' in html
    assert 'id="fp161-markets-updated"' in html
    for key in ("Gold", "Bitcoin", "SP500", "Brent_Oil",
                "GBP_USD", "GBP_EUR", "EUR_USD"):
        assert 'data-fp161-key="%s"' % key in html
    # Strip sits above the category chips (top of home screen) and
    # below the Market Watch panel markup it mirrors.
    assert html.index('id="fp161-markets-strip"') < html.index(
        '<div class="chips">')
    # Tap opens the full Markets view, like the old strip.
    strip = html[html.index('id="fp161-markets-strip"'):]
    assert 'onclick="showMarkets()"' in strip[:600]


def test_poll_is_five_minutes_and_visibility_aware():
    html = _index()
    assert "5 * 60 * 1000" in html
    assert "if (!document.hidden) updateFinanceTicker();" in html
    assert "visibilitychange" in html
    # The old blind 30-second poll is gone.
    assert "setInterval(updateFinanceTicker,30000)" not in html


def test_hub_and_brief_ride_the_same_poll():
    html = _index()
    # Poll renders strip + Hub figures from one payload.
    assert "renderFp161MarketsStrip(result.ticker" in html
    assert "renderHubMarkets(result.ticker" in html
    # Hub first load uses the same renderer (no stale snapshot path).
    assert "renderHubMarkets((result && result.ticker)" in html
    # Brief-card strip refreshes on the poll too.
    assert "window.fp160LoadBriefLive = loadBriefLive;" in html
    assert "window.fp160LoadBriefLive();" in html


def test_honest_updated_and_stale_labels():
    html = _index()
    assert "fp161UpdatedLabel" in html
    assert "' · stale'" in html
    assert "auto-updates" in html


def test_anchors_untouched():
    html = _index()
    for glyph in ("🌅", "📰", "🌤️", "💬", "★", "📚"):
        assert glyph in html
    with open(os.path.join(ROOT, "static", "service-worker.js")) as fh:
        assert "fp162-v1" in fh.read()  # bumped by FP162
