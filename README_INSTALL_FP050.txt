KAIVOR FP050 — REMOTE MCP GATEWAY
================================

WHAT THIS MILESTONE ADDS
- Protected MCP Streamable HTTP ASGI gateway.
- Bearer-token authentication at the ASGI boundary.
- Four stable tools: knowledge search, task submission, task status, task result.
- Task ownership checks: a connector can only read tasks created by its identity.
- Strict input bounds and no secret access.
- Task submission creates a pending research task; it does not run external actions.

IMPORTANT DEPLOYMENT SAFETY
This milestone is for local validation only. The runner binds to 127.0.0.1 by default.
Do not expose it publicly until HTTPS termination, secret provisioning, network controls,
rate limiting, monitoring, and deployment-specific security review are complete.
Never put the bearer token in source code, chat, ZIP files, URLs, or logs.

INSTALL (TERMUX)
1. Extract this ZIP into ~/Kaivor, preserving the included paths.
2. From Termux:
   cd ~/Kaivor
   pip install -r requirements-mcp.txt
3. Generate a strong token locally (keep it private):
   python -c 'import secrets; print(secrets.token_urlsafe(48))'
4. Set it in the current Termux session (replace the placeholder locally):
   export KAIVOR_MCP_BEARER_TOKEN='PASTE_YOUR_LOCALLY_GENERATED_TOKEN_HERE'
   export KAIVOR_MCP_IDENTITY='meta_muse'
5. Start the local server:
   python run_mcp.py

The local endpoint is http://127.0.0.1:8001/mcp. This is NOT a public HTTPS endpoint
and must not be entered into Muse as a production connector endpoint.

VALIDATION
   python -m py_compile core/integrations/mcp_gateway.py run_mcp.py
   python -m pytest -q tests/test_mcp_gateway_fp050.py tests/test_agents_fp049.py

MCP TOOL CONTRACTS
- kaivor_search_knowledge(query: string, limit: integer 1..10)
- kaivor_submit_task(objective: string, task_type: string, constraints: string[])
- kaivor_get_task_status(task_id: UUID)
- kaivor_get_task_result(task_id: UUID)

Task states are inherited from FP049: awaiting_approval, pending, running, completed, failed.
This gateway deliberately does not expose task approval, task execution, arbitrary writes,
secret access, or external actions.

CONFIGURATION
KAIVOR_MCP_BEARER_TOKEN: required, minimum 32 characters.
KAIVOR_MCP_IDENTITY: connector identity, defaults to meta_muse.
KAIVOR_MCP_HOST: defaults to 127.0.0.1.
KAIVOR_MCP_PORT: defaults to 8001.

CHANGELOG
See CHANGELOG_FP050.txt.
