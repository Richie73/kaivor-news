"""FP168: Freedium promoted back to the main (secondary) button row."""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
HTML = (ROOT / "templates" / "index.html").read_text()


def _secondary_rows():
    return re.findall(
        r'<div class="fp164-secondary-row">(.*?)</div>\s*<div class="fp164-more">',
        HTML, re.S)


def _more_panels():
    return re.findall(r'<div class="fp164-more">(.*?)</div>', HTML, re.S)


def test_freedium_in_secondary_row_both_renderers():
    rows = _secondary_rows()
    assert len(rows) == 2
    # Server card: Jinja-gated Freedium anchor in the row.
    assert "article_freedium_access(article).available" in rows[0]
    assert "fp168-freedium" in rows[0]
    # Saved renderer: JS helper call in the row.
    assert "${freediumReaderLink(article)}" in rows[1]


def test_no_freedium_in_more_panels():
    for panel in _more_panels():
        assert "reedium" not in panel
    # Other demoted actions stay behind More.
    joined = "".join(_more_panels())
    for label in ["Subscription ·", "Summarise pasted text",
                  "Why it matters", "Timeline", "AI Brief"]:
        assert label in joined, label


def test_short_label_title_and_order():
    # Short label fits five-across phone width; full name in title/aria.
    assert HTML.count("🔓 Freedium</a>") == 2
    assert HTML.count('aria-label="Unlock via Freedium"') == 2
    assert "Unlock via Freedium — open the full article" in HTML
    # FP172 order in both rows: Open in Chrome (or Read clean on
    # app-link/Deals cards), Freedium, Save offline. Freedium stays
    # in the secondary row, never demoted behind More.
    for row in _secondary_rows():
        assert row.index("Open in Chrome") < row.index("reedium") \
            < row.index("Save offline")
        assert "Read clean" in row


def test_declutter_invariants_kept():
    assert HTML.count('onclick="saveOffline(this)"') == 2
    assert HTML.count('class="fp164-primary-row"') == 2
    assert HTML.count('class="fp164-secondary-row"') == 2
    # Secondary-row anchors get the same 44px touch target as buttons.
    assert ".fp164-secondary-row > .btn-link" in HTML
    assert "min-height:var(--touch-min)" in HTML


def test_saved_helper_domains_match_server():
    for domain in ["medium.com", "nytimes.com", "washingtonpost.com",
                   "bloomberg.com", "reuters.com", "economist.com",
                   "ft.com"]:
        assert f"'{domain}'" in HTML, domain
    assert "https://freedium-mirror.cfd/" in HTML


def test_service_worker_bumped():
    sw = (ROOT / "static" / "service-worker.js").read_text()
    assert "fp182g-v1" in sw
