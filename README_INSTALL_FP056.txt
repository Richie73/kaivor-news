KAIVOR FP056 — ISOLATED POSTGRESQL TEST ENVIRONMENT
===================================================

PURPOSE
-------
FP056 makes real PostgreSQL integration tests opt-in and fail-closed. It
requires an explicitly confirmed dedicated test project and a separate
cleanup credential. It does not create a Supabase project, connect to any
remote service, apply migrations, or change production configuration.

IMPORTANT SAFETY RULES
----------------------
1. Create a NEW, disposable Supabase project for MCP testing. Do not use the
   existing Kaivor Reading project or any production project.
2. Keep the test project separate from production at the provider/project
   level. A different database role inside the same project is not enough.
3. Use a restricted runtime login for KAIVOR_TEST_POSTGRES_URL.
4. Use a different, test-only privileged login for
   KAIVOR_TEST_POSTGRES_CLEANUP_URL. It is used only to delete the unique test
   row created by the integration test.
5. Never put credentials in chat, source files, ZIPs, screenshots, or Git.
   Set environment variables locally in the Termux session only.
6. Do not set the confirmation variable until you have verified the project
   is dedicated and disposable.

INSTALL
-------
From Termux:

  cd ~/Kaivor
  unzip -l ~/storage/downloads/FP056.zip
  unzip -oq ~/storage/downloads/FP056.zip -d ~/Kaivor

COMPILE
-------
  python -m py_compile core/agents/postgres_store.py core/integrations/mcp_security.py core/integrations/mcp_gateway.py run_mcp.py tests/postgres_test_safety.py tests/test_mcp_postgres_fp056.py tests/test_mcp_reliability_fp054.py

OFFLINE / LOCAL TESTS
---------------------
  python -m pytest -q tests/test_mcp_postgres_fp056.py tests/test_mcp_reliability_fp054.py tests/test_mcp_security_fp055.py tests/test_mcp_security_fp052.py tests/test_mcp_gateway_fp051.py tests/test_mcp_gateway_fp050.py tests/test_agents_fp049.py

The real PostgreSQL test remains skipped until the three FP056 environment
variables below are set. The FP056 unit tests validate that unsafe settings
are rejected without making a network connection.

TEST PROJECT SETUP
------------------
Create a new Supabase project specifically for Kaivor MCP testing. Store its
project reference and credentials privately. Use the provider's secure role
management workflow to create:

  kaivor_mcp              restricted runtime role
  kaivor_mcp_test_cleanup test-only cleanup role (never use in hosted runtime)

Apply migrations/mcp/001_agent_tasks.sql manually in that TEST project using
a project administrator/migration identity after reviewing the SQL. The
migration expects the kaivor_mcp role to exist and grants it only SELECT,
INSERT and UPDATE on public.agent_tasks. It intentionally does not grant
DELETE to the runtime role.

Run migrations/mcp/VERIFY_AGENT_TASKS_FP056.sql in the TEST project. It is
read-only. Expected runtime permissions: schema USAGE, SELECT, INSERT and
UPDATE true; DELETE false. Confirm current_database and project identity
before proceeding. The script reports results; it does not change anything.

ENVIRONMENT VARIABLES — SET LOCALLY ONLY
----------------------------------------
Use connection strings from the TEST project, with TLS enabled. Do not paste
them into ChatGPT. Set these in the Termux session that runs pytest:

  export KAIVOR_TEST_POSTGRES_URL='postgresql://...test-runtime...'
  export KAIVOR_TEST_POSTGRES_CLEANUP_URL='postgresql://...test-cleanup...'
  export KAIVOR_TEST_POSTGRES_CONFIRM_ISOLATED='YES_I_HAVE_A_DEDICATED_TEST_PROJECT'

The cleanup URL must target the same TEST database but use a different
username/role. If KAIVOR_AGENT_DATABASE_URL is set locally, FP056 also checks
that its host and database do not match the test target.

Run the real integration test:

  python -m pytest -q tests/test_mcp_reliability_fp054.py -k postgres -vv

The test creates a uniquely identified row, verifies health and round-trip
persistence, races two conditional state transitions, then deletes only that
unique row using the separate cleanup credential. The cleanup credential is
never used by the MCP service. Do not run this against production.

CLEAR TEST CREDENTIALS AFTERWARD
--------------------------------
  unset KAIVOR_TEST_POSTGRES_URL
  unset KAIVOR_TEST_POSTGRES_CLEANUP_URL
  unset KAIVOR_TEST_POSTGRES_CONFIRM_ISOLATED

ROLLBACK
--------
FP056 changes only test code and adds a read-only SQL verification script.
It does not change production runtime code or schema. To roll back the bundle,
restore the three test files from your latest project snapshot. Do not drop
the test project until you have confirmed there is no data you need.

LIMITATIONS
-----------
A successful test proves connectivity and the exercised operations against
the test project only. It does not certify production deployment, backups,
monitoring, connection pooling, provider availability, or disaster recovery.
