KAIVOR FP055 — DATABASE AND GATEWAY SECURITY CORRECTIONS
========================================================

Scope
-----
- Reject PostgreSQL sslmode=disable, allow and prefer; enforce secure TLS modes.
- Reject duplicate sslmode query parameters to avoid ambiguous connection policy.
- Separate authenticated request quota from unauthenticated abuse quota.
- Invalid/missing bearer requests cannot consume the authenticated request quota.
- Preserve service-wide accounting without trusting client IP or forwarded headers.
- Require a dedicated kaivor_mcp database role and grant only SELECT, INSERT,
  UPDATE on public.agent_tasks. DELETE is intentionally not granted.
- Add regression tests for TLS and rate-limit isolation.
- Move optional integration-test cleanup to a separate test-only credential.

Install (Termux)
----------------
1. Stop the MCP server with CTRL+C in its own Termux session.
2. Inspect and extract the bundle:
   cd ~/Kaivor
   unzip -l ~/storage/downloads/FP055.zip
   unzip -oq ~/storage/downloads/FP055.zip -d ~/Kaivor
3. Compile:
   python -m py_compile core/agents/postgres_store.py core/integrations/mcp_security.py core/integrations/mcp_gateway.py run_mcp.py
4. Run the complete relevant regression suite:
   python -m pytest -q tests/test_mcp_security_fp055.py tests/test_mcp_reliability_fp054.py tests/test_mcp_security_fp052.py tests/test_mcp_gateway_fp051.py tests/test_mcp_gateway_fp050.py tests/test_agents_fp049.py

Database role and migration
---------------------------
The SQL migration is NOT applied automatically. Review it before use.
Create a dedicated PostgreSQL login role named kaivor_mcp through the provider's
secure role-management workflow, set its password securely, and use its private
connection URI for KAIVOR_AGENT_DATABASE_URL. Do not put credentials in source,
ZIP files, chat, or shell history.

After backup and explicit approval, apply migrations/mcp/001_agent_tasks.sql.
It revokes broad table grants and grants only SELECT, INSERT and UPDATE to
kaivor_mcp. It intentionally does not grant DELETE. The migration fails closed
if the role does not exist. It does not create a password or alter other roles.

Run migrations/mcp/VERIFY_AGENT_TASKS_FP055.sql while connected as kaivor_mcp.
Expected: table_exists/schema_usage/can_select/can_insert/can_update true;
can_delete false. The verification script is read-only.

PostgreSQL integration test
---------------------------
Use a dedicated, disposable test database only. Apply the reviewed schema to
that test database first. Set KAIVOR_TEST_POSTGRES_URL to a test credential with
SELECT/INSERT/UPDATE. For cleanup, set KAIVOR_TEST_POSTGRES_CLEANUP_URL to a
separate test-only credential that has DELETE on the test table. Never use the
production runtime role or production database for this cleanup credential.

Example (do not paste real credentials into chat):
  export KAIVOR_TEST_POSTGRES_URL='postgresql://...'
  export KAIVOR_TEST_POSTGRES_CLEANUP_URL='postgresql://...'
  python -m pytest -q tests/test_mcp_reliability_fp054.py -k postgres_task_store

The test leaves its uniquely identified row in place if no cleanup URL is set.
Unset both variables after testing. Do not point either variable at production.

Rate limiting
-------------
KAIVOR_MCP_RATE_LIMIT_PER_MINUTE controls the authenticated service-wide quota
(default 60). KAIVOR_MCP_UNAUTHENTICATED_RATE_LIMIT_PER_MINUTE controls the
separate invalid/missing-credential abuse quota (default 120). These counters
are in-process and per instance; they are not distributed across replicas.
Run one worker per instance as currently configured. Use an upstream WAF or
shared rate-limit service if horizontally scaling.

Safety boundary
---------------
No migration is applied by installation. No production database is contacted.
No public deployment is performed. Local tests do not prove provider-specific
role configuration, TLS certificate validation, backups, restore, or networking.
