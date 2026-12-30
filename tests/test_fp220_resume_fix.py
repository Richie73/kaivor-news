import pathlib
ROOT = pathlib.Path(__file__).resolve().parent.parent
TPL = (ROOT / "templates/genretube.html").read_text()
STORE = (ROOT / "podcast_store.py").read_text()
MAIN = (ROOT / "main.py").read_text()
SW = (ROOT / "static/service-worker.js").read_text()


def test_no_zero_wipe_before_resume_lands():
    # FP220: first timeupdate at 0 must not overwrite saved place
    assert "podResumeApplied" in TPL and "podResumeAt>30" in TPL
    assert "pos < 5 and played is None and not reset" in STORE
    assert 'reset=bool(data.get("reset"))' in MAIN


def test_save_on_close_and_frequently():
    assert "pagehide" in TPL and "sendBeacon" in TPL
    assert "visibilitychange" in TPL
    assert "Date.now()-podLastSave>5000" in TPL
    assert "addEventListener('seeked'" in TPL


def test_position_merged_from_history():
    # Continue/queue/ready payloads carry no position; merge it
    assert TPL.count("podState.history.find") >= 2
    assert "episode = dict(episode or {}, position=pos)" in STORE


def test_resume_applied_robustly():
    assert "onloadedmetadata=applyResume" in TPL
    assert "'canplay',applyResume" in TPL
    assert "Resumed at" in TPL
    assert "ep.position>5" in TPL


def test_preserved():
    assert "Cut ads" in TPL and "podMini" in TPL
    assert "fp231-v1" in SW
    assert "{#podNP" not in TPL  # FP218 Jinja comment trap
