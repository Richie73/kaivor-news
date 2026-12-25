import pathlib
ROOT = pathlib.Path(__file__).resolve().parents[1]
TPL = (ROOT / "templates/genretube.html").read_text()
STORE = (ROOT / "genretube_store.py").read_text()
SW = (ROOT / "static/service-worker.js").read_text()

def test_daily_mix():
    assert "Daily Mix" in TPL and "function dailyMix()" in TPL
    assert 'id="mixPlay"' in TPL and 'id="mixQueue"' in TPL and "mixOpen" in TPL
    assert "favs.has(i.id)?0.35:0" in TPL  # favourites weighted

def test_recently_added():
    assert "Recently added" in TPL and "recentlyAdded(10)" in TPL
    assert "a.added_at" in TPL and "b.added_at" in TPL
    assert '"added_at":added' in STORE and "created_at" in STORE.split("_COLS=")[1][:120]

def test_search_history():
    assert "gt_search_history" in TPL and "data-history" in TPL
    assert "data-clear-history" in TPL and "function saveSearch" in TPL

def test_share_button():
    assert "data-share" in TPL and "navigator.share" in TPL
    assert "navigator.clipboard.writeText" in TPL  # clipboard fallback

def test_continue_shelf():
    assert "gt_continue" in TPL and "function recordPlay" in TPL
    assert "data-play" in TPL and "continueItems()" in TPL

def test_intent_schemes_unchanged():
    for frag in ['I("open","pktc","au.com.shiftyjelly.pocketcasts"',
                 'I("home","tidal","com.aspiro.tidal"',
                 '"spotify","com.spotify.music"',
                 '"audible","com.audible.application"',
                 '"kindle","com.amazon.kindle"',
                 '"https","app.morphe.android.youtube"',
                 '"https","app.morphe.android.apps.youtube.music"',
                 "S.browser_fallback_url="]:
        assert frag in TPL, frag
    assert "play.google.com" not in TPL

def test_sw_bumped():
    assert "fp182c-v1" in SW  # bumped again in FP176
