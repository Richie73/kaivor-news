from dataclasses import dataclass

import pytest

from core.agents.models import AgentPermissions, AgentResult, AgentTask
from core.agents.orchestrator import AgentOrchestrator
from core.agents.registry import AgentRegistry
from core.agents.store import AgentTaskStore
from core.integrations.mcp_gateway import _run_owned_readonly_task


@dataclass
class FakeAgent:
    agent_id: str = "kaivor_ai"

    def execute(self, task):
        return AgentResult(agent_id=self.agent_id, output=f"Completed: {task.objective}")


@pytest.fixture
def service(tmp_path):
    registry = AgentRegistry()
    registry.register(FakeAgent())
    return AgentOrchestrator(registry=registry, store=AgentTaskStore(tmp_path / "tasks.db"))


def submit(service, *, owner="connector_a", permissions=None, assigned_to="kaivor_ai"):
    task = AgentTask(
        objective="Research a test topic", assigned_to=assigned_to,
        permissions=permissions or AgentPermissions(read=True), created_by=owner,
    )
    return service.submit(task)


def test_owner_can_execute_pending_readonly_task(service):
    record = submit(service)
    result = _run_owned_readonly_task(service, record["task_id"], "connector_a")
    assert result["status"] == "completed"
    saved = service.get(record["task_id"])
    assert saved["result"]["output"] == "Completed: Research a test topic"


def test_other_connector_cannot_execute_task(service):
    record = submit(service)
    with pytest.raises(LookupError, match="Task not found"):
        _run_owned_readonly_task(service, record["task_id"], "connector_b")
    assert service.get(record["task_id"])["status"] == "pending"


def test_execution_rejects_write_or_external_permissions(service):
    record = submit(service)
    saved = service.get(record["task_id"])
    saved["task"]["permissions"] = AgentPermissions(read=True, write=True).to_dict()
    service.store.update(record["task_id"], "pending", task=saved["task"], updated_at=saved["updated_at"], expected_status="pending")
    with pytest.raises(PermissionError, match="read-only"):
        _run_owned_readonly_task(service, record["task_id"], "connector_a")
    assert service.get(record["task_id"])["status"] == "pending"


def test_execution_rejects_non_kaivor_agent(service):
    record = submit(service, assigned_to="kaivor_ai")
    saved = service.get(record["task_id"])
    saved["task"]["assigned_to"] = "other_agent"
    service.store.update(record["task_id"], "pending", task=saved["task"], updated_at=saved["updated_at"], expected_status="pending")
    with pytest.raises(PermissionError, match="read-only"):
        _run_owned_readonly_task(service, record["task_id"], "connector_a")


def test_completed_task_cannot_be_executed_twice(service):
    record = submit(service)
    _run_owned_readonly_task(service, record["task_id"], "connector_a")
    with pytest.raises(ValueError, match="not pending"):
        _run_owned_readonly_task(service, record["task_id"], "connector_a")
