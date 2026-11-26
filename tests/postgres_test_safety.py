"""Fail-closed safety checks for opt-in real PostgreSQL integration tests."""
from __future__ import annotations

import os
from urllib.parse import urlsplit


CONFIRMATION = "YES_I_HAVE_A_DEDICATED_TEST_PROJECT"


def _parts(value: str, label: str):
    parsed = urlsplit(value)
    if parsed.scheme not in {"postgres", "postgresql"} or not parsed.hostname or not parsed.path.strip("/"):
        raise ValueError(f"{label} must be a valid PostgreSQL connection URI.")
    if not parsed.username:
        raise ValueError(f"{label} must include a database username.")
    return parsed


def validate_test_database_environment(env=None):
    """Validate isolation and cleanup credentials before a test can write data."""
    env = os.environ if env is None else env
    test_url = str(env.get("KAIVOR_TEST_POSTGRES_URL", "")).strip()
    cleanup_url = str(env.get("KAIVOR_TEST_POSTGRES_CLEANUP_URL", "")).strip()
    confirmation = str(env.get("KAIVOR_TEST_POSTGRES_CONFIRM_ISOLATED", "")).strip()

    if not test_url:
        raise ValueError("KAIVOR_TEST_POSTGRES_URL is required.")
    if confirmation != CONFIRMATION:
        raise ValueError("Set KAIVOR_TEST_POSTGRES_CONFIRM_ISOLATED to the exact confirmation value only after creating a dedicated disposable test project.")
    if not cleanup_url:
        raise ValueError("KAIVOR_TEST_POSTGRES_CLEANUP_URL is required; cleanup must use a separate privileged test-only credential.")

    test = _parts(test_url, "KAIVOR_TEST_POSTGRES_URL")
    cleanup = _parts(cleanup_url, "KAIVOR_TEST_POSTGRES_CLEANUP_URL")
    if (test.hostname, test.path) != (cleanup.hostname, cleanup.path):
        raise ValueError("Test and cleanup URLs must target the same dedicated test database.")
    if test.username == cleanup.username:
        raise ValueError("Runtime and cleanup URLs must use different database roles.")

    production_url = str(env.get("KAIVOR_AGENT_DATABASE_URL", "")).strip()
    if production_url:
        production = _parts(production_url, "KAIVOR_AGENT_DATABASE_URL")
        if (test.hostname, test.path) == (production.hostname, production.path):
            raise ValueError("Test database matches KAIVOR_AGENT_DATABASE_URL; refusing possible production writes.")

    return {"test_url": test_url, "cleanup_url": cleanup_url}
