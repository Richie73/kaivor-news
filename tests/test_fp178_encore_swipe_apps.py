import pathlib
ROOT = pathlib.Path(__file__).resolve().parents[1]
TPL = (ROOT / "templates/genretube.html").read_text()
SW = (ROOT / "static/service-worker.js").read_text()

def test_swipe_between_tabs():
    assert "touchstart" in TPL and "touchend" in TPL
    assert "Math.abs(dx)<70" in TPL and "Math.abs(dy)*1.8" in TPL
    assert "closest('.shelf,.tabbar,input,select,textarea,dialog,.approw')" in TPL
    assert "function setHomeTab" in TPL and "gt_home_tab" in TPL
    assert "fp182c-v1" in SW

def test_app_buttons_top_of_categories_and_home():
    assert "${appRowHTML()}" in TPL  # all 8 on For you
    assert 'appRowHTML(["Spotify","TIDAL","Morphe YT Music"])' in TPL
    assert 'appRowHTML(["Morphe YouTube"])' in TPL
    assert 'appRowHTML(["Pocket Casts","Audible","Kindle","Amazon Music"])' in TPL
    assert "gigAppRowHTML()" in TPL and "AXS tickets" in TPL
    # buttons precede category content
    assert TPL.index('appRowHTML(["Spotify"') < TPL.index("${because}")
    assert TPL.index('appRowHTML(["Morphe YouTube"])') < TPL.index("<h2>Your genres</h2>")

def test_intents_unchanged_no_play_store():
    assert "play.google" not in TPL
    assert 'scheme="+scheme' in TPL or "S.browser_fallback_url" in TPL
    assert '[[\"Home\",\"⌂\"],[\"Feed\",\"▦\"],[\"Genres\",\"⊞\"],[\"Following\",\"▶\"]]' in TPL
