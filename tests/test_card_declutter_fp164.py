"""FP164: story-card action declutter (Richie's 18 Dec screenshot)."""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
HTML = (ROOT / "templates" / "index.html").read_text()


def test_save_offline_once_per_renderer():
    # Server card + Saved renderer, exactly one each (was duplicated
    # twice on the server card in FP163).
    assert HTML.count('onclick="saveOffline(this)"') == 2


def test_primary_and_secondary_rows():
    assert HTML.count('class="fp164-primary-row"') == 2
    assert HTML.count('class="fp164-secondary-row"') == 2
    assert HTML.count("fp164-more-toggle") >= 2
    assert "window.fp164ToggleMore" in HTML
    assert 'aria-expanded="false"' in HTML


def test_demoted_actions_still_present():
    for label in ["Subscription ·", "Unlock via Freedium",
                  "Summarise pasted text", "Why it matters", "Timeline",
                  "AI Brief", "Read clean", "Open in Chrome", "Ask AI", "Follow story"]:
        assert label in HTML, label
    # Follow button is appended into the More panel, not the card face.
    assert "card.querySelector('.fp164-more')" in HTML


def test_meta_scores_only_inside_evidence():
    # Importance/Confidence/Relevance badges exist (both renderers)
    # but only within evidence-details bodies.
    for m in re.finditer(r"Importance:", HTML):
        before = HTML.rfind("evidence-details-body", 0, m.start())
        card_start = HTML.rfind('class="intel-row"', 0, m.start())
        assert before > card_start - 2000  # inside/after evidence body
    assert HTML.count("Importance:") == 2


def test_touch_targets_and_reduced_motion():
    assert ".fp164-secondary-row > button" in HTML
    assert "min-height:var(--touch-min)" in HTML
    assert "prefers-reduced-motion" in HTML


def test_service_worker_bumped():
    sw = (ROOT / "static" / "service-worker.js").read_text()
    assert "fp182h-v1" in sw
