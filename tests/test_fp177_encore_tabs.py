import pathlib
ROOT = pathlib.Path(__file__).resolve().parents[1]
TPL = (ROOT / "templates/genretube.html").read_text()
SW = (ROOT / "static/service-worker.js").read_text()

def test_tabs_present_and_remembered():
    assert 'const HOME_TABS=["For you","Music","Watch","Listen","Gigs"]' in TPL
    assert "gt_home_tab" in TPL
    assert 'class="tabbar"' in TPL and "position:sticky" in TPL
    assert "fp177-v1" in SW

def test_shelves_filed_not_removed():
    for fn in ["newWeekHTML()","moodsHTML()","radioHTML()","librivoxHTML()",
               "gigsHTML()","statsHTML()","searchEverywhereHTML()",
               "watchLaterItems()","recentlyAdded(10)","continueItems()"]:
        assert fn in TPL, fn
    # service split
    assert 'servicesHTML(["Spotify","TIDAL","Morphe YT Music"])' in TPL
    assert 'servicesHTML(["Morphe YouTube"])' in TPL
    assert 'servicesHTML(["Pocket Casts","Audible","Kindle","Amazon Music"])' in TPL

def test_bottom_nav_unchanged():
    assert '[["Home","⌂"],["Feed","▦"],["Genres","⊞"],["Following","▶"]]' in TPL
