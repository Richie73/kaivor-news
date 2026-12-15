"""FP150: FAB and back-to-top must never overlap.

Richie's screenshot (15 Dec 21:13) showed the FP146 FAB (+) and
the back-to-top (up arrow) as two pale circles stacked on the
same spot at bottom-right. Mobile geometry before the fix: FAB
bottom:104px, 60px tall (104-164px); back-to-top bottom:96px,
46px tall (96-142px), same right edge.

Fix: back-to-top stacks above the FAB with a 12px gap,
centre-aligned; it fades out while the FAB fan-out is open
(actions use that space), except in left-handed mode where the
FAB is on the opposite side.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def index():
    return (ROOT / "templates" / "index.html").read_text(encoding="utf-8")


def fp150_block(html):
    return html.split("/* FP150:")[1].split("/* Settings rows */")[0]


def bottom_px(block, selector):
    rule = re.search(re.escape(selector) + r" \{([^}]*)\}", block).group(1)
    return int(re.search(r"bottom:calc\((\d+)px", rule).group(1))


def test_back_to_top_stacks_above_fab_mobile():
    html = index()
    # FAB mobile geometry (FP146, unchanged).
    fab = re.search(r"#fp146-fab-wrap \{([^}]*)\}", html).group(1)
    fab_bottom = int(re.search(r"bottom:calc\((\d+)px", fab).group(1))
    fab_size = int(re.search(r"#fp146-fab \{ width:(\d+)px", html).group(1))
    top_bottom = bottom_px(fp150_block(html), "#kaivor-scroll-top")
    # Clear gap of at least 10px between FAB top and back-to-top.
    assert top_bottom >= fab_bottom + fab_size + 10
    # Centre-aligned with the FAB: right 16 + (54-46)/2 = 20
    # (FAB shrank 60 -> 54px in FP152 declutter round 2).
    assert "right:20px" in fp150_block(html)


def test_back_to_top_stacks_above_fab_tablet():
    block = fp150_block(index())
    tablet = block.split("@media (min-width:840px)")[1]
    # Tablet FAB bottom:26px + 54px + 12px gap = 92px (FP152).
    assert bottom_px(tablet, "#kaivor-scroll-top") >= 26 + 54 + 10
    assert "right:30px" in tablet


def test_back_to_top_hides_while_fab_menu_open():
    html = index()
    block = fp150_block(html)
    assert "body.fp150-fab-open #kaivor-scroll-top" in block
    assert "pointer-events:none" in block
    # JS toggles the body class from the FAB open/close path.
    assert "classList.toggle('fp150-fab-open', open)" in html


def test_left_handed_fab_keeps_back_to_top_visible():
    block = fp150_block(index())
    assert 'html[data-fab-side="left"] body.fp150-fab-open #kaivor-scroll-top' in block
    left_rule = block.split('html[data-fab-side="left"] body.fp150-fab-open')[1]
    assert "opacity:1" in left_rule and "pointer-events:auto" in left_rule
    # FP149 left-handed FAB rule itself is untouched.
    assert 'html[data-fab-side="left"] #fp146-fab-wrap' in index()


def test_targets_and_nav_glyphs_preserved():
    html = index()
    # Back-to-top stays a 46px target, FAB 54px (FP152).
    assert re.search(r"#kaivor-scroll-top \{[^}]*width: 46px", html)
    assert "#fp146-fab { width:54px; height:54px" in html
    # FP147 nav glyphs unchanged.
    assert re.findall(r'class="nav-icon">([^<]+)<', html) == \
        ["🌅", "📰", "🌤️", "💬", "★", "📚"]
