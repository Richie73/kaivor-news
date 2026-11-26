KAIVOR FP052 — REMOTE MCP PRODUCTION READINESS
================================================

SCOPE
- Adds a PostgreSQL task-store adapter for the existing agent orchestration API.
- Keeps SQLite as the local Termux/development default.
- Adds a separate Render Blueprint file for a dedicated MCP service.
- Adds an unauthenticated /healthz liveness endpoint.
- Adds bounded request bodies and per-process/per-client-IP rate limiting.
- Preserves the four FP050/FP051 MCP tool names and their input schemas.
- Does not modify the existing Render Kaivor News Blueprint or its database tables.

FILES IN THIS BUNDLE
- core/agents/postgres_store.py                 NEW
- core/integrations/mcp_security.py             NEW
- core/integrations/mcp_gateway.py              REPLACEMENT
- run_mcp.py                                    REPLACEMENT
- migrations/mcp/001_agent_tasks.sql            NEW
- render-mcp.yaml                               NEW (separate service Blueprint)
- requirements-mcp.txt                          REPLACEMENT
- requirements-postgres.txt                     REPLACEMENT
- tests/test_mcp_security_fp052.py               NEW
- README_INSTALL_FP052.txt                       NEW
- CHANGELOG_FP052.txt                            NEW
- BUNDLE_MANIFEST_FP052.txt                      NEW

PART A — INSTALL LOCALLY IN TERMUX
1. Stop the currently running local MCP instances with CTRL+C in their own
   Termux sessions. This is optional for file extraction, but required before
   restarting a server on a port already in use.
2. Extract this ZIP into ~/Kaivor, preserving folder structure and allowing
   replacement of the listed files only.
3. From Termux:

   cd ~/Kaivor
   python -m pip install -r requirements-mcp.txt
   python -m py_compile core/agents/postgres_store.py core/integrations/mcp_security.py core/integrations/mcp_gateway.py run_mcp.py
   python -m pytest -q tests/test_mcp_security_fp052.py tests/test_mcp_gateway_fp051.py tests/test_mcp_gateway_fp050.py tests/test_agents_fp049.py

4. For local SQLite validation, set a strong random bearer token and start:

   export KAIVOR_MCP_BEARER_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
   export KAIVOR_MCP_IDENTITY="meta_muse"
   export KAIVOR_MCP_PORT=8001
   python run_mcp.py

5. Local development defaults to SQLite at data/agent_tasks.db. It does not
   automatically switch to PostgreSQL unless KAIVOR_AGENT_DATABASE_URL is set.

PART B — PREPARE SUPABASE POSTGRESQL (EXPLICIT ACTION REQUIRED)
1. Open the existing KaivorDatabase Supabase project and its SQL Editor.
2. Review and run the complete migration:
   migrations/mcp/001_agent_tasks.sql
3. This creates only public.agent_tasks and its indexes. It does not alter the
   existing Reading tables. It revokes table access from anon/authenticated.
4. Obtain the private PostgreSQL transaction-pooler URI (TLS; typically port
   6543) from Supabase Project Settings > Database > Connection string.
5. Keep the URI private. Do not paste it into chat, commit it, or place it in
   the ZIP. No Supabase service-role or anon key is required by this adapter.

PART C — DEPLOY A SEPARATE RENDER MCP SERVICE
1. Keep the existing render.yaml unchanged. Use render-mcp.yaml as a separate
   Render Blueprint/service configuration. It creates a service named
   kaivor-mcp and does not replace kaivor-news.
2. Configure KAIVOR_AGENT_DATABASE_URL in the new Render service using the
   private Supabase PostgreSQL transaction-pooler URI.
3. Render generates KAIVOR_MCP_BEARER_TOKEN via generateValue. Treat it as a
   secret. To rotate it, replace the secret in the Render service environment
   with a newly generated high-entropy value and redeploy. The previous token
   is immediately invalid after the new process starts; coordinate connector
   updates during the rotation window.
4. KAIVOR_MCP_IDENTITY is set to meta_muse. Do not share this token with other
   connectors. A future multi-connector credential registry is a separate
   milestone; this release intentionally retains one identity per service.
5. Deploy and verify GET /healthz returns {"status":"ok"}. This endpoint is a
   liveness check only; it does not expose database status or sensitive data.
6. The MCP endpoint is /mcp. Use the Render HTTPS URL in Meta Muse, with Bearer
   authentication and the generated token. Do not use the local Termux URL.

SECURITY / OPERATIONAL LIMITS
- Render terminates HTTPS at its edge; the service must only be exposed through
  its Render HTTPS hostname. Do not configure a plaintext public endpoint.
- Rate limiting is in-memory and per process/client IP. The Blueprint runs one
  Uvicorn worker. For multiple instances/workers, move rate-limit state to a
  shared store (e.g. Redis) before scaling horizontally.
- Request bodies are buffered up to KAIVOR_MCP_MAX_BODY_BYTES (default 1 MiB).
- Uvicorn concurrency is capped by KAIVOR_MCP_MAX_CONCURRENCY (default 100).
- The MCP service uses a private PostgreSQL URI and fails closed in production
  if KAIVOR_AGENT_DATABASE_URL is missing. It will not fall back to ephemeral
  SQLite in production.
- One connector identity is configured per service instance in this release.
- No remote task execution, task approval, writes, external actions, or secret
  access are added. Memory access remains deny-by-default.
- This is a production-readiness implementation, not a security certification.
  Review Render access controls, Supabase network policy, backups, alerting and
  operational recovery before relying on it for critical workflows.

ROLLBACK
- Remove/disable only the kaivor-mcp Render service to roll back the new MCP
  endpoint. Leave kaivor-news and existing Reading tables untouched.
- Do not drop public.agent_tasks during rollback; it contains durable task data.
- Local rollback: restore the FP051 versions of the two replacement files and
  run_mcp.py from the user's previous snapshot if needed.

SNAPSHOT AFTER INSTALL
Use the established Kaivor-latest.zip snapshot command and exclude secrets,
Git internals, caches, virtual environments and local database files.
