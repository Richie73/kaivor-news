import pytest

from tests.postgres_test_safety import CONFIRMATION, validate_test_database_environment


def base_env():
    return {
        "KAIVOR_TEST_POSTGRES_URL": "postgresql://runtime:test@db-test.example.test:5432/postgres?sslmode=require",
        "KAIVOR_TEST_POSTGRES_CLEANUP_URL": "postgresql://cleanup:test@db-test.example.test:5432/postgres?sslmode=require",
        "KAIVOR_TEST_POSTGRES_CONFIRM_ISOLATED": CONFIRMATION,
        "KAIVOR_AGENT_DATABASE_URL": "postgresql://runtime:prod@db-prod.example.test:5432/postgres?sslmode=require",
    }


def test_fp056_accepts_separate_test_project_and_cleanup_role():
    config = validate_test_database_environment(base_env())
    assert "db-test" in config["test_url"]


@pytest.mark.parametrize("key,value", [
    ("KAIVOR_TEST_POSTGRES_CONFIRM_ISOLATED", "yes"),
    ("KAIVOR_TEST_POSTGRES_CONFIRM_ISOLATED", ""),
    ("KAIVOR_TEST_POSTGRES_CLEANUP_URL", ""),
])
def test_fp056_requires_explicit_isolation_and_cleanup(key, value):
    env = base_env()
    env[key] = value
    with pytest.raises(ValueError):
        validate_test_database_environment(env)


def test_fp056_rejects_same_project_as_production():
    env = base_env()
    env["KAIVOR_AGENT_DATABASE_URL"] = env["KAIVOR_TEST_POSTGRES_URL"]
    with pytest.raises(ValueError, match="matches"):
        validate_test_database_environment(env)


def test_fp056_rejects_cleanup_role_same_as_runtime_role():
    env = base_env()
    env["KAIVOR_TEST_POSTGRES_CLEANUP_URL"] = env["KAIVOR_TEST_POSTGRES_URL"]
    with pytest.raises(ValueError, match="different database roles"):
        validate_test_database_environment(env)


def test_fp056_rejects_cleanup_database_mismatch():
    env = base_env()
    env["KAIVOR_TEST_POSTGRES_CLEANUP_URL"] = "postgresql://cleanup:test@other.example.test:5432/postgres?sslmode=require"
    with pytest.raises(ValueError, match="same dedicated test database"):
        validate_test_database_environment(env)
