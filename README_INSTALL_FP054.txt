KAIVOR FP054 — POSTGRESQL RELIABILITY AND HEALTH CHECKS
======================================================

Scope
-----
- Adds a database SELECT 1 health check to PostgresAgentTaskStore.
- Adds unauthenticated /livez (process liveness) and /readyz (dependency readiness).
- Keeps /healthz as a readiness alias for the existing Render healthCheckPath.
- Readiness returns 503 when the configured PostgreSQL health check fails.
- Adds deterministic ASGI health tests and an opt-in real PostgreSQL integration test.
- Adds a read-only SQL verification script for schema and effective table privileges.

No database migration is applied by this bundle. No existing SQLite data is migrated.
No startup-time schema mutation is introduced.

Install (Termux)
----------------
1. Stop the MCP server with CTRL+C in its own Termux session.
2. Extract this ZIP into ~/Kaivor, preserving the included paths:
   cd ~/Kaivor
   unzip -oq ~/storage/downloads/FP054.zip -d ~/Kaivor
3. Compile:
   python -m py_compile core/agents/postgres_store.py core/integrations/mcp_security.py core/integrations/mcp_gateway.py run_mcp.py
4. Run regression and FP054 tests:
   python -m pytest -q tests/test_mcp_reliability_fp054.py tests/test_mcp_security_fp052.py tests/test_mcp_gateway_fp051.py tests/test_mcp_gateway_fp050.py tests/test_agents_fp049.py

The PostgreSQL integration test is skipped unless KAIVOR_TEST_POSTGRES_URL is set.
Only set that variable to a dedicated test database where the FP052 agent_tasks
migration has already been applied. Never point this test at production data.

To run the real integration test against a dedicated test database:
   export KAIVOR_TEST_POSTGRES_URL='postgresql://...'
   python -m pytest -q tests/test_mcp_reliability_fp054.py -k postgres_task_store

Database verification
---------------------
Run migrations/mcp/VERIFY_AGENT_TASKS_FP054.sql in the database console while
connected as the exact role used by the MCP service. It is read-only. Confirm
SELECT, INSERT, UPDATE and DELETE are true and that the expected columns/indexes
are present. Do not grant broader privileges to anon/authenticated roles.

Health endpoints
----------------
/livez  -> process liveness only; does not query PostgreSQL.
/readyz -> dependency readiness; runs SELECT 1 when PostgreSQL is configured.
/healthz -> readiness alias retained for Render compatibility.

Important limits
----------------
- The real PostgreSQL concurrency test still needs to be run against a dedicated
  PostgreSQL/Supabase test database; local tests cannot prove hosted DB behaviour.
- This does not validate Render proxy networking, secrets, TLS certificates,
  backups, restore procedures, or production role grants.
- Do not apply a migration or deploy publicly as part of this milestone.
