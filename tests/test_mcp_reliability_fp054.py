import asyncio
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from core.agents.postgres_store import PostgresAgentTaskStore
from core.integrations.mcp_security import MCPRequestGuard
from tests.postgres_test_safety import validate_test_database_environment


def _run_asgi(app, path):
    sent = []
    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}
    async def send(message):
        sent.append(message)
    asyncio.run(app({"type": "http", "method": "GET", "path": path, "headers": [], "client": ("test", 1)}, receive, send))
    return sent


def test_liveness_does_not_depend_on_database():
    async def unavailable(*args):
        raise AssertionError("health endpoint must not call downstream app")
    guard = MCPRequestGuard(unavailable, health_check=lambda: False)
    response = _run_asgi(guard, "/livez")
    assert response[0]["status"] == 200
    assert b'"alive"' in response[1]["body"]


def test_readiness_returns_503_when_database_check_fails():
    async def unavailable(*args):
        raise AssertionError("health endpoint must not call downstream app")
    def broken_check():
        raise ConnectionError("database unavailable")
    guard = MCPRequestGuard(unavailable, health_check=broken_check)
    response = _run_asgi(guard, "/readyz")
    assert response[0]["status"] == 503
    assert b'"not_ready"' in response[1]["body"]


def test_healthz_is_readiness_alias():
    async def unavailable(*args):
        raise AssertionError("health endpoint must not call downstream app")
    guard = MCPRequestGuard(unavailable, health_check=lambda: True)
    response = _run_asgi(guard, "/healthz")
    assert response[0]["status"] == 200
    assert b'"ready":true' in response[1]["body"]


def test_postgres_task_store_round_trip_and_conditional_concurrency():
    database_url = os.getenv("KAIVOR_TEST_POSTGRES_URL", "").strip()
    if not database_url:
        pytest.skip("Set up a dedicated PostgreSQL test project and its FP056 safety variables to run real integration tests.")
    test_config = validate_test_database_environment()
    store = PostgresAgentTaskStore(test_config["test_url"])
    task_id = str(uuid4())
    now = datetime.now(timezone.utc).isoformat()
    task = {
        "task_id": task_id,
        "assigned_to": "kaivor_ai",
        "task_type": "research",
        "created_at": now,
        "created_by": "fp054_test",
        "objective": "FP054 isolated integration test",
    }
    try:
        assert store.health_check() is True
        store.create(task, "pending")
        record = store.get(task_id)
        assert record is not None
        assert record["task"] == task
        assert record["status"] == "pending"

        def transition(target):
            try:
                store.update(task_id, target, updated_at=datetime.now(timezone.utc).isoformat(), expected_status="pending")
                return "updated"
            except ValueError:
                return "conflict"

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(transition, ("running", "failed")))
        assert sorted(outcomes) == ["conflict", "updated"]
        assert store.get(task_id)["status"] in {"running", "failed"}
    finally:
        # Cleanup uses a separate credential intended only for an isolated test DB.
        # The production runtime role intentionally has no DELETE permission.
        cleanup_store = PostgresAgentTaskStore(test_config["cleanup_url"])
        with cleanup_store._connection() as conn:
            conn.execute("DELETE FROM public.agent_tasks WHERE task_id=%s", (task_id,))
