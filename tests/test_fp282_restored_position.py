import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
T = (ROOT / 'templates/genretube.html').read_text()
S = (ROOT / 'podcast_store.py').read_text()
M = (ROOT / 'main.py').read_text()


def test_restored_np_shows_saved_place_not_zero():
    # FP282: waveform/time/left use the saved place when restored
    assert "const _pos=podRestored?((podNow&&podNow.position)||0)" in T
    assert "frac=dur>0?_pos/dur:0" in T
    assert 'value="${_pos}"' in T
    assert "${podFmt(_pos)}" in T
    assert "podFmt(Math.max(0,dur-_pos))" in T


def test_restored_nudge_and_seek_move_saved_place():
    assert "const nudge=delta=>{if(podRestored&&podNow){" in T
    assert "podNow.position=Math.max(0,parseFloat(seek.value)||0)" in T


def test_bound_save_attestation():
    assert "bound:true" in T
    assert "bound=bool(data.get(\"bound\"))" in M
    assert "not reset and not bound and pos > 900" in S
    # duration guard still applies to bound saves
    assert "if dur and pos > dur + 60:" in S


def test_resume_toast_from_five_seconds():
    assert "if(resume>5)toast('Resumed at '" in T


def test_guard_behaviour_bound_vs_unbound():
    sys.path.insert(0, str(ROOT))
    import podcast_store

    class FakeStore(podcast_store.PodcastStore):
        def __init__(self, existing=16.0):
            self.saved = None
            self.existing = existing

        def ensure_tables(self):
            pass

        def episode_states(self, keys=None):
            return {keys[0]: {"position": self.existing,
                              "played": False, "archived": False}}

        def settings(self):
            return {}

        def _connection(self):
            store = self

            class Conn:
                def __enter__(self):
                    return self

                def __exit__(self, *a):
                    return False

                def execute(self, sql, params):
                    store.saved = params

            return Conn()

    ep = {"key": "k506", "title": "#506", "duration": 13681}
    # unbound jump >15 min past saved place: still rejected (FP257)
    st = FakeStore()
    assert st.save_episode_state(ep, 11917) is False
    assert st.saved is None
    # bound save (loaded-episode verified): genuine place lands
    st = FakeStore()
    assert st.save_episode_state(ep, 11917, bound=True) is True
    assert st.saved is not None
    # bound save beyond duration: still rejected
    st = FakeStore()
    assert st.save_episode_state(ep, 99999, bound=True) is False
    # zero-wipe guard still applies over a real place (>30s)
    st = FakeStore(existing=5000.0)
    assert st.save_episode_state(ep, 0, bound=True) is False


def test_sw_and_no_jinja_trap():
    assert "fp282-v1" in (ROOT / 'static/service-worker.js').read_text()
    assert "{#" not in T
