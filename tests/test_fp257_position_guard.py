import pathlib
ROOT=pathlib.Path(__file__).resolve().parents[1]
T=(ROOT/'templates/genretube.html').read_text()
S=(ROOT/'podcast_store.py').read_text()
def test_save_bound_to_loaded_audio():
    assert "podAudioKey!==podNow.key" in T
    assert "podAudio.src=src;podAudioKey=ep.key" in T
    assert "podAudioKey=''" in T
def test_switch_pauses_and_generation():
    assert "const gen=++podPlayGen" in T
    assert T.count("gen!==podPlayGen")>=2
def test_server_jump_and_duration_guards():
    assert "pos > dur + 60" in S
    assert "pos > existing_pos + 900" in S  # FP283 refactor, same guard
def test_sw():
    assert "fp274-v1" in (ROOT/'static/service-worker.js').read_text()
    assert "{#" not in T
