"""FP182j diagnostic findings, FP182k production fix.

Matrix (26 Dec 2026): 120-480s samples completed; 540/600s
failed with errors[0].code=UNAVAILABLE (Google high demand).
FP182k: 7-min chunks, retry-with-backoff on Google-side
failure, diagnostic route removed, sanitiser kept.
"""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import podcasts  # noqa: E402

SW = (ROOT / "static/service-worker.js").read_text()
MAIN = (ROOT / "main.py").read_text()


def test_sanitise_keeps_nested_error_redacts_uri():
    data = {"status": "failed",
            "steps": [{"type": "model_output",
                       "error": {"code": 400,
                                 "message": "bad mime"}}],
            "input": [{"uri": "https://files.example/secret",
                       "mime_type": "audio/mpeg"}],
            "output_text": "hello world"}
    out = podcasts.sanitise_interaction(data)
    assert out["status"] == "failed"
    assert out["steps"][0]["error"]["message"] == "bad mime"
    assert out["input"][0]["uri"] == "<redacted>"
    assert out["input"][0]["mime_type"] == "audio/mpeg"
    assert "hello" not in str(out)


def test_diagnose_route_removed():
    assert "podcasts-diagnose" not in MAIN
    assert not hasattr(podcasts, "diagnose_transcription")


def test_chunk_is_seven_minutes():
    assert podcasts._CHUNK_SECONDS == 420


def test_retry_on_google_side_failure(monkeypatch):
    calls = {"n": 0}

    def flaky(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] < 3:
            raise podcasts.TranscriptionError(
                "failed", stage="poll", detail="UNAVAILABLE")
        return [{"start": 0.0, "end": 1.0, "text": "hi"}]

    monkeypatch.setattr(podcasts, "_transcribe_chunk_once", flaky)
    out = podcasts._transcribe_chunk(
        "k", b"x", "audio/mpeg", 1, 1, sleep=lambda s: None)
    assert calls["n"] == 3
    assert out[0]["text"] == "hi"


def test_no_retry_on_other_stages(monkeypatch):
    def bad(*args, **kwargs):
        raise podcasts.TranscriptionError(
            "no", stage="download")

    monkeypatch.setattr(podcasts, "_transcribe_chunk_once", bad)
    try:
        podcasts._transcribe_chunk(
            "k", b"x", "audio/mpeg", 1, 1, sleep=lambda s: None)
        raise AssertionError("should raise")
    except podcasts.TranscriptionError as exc:
        assert exc.stage == "download"


def test_sw_version():
    assert "fp182p-v1" in SW


def _mp3_bytes(seconds):
    # 128kbps 44.1kHz frame: 417 bytes, 1152/44100 s each
    frame = b"\xff\xfb\x90\x00" + b"\x00" * 413
    return frame * (int(seconds / (1152 / 44100)) + 1)


def test_safety_failure_splits_chunk(monkeypatch):
    calls = []

    def fake_once(key, audio, mime, poll_seconds, max_polls,
                  sleep=None):
        dur = podcasts._mp3_duration(audio)
        calls.append(round(dur))
        if dur > 220:
            raise podcasts.TranscriptionError(
                "failed", stage="poll",
                detail="safety sensitive words")
        return [{"start": 0.0, "end": dur, "text": "ok"}]

    monkeypatch.setattr(podcasts, "_transcribe_chunk_once",
                        fake_once)
    out = podcasts._transcribe_chunk(
        "k", _mp3_bytes(420), "audio/mpeg", 1, 1,
        sleep=lambda s: None)
    assert calls[0] == 420
    assert len(out) == 2
    assert out[1]["start"] > 200  # offset by first half


def test_safety_blocked_sliver_placeholder(monkeypatch):
    def fake_once(*args, **kwargs):
        raise podcasts.TranscriptionError(
            "failed", stage="poll", detail="safety")

    monkeypatch.setattr(podcasts, "_transcribe_chunk_once",
                        fake_once)
    out = podcasts._transcribe_chunk(
        "k", _mp3_bytes(30), "audio/mpeg", 1, 1,
        sleep=lambda s: None)
    assert "could not be transcribed" in out[0]["text"]
