"""FP146: Material 3 Expressive, motion system, living colour and
professional polish — all four packs Richie chose after FP145.

Frontend-only progressive enhancement in the two templates plus
PWA manifest shortcuts. No libraries, no web fonts, no icon fonts
(inline SVG paths), PIN/reader/deep links untouched, reduced
motion respected (system setting and Settings toggle).
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "templates" / "index.html"
READING = ROOT / "templates" / "reading.html"
MANIFEST = ROOT / "static" / "manifest.webmanifest"


def index():
    return INDEX.read_text(encoding="utf-8")


def reading():
    return READING.read_text(encoding="utf-8")


def test_expressive_shape_morph_and_type():
    html = index()
    assert "--shape-morph" in html and "--ease-expressive" in html
    assert ".chip.active" in html and "border-radius:var(--shape-morph)" in html
    assert ".nav-item.active" in html
    assert "--type-display" in html  # expressive type scale
    # Buttons compress and reshape on press.
    assert "button:active" in html and "border-radius:var(--shape-sm)" in html


def test_search_carousel_fab_loader():
    html = index()
    assert "fp146-search" in html and "Search Kaivor" in html
    assert "Nothing found" in html  # honest empty state
    assert "/api/prompts" in html  # prompts are searchable too
    assert "fp146-carousel" in html and "fp146-slide" in html
    assert "Top stories carousel" in html
    assert "fp146-fab" in html
    for action in ("Refresh news", "Bedside mode", "Add price watch", "Search"):
        assert action in html
    assert 'aria-expanded' in html
    assert "fp146-loader" in html and "fp146-morph" in html  # contained loader
    # Split refresh button keeps the original IDs/contracts.
    assert 'id="refresh-news-btn"' in html and 'id="refresh-markets-btn"' in html
    assert "refreshNewsFromButton" in html


def test_inline_svg_icons_no_icon_font():
    html = index()
    assert "fp146-icon" in html and "ICONS" in html
    assert "fonts.googleapis" not in html
    assert "material-symbols" not in html.lower()
    # FP147: bottom-nav icons reverted to pre-FP146 emoji glyphs at
    # Richie's request; SVG icons remain for chips/Hub/buttons.
    assert "NAV_ICONS" not in html
    assert "CHIP_ICONS" in html and "HUB_ICONS" in html
    assert "fp146-icon" in reading()


def test_motion_system():
    html = index()
    assert "fp146-transforming" in html  # container transform into reader
    assert "openReader.fp146Wrapped" in html
    assert "fp146-fade-through" in html  # tab/category transitions
    assert "fp146-header-inner" in html  # collapsing parallax header
    assert "fp146-pull" in html  # pull-to-refresh
    assert "countUp" in html
    assert "fp146-draw" in html  # chart draw-in
    assert "fp146-wave" in html  # brief Listen waveform
    assert "fp146-shimmer" in html  # skeleton shimmer
    assert "prefers-reduced-motion" in html
    assert "data-reduce-motion" in html  # Settings toggle


def test_living_colour_seed_and_matchday():
    html = index()
    assert "kaivor-seed" in html and "kaivorSetSeed" in html
    assert "From top story" in html
    assert "data-seed-active" in html and "color-mix" in html
    # Newspaper stays paper, LED keeps red identity.
    assert 'html[data-theme="newspaper"][data-seed-active="1"]' in html
    assert 'html[data-theme="led"][data-seed-active="1"]' in html
    assert "kaivor-matchday" in html and "kaivorSetMatchday" in html
    assert "data-matchday" in html
    assert "/api/football/scores" in html
    assert "Europe/London" in html
    assert "fp146-mesh" in html  # ambient Hub mesh
    # Reading page follows seed/matchday/motion.
    page = reading()
    assert "kaivor-seed" in page and "kaivor-matchday" in page
    assert "kaivor-reduce-motion" in page


def test_professional_polish_tokens_adaptive_a11y():
    html = index()
    assert "--space-1" in html and "--touch-min:44px" in html
    assert "min-height:var(--touch-min)" in html
    assert "@media (min-width:840px)" in html  # navigation rail / tablet
    assert "@media (min-width:1200px)" in html
    assert "focus-visible" in html
    assert 'aria-label="Quick actions"' in html
    # Designed empty/error/offline states.
    assert "No parcels on the way" in html
    assert "No gigs nearby yet" in html
    assert "Nothing saved yet" in html
    assert "fp146-offline-retry" in html
    # theme-color updates + splash morph.
    assert "theme-color" in html and "fp146-splash-morph" in html
    assert "@media(min-width:840px)" in reading()


def test_manifest_shortcuts_and_deep_links():
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    urls = [s["url"] for s in manifest.get("shortcuts", [])]
    assert urls == ["/?view=hub", "/?view=deals", "/?view=bedside"]
    html = index()
    assert "deepLink" in html and "'bedside'" in html and "'deals'" in html
