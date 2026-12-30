"""FP222-226: mark played/archive packs (30 Dec 2026).

Played/unplayed + archive/restore on rows and detail, archived
view per show, auto-archive on finish (default off), bulk older/
archive-played/multi-select, hide-played + archived-hidden
filters with honest counts, swipe with Undo. Server persisted in
podcast_episode_state.archived; nothing is ever deleted.
"""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _store():
    from podcast_store import PodcastStore
    store = PodcastStore.__new__(PodcastStore)
    store.database_url = ""
    store.ensure_tables = lambda: True
    return store


class _Conn:
    def __init__(self):
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=()):
        self.calls.append((sql, params))
        return self


def test_clean_settings_auto_archive_default_off():
    from podcast_store import clean_settings
    assert clean_settings({})["auto_archive_played"] is False
    assert clean_settings(
        {"auto_archive_played": True})["auto_archive_played"] is True


def test_set_episode_flags_bulk_and_queue_drop():
    store = _store()
    conn = _Conn()
    store._connection = lambda: conn
    eps = [{"key": "a", "title": "A"}, {"key": "b", "title": "B"},
           {"key": "a", "title": "dup"}, {"no": "key"}, "junk"]
    assert store.set_episode_flags(eps, played=True,
                                   archived=True) == 2
    upserts = [c for c in conn.calls if "INSERT INTO" in c[0]]
    assert len(upserts) == 2
    # position preserved: upsert never touches position_seconds
    assert "position_seconds=EXCLUDED" not in upserts[0][0]
    assert "COALESCE(%s" in upserts[0][0]
    deletes = [c for c in conn.calls if "podcast_queue" in c[0]]
    assert len(deletes) == 1
    assert set(deletes[0][1][0]) == {"a", "b"}
    # restore/unplay does not touch the queue
    conn.calls.clear()
    assert store.set_episode_flags(eps[:1], played=False,
                                   archived=False) == 1
    assert not [c for c in conn.calls if "DELETE" in c[0]]
    # nothing to change / no episodes
    assert store.set_episode_flags(eps) == 0
    assert store.set_episode_flags([], played=True) == 0


def test_state_excludes_archived_from_queue_and_unplayed():
    store = _store()
    store.episode_states = lambda keys=None: [
        {"key": "a", "position": 500, "played": False,
         "archived": True,
         "episode": {"key": "a", "show_title": "Show"}},
        {"key": "b", "position": 500, "played": False,
         "archived": False,
         "episode": {"key": "b", "show_title": "Show"}},
        {"key": "c", "position": 0, "played": True,
         "archived": False,
         "episode": {"key": "c", "show_title": "Show"}},
    ]
    store.queue_list = lambda: [
        {"key": "a", "show_title": "Show"},
        {"key": "d", "show_title": "Show"}]
    store.processing_ready_keys = lambda: []
    store.processing_ready_recent = lambda: []
    store.stats = lambda: {}
    store.list_subscriptions = lambda: []
    store.bookmark_list = lambda: []
    store.settings = lambda: {}
    state = store.state()
    assert [e["key"] for e in state["queue"]] == ["d"]
    # b (started) + d (queued); archived a and played c excluded
    assert state["unplayed_by_show"] == {"Show": 2}


def test_wiring_template_main_sw():
    tpl = (ROOT / "templates/genretube.html").read_text()
    for needle in ("data-pod-mark-played", "data-pod-archive",
                   "data-pod-bulk-older",
                   "data-pod-bulk-archive-played",
                   "data-pod-select-mode", "data-pod-sel-archive",
                   "data-pod-ephideplayed", "data-pod-eparchived",
                   "data-pod-swipe", "podUndoToast",
                   "podSetAutoArchive", "✓ Played",
                   "(showing archived)", "podEpArchivedView"):
        assert needle in tpl, needle
    assert "{#" not in tpl
    # resume + Cut ads preserved
    assert "podResumeApplied" in tpl
    main = (ROOT / "main.py").read_text()
    assert '"/api/podcasts/episode-flags"' in main
    assert '"api_podcasts_episode_flags"' in main  # PIN-gated
    assert 'ep["archived"] = bool(st.get("archived"))' in main
    store = (ROOT / "podcast_store.py").read_text()
    assert "ADD COLUMN IF NOT EXISTS archived" in store
    assert "auto_archive_played" in store
    sw = (ROOT / "static/service-worker.js").read_text()
    assert "fp229-v1" in sw
