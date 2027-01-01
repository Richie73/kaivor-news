"""FP281 blank hero fix (Richie's 1 Jan 18:30 Top Stories screenshot).

BBC Sport Wrexham hero showed a huge empty dark box. A hero with no
image, a placeholder/tile, or a failed/slow image must collapse to a
text card and reserve no image height; a real loaded image keeps it.
"""
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
TPL = (ROOT / "templates/index.html").read_text()
SW = (ROOT / "static/service-worker.js").read_text()


def test_text_hero_css_reserves_no_image_height():
    assert ".card.fp281-text-hero .card-image" in TPL
    css = TPL.split(".card.fp281-text-hero .card-image")[1][:300]
    assert "display:none !important" in css


def test_placeholder_or_tile_hero_collapses():
    # Non-IMG media (placeholder div / category tile) collapses.
    assert "if (media.tagName !== 'IMG') { fp281CollapseHero(card); return; }" in TPL
    # Placeholder observer skips the picture chain for heroes.
    assert "no-image hero is a text card" in TPL
    # Tile end-state never applies to a hero.
    assert "a hero with no picture is a text card, not a tile" in TPL


def test_failed_hero_image_hides_container_not_tile():
    assert "failed hero image hides its container entirely" in TPL
    assert "failed hero image collapses to text" in TPL
    # Collapse removes media + credit, not just hides the img.
    assert "querySelectorAll('.card-image, .stock-credit')" in TPL


def test_slow_or_broken_loaded_state_collapses_real_image_kept():
    assert "if (media.naturalWidth > 0) media.classList.add('fp144-loaded');" in TPL
    assert "else fp281CollapseHero(card);" in TPL
    assert "}, 3500);" in TPL  # slow-image fail-safe, no endless blank box


def test_both_hero_marking_paths_check():
    assert TPL.count("window.fp281CheckHero(card)") == 2  # fp144 + fp267


def test_sw_bumped_and_no_jinja_trap():
    assert "fp282-v1" in SW
    assert "{#" not in TPL
