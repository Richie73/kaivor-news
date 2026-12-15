"""FP152: declutter round 2.

Richie's 21:29 screenshot was better than FP151's starting point
but still cluttered: everything big — header, live pill, search
bar, populated Market Watch, category chips, Top Stories heading
+ refresh split, huge carousel, then a TOP STORY card duplicating
the carousel, FAB, nav.

Braver demotion, nothing removed functionally: Market Watch
moves to the Hub as a tile, search becomes a header icon that
expands, the live pill slims to a thin strip, the big category
heading goes on news views with compact refresh icon buttons,
the carousel shortens and its stories leave the list below, and
chips/FAB shrink a notch keeping 44px+ targets.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def index():
    return (ROOT / "templates" / "index.html").read_text(encoding="utf-8")


def fp152_block(html):
    return html.split("/* FP152:")[1].split("</style>")[0]


def test_market_watch_only_painted_on_hub():
    html = index()
    block = fp152_block(html)
    # Panel never paints on the news top; only inside the Hub.
    assert ".market-panel { display:none; }" in block
    assert "#morning-hub-section .market-panel { display:block; margin:0; }" in block
    # Still hidden while it has no live values (FP151 rule kept).
    assert ".market-panel.fp151-empty { display:none !important; }" in block
    # JS moves the panel into the Hub as a customisable tile.
    assert "panel.classList.add('card')" in html
    assert "panel.id = 'hub-market-watch'" in html
    assert "anchor.after(panel)" in html
    # Ticker data/refresh plumbing untouched.
    assert 'id="market-track"' in html
    assert "function updateMarketPanelVisibility()" in html


def test_search_is_header_icon_that_expands():
    html = index()
    block = fp152_block(html)
    # No permanent search bar.
    assert "#fp146-search { display:none; margin:8px 0 0; }" in block
    assert "#fp146-search.fp152-expanded { display:block;" in block
    # Header icon button, 44px, labelled, aria-expanded tracked.
    assert "searchBtn.id = 'fp152-search-btn'" in html
    assert "searchBtn.setAttribute('aria-label', 'Search Kaivor')" in html
    assert "#fp152-search-btn { margin-top:0; min-height:44px; min-width:44px;" in block
    assert "setSearchExpanded(!wrap.classList.contains('fp152-expanded'), true)" in html
    # Esc/outside collapse; FAB search action expands first.
    assert "setSearchExpanded(false, false)" in html
    assert "setSearchExpanded(true, false)" in html
    # FP146 search behaviour itself unchanged.
    assert 'placeholder="Search Kaivor…"' in html
    assert "storyResults" in html


def test_live_pill_slim_strip():
    block = fp152_block(index())
    assert ".fp145-pill-main { padding:6px 13px; font-size:13.5px;" in block
    assert "min-height:40px" in block
    assert "#fp145-live-pill { margin:0 auto;" in block


def test_no_big_heading_on_news_refresh_icons():
    html = index()
    block = fp152_block(html)
    # Heading hidden on news views only; other views keep theirs.
    assert "#section-title-row.fp152-news #section-title { display:none; }" in block
    assert "row.classList.toggle('fp152-news', isNews)" in html
    assert "/Stories$/.test" in html
    # Refresh is compact icon buttons with words for AT/tooltips.
    assert 'aria-label="Refresh news" title="Refresh news"' in html
    assert 'aria-label="Refresh markets" title="Refresh markets"' in html
    assert "#refresh-buttons .refresh-btn { width:44px; min-width:44px;" in block
    assert "['refresh-news-btn', 'news', 'Refresh news']" in html
    assert "['refresh-markets-btn', 'markets', 'Refresh markets']" in html
    # No big text labels restored by the refresh plumbing.
    assert "newsBtn.textContent = '↻ News'" not in html
    assert "marketsBtn.textContent = '↻ Markets'" not in html


def test_carousel_shorter_and_list_deduped():
    html = index()
    block = fp152_block(html)
    # Hero height cut ~35%: 196px -> 128px, smaller headline.
    assert ".fp146-slide { min-height:128px; }" in block
    assert ".fp146-slide h3 { font-size:18px; }" in block
    # Arrows kept clear of the FAB zone.
    assert ".fp146-carousel-foot { padding-right:68px; }" in block
    # Carousel stories leave the list below; cleared each refresh.
    assert "#articles-container .card.fp152-in-carousel { display:none !important; }" in block
    assert "card.classList.add('fp152-in-carousel')" in html
    assert "card.classList.remove('fp152-in-carousel')" in html
    # No TOP STORY hero marking while the carousel shows.
    assert "var carouselShowing = carousel && carousel.classList.contains('show');" in html
    assert "var first = carouselShowing ? null" in html


def test_chips_and_fab_shrink_targets_kept():
    html = index()
    block = fp152_block(html)
    assert ".chip { padding:4px 10px; font-size:12.5px; }" in block
    assert ".chips { padding:4px 20px 4px 10px; margin-bottom:6px; gap:5px; }" in block
    # 44px chip target rule (FP146) untouched.
    assert ".chip { border-radius:var(--shape-full); min-height:var(--touch-min);" in html
    # FAB 60 -> 54px; FP150 stack geometry updated to match.
    assert "#fp146-fab { width:54px; height:54px" in html
    assert "bottom:calc(170px + env(safe-area-inset-bottom, 0px))" in html
    assert "bottom:calc(92px + env(safe-area-inset-bottom, 0px))" in html
    # FP147 nav glyphs preserved.
    assert re.findall(r'class="nav-icon">([^<]+)<', html) == \
        ["🌅", "📰", "🌤️", "💬", "★", "📚"]
