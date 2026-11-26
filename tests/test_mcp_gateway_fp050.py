import asyncio
import pytest
from core.integrations.mcp_gateway import BearerAuthMiddleware, _validate_task_id, _safe_text


def test_token_minimum_length():
    with pytest.raises(ValueError):
        BearerAuthMiddleware(None, "short")


def test_valid_token_configures():
    app = BearerAuthMiddleware(None, "x" * 40)
    assert app.token == "x" * 40


def test_invalid_task_id_rejected():
    with pytest.raises(ValueError):
        _validate_task_id("../other-user")


def test_uuid_task_id_accepted():
    value = "12345678-1234-1234-1234-123456789abc"
    assert _validate_task_id(value) == value


def test_text_bounds():
    assert _safe_text("  hello  ") == "hello"
    with pytest.raises(ValueError):
        _safe_text(" ")
    with pytest.raises(ValueError):
        _safe_text("x" * 11, maximum=10)


def test_auth_middleware_rejects_missing_token_without_forwarding():
    called = []
    async def app(scope, receive, send):
        called.append(True)
    middleware = BearerAuthMiddleware(app, "s" * 40)
    sent = []
    async def send(message): sent.append(message)
    asyncio.run(middleware({"type":"http", "headers":[]}, None, send))
    assert not called
    assert sent[0]["status"] == 401
