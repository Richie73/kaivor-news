import asyncio
from dataclasses import dataclass

import pytest

from core.integrations.mcp_gateway import (
    BearerAuthMiddleware,
    _filter_approved_memories,
    _memory_to_public_dict,
    _normalise_categories,
    _safe_text,
    _task_owned_by,
    _validate_task_id,
)


@dataclass
class Memory:
    id: int
    category: str
    title: str
    content: str
    created_at: str = "2026-01-01"
    secret_extra: str = "must never leave gateway"

    def to_dict(self):
        return self.__dict__.copy()


def test_memory_access_is_deny_by_default(monkeypatch):
    monkeypatch.delenv("KAIVOR_MCP_ALLOWED_MEMORY_CATEGORIES", raising=False)
    assert _normalise_categories(None) == frozenset()
    assert _filter_approved_memories([Memory(1, "general", "t", "c")], frozenset(), 5) == []


def test_category_allowlist_is_case_insensitive():
    assert _normalise_categories(" General, Work ") == frozenset({"general", "work"})


def test_only_allowlisted_categories_are_returned():
    items = [Memory(1, "private", "Private", "secret"), Memory(2, "general", "Public", "safe")]
    result = _filter_approved_memories(items, frozenset({"general"}), 5)
    assert len(result) == 1
    assert result[0]["title"] == "Public"
    assert "secret_extra" not in result[0]


def test_memory_projection_uses_explicit_safe_fields():
    result = _memory_to_public_dict(Memory(1, "general", "T", "C"))
    assert set(result) == {"id", "category", "title", "content", "created_at"}


def test_unstructured_memory_is_rejected():
    assert _memory_to_public_dict("private memory") is None
    assert _memory_to_public_dict({"title": "missing category", "content": "x"}) is None


def test_task_ownership_is_enforced():
    record = {"task": {"created_by": "meta_muse"}}
    assert _task_owned_by(record, "meta_muse")
    assert not _task_owned_by(record, "other_connector")
    assert not _task_owned_by(None, "meta_muse")


def test_task_id_requires_canonical_uuid():
    value = "12345678-1234-1234-1234-123456789abc"
    assert _validate_task_id(value) == value
    for invalid in ("../other-user", "12345678123412341234123456789abc", "x" * 36):
        with pytest.raises(ValueError):
            _validate_task_id(invalid)


def test_safe_text_rejects_control_characters():
    with pytest.raises(ValueError):
        _safe_text("hello\x00world")


def test_token_minimum_length_and_identity_validation():
    with pytest.raises(ValueError):
        BearerAuthMiddleware(None, "short")
    with pytest.raises(ValueError):
        BearerAuthMiddleware(None, "x" * 40, "bad identity\n")


def test_auth_rejects_missing_and_duplicate_authorization_headers():
    async def run(headers):
        called, sent = [], []
        async def app(scope, receive, send):
            called.append(True)
        async def send_fn(message):
            sent.append(message)
        middleware = BearerAuthMiddleware(app, "s" * 40)
        await middleware({"type": "http", "headers": headers}, None, send_fn)
        return called, sent
    for headers in ([], [(b"authorization", b"Bearer " + b"s" * 40), (b"authorization", b"Bearer " + b"s" * 40)]):
        called, sent = asyncio.run(run(headers))
        assert not called
        assert sent[0]["status"] == 401
        assert (b"cache-control", b"no-store") in sent[0]["headers"]


def test_auth_context_is_scoped_and_reset():
    from core.integrations import mcp_gateway
    observed = []
    async def app(scope, receive, send):
        observed.append(mcp_gateway._identity_or_raise())
    async def run():
        middleware = BearerAuthMiddleware(app, "s" * 40, "meta_muse")
        async def send(message): pass
        await middleware({"type": "http", "headers": [(b"authorization", b"Bearer " + b"s" * 40)]}, None, send)
    asyncio.run(run())
    assert observed == ["meta_muse"]
    assert mcp_gateway._identity.get() is None
