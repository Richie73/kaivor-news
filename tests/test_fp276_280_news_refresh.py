"""FP276-280 professional news refresh (Richie's Android screenshots).

FP276 clean card header (source+time, one New pill), FP277 summary
boilerplate gated, FP278 secondary buttons fit, FP279 hero capped
half-screen, FP280 category-appropriate extras only.
"""
import pathlib
import re

from story_intelligence import IMPACT_RULES, _impact_hint

ROOT = pathlib.Path(__file__).resolve().parents[1]
TPL = (ROOT / "templates/index.html").read_text()
SW = (ROOT / "static/service-worker.js").read_text()
MESSAGES = {name: message for name, _, message in IMPACT_RULES}


def hint(title, description="", category="Android"):
    return _impact_hint(
        {"title": title, "description": description, "category": category}
    )


# FP277 regression: the SATA/XDA screenshot story.
def test_sata_story_never_gets_infrastructure_line():
    result = hint(
        "This SATA SSD enclosure turns an old drive into fast portable storage",
        "Plug it into a USB port; the aluminium shell needs no extra power "
        "and the road-tested cable is included.",
    )
    assert result != MESSAGES["infrastructure"]
    assert "infrastructure that can affect movement" not in result


def test_unmatched_story_gets_no_boilerplate():
    assert hint("Local bakery wins award for best sourdough", category="UK") == ""
    assert hint("Celebrity couple announce engagement", category="Culture") == ""


def test_genuine_infrastructure_disruption_still_matches():
    result = hint(
        "Bridge closed after flooding damages approach road",
        "The bridge is shut and diversions are in place.",
        category="UK",
    )
    assert result == MESSAGES["infrastructure"]


def test_new_bridge_opening_is_not_disruption():
    assert hint("New bridge opens to traffic ahead of schedule",
                category="UK") != MESSAGES["infrastructure"]


def test_ferrari_road_car_no_infrastructure():
    assert hint("Ferrari unveils new road car", category="World") == ""


# FP276 header
def test_card_header_one_source_label():
    assert 'provider-badge">{{ article_provider_label' not in TPL
    assert 'source-tag">${escapeHtml(article.category)}' not in TPL
    assert "FP276: one source label only" in TPL
    # cached-HTML belt: old chips hidden, published duplicate hidden
    assert ".fp160-mono," in TPL and "display:none !important" in TPL
    # no TOP STORY chip creation; monogram enhancement disabled
    assert "tag.textContent = 'Top story'" not in TPL
    assert "monogram badge duplicated the source name" in TPL
    # single short New pill, meaning kept in title
    assert "pill.textContent = '✦ New';" in TPL
    assert "pill.title = 'New since last visit';" in TPL


def test_evidence_status_and_hint_inside_evidence_not_face():
    # server card: hint only inside details, guarded on presence
    assert "{% if article.why_matters_hint %}<p class=\"intel-hint\">" in TPL
    assert "limited evidence for this report" not in TPL.split(
        "showSaved")[1].split("// FP077")[0]


# FP278 buttons
def test_secondary_row_grid_fits():
    assert "grid-auto-columns:minmax(0, 1fr)" in TPL
    assert "white-space:normal; text-align:center" in TPL
    # Read clean primary + Freedium secondary row kept
    assert "fp172-read-clean" in TPL and "fp168-freedium" in TPL
    assert ">Open in Chrome</a>" in TPL


# FP279 hero cap
def test_hero_capped_half_screen():
    assert "height:min(24vh, 190px)" in TPL
    assert "-webkit-line-clamp:3" in TPL
    assert ".card.fp267-hero .article-description" in TPL


# FP280 extras gating; ticker stays
def test_extras_category_gated_ticker_kept():
    assert "['All', 'UK'].indexOf(currentCategory()) >= 0" in TPL
    assert "fp280Category !== 'All'" in TPL
    assert "cat !== 'All' && cat !== 'Sport'" in TPL
    assert "applyLivePillGate" in TPL
    assert 'id="fp161-markets-strip"' in TPL
    # bottom-nav glyphs unchanged
    for glyph in ["🌅", "📰", "🌤️", "💬", "★", "📚"]:
        assert glyph in TPL


def test_no_jinja_trap_and_sw():
    assert "{#" not in TPL
    assert "fp280-v1" in SW
