"""FP180: schema DDL once per process, deadlock retry, friendly errors."""
import pathlib, sys, threading
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import db_ensure
from db_ensure import ensure_once, with_deadlock_retry, is_deadlock

ROOT = pathlib.Path(__file__).resolve().parents[1]

def setup_function():
    db_ensure.reset_for_tests()

def test_ensure_once_concurrent_runs_fn_once():
    calls = []
    def fn():
        calls.append(1)
    threads = [threading.Thread(target=lambda: ensure_once("k", fn))
               for _ in range(20)]
    [t.start() for t in threads]; [t.join() for t in threads]
    assert len(calls) == 1

def test_ensure_once_failure_not_cached():
    attempts = []
    def flaky():
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("boom")
    try:
        ensure_once("k2", flaky)
    except RuntimeError:
        pass
    ensure_once("k2", flaky)
    ensure_once("k2", flaky)
    assert len(attempts) == 2

class Deadlock(Exception):
    sqlstate = "40P01"

def test_deadlock_retry_recovers():
    n = []
    def fn():
        n.append(1)
        if len(n) < 3:
            raise Deadlock("deadlock detected DETAIL: Process 1")
        return "ok"
    assert with_deadlock_retry(fn, sleep=lambda s: None) == "ok"
    assert len(n) == 3

def test_non_deadlock_not_retried():
    n = []
    def fn():
        n.append(1); raise ValueError("nope")
    try:
        with_deadlock_retry(fn, sleep=lambda s: None)
    except ValueError:
        pass
    assert len(n) == 1

def test_is_deadlock_by_message():
    assert is_deadlock(Exception("deadlock detected"))
    assert not is_deadlock(Exception("syntax error"))

STORES = ["price_history_store.py","parcels_store.py","prompts_store.py",
 "todoist_sync_store.py","hardcover_store.py","health_store.py",
 "push_store.py","cis_store.py","gig_prices_store.py","hub_tools_store.py",
 "fp163_store.py","fp170_store.py","investing_store.py","genretube_store.py"]

def test_all_stores_ensure_once_with_advisory_lock():
    for name in STORES:
        src = (ROOT / name).read_text()
        assert "ensure_once(" in src, name
        assert "advisory_lock_sql(" in src, name

def test_no_raw_db_error_leak_in_ui_surfaces():
    for name in ["main.py", "reading_web.py"]:
        src = (ROOT / name).read_text()
        assert "unavailable: {exc}" not in src, name
    assert "Price history unavailable just now." in (ROOT / "main.py").read_text()

def test_sw_version():
    assert "fp182g-v1" in (ROOT / "static/service-worker.js").read_text()
