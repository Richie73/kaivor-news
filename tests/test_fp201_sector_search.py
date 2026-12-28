"""FP201: sector search decoupled from chart/ticker search (28 Dec screenshot:
Technology (29) showing 0 of 0 because FILTER/SPACEX leaked into q=)."""
import pathlib, sys
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import investing_store as inv

TPL = (ROOT / "templates/investing.html").read_text()
SW = (ROOT / "static/service-worker.js").read_text()
MAIN = (ROOT / "main.py").read_text()

def test_sector_default_nonempty():
    v = inv.market_view("Technology")
    assert v["total"] == 29
    assert len(v["companies"]) == 25  # page cap, not empty
    v2 = inv.market_view("Technology", query="")
    assert v2["companies"]

def test_sector_filter_and_clear_restores():
    v = inv.market_view("Technology", query="SPACEX")
    assert v["companies"] == []
    cleared = inv.market_view("Technology", query="")
    assert len(cleared["companies"]) == 25
    hit = inv.market_view("Technology", query="nvidia")
    assert hit["companies"]

def test_search_state_decoupled():
    # sector endpoint query comes only from its own box
    assert "encodeURIComponent(MKT_FILTER)" in TPL
    assert "encodeURIComponent(FILTER)" not in TPL
    # chart filter no longer resets/reloads the market
    assert "if(id==='chartFilter'){MARKET=null" not in TPL
    # own sector search box + clear buttons
    assert 'id="mktFilter"' in TPL
    assert "Search this sector" in TPL
    assert "mktClear" in TPL and "Clear search" in TPL
    assert "MKT_FILTER='';reloadMarket()" in TPL
    # ticker lookup state persists and never filters the sector list
    assert "ANY_TICKER" in TPL and "ANY_RESULT" in TPL

def test_private_company_message():
    assert "private and not on the stock" in MAIN
    assert "SpaceX" in MAIN

def test_release_markers():
    assert "FP201" in TPL
    assert "fp201-v1" in SW
    assert "\\u2" not in TPL
