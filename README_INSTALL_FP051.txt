KAIVOR FP051 — MCP SECURITY HARDENING
====================================

SCOPE
- Replaces core/integrations/mcp_gateway.py.
- Adds dedicated security regression tests.
- External memory search is deny-by-default.
- Only explicitly allowlisted memory categories can be returned.
- Memory objects are projected onto a fixed public schema; extra/private fields are never serialized.
- Task ownership checks are centralized and tested.
- Canonical UUID validation, connector identity validation, duplicate Authorization header rejection,
  no-store authentication responses, and safer text validation are added.
- Task result output is bounded before returning to the connector.

INSTALL (TERMUX)
1. Extract this ZIP into ~/Kaivor, preserving folder structure and overwriting the one listed replacement.
2. Run:
   cd ~/Kaivor
   python -m py_compile core/integrations/mcp_gateway.py
   python -m pytest -q tests/test_mcp_gateway_fp051.py tests/test_mcp_gateway_fp050.py tests/test_agents_fp049.py

MEMORY ACCESS POLICY
External memory search is disabled unless the owner explicitly configures categories.
Default (safe): leave KAIVOR_MCP_ALLOWED_MEMORY_CATEGORIES unset.
To permit selected categories, set a comma-separated allowlist locally, for example:
   export KAIVOR_MCP_ALLOWED_MEMORY_CATEGORIES='general,public'
Only use categories that have been reviewed and contain no personal, confidential, financial,
health, credential, or otherwise sensitive information. Category labels alone are not proof
that the underlying content is safe. Review the actual memories in each category first.

SECURITY NOTES
- Do not expose the gateway publicly as part of this local test.
- Do not put bearer tokens in source files, ZIPs, URLs, chat, or logs.
- This milestone does not provide HTTPS termination, rate limiting, a production reverse proxy,
  deployment monitoring, token rotation, or a public-hosting configuration. Those remain separate
  deployment requirements before connecting Meta Muse remotely.
- The connector can submit read-only research tasks; it cannot approve or execute tasks through MCP.

ROLLBACK
Restore the previous core/integrations/mcp_gateway.py from the FP050 snapshot/bundle if required.
