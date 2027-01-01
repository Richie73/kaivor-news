import pathlib
ROOT=pathlib.Path(__file__).resolve().parent.parent
def test_bar_only_in_podcasts():
    for f in ("index","reading","investing","cis"):
        assert "podbar" not in (ROOT/f"templates/{f}.html").read_text(),f
    tpl=(ROOT/"templates/genretube.html").read_text()
    for m in ("podMiniProg","pod_now_bar","podBarPlay","podStopBar"):
        assert m in tpl,m
    assert "{#" not in tpl
def test_stub_and_sw():
    bar=(ROOT/"static/podbar.js").read_text()
    assert "pod_now_bar" not in bar and "createElement" not in bar
    assert "fp274-v1" in (ROOT/"static/service-worker.js").read_text()
