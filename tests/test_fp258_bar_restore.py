import pathlib
TPL=pathlib.Path('templates/genretube.html').read_text()
SW=pathlib.Path('static/service-worker.js').read_text()
def test_no_swipe_dismiss():
    assert 'dy>48' not in TPL and 'pod_bar_dismissed' in TPL
def test_history_fallback_and_save_hooks():
    assert "x.episode&&x.episode.title" in TPL
    assert "visibilitychange" in TPL and "pagehide" in TPL
def test_bar_above_nav_and_sw():
    assert 'z-index:25' in TPL and 'fp260-v1' in SW
    assert '{#' not in TPL
