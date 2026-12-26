"""FP182i: wait for Files API ACTIVE before transcribing.

FP182h's first chunked run (26 Dec 2026) uploaded part 1 of Those
Conspiracy Guys S09E04, started the interaction immediately, and
Google failed it ~40s later: a freshly uploaded file is PROCESSING
and cannot be referenced until ACTIVE. Upload now waits, and a
failed interaction keeps Google's error detail for the server log.
"""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import podcasts  # noqa: E402

SW = (ROOT / "static/service-worker.js").read_text()


class _Resp:
    def __init__(self, payload, headers=None, status_code=200):
        self._payload = payload
        self.headers = headers or {}
        self.status_code = status_code

    def json(self):
        return self._payload

    def raise_for_status(self):
        pass


def _fake_requests(monkeypatch, states):
    calls = {"get": 0}

    def fake_post(url, **kwargs):
        if "upload/v1beta/files" in url:
            return _Resp({}, headers={
                "x-goog-upload-url": "https://upload.example/x"})
        return _Resp({"file": {
            "uri": "https://files.example/abc", "name": "files/abc",
            "state": states[0]}})

    def fake_get(url, **kwargs):
        calls["get"] += 1
        state = states[min(calls["get"], len(states) - 1)]
        return _Resp({"uri": "https://files.example/abc",
                      "name": "files/abc", "state": state})

    monkeypatch.setattr(podcasts.requests, "post", fake_post)
    monkeypatch.setattr(podcasts.requests, "get", fake_get)
    return calls


def test_upload_waits_for_active(monkeypatch):
    calls = _fake_requests(
        monkeypatch, ["PROCESSING", "PROCESSING", "ACTIVE"])
    uri, name = podcasts._gemini_upload_audio(
        "k", b"audio", sleep=lambda s: None)
    assert uri == "https://files.example/abc"
    assert name == "files/abc"
    assert calls["get"] == 2


def test_upload_already_active_no_poll(monkeypatch):
    calls = _fake_requests(monkeypatch, ["ACTIVE"])
    uri, _ = podcasts._gemini_upload_audio(
        "k", b"audio", sleep=lambda s: None)
    assert uri == "https://files.example/abc"
    assert calls["get"] == 0


def test_upload_failed_state_is_staged_error(monkeypatch):
    _fake_requests(monkeypatch, ["PROCESSING", "FAILED"])
    try:
        podcasts._gemini_upload_audio(
            "k", b"audio", sleep=lambda s: None)
        raise AssertionError("expected TranscriptionError")
    except podcasts.TranscriptionError as exc:
        assert exc.stage == "upload_wait"


def test_sw_version():
    assert "fp182i-v1" in SW
