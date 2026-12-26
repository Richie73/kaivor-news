"""FP182h: chunked transcription for long/large episodes.

Root cause of Richie's first real attempt failing (26 Dec 2026):
Those Conspiracy Guys S09E04 is 5h03 / 567MB, over the old 220MB
single-download cap, and the FeedCheckError escaped as a generic
"could not finish". Episodes are now range-fetched and cut on MP3
frame boundaries into ~30-minute parts, with staged plain errors
and server logging. Cron token may process/poll so Eddie can
prove a repair server-side; free-key stays PIN-only.
"""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import main  # noqa: E402
import podcasts  # noqa: E402
from source_manager import FeedCheckError  # noqa: E402

MAIN = (ROOT / "main.py").read_text()
SW = (ROOT / "static/service-worker.js").read_text()
TEMPLATE = (ROOT / "templates/genretube.html").read_text()


def _mp3_bytes(seconds):
    """Synthetic MPEG1 Layer III 128kbps/44.1kHz frames."""
    frame_len = 144 * 128000 // 44100  # 417
    frame = bytes([0xFF, 0xFB, 0x90, 0x00]) + b"\x00" * (frame_len - 4)
    count = int(seconds / (1152 / 44100)) + 1
    return frame * count


def test_mp3_chunk_cuts_on_frame_boundary():
    data = b"ID3" + b"\x00" * 100 + _mp3_bytes(120)
    cut = podcasts._mp3_chunk(data, 60)
    assert cut is not None
    chunk, duration, consumed = cut
    assert 59 < duration <= 60
    assert chunk[:2] == b"\xff\xfb"
    assert consumed > len(chunk)  # ID3/junk counted as consumed


def test_mp3_chunk_rejects_non_mp3():
    assert podcasts._mp3_chunk(b"\x00" * 10000, 60) is None


def test_transcribe_long_episode_in_parts_with_offsets():
    audio = _mp3_bytes(3700)  # ~62 min at 128kbps
    calls = []

    def fake_fetch(url, byte_range=None, **kwargs):
        start, end = byte_range
        return {"content": audio[start:end + 1],
                "range_honored": True,
                "total_bytes": len(audio), "status": 206}

    def fake_chunk(chunk, mime):
        calls.append(len(chunk))
        return [{"start": 1.0, "end": 2.0, "text": "hello"},
                {"start": 3.0, "end": 4.0, "text": "world"}]

    progress = []
    segments = podcasts.transcribe_with_gemini_free(
        "https://example.com/ep.mp3", key="test-key",
        fetcher=fake_fetch, chunk_transcriber=fake_chunk,
        progress=progress.append, sleep=lambda s: None)
    assert len(calls) >= 8  # FP182k: 62 min in 7-min parts
    starts = [s["start"] for s in segments]
    assert starts[0] == 1.0
    # later parts are offset by the earlier parts' durations
    assert max(starts) > 3300
    assert progress and "part 1" in progress[0]


def test_download_failure_is_staged_and_plain():
    def fake_fetch(url, byte_range=None, **kwargs):
        raise FeedCheckError(
            "The feed server returned HTTP 403 Forbidden. "
            "Check the address and try again.")

    try:
        podcasts.transcribe_with_gemini_free(
            "https://example.com/ep.mp3", key="test-key",
            fetcher=fake_fetch, sleep=lambda s: None)
        raise AssertionError("should have raised")
    except podcasts.TranscriptionError as exc:
        assert exc.stage == "download"
        assert exc.status == 403
        assert "403" in str(exc)
        assert "example.com" not in str(exc)


def test_range_ignored_oversize_refused_plainly():
    def fake_fetch(url, byte_range=None, **kwargs):
        return {"content": b"\xff\xfb" + b"\x00" * (
                    podcasts._CHUNK_FETCH_MAX - 2),
                "range_honored": False, "total_bytes": None,
                "status": 200}

    try:
        podcasts.transcribe_with_gemini_free(
            "https://example.com/ep.mp3", key="test-key",
            fetcher=fake_fetch, sleep=lambda s: None)
        raise AssertionError("should have raised")
    except podcasts.TranscriptionError as exc:
        assert exc.stage == "download"
        assert "too large" in str(exc)


def test_detect_windows_long_transcript():
    segments = [{"start": float(i * 10), "end": float(i * 10 + 9),
                 "text": "word " * 40} for i in range(600)]
    calls = []

    def fake_llm(system, user):
        calls.append(user)
        return '{"spans": []}'

    spans = podcasts.detect_ads_with_model(
        segments, "Show", "Episode", llm=fake_llm)
    assert spans == []
    assert len(calls) >= 2  # not truncated to the first window


class _FakeStore:
    def __init__(self):
        self.record = None

    def processing_get(self, key):
        return self.record

    def processing_set(self, key, episode=None, status=None,
                       error="", **kwargs):
        self.record = {"status": status, "error": error,
                       "spans": [], "transcript": [],
                       "summary": ""}


def _client(monkeypatch):
    monkeypatch.setenv("KAIVOR_READING_PIN", "test-pin-1234")
    monkeypatch.setenv("KAIVOR_SESSION_SECRET", "test-secret-" + "x" * 40)
    monkeypatch.setenv("KAIVOR_CRON_TOKEN", "test-cron-token")
    store = _FakeStore()
    monkeypatch.setattr(main, "podcast_store_or_none", lambda: store)
    monkeypatch.setattr(main, "_run_podcast_pipeline",
                        lambda episode: None)
    main._podcast_processing_keys.clear()
    return main.app.test_client(), store


def test_cron_token_can_process_and_poll(monkeypatch):
    client, _store = _client(monkeypatch)
    headers = {"Authorization": "Bearer test-cron-token"}
    episode = {"key": "abc123", "audio_url": "https://x/ep.mp3",
               "title": "Episode"}
    resp = client.post("/api/podcasts/process",
                       json={"episode": episode}, headers=headers)
    assert resp.status_code == 200
    resp = client.get("/api/podcasts/processing?key=abc123",
                      headers=headers)
    assert resp.status_code == 200


def test_unauthenticated_process_and_poll_are_401(monkeypatch):
    client, _store = _client(monkeypatch)
    episode = {"key": "abc123", "audio_url": "https://x/ep.mp3"}
    assert client.post("/api/podcasts/process",
                       json={"episode": episode}).status_code == 401
    assert client.get(
        "/api/podcasts/processing?key=abc123").status_code == 401


def test_cron_token_still_cannot_reach_free_key(monkeypatch):
    client, _store = _client(monkeypatch)
    headers = {"Authorization": "Bearer test-cron-token"}
    assert client.put("/api/podcasts/free-key", json={},
                      headers=headers).status_code == 401
    assert client.delete("/api/podcasts/free-key",
                         headers=headers).status_code == 401
    assert client.post("/api/podcasts/free-key/test", json={},
                       headers=headers).status_code == 401
    assert client.post("/api/podcasts/subscribe", json={},
                       headers=headers).status_code == 401


def test_toast_cannot_cover_player_controls():
    assert "bottom:92px" not in TEMPLATE
    assert "max-width:min(92vw,420px)" in TEMPLATE


def test_source_and_sw_version():
    assert '"api_podcasts_process")' in MAIN
    assert "fp182m-v1" in SW
