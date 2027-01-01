import pathlib, sys
ROOT = pathlib.Path(__file__).resolve().parents[1]
T = (ROOT/'templates/genretube.html').read_text()
S = (ROOT/'podcast_store.py').read_text()
M = (ROOT/'main.py').read_text()

def test_pending_queue_and_flush():
    assert "pod_pending_position" in T
    assert "function podFlushPending()" in T
    assert "window.addEventListener('online'" in T
    assert "if(d&&d.saved)podPendingClear" in T
    assert "pend.position>podNow.position+5" in T

def test_interval_saver_independent_of_timeupdate():
    assert "setInterval(()=>{" in T and "},15000);" in T
    assert "function podCheckSpans()" in T
    assert "podCheckSpans();podSavePosition();podBarSave();podDiaryFlush();" in T

def test_diary_mark_only_on_success():
    assert ".then(()=>{podListenedMark=Math.max(podListenedMark,at)})" in T
    assert "min(18000.0" in S

def test_endpoint_reports_saved():
    assert '"saved": bool(saved)' in M
    assert "episode-state save rejected" in M

def _store(existing):
    sys.path.insert(0, str(ROOT))
    import podcast_store
    class Fake(podcast_store.PodcastStore):
        def __init__(self):
            self.saved=None; self.existing=existing
        def ensure_tables(self): pass
        def episode_states(self, keys=None):
            return {keys[0]: {"position": self.existing, "played": False, "archived": False}}
        def settings(self): return {}
        def _connection(self):
            st=self
            class Conn:
                def __enter__(self): return self
                def __exit__(self,*a): return False
                def execute(self, sql, params):
                    if sql.startswith("SELECT payload"):
                        class R:
                            def fetchone(self): return None
                        return R()
                    st.saved=params
            return Conn()
    return Fake()

EP={"key":"k506","title":"#506","duration":13681}

def test_stale_backward_save_rejected_seek_lands():
    st=_store(5400.0)
    assert st.save_episode_state(EP, 16, bound=True) is False
    assert st.saved is None
    st=_store(5400.0)
    assert st.save_episode_state(EP, 16, bound=True, reset=True) is True
    # small rewind/replay within 15 min still lands
    st=_store(702.0)
    assert st.save_episode_state(EP, 300, bound=True) is True

def test_bound_forward_jump_still_lands():
    st=_store(16.0)
    assert st.save_episode_state(EP, 5400, bound=True) is True

def test_sw_and_no_jinja_trap():
    assert "fp283-v1" in (ROOT/'static/service-worker.js').read_text()
    assert "{#" not in T
