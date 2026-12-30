"""FP184-188 Encore Podcasts packs."""
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
HTML = (ROOT / "templates/genretube.html").read_text()
MAIN = (ROOT / "main.py").read_text()
STORE = (ROOT / "podcast_store.py").read_text()


def test_fp184_player_pack():
    for marker in ("podMini", "podNP", "spanbar", "podTintFromArtwork",
                   "podLoadChapters", "exact ad-mapped copy"):
        assert marker in HTML, marker


def test_fp185_library_pack():
    for marker in ("podgrid", "Continue listening", "data-pod-view",
                   "data-pod-filter", "folderchip", "podbadge",
                   "unplayed_by_show", "ad_ready_keys"):
        assert marker in HTML or marker in STORE, marker


def test_fp186_auto_prepare_free_only():
    assert "auto_prepare" in STORE
    assert "BOOLEAN NOT NULL DEFAULT FALSE" in STORE
    assert "/api/cron/podcasts-auto-prepare" in MAIN
    assert "free_only" in MAIN
    assert 'paid_key = "" if free_only' in MAIN
    assert "len(started) >= 3" in MAIN
    assert "api_podcasts_auto_prepare" in MAIN
    assert "free key only" in HTML


def test_fp187_comfort_pack():
    for marker in ("silence_trim", "voice_boost", "show_speeds",
                   "podCar", "podSetupComfort", "podSilenceTick"):
        assert marker in HTML or marker in STORE, marker
    from podcast_store import clean_settings
    s = clean_settings({"silence_trim": True,
                        "show_speeds": {"Show": 9, "Bad": "x"}})
    assert s["silence_trim"] is True
    assert s["voice_boost"] is False
    assert s["show_speeds"] == {"Show": 3.0}


def test_fp188_transcript_pack():
    for marker in ("podline", "adline", "wasn't an advert",
                   "karaoke"):
        assert marker in HTML, marker


def test_sw_bumped():
    sw = (ROOT / "static/service-worker.js").read_text()
    assert "fp230-v1" in sw
