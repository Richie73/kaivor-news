"""Opt-in live PostgreSQL integration test for an isolated disposable project."""
from __future__ import annotations

import os
import uuid

import pytest

from tests.postgres_test_safety import validate_test_database_environment


_REQUIRED = (
    "KAIVOR_TEST_POSTGRES_URL",
    "KAIVOR_TEST_POSTGRES_CLEANUP_URL",
    "KAIVOR_TEST_POSTGRES_CONFIRM_ISOLATED",
)


def _config_or_skip():
    if not all(os.environ.get(key, "").strip() for key in _REQUIRED):
        pytest.skip("Dedicated disposable PostgreSQL test project is not configured.")
    try:
        return validate_test_database_environment()
    except ValueError as exc:
        pytest.fail(f"PostgreSQL safety preflight refused to run: {exc}")


def test_fp058_runtime_role_task_crud_and_isolation():
    config = _config_or_skip()
    psycopg = pytest.importorskip("psycopg", reason="Install requirements-postgres.txt")
    from core.agents.postgres_store import PostgresAgentTaskStore

    task_id = "fp058-" + str(uuid.uuid4())
    runtime_url = config["test_url"]
    cleanup_url = config["cleanup_url"]

    try:
        with psycopg.connect(runtime_url, connect_timeout=10, prepare_threshold=None) as conn:
            row = conn.execute(
                """SELECT current_user,
                          has_table_privilege(current_user, 'public.agent_tasks', 'SELECT'),
                          has_table_privilege(current_user, 'public.agent_tasks', 'INSERT'),
                          has_table_privilege(current_user, 'public.agent_tasks', 'UPDATE'),
                          has_table_privilege(current_user, 'public.agent_tasks', 'DELETE')"""
            ).fetchone()
            assert row[0] == "kaivor_mcp", "Connect using the dedicated kaivor_mcp runtime role."
            assert row[1:4] == (True, True, True), "Runtime role needs SELECT, INSERT and UPDATE."
            assert row[4] is False, "Runtime role must not have DELETE privilege."

            reading_tables = ("reading_books", "reading_lists", "reading_list_items",
                              "reading_notes", "reading_progress")
            for table in reading_tables:
                exists = conn.execute("SELECT to_regclass(%s)", (f"public.{table}",)).fetchone()[0]
                if exists is not None:
                    can_read = conn.execute(
                        "SELECT has_table_privilege(current_user, %s, 'SELECT')", (exists,)
                    ).fetchone()[0]
                    assert can_read is False, f"MCP runtime role unexpectedly reads {table}."

        store = PostgresAgentTaskStore(runtime_url)
        assert store.health_check() is True
        task = {
            "task_id": task_id,
            "assigned_to": "kaivor_ai",
            "task_type": "research",
            "objective": "FP058 isolated PostgreSQL integration check",
            "created_by": "fp058_test",
            "created_at": "2026-01-01T00:00:00+00:00",
            "permissions": {"read": True, "write": False,
                            "external_actions": False, "access_secrets": False},
            "metadata": {"test": "fp058", "disposable": True},
        }
        store.create(task, "pending")
        created = store.get(task_id)
        assert created is not None
        assert created["status"] == "pending"
        assert created["task"]["metadata"]["test"] == "fp058"

        store.update(task_id, "completed", result={"output": "database round-trip passed"},
                     updated_at="2026-01-01T00:01:00+00:00", expected_status="pending")
        updated = store.get(task_id)
        assert updated is not None
        assert updated["status"] == "completed"
        assert updated["result"]["output"] == "database round-trip passed"
        assert any(item["task_id"] == task_id for item in store.list(limit=200))
    finally:
        # Cleanup uses a separate privileged credential and only this unique ID.
        with psycopg.connect(cleanup_url, connect_timeout=10, prepare_threshold=None) as conn:
            conn.execute("DELETE FROM public.agent_tasks WHERE task_id = %s", (task_id,))
