from __future__ import annotations

import json

import pytest

from core.integrations.mcp_runtime import MCPRuntimeConfig

TOKEN = "T" * 48
DB_URL = "postgresql://kaivor:secret@example.test:5432/kaivor"


def production_env(**overrides):
    env = {
        "KAIVOR_MCP_ENV": "production",
        "KAIVOR_MCP_HOST": "0.0.0.0",
        "KAIVOR_MCP_REQUIRE_POSTGRES": "true",
        "KAIVOR_AGENT_DATABASE_URL": DB_URL,
        "KAIVOR_MCP_BEARER_TOKEN": TOKEN,
        "KAIVOR_MCP_IDENTITY": "meta_muse",
    }
    env.update(overrides)
    return env


def test_defaults_are_safe_for_local_development():
    config = MCPRuntimeConfig.from_environment({})
    assert config.environment == "development"
    assert config.host == "127.0.0.1"
    assert config.port == 8001
    assert config.max_concurrency == 100
    assert config.graceful_shutdown_seconds == 30


def test_platform_port_is_used_when_kaivor_port_is_not_set():
    config = MCPRuntimeConfig.from_environment({"PORT": "10000"})
    assert config.port == 10000


def test_explicit_kaivor_port_overrides_platform_port():
    config = MCPRuntimeConfig.from_environment({"PORT": "10000", "KAIVOR_MCP_PORT": "8123"})
    assert config.port == 8123


@pytest.mark.parametrize("port", ["0", "65536", "abc", "-1"])
def test_invalid_ports_are_rejected(port):
    with pytest.raises(ValueError, match="integer"):
        MCPRuntimeConfig.from_environment({"PORT": port})


def test_production_requires_postgres_and_strong_bearer_token():
    with pytest.raises(ValueError, match="PostgreSQL"):
        MCPRuntimeConfig.from_environment(production_env(KAIVOR_AGENT_DATABASE_URL=""))
    with pytest.raises(ValueError, match="BEARER_TOKEN"):
        MCPRuntimeConfig.from_environment(production_env(KAIVOR_MCP_BEARER_TOKEN="short"))


def test_production_rejects_sqlite_and_postgres_fallback():
    with pytest.raises(ValueError, match="PostgreSQL"):
        MCPRuntimeConfig.from_environment(production_env(KAIVOR_AGENT_DATABASE_URL="sqlite:///kaivor.db"))
    with pytest.raises(ValueError, match="REQUIRE_POSTGRES"):
        MCPRuntimeConfig.from_environment(production_env(KAIVOR_MCP_REQUIRE_POSTGRES="false"))


def test_production_validates_connector_identity_and_bind_host():
    with pytest.raises(ValueError, match="unsupported characters"):
        MCPRuntimeConfig.from_environment(production_env(KAIVOR_MCP_IDENTITY="bad identity"))
    with pytest.raises(ValueError, match="HOST"):
        MCPRuntimeConfig.from_environment(production_env(KAIVOR_MCP_HOST="localhost"))


def test_multi_connector_production_requires_explicit_operator_allowlist():
    connectors = json.dumps({"kaivor_ops": TOKEN, "research": "R" * 48})
    with pytest.raises(ValueError, match="METRICS_IDENTITIES"):
        MCPRuntimeConfig.from_environment(production_env(
            KAIVOR_MCP_BEARER_TOKEN="",
            KAIVOR_MCP_CONNECTORS=connectors,
        ))
    config = MCPRuntimeConfig.from_environment(production_env(
        KAIVOR_MCP_BEARER_TOKEN="",
        KAIVOR_MCP_CONNECTORS=connectors,
        KAIVOR_MCP_METRICS_IDENTITIES="kaivor_ops",
    ))
    assert config.environment == "production"


def test_multi_connector_production_rejects_duplicate_tokens_and_legacy_token():
    duplicate = json.dumps({"ops": TOKEN, "research": TOKEN})
    with pytest.raises(ValueError, match="unique"):
        MCPRuntimeConfig.from_environment(production_env(
            KAIVOR_MCP_BEARER_TOKEN="",
            KAIVOR_MCP_CONNECTORS=duplicate,
            KAIVOR_MCP_METRICS_IDENTITIES="ops",
        ))
    with pytest.raises(ValueError, match="either"):
        MCPRuntimeConfig.from_environment(production_env(
            KAIVOR_MCP_CONNECTORS=json.dumps({"ops": TOKEN}),
            KAIVOR_MCP_METRICS_IDENTITIES="ops",
        ))


@pytest.mark.parametrize(
    "name,value",
    [
        ("KAIVOR_MCP_MAX_CONCURRENCY", "0"),
        ("KAIVOR_MCP_MAX_CONCURRENCY", "2001"),
        ("KAIVOR_MCP_GRACEFUL_SHUTDOWN_SECONDS", "0"),
        ("KAIVOR_MCP_KEEP_ALIVE_SECONDS", "121"),
        ("KAIVOR_MCP_LOG_LEVEL", "VERBOSE"),
    ],
)
def test_runtime_limits_and_log_level_are_validated(name, value):
    with pytest.raises(ValueError):
        MCPRuntimeConfig.from_environment({name: value})
