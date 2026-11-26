"""FP062a regression tests for rate-limit lock contention."""
from __future__ import annotations

import asyncio

from core.integrations.mcp_security import MCPRequestGuard


async def _ok_app(scope, receive, send):
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"ok"})


def test_slow_rate_limit_response_does_not_block_another_connector():
    async def scenario():
        guard = MCPRequestGuard(
            _ok_app,
            requests_per_minute=1,
            authenticated_identity_resolver=lambda scope: scope.get("connector"),
        )
        scope_a = {"type": "http", "method": "POST", "path": "/mcp", "headers": [],
                   "client": ("127.0.0.1", 1001), "connector": "connector_a"}
        scope_b = {"type": "http", "method": "POST", "path": "/mcp", "headers": [],
                   "client": ("127.0.0.1", 1002), "connector": "connector_b"}

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def ordinary_send(message):
            return None

        # Fill connector A's one-request quota.
        await guard(scope_a, receive, ordinary_send)

        response_started = asyncio.Event()
        release_response = asyncio.Event()

        async def deliberately_slow_send(message):
            if message.get("type") == "http.response.start":
                response_started.set()
                await release_response.wait()

        denied = asyncio.create_task(guard(scope_a, receive, deliberately_slow_send))
        await asyncio.wait_for(response_started.wait(), timeout=1)
        try:
            # This must finish while A's 429 sender is still deliberately blocked.
            await asyncio.wait_for(guard(scope_b, receive, ordinary_send), timeout=1)
            assert not release_response.is_set()
        finally:
            release_response.set()
            await asyncio.wait_for(denied, timeout=1)

    asyncio.run(scenario())
