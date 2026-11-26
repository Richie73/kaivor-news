KAIVOR FP057 — MCP MILESTONE RECONCILIATION
==========================================

PURPOSE
-------
Reconcile the uploaded Kaivor snapshot's MCP runtime with the FP054–FP056
contracts already represented by its tests. This bundle hardens PostgreSQL TLS,
adds liveness/readiness checks, separates unauthenticated abuse quotas from the
authenticated connector quota, and closes PUBLIC table privileges in the
provided migration.

SCOPE / SAFETY
--------------
- No Supabase SQL has been executed by this bundle.
- Do NOT deploy this service yet.
- Do NOT point tests at KaivorDatabase or job-search-system.
- The migration remains an explicit, separately reviewed database operation.
- PostgreSQL task table remains public.agent_tasks for compatibility with the
  existing FP052 migration and runtime; no Reading tables are changed.
- A dedicated PostgreSQL login role is recommended. Never use Supabase anon,
  authenticated, or service_role API keys as the database URI.

INSTALL (TERMUX)
----------------
Project root: ~/Kaivor
Bundle extraction location: ~/storage/shared/FP057_MCP_Reconciliation.zip

1. Copy the downloaded ZIP into Android internal storage, then in Termux run:

   mkdir -p ~/storage/shared
   cp ~/storage/shared/Download/FP057_MCP_Reconciliation.zip ~/FP057_MCP_Reconciliation.zip

   If your browser saved it elsewhere, adjust only the source path above.

2. Back up the exact files being replaced:

   cd ~/Kaivor
   mkdir -p ~/Kaivor-backups/FP057
   for f in core/agents/postgres_store.py core/integrations/mcp_security.py core/integrations/mcp_gateway.py render-mcp.yaml migrations/mcp/001_agent_tasks.sql; do
     mkdir -p "$HOME/Kaivor-backups/FP057/$(dirname "$f")"
     cp --parents "$f" "$HOME/Kaivor-backups/FP057/"
   done

   Note: if `cp --parents` is unavailable in your Termux build, create a ZIP
   backup instead:
   zip -r ~/Kaivor-backups/FP057-before.zip core/agents/postgres_store.py core/integrations/mcp_security.py core/integrations/mcp_gateway.py render-mcp.yaml migrations/mcp/001_agent_tasks.sql

3. Extract the bundle over the project root:

   cd ~/Kaivor
   unzip -o ~/FP057_MCP_Reconciliation.zip -d .

   This replaces only the paths listed in the bundle and leaves unrelated
   project files untouched. run_mcp.py is not changed by FP057.

VALIDATION
----------
Run from ~/Kaivor:

   python -m compileall -q core/agents/postgres_store.py core/integrations/mcp_security.py core/integrations/mcp_gateway.py run_mcp.py

   python -m pytest -q tests/test_mcp_reconciliation_fp057.py tests/test_mcp_security_fp055.py tests/test_mcp_reliability_fp054.py tests/test_mcp_security_fp052.py tests/test_mcp_gateway_fp051.py tests/test_mcp_gateway_fp050.py tests/test_agents_fp049.py tests/test_mcp_postgres_fp056.py

The expected result in the bundle validation environment was 65 passed, 1
skipped. The skipped test is the real PostgreSQL integration test, because no
dedicated disposable PostgreSQL test project/credentials were configured.

HEALTH ENDPOINTS
----------------
/livez   — process liveness only; does not depend on PostgreSQL.
/readyz  — readiness; returns 503 if the configured database health check fails.
/healthz — compatibility alias for readiness (retains status=ok on success).

Render healthCheckPath is changed to /readyz. Authenticated requests and
unauthenticated requests have independent rate-limit buckets. Configure
KAIVOR_MCP_UNAUTHENTICATED_RATE_LIMIT_PER_MINUTE (default 20) if required.

DATABASE PRIVILEGES
-------------------
The revised SQL revokes table privileges from PUBLIC, anon and authenticated.
It does not create a login role or grant runtime privileges automatically.
After reviewing the SQL and creating a dedicated runtime login role through
your database's supported role-management process, grant only:

   GRANT USAGE ON SCHEMA public TO kaivor_mcp_runtime;
   GRANT SELECT, INSERT, UPDATE ON TABLE public.agent_tasks TO kaivor_mcp_runtime;

Do not execute these grants until the dedicated role exists and the database
project has been positively confirmed. The runtime role does not need DELETE.
The integration-test cleanup credential is separate and privileged.

REAL POSTGRESQL TESTS
---------------------
Only use a dedicated disposable test project. Configure the four FP056
variables locally in Termux (do not paste credentials into chat):

   KAIVOR_TEST_POSTGRES_URL
   KAIVOR_TEST_POSTGRES_CLEANUP_URL
   KAIVOR_TEST_POSTGRES_CONFIRM_ISOLATED=YES_I_HAVE_A_DEDICATED_TEST_PROJECT
   KAIVOR_AGENT_DATABASE_URL (production URL is used only to reject same-target tests)

Then run the focused test command above. The test helper refuses matching
production/test database targets and requires distinct runtime/cleanup roles.

ROLLBACK
--------
If validation fails, restore the pre-install backup ZIP:

   cd ~/Kaivor
   unzip -o ~/Kaivor-backups/FP057-before.zip -d .

If you used the per-file backup instead, restore the five files from
~/Kaivor-backups/FP057/ using their preserved relative paths.

No database rollback is needed unless you separately execute the SQL migration.
If SQL is later applied, do not drop the task table as a casual rollback; that
would delete persisted agent tasks. Review privilege rollback separately.

SNAPSHOT AFTER APPROVAL
-----------------------
After the code is installed and validated, create the standard snapshot:

   cd ~/Kaivor && mkdir -p ~/storage/shared/"Kaivor Snapshots" && zip -r -FS ~/storage/shared/"Kaivor Snapshots"/Kaivor-latest.zip . \
   -x "*/.git/*" ".git/*" "*/__pycache__/*" "*.pyc" \
   "*/.venv/*" ".venv/*" "*/venv/*" "venv/*" "*/node_modules/*" \
   "*/.pytest_cache/*" ".pytest_cache/*" \
   "config/secrets.py" "Kaivor/config/secrets.py" \
   "config/news_secrets.json" "Kaivor/config/news_secrets.json" \
   "*.env" ".env" ".env.*" "*/.env" "*/.env.*" \
   "data/*.db" "data/*.sqlite" "data/*.sqlite3" "*/data/*.db" "*/data/*.sqlite" "*/data/*.sqlite3"

Verify:

   ls -lh ~/storage/shared/"Kaivor Snapshots"/Kaivor-latest.zip
   unzip -t ~/storage/shared/"Kaivor Snapshots"/Kaivor-latest.zip | tail -n 2

Do not deploy or apply SQL as part of this milestone.
