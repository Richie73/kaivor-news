import pathlib
ROOT=pathlib.Path(__file__).resolve().parent.parent
TPL=(ROOT/'templates/genretube.html').read_text()
SW=(ROOT/'static/service-worker.js').read_text()

def test_scope_helper():
    # Podcasts view or Listen tab only; hub tabs/other views excluded
    assert "function podInPodcasts(){return podOpen||(tab==='Home'&&!genre&&!mixOpen&&homeTab==='Listen')}" in TPL
    for t in ('For you','Music','Watch','Gigs'):
        assert f"homeTab==='{t}'" not in TPL.split('podInPodcasts')[1].split('}')[0]

def test_mini_gated_and_render_refresh():
    assert "const _showMini=podInPodcasts()&&!podBarPending" in TPL
    assert "let html=_showMini?`<div id=\"podMini\"" in TPL
    # every render (tab/view change) re-evaluates bar visibility
    seg=TPL[TPL.index('function render(){'):]
    assert 'podRenderPlayer(); // FP260' in seg

def test_stale_snapshot_reconciles_with_server():
    seg=TPL[TPL.index('async function podLoad(){'):TPL.index('function podFmt')]
    assert 'podRestored&&podNow&&podState.history' in seg
    assert 'podNow.position=Math.max(0,h.position||0)' in seg
    assert 'if(!h||h.played||h.archived)' in seg and 'podBarClear()' in seg
    # restored bar stays hidden until reconcile; dismissed not resurrected
    assert 'podRestored=true;podBarPending=true' in TPL
    assert "b.key!==lsGet('pod_bar_dismissed','')" in TPL

def test_sw_and_no_jinja_trap():
    assert 'fp274-v1' in SW and '{#' not in TPL
