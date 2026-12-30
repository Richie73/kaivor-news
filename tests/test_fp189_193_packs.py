"""FP189-193: discovery, smart queue, downloads, stats, chapters."""
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
MAIN = (ROOT / "main.py").read_text()
STORE = (ROOT / "podcast_store.py").read_text()
LIB = (ROOT / "podcasts.py").read_text()
TPL = (ROOT / "templates/genretube.html").read_text()
SW = (ROOT / "static/service-worker.js").read_text()


def test_sw_bumped():
    assert "fp229-v1" in SW


def test_discovery_pack():
    assert "/api/podcasts/discover" in MAIN
    assert "check_mutation_access" in MAIN.split(
        "def api_podcasts_discover")[1][:600]
    assert "New episodes" in TPL and "Find a guest" in TPL
    assert "For you" in TPL  # FP228 replaced You-might-like
    assert "history is still thin" in TPL  # honest recs labelling


def test_smart_queue_pack():
    assert 'position="next"' in MAIN
    assert "MIN(sort_order)" in STORE  # play-next goes to front
    assert "autoplay_next" in STORE and "podSetAutoplay" in TPL
    assert "Ready for today" in TPL
    assert "processing_ready_recent" in STORE


def test_downloads_pack():
    for needle in ("wifi_only_downloads", "auto_delete_played",
                   "keep_latest_n"):
        assert needle in STORE and needle in TPL
    assert "Delete all offline copies" in TPL
    assert "subscriptions and history stay" in TPL
    assert "pod_dl_meta" in TPL  # per-show storage totals


def test_stats_pack():
    assert "podcast_skip_events" in STORE
    assert "podcast_listening" in STORE
    assert "/api/podcasts/skip-event" in MAIN
    assert "api_podcasts_skip_event" in MAIN  # guarded mutation
    assert "Counting since" in TPL and "27 Dec 2026" in STORE
    assert "segments skipped" in TPL


def test_chapters_clips_pack():
    assert "generate_chapters" in LIB and "parse_chapters" in LIB
    assert "/api/podcasts/chapters" in MAIN
    assert "api_podcasts_chapters" in MAIN  # guarded mutation
    assert "Share this moment" in TPL
    assert "PIN needed" in TPL
    assert "Export bookmarks" in TPL
    assert "encore-bookmarks.md" in TPL


def test_parse_chapters_validation():
    import sys
    sys.path.insert(0, str(ROOT))
    import podcasts as lib
    good = lib.parse_chapters(
        '{"chapters":[{"start_seconds":0,"title":"Intro"},'
        '{"start_seconds":300,"title":"Topic"},'
        '{"start_seconds":900,"title":"Wrap"}]}', max_seconds=1000)
    assert [c["start"] for c in good] == [0, 300, 900]
    # non-monotonic / out-of-range / too few are dropped honestly
    assert lib.parse_chapters(
        '{"chapters":[{"start_seconds":500,"title":"A"},'
        '{"start_seconds":100,"title":"B"}]}') == []
    assert lib.parse_chapters("no json here") == []
    assert lib.parse_chapters(
        '{"chapters":[{"start_seconds":0,"title":"Only"}]}') == []


def test_settings_cleaning():
    import sys
    sys.path.insert(0, str(ROOT))
    from podcast_store import clean_settings
    s = clean_settings({"keep_latest_n": 7, "autoplay_next": False,
                        "wifi_only_downloads": True})
    assert s["keep_latest_n"] == 0  # only offered values stick
    assert s["autoplay_next"] is False
    assert s["wifi_only_downloads"] is True
    assert clean_settings({})["autoplay_next"] is True


def test_grid_density_unchanged():
    # Richie approved the 3-across grid 27 Dec; do not change it.
    assert "grid-template-columns:repeat(3,1fr)" in TPL
