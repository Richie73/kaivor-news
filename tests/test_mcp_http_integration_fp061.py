"""FP061: exercise Kaivor through a real MCP Streamable HTTP client.

Requires the standalone MCP dependencies:
    python -m pip install -r requirements-mcp.txt
"""
from __future__ import annotations

import asyncio
import json
import socket
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

mcp = pytest.importorskip("mcp", reason="Install requirements-mcp.txt for HTTP protocol integration tests")
uvicorn = pytest.importorskip("uvicorn", reason="Install requirements-mcp.txt for HTTP protocol integration tests")
httpx = pytest.importorskip("httpx", reason="Install httpx for MCP HTTP protocol integration tests")

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from core.agents.models import AgentResult
from core.agents.orchestrator import AgentOrchestrator
from core.agents.registry import AgentRegistry
from core.agents.store import AgentTaskStore
from core.integrations.mcp_gateway import build_mcp_app


TOKEN_A = "fp061-test-token-connector-a-000000000000"
TOKEN_B = "fp061-test-token-connector-b-000000000000"


@dataclass
class FakeResearchAgent:
    agent_id: str = "kaivor_ai"

    def execute(self, task):
        return AgentResult(
            agent_id=self.agent_id,
            output=f"FP061 verified execution: {task.objective}",
            sources=["https://example.invalid/test-source"],
            limitations=["Test executor; no external AI provider was called."],
        )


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
            self.app,
            host="127.0.0.1",
            port=self.port,
            log_level="critical",
            access_log=False,
            lifespan="on",
        )
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()

        deadline = time.monotonic() + 10
        while not self.server.started:
            if not self.thread.is_alive():
                raise RuntimeError("Uvicorn MCP test server stopped before startup.")
            if time.monotonic() >= deadline:
                self.server.should_exit = True
                raise TimeoutError("Timed out starting MCP test server.")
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
    raise AssertionError(f"MCP tool did not return a structured object: {result!r}")


async def _connect(url: str, token: str):
    transport = streamablehttp_client(
        url,
        headers={"Authorization": f"Bearer {token}"},
    )
    read_stream, write_stream, get_session_id = await transport.__aenter__()
    session = ClientSession(read_stream, write_stream)
    await session.__aenter__()
    await session.initialize()
    return transport, session


async def _disconnect(transport, session):
    await session.__aexit__(None, None, None)
    await transport.__aexit__(None, None, None)


def test_real_mcp_client_discovery_submit_execute_and_result_isolation(tmp_path: Path):
    registry = AgentRegistry()
    registry.register(FakeResearchAgent())
    store = AgentTaskStore(tmp_path / "fp061_tasks.db")
    orchestrator = AgentOrchestrator(registry=registry, store=store)

    owner_app = build_mcp_app(
        orchestrator=orchestrator,
        bearer_token=TOKEN_A,
        identity="fp061_connector_a",
    )
    other_app = build_mcp_app(
        orchestrator=orchestrator,
        bearer_token=TOKEN_B,
        identity="fp061_connector_b",
    )

    async def workflow():
        with RunningASGIServer(owner_app) as owner_url, RunningASGIServer(other_app) as other_url:
            owner_transport, owner = await _connect(owner_url, TOKEN_A)
            other_transport, other = await _connect(other_url, TOKEN_B)
            try:
                discovered = await owner.list_tools()
                names = {tool.name for tool in discovered.tools}
                assert {
                    "kaivor_submit_task",
                    "kaivor_run_task",
                    "kaivor_get_task_status",
                    "kaivor_get_task_result",
                }.issubset(names)

                submitted_result = await owner.call_tool(
                    "kaivor_submit_task",
                    {"objective": "Verify the complete MCP HTTP workflow", "task_type": "research"},
                )
                submitted = _structured(submitted_result)
                task_id = submitted["task_id"]
                assert submitted["status"] == "pending"

                # A second authenticated connector cannot read or execute this task.
                foreign_status = await other.call_tool(
                    "kaivor_get_task_status", {"task_id": task_id}
                )
                assert foreign_status.isError is True

                foreign_run = await other.call_tool(
                    "kaivor_run_task", {"task_id": task_id}
                )
                assert foreign_run.isError is True

                # Ownership remains intact and task is still pending after denied calls.
                before_run = await owner.call_tool(
                    "kaivor_get_task_status", {"task_id": task_id}
                )
                assert _structured(before_run)["status"] == "pending"

                executed_result = await owner.call_tool(
                    "kaivor_run_task", {"task_id": task_id}
                )
                executed = _structured(executed_result)
                assert executed["task_id"] == task_id
                assert executed["status"] == "completed"

                retrieved_result = await owner.call_tool(
                    "kaivor_get_task_result", {"task_id": task_id}
                )
                retrieved = _structured(retrieved_result)
                assert retrieved["status"] == "completed"
                assert "FP061 verified execution" in retrieved["result"]["output"]

                # A completed task cannot be run a second time.
                duplicate_run = await owner.call_tool(
                    "kaivor_run_task", {"task_id": task_id}
                )
                assert duplicate_run.isError is True
            finally:
                await _disconnect(other_transport, other)
                await _disconnect(owner_transport, owner)

    asyncio.run(workflow())
