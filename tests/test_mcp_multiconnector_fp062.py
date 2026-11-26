"""FP062 multi-connector authentication and isolation tests."""
from __future__ import annotations
import httpx

import asyncio
import json
import socket
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("mcp", reason="Install requirements-mcp.txt for MCP HTTP integration tests")
pytest.importorskip("uvicorn", reason="Install requirements-mcp.txt for MCP HTTP integration tests")
httpx = pytest.importorskip("httpx", reason="Install httpx for MCP HTTP integration tests")

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from core.agents.models import AgentResult
from core.agents.orchestrator import AgentOrchestrator
from core.agents.registry import AgentRegistry
from core.agents.store import AgentTaskStore
from core.integrations.mcp_gateway import (
    _normalise_connectors,
    _parse_connector_environment,
    build_mcp_app,
)
from core.integrations.mcp_security import MCPRequestGuard

TOKEN_A = "fp062-connector-a-secret-token-000000000000"
TOKEN_B = "fp062-connector-b-secret-token-000000000000"
TOKEN_C = "fp062-connector-c-secret-token-000000000000"


@dataclass
class FakeResearchAgent:
    agent_id: str = "kaivor_ai"

    def execute(self, task):
        return AgentResult(
            agent_id=self.agent_id,
            output=f"FP062 isolated result for {task.created_by}: {task.objective}",
            sources=[],
            limitations=["Fake test executor; no external AI provider was called."],
        )


import uvicorn

