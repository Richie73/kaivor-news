"""FP180: run create-on-first-use schema DDL once, safely.

Every Kaivor store used to run its CREATE TABLE IF NOT EXISTS /
ALTER TABLE ... ENABLE ROW LEVEL SECURITY block on *every* call.
ALTER TABLE takes an AccessExclusiveLock, so when the Hub fired a
burst of concurrent requests (one price-history fetch per tracked
item) the DDL transactions deadlocked each other and Postgres
killed most of them — Richie's 24 Dec 2026 screenshots.

ensure_once() runs the DDL block once per process per key under a
thread lock; concurrent callers wait, later callers skip it. A
failed attempt is not cached, so the next call retries. Callers
also take a Postgres advisory transaction lock inside the DDL
block (see advisory_lock_sql) so two Cloud Run instances racing
first use serialise instead of deadlocking.

with_deadlock_retry() retries a read/write once or twice when
Postgres reports a deadlock (40P01) or serialization failure
(40001), with a short backoff, then lets the caller degrade
gracefully with a friendly message.
"""
from __future__ import annotations

import threading
import time

_lock = threading.Lock()
_done = set()


def ensure_once(key, fn):
    """Run fn() once per process for key; thread-safe.

    Returns fn()'s result on the run that executes it, None when
    another caller already completed it. Exceptions propagate and
    are not remembered.
    """
    with _lock:
        if key in _done:
            return None
        result = fn()
        _done.add(key)
        return result


def reset_for_tests():
    with _lock:
        _done.clear()


def advisory_lock_sql(name):
    """SQL taking a transaction-scoped advisory lock for `name`.

    Run as the first statement inside a store's DDL transaction so
    concurrent first-use DDL across processes/instances queues
    instead of deadlocking on AccessExclusiveLock.
    """
    safe = "".join(c for c in str(name) if c.isalnum() or c in "_-")
    return f"SELECT pg_advisory_xact_lock(hashtext('kaivor-ensure-{safe}'))"


def is_deadlock(exc) -> bool:
    sqlstate = getattr(exc, "sqlstate", None) or getattr(
        getattr(exc, "diag", None), "sqlstate", None)
    if sqlstate in ("40P01", "40001"):
        return True
    text = str(exc).lower()
    return "deadlock detected" in text or "could not serialize" in text


def with_deadlock_retry(fn, attempts=3, backoff=0.15, sleep=time.sleep):
    """Call fn(), retrying deadlock/serialization failures."""
    last = None
    for attempt in range(max(1, attempts)):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001 - re-raised unless deadlock
            if not is_deadlock(exc) or attempt == attempts - 1:
                raise
            last = exc
            sleep(backoff * (attempt + 1))
    raise last  # pragma: no cover
