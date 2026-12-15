"""FP151: declutter the home/news top.

Richie's 15 Dec screenshot had ten layers of chrome before the
first story: centred logo, tagline, big Settings button, live
pill, search bar, empty Market Watch, category rail, weather
pill, Top Stories heading + refresh split + subtitle.

Nothing is removed functionally; chrome is demoted: one-row
compact header, Market Watch hidden while it has no live values,
weather pill off the news top (element kept as data source),
short search placeholder, slimmer chips/title/refresh, and the
status line only takes space when a view sets a real message.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def index():
    return (ROOT / "templates" / "index.html").read_text(encoding="utf-8")


def fp151_block(html):
    return html.split("/* FP151:")[1].split("</style>")[0]


def test_compact_one_row_header():
    html = index()
    block = fp151_block(html)
    # Header and its collapsing inner wrapper are one flex row.
    assert "header, header .fp146-header-inner { display:flex" in block
    # Logo pushed left, actions right.
    assert "margin-right:auto" in block
    # Tagline no longer takes a row.
    assert ".sub-header { display:none; }" in block
    # Settings stays findable: visible text, aria-label, 44px.
    assert 'id="settings-btn" class="install-app" aria-label="Settings"' in html
    assert "#settings-btn, #fp149-bell, #install-app { margin-top:0; min-height:44px" in block
    # Bell still inserted before Settings in the header.
    assert "header.insertBefore(bell, settings)" in html


def test_market_watch_hidden_when_empty():
    html = index()
    block = fp151_block(html)
    assert ".market-panel.fp151-empty { display:none; }" in block
    # Server renders it hidden when no values are cached.
    assert "fp151-empty{% endif %}" in html
    # JS shows it again once real values land, hides if they vanish.
    assert "function updateMarketPanelVisibility()" in html
    assert "panel.classList.toggle('fp151-empty', !hasValue)" in html
    assert "updateMarketPanelVisibility();" in html
    # Refresh markets still reachable without the panel.
    assert 'id="refresh-markets-btn"' in html


def test_weather_pill_off_news_top_but_data_kept():
    html = index()
    block = fp151_block(html)
    assert "#weather-strip { display:none !important; }" in block
    # Element and its data spans stay in the DOM (header tint and
    # bedside mode read them; weather loading is untouched).
    assert 'id="weather-strip"' in html
    assert 'id="weather-strip-now"' in html
    # Weather still reachable: nav tab + full section remain.
    assert 'id="weather-section"' in html
    assert 'id="nav-weather"' in html


def test_short_search_placeholder_and_slim_chrome():
    html = index()
    block = fp151_block(html)
    assert 'placeholder="Search Kaivor…"' in html
    assert "news, deals, saved, prompts" not in html.split("placeholder=")[1][:80]
    # Search behaviour itself is FP146's, unchanged.
    assert "fp146-search-input" in html and "storyResults" in html
    # Slimmer search bar, chips, title and refresh.
    assert ".fp146-search-bar { min-height:46px" in block
    assert ".chips { padding:6px 24px 6px 12px; margin-bottom:10px" in block
    assert ".chip { padding:6px 12px; font-size:13px; }" in block
    assert "#section-title { font-size:20px; margin:0; }" in block
    assert "#refresh-buttons .refresh-btn { padding:6px 10px; font-size:12px; }" in block
    # Chips keep 44px targets and shape morph (FP146 rules intact).
    assert ".chip { border-radius:var(--shape-full); min-height:var(--touch-min);" in html
    assert ".chip.active { border-radius:var(--shape-morph);" in html


def test_status_subtitle_gone():
    html = index()
    assert "Stories are deduplicated and saved locally" not in html
    assert '<div id="status" class="status"></div>' in html
    assert ".status:empty { display:none; }" in fp151_block(html)
    # Views that set a real status message still show it.
    assert "Football is prioritised first" in html


def test_nav_glyphs_and_live_pill_preserved():
    html = index()
    assert re.findall(r'class="nav-icon">([^<]+)<', html) == \
        ["🌅", "📰", "🌤️", "💬", "★", "📚"]
    assert 'id="fp145-live-pill"' in html or "fp145-live-pill" in html
    # Reading header compacted to match.
    reading = (ROOT / "templates" / "reading.html").read_text(encoding="utf-8")
    assert "header{padding:9px 16px}" in reading