class RunningASGIServer:
    def __init__(self, app):
        self.app = app
        self.server = None
        self.thread = None
        self.port = None

    def __enter__(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        config = uvicorn.Config(
            self.app, host="127.0.0.1", port=self.port,
            log_level="critical", access_log=False, lifespan="on",
        )
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        deadline = time.monotonic() + 10
        while not self.server.started:
            if not self.thread.is_alive():
                raise RuntimeError("FP062 test server stopped during startup.")
            if time.monotonic() >= deadline:
                self.server.should_exit = True
                raise TimeoutError("Timed out starting FP062 MCP test server.")
            time.sleep(0.02)
        return f"http://127.0.0.1:{self.port}/mcp"

    def __exit__(self, exc_type, exc, tb):
        if self.server is not None:
            self.server.should_exit = True
        if self.thread is not None:
            self.thread.join(timeout=10)


def _structured(result: Any) -> dict[str, Any]:
    value = getattr(result, "structuredContent", None)
    if isinstance(value, dict):
        return value
    for item in getattr(result, "content", []) or []:
        text = getattr(item, "text", None)
        if isinstance(text, str):
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                return parsed
    raise AssertionError(f"MCP tool did not return structured data: {result!r}")


async def _connect(url: str, token: str):
    http_client = httpx.AsyncClient(
        headers={"Authorization": f"Bearer {token}"},
        timeout=httpx.Timeout(30.0),
    )
    transport = streamable_http_client(url, http_client=http_client)
    try:
        read_stream, write_stream, _ = await transport.__aenter__()
        session = ClientSession(read_stream, write_stream)
        await session.__aenter__()
        await session.initialize()
        return transport, session, http_client
    except BaseException:
        await transport.__aexit__(None, None, None)
        await http_client.aclose()
        raise


async def _disconnect(transport, session, http_client):
    try:
        await session.__aexit__(None, None, None)
    finally:
        try:
            await transport.__aexit__(None, None, None)
        finally:
            await http_client.aclose()


def test_connector_configuration_validation():
    assert _normalise_connectors({"assistant_a": TOKEN_A}) == {"assistant_a": TOKEN_A}
    with pytest.raises(ValueError):
        _normalise_connectors({"bad identity\n": TOKEN_A})
    with pytest.raises(ValueError):
        _normalise_connectors({"assistant_a": "short"})
    with pytest.raises(ValueError):
        _normalise_connectors({"assistant_a": TOKEN_A, "assistant_b": TOKEN_A})
    with pytest.raises(ValueError):
        _parse_connector_environment('{"assistant_a":"' + TOKEN_A + '","assistant_a":"' + TOKEN_B + '"}')
    with pytest.raises(ValueError):
        _parse_connector_environment('["not", "an", "object"]')


def test_authenticated_rate_limit_buckets_are_per_connector():
    guard = MCPRequestGuard(
        app=None,
        requests_per_minute=1,
        authenticated_identity_resolver=lambda scope: {
            b"Bearer " + TOKEN_A.encode(): "assistant_a",
            b"Bearer " + TOKEN_B.encode(): "assistant_b",
        }.get(next((v for k, v in scope.get("headers", []) if k.lower() == b"authorization"), b"")),
    )
    scope_a = {"headers": [(b"authorization", ("Bearer " + TOKEN_A).encode())], "client": ("127.0.0.1", 1)}
    scope_b = {"headers": [(b"authorization", ("Bearer " + TOKEN_B).encode())], "client": ("127.0.0.1", 1)}
    assert guard._quota_key(scope_a) == ("authenticated:assistant_a", 1)
    assert guard._quota_key(scope_b) == ("authenticated:assistant_b", 1)


def test_two_connectors_share_one_http_gateway_with_isolated_tasks(tmp_path: Path):
    registry = AgentRegistry()
    registry.register(FakeResearchAgent())
    orchestrator = AgentOrchestrator(registry=registry, store=AgentTaskStore(tmp_path / "fp062_tasks.db"))
    app = build_mcp_app(orchestrator=orchestrator, connectors={
        "fp062_assistant_a": TOKEN_A,
        "fp062_assistant_b": TOKEN_B,
    })

    async def workflow():
        with RunningASGIServer(app) as url:
            transport_a, client_a, http_a = await _connect(url, TOKEN_A)
            transport_b, client_b, http_b = await _connect(url, TOKEN_B)
            try:
                tools_a, tools_b = await asyncio.gather(client_a.list_tools(), client_b.list_tools())
                names_a = {tool.name for tool in tools_a.tools}
                names_b = {tool.name for tool in tools_b.tools}
                assert "kaivor_submit_task" in names_a and names_a == names_b

                submitted_a, submitted_b = await asyncio.gather(
                    client_a.call_tool("kaivor_submit_task", {"objective": "Task owned by A"}),
                    client_b.call_tool("kaivor_submit_task", {"objective": "Task owned by B"}),
                )
                task_a = _structured(submitted_a)["task_id"]
                task_b = _structured(submitted_b)["task_id"]
                assert task_a != task_b

                own_a = await client_a.call_tool("kaivor_get_task_status", {"task_id": task_a})
                own_b = await client_b.call_tool("kaivor_get_task_status", {"task_id": task_b})
                assert _structured(own_a)["status"] == "pending"
                assert _structured(own_b)["status"] == "pending"
                denied_a = await client_a.call_tool("kaivor_get_task_status", {"task_id": task_b})
                denied_b = await client_b.call_tool("kaivor_get_task_status", {"task_id": task_a})
                assert denied_a.isError is True
                assert denied_b.isError is True

                run_a, run_b = await asyncio.gather(
                    client_a.call_tool("kaivor_run_task", {"task_id": task_a}),
                    client_b.call_tool("kaivor_run_task", {"task_id": task_b}),
                )
                assert _structured(run_a)["status"] == "completed"
                assert _structured(run_b)["status"] == "completed"

                result_a = _structured(await client_a.call_tool("kaivor_get_task_result", {"task_id": task_a}))
                result_b = _structured(await client_b.call_tool("kaivor_get_task_result", {"task_id": task_b}))
                assert "fp062_assistant_a" in result_a["result"]["output"]
                assert "fp062_assistant_b" in result_b["result"]["output"]
            finally:
                await _disconnect(transport_b, client_b, http_b)
                await _disconnect(transport_a, client_a, http_a)

    asyncio.run(workflow())


def test_build_rejects_mixed_single_and_multi_connector_configuration(monkeypatch, tmp_path):
    monkeypatch.delenv("KAIVOR_MCP_CONNECTORS", raising=False)
    monkeypatch.setenv("KAIVOR_MCP_BEARER_TOKEN", TOKEN_C)
    registry = AgentRegistry()
    registry.register(FakeResearchAgent())
    service = AgentOrchestrator(registry=registry, store=AgentTaskStore(tmp_path / "config_test.db"))
    with pytest.raises(ValueError, match="Remove KAIVOR_MCP_BEARER_TOKEN"):
        build_mcp_app(orchestrator=service, connectors={"assistant_a": TOKEN_A})
