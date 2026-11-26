"""Offline safety tests for FP058 PostgreSQL integration configuration."""
import pytest

from tests.postgres_test_safety import CONFIRMATION, validate_test_database_environment


def valid_env():
    return {
        "KAIVOR_TEST_POSTGRES_URL": "postgresql://kaivor_mcp:test@db-test.example.test:5432/postgres?sslmode=require",
        "KAIVOR_TEST_POSTGRES_CLEANUP_URL": "postgresql://postgres:cleanup@db-test.example.test:5432/postgres?sslmode=require",
        "KAIVOR_TEST_POSTGRES_CONFIRM_ISOLATED": CONFIRMATION,
        "KAIVOR_AGENT_DATABASE_URL": "postgresql://kaivor_mcp:prod@db-prod.example.test:5432/postgres?sslmode=require",
    }


def test_fp058_validates_separate_test_and_cleanup_roles():
    result = validate_test_database_environment(valid_env())
    assert "db-test" in result["test_url"]


@pytest.mark.parametrize("field,value", [
    ("KAIVOR_TEST_POSTGRES_CONFIRM_ISOLATED", "YES"),
    ("KAIVOR_TEST_POSTGRES_CONFIRM_ISOLATED", ""),
    ("KAIVOR_TEST_POSTGRES_CLEANUP_URL", ""),
    ("KAIVOR_TEST_POSTGRES_URL", ""),
])
def test_fp058_fails_closed_when_required_safety_input_missing(field, value):
    env = valid_env()
    env[field] = value
    with pytest.raises(ValueError):
        validate_test_database_environment(env)


def test_fp058_rejects_production_database_target():
    env = valid_env()
    env["KAIVOR_AGENT_DATABASE_URL"] = env["KAIVOR_TEST_POSTGRES_URL"]
    with pytest.raises(ValueError, match="matches"):
        validate_test_database_environment(env)


def test_fp058_rejects_same_runtime_and_cleanup_login():
    env = valid_env()
    env["KAIVOR_TEST_POSTGRES_CLEANUP_URL"] = env["KAIVOR_TEST_POSTGRES_URL"]
    with pytest.raises(ValueError, match="different database roles"):
        validate_test_database_environment(env)
