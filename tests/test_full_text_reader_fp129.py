"""FP129: full-text reader — read an article's extracted text in the app.

The Verge's paywall is client-side: the full text sits in the page
HTML and Kaivor's extractor (no JavaScript) reads it fine, so a
"Read clean" button on each card (FP172 rename) shows the article in the app
instead of sending Richie to the browser paywall. The route reuses
extract_article_text (same as the AI brief, including the Freedium
fallback) and is PIN-gated like the brief. No AI call is made.

FP138: the drawer was replaced by a full-screen reader overlay —
tapping an article title opens the clean text in the overlay, and
"Read clean" opens the same overlay.
"""
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest

import main

TEMPLATE = Path(__file__).resolve().parents[1] / "templates" / "index.html"
VERGE_URL = "https://www.theverge.com/tech/1038650/kodak-slidetag-keychain-photo-display-tracker-find-my-hub-google-apple-e-ink"


def template_text():
    return TEMPLATE.read_text(encoding="utf-8")


# --- route ---------------------------------------------------------------

def test_read_text_requires_unlock(monkeypatch):
    # Gate configured (PIN + secret set) but the session locked.
    monkeypatch.setenv("KAIVOR_READING_PIN", "test-pin-1234")
    monkeypatch.setenv("KAIVOR_SESSION_SECRET", "test-session-secret-32-chars-long!")
    res = main.app.test_client().post("/api/read_text", json={"url": VERGE_URL})
    assert res.status_code == 401
    assert res.get_json()["success"] is False


def test_read_text_missing_url_is_400(authed_client):
    res = authed_client.post("/api/read_text", json={})
    assert res.status_code == 400
    assert res.get_json()["success"] is False


def test_read_text_returns_extracted_text(authed_client):
    extraction = {
        "success": True,
        "text": "First sentence. Second sentence. Third sentence.",
        "quality_score": 84,
        "content_source": "semantic_container",
        "via_freedium": False,
    }
    with patch.object(main, "extract_article_text", return_value=extraction) as fetch:
        res = authed_client.post("/api/read_text", json={"url": VERGE_URL})
    assert res.status_code == 200
    assert res.get_json() == {
        "success": True,
        "text": "First sentence. Second sentence. Third sentence.",
        "quality_score": 84,
        "content_source": "semantic_container",
        "via_freedium": False,
    }
    fetch.assert_called_once_with(VERGE_URL)


def test_read_text_extraction_failure_is_success_false(authed_client):
    extraction = {
        "success": False,
        "status": "extraction_failed",
        "message": "Readable, article-like text could not be extracted with sufficient quality.",
    }
    with patch.object(main, "extract_article_text", return_value=extraction):
        res = authed_client.post("/api/read_text", json={"url": VERGE_URL})
    assert res.status_code == 200
    body = res.get_json()
    assert body["success"] is False
    assert body["status"] == "extraction_failed"
    assert "could not be extracted" in body["error"]


def test_read_text_carries_freedium_flag(authed_client):
    extraction = {
        "success": True,
        "text": "Mirror text.",
        "quality_score": 70,
        "content_source": "freedium_mirror",
        "via_freedium": True,
    }
    with patch.object(main, "extract_article_text", return_value=extraction):
        res = authed_client.post("/api/read_text", json={"url": VERGE_URL})
    assert res.get_json()["via_freedium"] is True
    assert res.get_json()["content_source"] == "freedium_mirror"


# --- template ------------------------------------------------------------

def test_read_button_in_both_renders():
    html = template_text()
    # FP172: primary + exception-secondary branch in both renderers.
    assert html.count('fp172-read-clean" onclick="triggerReadText(this)"') == 4
    assert html.count(">Read clean</button>") == 4


def test_reader_overlay_present_and_drawer_gone():
    # FP138: the inline reader drawer was replaced by a full-screen overlay.
    html = template_text()
    assert 'id="reader-overlay"' in html
    assert html.count('data-drawer="reader"') == 0


def test_trigger_read_text_posts_to_endpoint():
    # FP138/FP172: "Read clean" opens the overlay, which fetches /api/read_text.
    html = template_text()
    assert "function triggerReadText(button){" in html
    assert "openReaderFromCard(button.closest('.card'));" in html
    assert "function openReader(article){" in html
    assert "fetch('/api/read_text',{method:'POST'" in html
    assert "function openReaderFromCard(card){" in html
    assert "onclick=\"openReaderFromCard(this.closest('.card')); return false;\"" in html


def test_reader_css():
    html = template_text()
    assert ".reader-text { font-size:var(--text-md); line-height:var(--leading-relaxed); }" in html
    assert ".reader-text p { margin:0 0 var(--space-md); }" in html


# --- node: paragraph splitting -------------------------------------------

def test_reader_paragraphs_groups_sentences():
    if shutil.which("node") is None:
        pytest.skip("node not available")
    html = template_text()
    func = re.search(r"function readerParagraphs\(text\)\{(.*?)\n\}", html, re.S)
    assert func is not None
    script = (
        "import assert from 'node:assert/strict';\n"
        + func.group(0)
        + "\n"
        + "assert.deepEqual(readerParagraphs(''), []);\n"
        + "assert.deepEqual(readerParagraphs('One sentence.'), ['One sentence.']);\n"
        + "assert.deepEqual(readerParagraphs('One. Two. Three. Four. Five. Six. Seven.'), ['One. Two. Three.', 'Four. Five. Six.', 'Seven.']);\n"
        + "assert.deepEqual(readerParagraphs('What now? Really! Yes.'), ['What now? Really! Yes.']);\n"
    )
    with tempfile.NamedTemporaryFile("w", suffix=".mjs", delete=False) as handle:
        handle.write(script)
        path = handle.name
    result = subprocess.run(["node", path], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
