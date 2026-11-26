KAIVOR FP053 — MCP PRODUCTION HARDENING
=======================================

Purpose
-------
FP053 corrects the hosted-proxy rate-limit assumption and tightens the task
 table migration permissions. It is a hardening increment, not a declaration
that public production deployment is approved.

Files in this bundle
--------------------
core/integrations/mcp_security.py       REPLACEMENT
migrations/mcp/001_agent_tasks.sql      REPLACEMENT (review before applying)
tests/test_mcp_security_fp052.py        REPLACEMENT
README_INSTALL_FP053.txt                THIS FILE
CHANGELOG_FP053.txt
BUNDLE_MANIFEST_FP053.txt

Install on Android / Termux
---------------------------
1. Stop the FP052 MCP server in its own Termux session with CTRL+C.
2. Keep a copy of your current project snapshot before installing.
3. Extract this ZIP into ~/Kaivor, preserving the folder structure and allowing
   replacement of the listed files only.

Commands:
  cd ~/Kaivor
  unzip -l ~/storage/downloads/Kaivor_FP053_MCP_Production_Hardening.zip
  unzip -oq ~/storage/downloads/Kaivor_FP053_MCP_Production_Hardening.zip -d ~/Kaivor

Compile:
  python -m py_compile core/integrations/mcp_security.py

Tests:
  python -m pytest -q tests/test_mcp_security_fp052.py tests/test_mcp_gateway_fp051.py tests/test_mcp_gateway_fp050.py tests/test_agents_fp049.py

Expected targeted result: 37 passed (subject to the installed environment).

Security and deployment notes
-----------------------------
- The limiter is intentionally service-wide, not per-user. This avoids trusting
  spoofable forwarded headers and avoids treating a shared hosting proxy IP as
  the identity of every caller.
- The limiter is in-memory and per process. Keep one Uvicorn worker and one
  service instance unless/until a shared distributed limiter is implemented.
  Horizontal scaling creates independent buckets and is not yet supported as
  a coordinated rate-limit design.
- /healthz remains a liveness endpoint; it does not prove PostgreSQL readiness.
- The SQL migration now revokes table privileges from PUBLIC as well as the
  Supabase anon/authenticated roles. Review the SQL and current grants before
  applying it to an existing database. Do not apply automatically.
- Real PostgreSQL/Supabase integration tests are still required. Do not deploy
  publicly until a real database connection, CRUD, conditional transitions,
  failure handling, pooler compatibility, TLS, and role permissions are tested.
- Do not expose database URLs or bearer tokens in chat, logs, screenshots, or
  repository files.

Rollback
--------
Restore the previous copies of the two replacement files from your backup.
No database migration is executed by installing this bundle.
