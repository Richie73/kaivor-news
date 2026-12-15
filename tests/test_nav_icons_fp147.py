"""FP147: bottom-nav icons reverted to pre-FP146 emoji glyphs.

Richie asked for the bottom-of-home-page icons back as they were
before FP146 swapped them for inline SVG. Only the nav reverts;
FP146 SVG icons elsewhere (chips, Hub headings, buttons) stay.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GLYPHS = ["🌅", "📰", "🌤️", "💬", "★", "📚"]


def index():
    return (ROOT / "templates" / "index.html").read_text(encoding="utf-8")


def reading():
    return (ROOT / "templates" / "reading.html").read_text(encoding="utf-8")


def test_home_nav_uses_previous_glyphs():
    html = index()
    assert re.findall(r'class="nav-icon">([^<]+)<', html) == GLYPHS
    # No runtime swap of nav icons to SVG.
    assert "NAV_ICONS" not in html
    assert "#bottom-nav .nav-item" not in html.split("function applyIcons")[1].split("}")[0]


def test_reading_nav_matches_home():
    html = reading()
    assert re.findall(r'class="nav-icon">([^<]+)<', html) == GLYPHS
    assert "querySelectorAll('#bottom-nav .nav-item')" not in html


def test_fp146_elsewhere_untouched():
    html = index()
    assert "fp146-icon" in html and "CHIP_ICONS" in html and "HUB_ICONS" in html
    assert "fp146-fab" in html and "fp146-carousel" in html
    assert "fp146-icon" in reading()  # empty-state icon stays
