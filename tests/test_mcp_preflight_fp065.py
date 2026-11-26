from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

from scripts.mcp_preflight import Preflight, check_config, check_health

TOKEN = "T" * 48
DB = "postgresql://user:password@example.test:5432/kaivor"


def production_env(**extra):
    env = {
        "KAIVOR_MCP_ENV": "production",
        "KAIVOR_MCP_HOST": "0.0.0.0",
        "KAIVOR_MCP_REQUIRE_POSTGRES": "true",
        "KAIVOR_AGENT_DATABASE_URL": DB,
        "KAIVOR_MCP_BEARER_TOKEN": TOKEN,
        "KAIVOR_MCP_IDENTITY": "ops",
    }
    env.update(extra)
    return env


def test_valid_production_configuration_passes_preflight():
    report = Preflight()
    check_config(report, production_env())
    assert report.ok
    assert report.report()["summary"]["failed"] == 0


def test_invalid_production_configuration_fails_preflight_without_echoing_secret():
    report = Preflight()
    check_config(report, production_env(KAIVOR_MCP_BEARER_TOKEN="private-secret-short"))
    rendered = json.dumps(report.report())
    assert not report.ok
    assert "private-secret-short" not in rendered


def test_development_configuration_is_allowed():
    report = Preflight()
    check_config(report, {})
    assert report.ok


def test_health_url_rejects_remote_http():
    report = Preflight()
    check_health(report, "http://service.example.com")
    assert not report.ok
    assert report.checks[0].name == "health_endpoint_tls"


def test_health_url_rejects_embedded_credentials():
    report = Preflight()
    check_health(report, "https://user:password@example.com")
    assert not report.ok
    assert "password" not in json.dumps(report.report())


def test_health_url_allows_local_http_without_network_call():
    report = Preflight()
    check_health(report, "http://127.0.0.1:8001")
    assert not report.ok  # Local endpoint is valid, but unreachable in this unit test.
    assert report.checks[0].name == "remote_readiness"


def test_report_is_machine_readable_and_summarized():
    report = Preflight()
    report.add("sample", True, "passed")
    payload = report.report()
    assert payload["ready"] is True
    assert payload["summary"] == {"passed": 1, "failed": 0}


def test_direct_script_execution_works_without_pythonpath(tmp_path):
    project_root = Path(__file__).resolve().parents[1]
    script = project_root / "scripts" / "mcp_preflight.py"
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env.pop("KAIVOR_MCP_ENV", None)
    result = subprocess.run(
        [sys.executable, str(script), "--json"],
        cwd=tmp_path,
        env=env,
        text=True,
        capture_output=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["service"] == "kaivor-mcp"
    assert payload["ready"] is True
    assert payload["summary"]["failed"] == 0
