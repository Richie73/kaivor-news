import asyncio

import pytest

from core.agents.postgres_store import PostgresAgentTaskStore
from core.integrations.mcp_security import MCPRequestGuard
from core.integrations.mcp_gateway import BearerAuthMiddleware


def run_asgi(app, headers=(), path="/mcp"):
    sent = []
    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}
    async def send(message):
        sent.append(message)
    scope = {"type": "http", "method": "POST", "path": path,
             "headers": list(headers), "client": ("proxy", 1)}
    asyncio.run(app(scope, receive, send))
    return sent


async def ok_app(scope, receive, send):
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"ok"})


def test_tls_disable_is_rejected():
    with pytest.raises(ValueError, match="TLS"):
        PostgresAgentTaskStore("postgresql://user:pass@localhost/db?sslmode=disable")


def test_tls_prefer_is_rejected():
    with pytest.raises(ValueError, match="TLS"):
        PostgresAgentTaskStore("postgresql://user:pass@localhost/db?sslmode=prefer")


def test_duplicate_sslmode_is_rejected():
    with pytest.raises(ValueError, match="at most one"):
        PostgresAgentTaskStore("postgresql://user:pass@localhost/db?sslmode=require&sslmode=disable")


@pytest.mark.parametrize("mode", ["require", "verify-ca", "verify-full"])
def test_secure_tls_modes_are_accepted(mode):
    store = PostgresAgentTaskStore(f"postgresql://user:pass@localhost/db?sslmode={mode}")
    assert f"sslmode={mode}" in store.database_url


def test_unauthenticated_traffic_does_not_consume_authenticated_quota():
    token = "x" * 40
    guard = MCPRequestGuard(BearerAuthMiddleware(ok_app, token), bearer_token=token,
                            requests_per_minute=1, unauthenticated_requests_per_minute=1)
    invalid = run_asgi(guard, [(b"authorization", b"Bearer wrong")])
    assert invalid[0]["status"] == 401
    valid = run_asgi(guard, [(b"authorization", b"Bearer " + b"x" * 40)])
    assert valid[0]["status"] == 200


def test_unauthenticated_abuse_bucket_does_not_block_valid_bearer():
    token = "y" * 40
    guard = MCPRequestGuard(BearerAuthMiddleware(ok_app, token), bearer_token=token,
                            requests_per_minute=1, unauthenticated_requests_per_minute=1)
    first = run_asgi(guard, [(b"authorization", b"Bearer bad")])
    second = run_asgi(guard, [(b"authorization", b"Bearer bad")])
    valid = run_asgi(guard, [(b"authorization", b"Bearer " + b"y" * 40)])
    assert first[0]["status"] == 401
    assert second[0]["status"] == 429
    assert valid[0]["status"] == 200


def test_missing_and_duplicate_authorization_use_unauthenticated_bucket():
    token = "z" * 40
    guard = MCPRequestGuard(BearerAuthMiddleware(ok_app, token), bearer_token=token,
                            unauthenticated_requests_per_minute=1)
    assert run_asgi(guard)[0]["status"] == 401
    assert run_asgi(guard, [(b"authorization", b"Bearer " + b"z" * 40),
                            (b"authorization", b"Bearer " + b"z" * 40)])[0]["status"] == 429
