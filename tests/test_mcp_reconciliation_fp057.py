import asyncio

import pytest

from core.agents.postgres_store import PostgresAgentTaskStore
from core.integrations.mcp_security import MCPRequestGuard


def invoke(app, path="/readyz"):
    sent = []
    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}
    async def send(message):
        sent.append(message)
    asyncio.run(app({"type": "http", "method": "GET", "path": path,
                     "headers": [], "client": ("test-client", 1)}, receive, send))
    return sent


@pytest.mark.parametrize("mode", ["disable", "allow", "prefer", "", "bogus"])
def test_postgres_rejects_non_secure_tls_modes(mode):
    with pytest.raises(ValueError, match="TLS"):
        PostgresAgentTaskStore(f"postgresql://user:pass@localhost/db?sslmode={mode}")


def test_postgres_adds_tls_when_unspecified():
    store = PostgresAgentTaskStore("postgresql://user:pass@localhost/db")
    assert "sslmode=require" in store.database_url


def test_postgres_rejects_duplicate_tls_parameters():
    with pytest.raises(ValueError, match="at most one"):
        PostgresAgentTaskStore("postgresql://user:pass@localhost/db?sslmode=require&sslmode=verify-full")


def test_liveness_is_independent_of_readiness():
    def broken():
        raise ConnectionError("db offline")
    guard = MCPRequestGuard(None, health_check=broken)
    response = invoke(guard, "/livez")
    assert response[0]["status"] == 200
    assert b'"alive":true' in response[1]["body"]


def test_readiness_fails_closed_on_database_error():
    def broken():
        raise ConnectionError("db offline")
    guard = MCPRequestGuard(None, health_check=broken)
    response = invoke(guard, "/readyz")
    assert response[0]["status"] == 503
    assert b'"ready":false' in response[1]["body"]


def test_readiness_accepts_successful_database_check():
    guard = MCPRequestGuard(None, health_check=lambda: True)
    response = invoke(guard, "/healthz")
    assert response[0]["status"] == 200
    assert b'"ready":true' in response[1]["body"]
