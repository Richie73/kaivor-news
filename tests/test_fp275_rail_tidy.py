"""FP275: Topics/Later hidden from rail, category order tidied."""
import pathlib, re
ROOT = pathlib.Path(__file__).resolve().parents[1]
HTML = (ROOT / "templates/index.html").read_text()
SW = (ROOT / "static/service-worker.js").read_text()

def test_rail_order():
    rail = re.search(r'<div class="chips">(.*?)</div>\s*\n\s*<!-- FP082', HTML, re.S).group(1)
    cats = re.findall(r"filterCategory\('(\w+)'", rail)
    assert cats == ["All","UK","World","Sport","Technology","Android",
                    "Business","Science","Culture","Media","Deals","Puzzles"], cats

def test_no_topics_later_rail_chips():
    assert "topics.id = 'fp263-topics-chip'" not in HTML
    assert "later.id = 'fp264-later-chip'" not in HTML
    assert "function buildRailChips() { /* intentionally no rail chips */ }" in HTML

def test_features_kept_via_saved():
    assert "window.fp275SavedEntries" in HTML
    assert "fp263ShowTopics()" in HTML and "fp264ShowLater()" in HTML
    assert HTML.count("fp275SavedEntries ? window.fp275SavedEntries()") == 3
    # data/functions not deleted
    assert "function showTopicsShelf" in HTML
    assert "function showReadLater" in HTML
    assert "function toggleReadLater" in HTML

def test_no_stale_chip_wording():
    assert "badge the Topics chip" not in HTML
    assert "badge on the Topics chip" not in HTML

def test_sw_and_no_jinja_trap():
    assert "fp281-v1" in SW
    assert "{#" not in HTML
