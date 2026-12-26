"""FP182o: pin playback to the transcribed stitched copy.

Richie heard a McDonald's advert at the very start of S09E04
(26 Dec 2026) that was not in the transcript at all: Megaphone
dynamic insertion stitches a different file per request (same
enclosure returned 567,433,464 and 568,398,112 bytes minutes
apart). Transcription range fetches and playback now pin to the
one resolved copy, adopted only on a byte-size match.
"""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import podcasts  # noqa: E402

MAIN = (ROOT / "main.py").read_text()
SW = (ROOT / "static/service-worker.js").read_text()
TEMPLATE = (ROOT / "templates/genretube.html").read_text()


def _mp3_bytes(seconds):
    frame_len = 144 * 128000 // 44100
    frame = bytes([0xFF, 0xFB, 0x90, 0x00]) + b"\x00" * (frame_len - 4)
    return frame * (int(seconds / (1152 / 44100)) + 1)


def test_resolve_audio_copy_returns_pinned_url_and_size():
    def fake_fetch(url, byte_range=None, **kwargs):
        assert byte_range == (0, 0)
        return {"content": b"\xff", "range_honored": True,
                "total_bytes": 567433464, "status": 206,
                "final_url": "https://cdn.example/ep.mp3?sig=x"}
    out = podcasts.resolve_audio_copy(
        "https://example.com/ep.mp3", fetcher=fake_fetch)
    assert out == {"playback_url": "https://cdn.example/ep.mp3?sig=x",
                   "copy_bytes": 567433464}


def test_resolve_audio_copy_failure_is_empty_not_fatal():
    def fake_fetch(url, **kwargs):
        raise RuntimeError("nope")
    assert podcasts.resolve_audio_copy(
        "https://example.com/ep.mp3", fetcher=fake_fetch) == {}


def test_transcription_pins_later_fetches_to_resolved_copy():
    audio = _mp3_bytes(1000)
    urls = []

    def fake_fetch(url, byte_range=None, **kwargs):
        urls.append(url)
        start, end = byte_range
        return {"content": audio[start:end + 1],
                "range_honored": True,
                "total_bytes": len(audio), "status": 206,
                "final_url": "https://cdn.example/pinned.mp3"}

    def fake_chunk(chunk, mime):
        return [{"start": 1.0, "end": 2.0, "text": "hello"}]

    copy_out = {}
    podcasts.transcribe_with_gemini_free(
        "https://example.com/ep.mp3", key="test-key",
        fetcher=fake_fetch, chunk_transcriber=fake_chunk,
        sleep=lambda s: None, copy_out=copy_out)
    assert urls[0] == "https://example.com/ep.mp3"
    assert len(urls) > 1
    assert all(u == "https://cdn.example/pinned.mp3"
               for u in urls[1:])
    assert copy_out == {
        "playback_url": "https://cdn.example/pinned.mp3",
        "copy_bytes": len(audio)}


def test_wiring():
    assert "copy_out=copy_out" in MAIN
    assert "resolve_audio_copy" in MAIN
    assert "copy_bytes" in MAIN
    assert "playback_url" in TEMPLATE
    assert "fp182p-v1" in SW
