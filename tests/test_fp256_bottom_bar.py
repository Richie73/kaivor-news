import pathlib
ROOT=pathlib.Path(__file__).resolve().parent.parent
TPL=(ROOT/'templates/genretube.html').read_text()
BAR=(ROOT/'static/podbar.js').read_text()
SW=(ROOT/'static/service-worker.js').read_text()
def test_bar():
    for m in ('podMiniProg','podFwd30Mini','podMiniClose','podStopBar',
              'pod_now_bar','podRestored','podBarPlay','Now playing'):
        assert m in TPL,m
    assert '{#' not in TPL
def test_snapshot_no_urls():
    seg=TPL[TPL.index('function podBarSave'):TPL.index('function podBarClear')]
    assert 'audio_url' not in seg and 'feed_url' not in seg
def test_restore_and_close_guard():
    assert "lsGet('pod_now_bar'" in TPL
    assert 'if(!podRestored)podSavePosition()' in TPL
    assert 'podBarClear();podRenderPlayer()' in TPL
def test_cross_page():
    # FP259: bar scoped to Encore Podcasts only (Richie 31 Dec)
    for f in ('index','reading','investing','cis'):
        assert 'podbar' not in (ROOT/f'templates/{f}.html').read_text(),f
    assert 'pod_now_bar' not in BAR  # retired no-op stub
def test_sw(): assert 'fp274-v1' in SW
