"""Offline regression tests for the FP059 repeatable PostgreSQL migration."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "migrations/mcp/001_agent_tasks.sql"
VERIFY = ROOT / "migrations/mcp/VERIFY_AGENT_TASKS_FP059.sql"


def _sql(path):
    return "\\n".join(line for line in path.read_text(encoding="utf-8").lower().splitlines() if not line.lstrip().startswith("--"))


def test_fp059_prerequisite_check_precedes_all_schema_changes():
    sql = _sql(MIGRATION)
    role_check = sql.index("if not exists (select 1 from pg_roles where rolname = 'kaivor_mcp')")
    first_create = sql.index("create table if not exists public.agent_tasks")
    assert role_check < first_create


def test_fp059_migration_enables_rls_and_installs_expected_policy():
    sql = _sql(MIGRATION)
    assert "alter table public.agent_tasks enable row level security" in sql
    assert "drop policy if exists kaivor_mcp_task_access" in sql
    assert "create policy kaivor_mcp_task_access" in sql
    assert "for all" in sql
    assert "to kaivor_mcp" in sql
    assert "using (true)" in sql
    assert "with check (true)" in sql


def test_fp059_migration_fails_closed_if_runtime_role_is_missing():
    sql = _sql(MIGRATION)
    assert "if not exists (select 1 from pg_roles where rolname = 'kaivor_mcp')" in sql
    assert "raise exception" in sql


def test_fp059_runtime_grants_are_least_privilege():
    sql = _sql(MIGRATION)
    assert "revoke all on table public.agent_tasks from kaivor_mcp" in sql
    assert "revoke create on schema public from kaivor_mcp" in sql
    assert "grant usage on schema public to kaivor_mcp" in sql
    assert "grant select, insert, update on table public.agent_tasks to kaivor_mcp" in sql
    assert "grant all" not in sql
    assert "grant delete" not in sql
    assert "grant truncate" not in sql


def test_fp059_migration_is_non_destructive_and_rerunnable():
    sql = _sql(MIGRATION)
    assert "create table if not exists public.agent_tasks" in sql
    assert "create index if not exists" in sql
    assert "drop table " not in sql
    assert "truncate table" not in sql
    assert "delete from" not in sql


def test_fp059_verification_checks_rls_policy_and_privilege_boundaries():
    sql = _sql(VERIFY)
    for expected in (
        "relrowsecurity", "expected_runtime_policy_exists", "pg_policies",
        "schema_create", "can_select", "can_insert", "can_update",
        "can_delete", "can_truncate", "can_references", "can_trigger",
        "reading_books", "inherited_role", "current_setting('ssl')", "pg_stat_ssl", "this_connection_uses_tls",
    ):
        assert expected in sql
