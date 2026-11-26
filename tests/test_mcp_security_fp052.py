import asyncio
import json
import pytest
from core.integrations.mcp_security import MCPRequestGuard
from core.agents.postgres_store import PostgresAgentTaskStore


def run_asgi(app, scope, messages):
    sent = []
    queue = list(messages)
    async def receive():
        return queue.pop(0) if queue else {"type": "http.request", "body": b"", "more_body": False}
    async def send(message):
        sent.append(message)
    asyncio.run(app(scope, receive, send))
    return sent


def scope(path="/mcp", headers=(), client=("127.0.0.1", 1)):
    return {"type": "http", "method": "POST", "path": path, "headers": list(headers), "client": client}


def test_health_endpoint_is_available_without_auth():
    async def app(scope, receive, send):
        raise AssertionError("health must be handled by guard")
    sent = run_asgi(MCPRequestGuard(app), scope("/healthz"), [])
    assert sent[0]["status"] == 200
    assert b'"status":"ok"' in sent[1]["body"]


def test_content_length_over_limit_rejected():
    async def app(*args):
        raise AssertionError("oversized request must not reach app")
    sent = run_asgi(MCPRequestGuard(app, max_body_bytes=1024), scope(headers=[(b"content-length", b"2048")]), [])
    assert sent[0]["status"] == 413


def test_chunked_body_over_limit_rejected():
    async def app(*args):
        raise AssertionError("oversized request must not reach app")
    messages = [{"type":"http.request", "body":b"x"*600, "more_body":True},
                {"type":"http.request", "body":b"y"*600, "more_body":False}]
    sent = run_asgi(MCPRequestGuard(app, max_body_bytes=1024), scope(), messages)
    assert sent[0]["status"] == 413


def test_rate_limit_enforced_per_client():
    async def app(scope, receive, send):
        await send({"type":"http.response.start", "status":200, "headers":[]})
        await send({"type":"http.response.body", "body":b"ok"})
    guard = MCPRequestGuard(app, requests_per_minute=1)
    assert run_asgi(guard, scope(), [])[0]["status"] == 200
    assert run_asgi(guard, scope(), [])[0]["status"] == 429


def test_postgres_store_fails_closed_without_database_url(monkeypatch):
    monkeypatch.delenv("KAIVOR_AGENT_DATABASE_URL", raising=False)
    with pytest.raises(ValueError):
        PostgresAgentTaskStore()


def test_postgres_store_rejects_non_postgres_url():
    with pytest.raises(ValueError):
        PostgresAgentTaskStore("https://example.com")


def test_postgres_store_enforces_tls():
    store = PostgresAgentTaskStore("postgresql://user:pass@example.com/db")
    assert "sslmode=require" in store.database_url
