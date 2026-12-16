"""FP153: card pictures stuck invisible (blank dark boxes).

Richie's 16 Dec 05:58 screenshot: article cards with large blank
dark image areas, one earlier card showing an "Illustrative photo"
credit over a blank image. Root cause: FP144's fade-in CSS holds
.card-image at opacity 0 until .fp144-loaded, but stock-photo
images swapped in by loadStockPhoto after the card was enhanced
never got the class (enhanceCard early-returned on dataset.fp144),
and feed images could miss it when load/error fired before the
listener was attached (complete with naturalWidth 0).

Fix is layered: stock img reveals on load (handler before src,
complete check after insert), enhanceCard always re-checks the
image and treats any complete image as revealed, a document-level
capture load/error listener covers every arrival path, and a CSS
animation safety net guarantees no card image stays opacity 0.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def index():
    return (ROOT / "templates" / "index.html").read_text(encoding="utf-8")


def test_css_safety_net_reveals_any_missed_image():
    html = index()
    assert "animation:fp153-img-reveal .55s var(--ease-out) 2.5s forwards" in html
    assert "@keyframes fp153-img-reveal { to { opacity:1; } }" in html
    # The normal fade-in contract is unchanged.
    assert "html.fp144-js #articles-container .card-image.fp144-loaded" in html
    assert ".card-image-placeholder { opacity:1; }" in html


def test_reduced_motion_disables_safety_animation():
    html = index()
    assert (
        "html.fp144-js #articles-container .card-image "
        "{ opacity:1; transition:none; animation:none; }"
    ) in html


def test_stock_photo_reveals_on_load():
    html = index()
    stock = html.split("async function loadStockPhoto")[1].split(
        "observeStockPlaceholders();"
    )[0]
    # Load handler attached before src is set, so a cached stock
    # image cannot race past it.
    assert stock.index("addEventListener('load'") < stock.index(
        "img.src = data.image_url"
    )
    assert "img.classList.add('fp144-loaded')" in stock
    # Already-complete (cached) images reveal immediately on insert.
    assert "if (img.complete && img.naturalWidth)" in stock
    # Error path still removes image + caption entirely.
    assert "img.onerror" in stock and "caption.remove()" in stock


def test_enhance_card_always_rechecks_image():
    html = index()
    block = html.split("function revealCardImage")[1].split(
        "function enhanceCards"
    )[0]
    # Any complete image (loaded, cached or errored) is revealed;
    # listeners only for images still in flight.
    assert "if (img.complete) img.classList.add('fp144-loaded');" in block
    # Reveal runs before the already-enhanced early return, so a
    # stock photo swapped into an enhanced card is still caught.
    assert block.index("revealCardImage(card);") < block.index(
        "if (card.dataset.fp144) return;"
    )


def test_global_capture_listener_covers_all_arrival_paths():
    html = index()
    assert "['load', 'error'].forEach" in html
    assert "t.tagName === 'IMG' && t.classList.contains('card-image')" in html
    # Capture phase (load/error do not bubble).
    assert "}, true);" in html.split("['load', 'error'].forEach")[1][:600]


def test_nav_glyphs_and_reader_untouched():
    html = index()
    for glyph in ["🌅", "📰", "🌤️", "💬", "★", "📚"]:
        assert glyph in html
    assert 'id="reader-image"' in html
