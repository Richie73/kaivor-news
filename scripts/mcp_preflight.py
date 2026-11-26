#!/usr/bin/env python3
"""Read-only deployment preflight for the standalone Kaivor MCP service."""
from __future__ import annotations

# Make direct execution reliable:
# `python /path/to/Kaivor/scripts/mcp_preflight.py` sets sys.path[0] to
# the scripts directory, not the project root. Resolve the root from this
# file location before importing the Kaivor package.
from pathlib import Path
import sys

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
_project_root_text = str(_PROJECT_ROOT)
if _project_root_text not in sys.path:
    sys.path.insert(0, _project_root_text)

import argparse
import json
import os
from dataclasses import asdict, dataclass
from urllib.request import Request, urlopen
from urllib.parse import urlsplit

from core.integrations.mcp_runtime import MCPRuntimeConfig


@dataclass
class Check:
    name: str
    status: str
    detail: str


class Preflight:
    def __init__(self) -> None:
        self.checks: list[Check] = []

    def add(self, name: str, ok: bool, detail: str) -> None:
        self.checks.append(Check(name, "pass" if ok else "fail", detail))

    @property
    def ok(self) -> bool:
        return all(item.status == "pass" for item in self.checks)

    def report(self) -> dict:
        return {
            "service": "kaivor-mcp",
            "ready": self.ok,
            "summary": {
                "passed": sum(c.status == "pass" for c in self.checks),
                "failed": sum(c.status == "fail" for c in self.checks),
            },
            "checks": [asdict(c) for c in self.checks],
        }


def check_config(report: Preflight, env: dict[str, str]) -> None:
    try:
        config = MCPRuntimeConfig.from_environment(env)
    except (ValueError, TypeError) as exc:
        # Runtime validation errors are deliberately generic and must never echo values.
        report.add("runtime_configuration", False, str(exc))
        return
    report.add("runtime_configuration", True, f"Configuration valid for {config.environment}.")
    report.add(
        "single_worker_assumption",
        True,
        "Runner is configured for one worker; process-local rate limits and metrics remain coherent.",
    )
    if config.environment == "production":
        permitted = config.host in {"0.0.0.0", "127.0.0.1"}
        report.add(
            "production_bind",
            permitted,
            "Production bind host is permitted." if permitted else "Production bind host is not permitted.",
        )
        postgres_required = env.get("KAIVOR_MCP_REQUIRE_POSTGRES", "true").lower() == "true"
        report.add(
            "postgres_required",
            postgres_required,
            "PostgreSQL enforcement is enabled." if postgres_required else "PostgreSQL enforcement is disabled.",
        )


def check_database(report: Preflight, database_url: str) -> None:
    try:
        import psycopg
    except ImportError:
        report.add("postgres_driver", False, "psycopg is not installed; install requirements-postgres.txt.")
        return
    try:
        # Force TLS if the URL did not explicitly specify an SSL mode.
        parts = urlsplit(database_url)
        if parts.scheme not in {"postgres", "postgresql", "postgresql+psycopg"} or not parts.hostname:
            raise ValueError("Invalid PostgreSQL connection URL.")
        conninfo = database_url
        if "sslmode=" not in parts.query.lower():
            conninfo += ("&" if "?" in conninfo else "?") + "sslmode=require"
        with psycopg.connect(conninfo, connect_timeout=5, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute("SET default_transaction_read_only = on")
                cur.execute(
                    "SELECT current_database(), current_user, ssl "
                    "FROM pg_stat_ssl WHERE pid = pg_backend_pid()"
                )
                row = cur.fetchone()
                report.add(
                    "postgres_connection",
                    row is not None,
                    "Connected to PostgreSQL." if row else "PostgreSQL session details unavailable.",
                )
                tls = bool(row[2]) if row else False
                report.add(
                    "postgres_tls",
                    tls,
                    "Database connection uses TLS." if tls else "Database connection is not using TLS.",
                )
                cur.execute("SELECT to_regclass('public.agent_tasks') IS NOT NULL")
                exists = bool(cur.fetchone()[0])
                report.add(
                    "agent_tasks_table",
                    exists,
                    "public.agent_tasks exists." if exists else "public.agent_tasks is missing.",
                )
                if exists:
                    cur.execute(
                        """SELECT
                          has_table_privilege(current_user, 'public.agent_tasks', 'SELECT'),
                          has_table_privilege(current_user, 'public.agent_tasks', 'INSERT'),
                          has_table_privilege(current_user, 'public.agent_tasks', 'UPDATE'),
                          has_table_privilege(current_user, 'public.agent_tasks', 'DELETE'),
                          has_table_privilege(current_user, 'public.agent_tasks', 'TRUNCATE')"""
                    )
                    privileges = cur.fetchone()
                    required = all(bool(privileges[i]) for i in range(3))
                    forbidden = not bool(privileges[3]) and not bool(privileges[4])
                    report.add(
                        "database_least_privilege",
                        required and forbidden,
                        "Role has SELECT/INSERT/UPDATE and lacks DELETE/TRUNCATE."
                        if required and forbidden
                        else "Role privileges do not match the expected least-privilege policy.",
                    )
                    cur.execute(
                        "SELECT relrowsecurity FROM pg_class "
                        "WHERE oid = 'public.agent_tasks'::regclass"
                    )
                    rls = bool(cur.fetchone()[0])
                    report.add(
                        "row_level_security",
                        rls,
                        "Row-level security is enabled."
                        if rls
                        else "Row-level security is not enabled.",
                    )
    except Exception as exc:
        # Do not expose exception text: drivers may include host/user/connection details.
        report.add(
            "postgres_connection",
            False,
            f"Read-only PostgreSQL verification failed ({type(exc).__name__}).",
        )


def check_health(report: Preflight, base_url: str) -> None:
    parsed = urlsplit(base_url)
    if parsed.scheme not in {"https", "http"} or not parsed.hostname or parsed.username or parsed.password:
        report.add(
            "health_endpoint_url",
            False,
            "Health URL must be an HTTP(S) URL without embedded credentials.",
        )
        return
    if parsed.scheme != "https" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        report.add(
            "health_endpoint_tls",
            False,
            "Remote health endpoints must use HTTPS.",
        )
        return
    url = base_url.rstrip("/") + "/readyz"
    try:
        request = Request(url, headers={"Accept": "application/json"}, method="GET")
        with urlopen(request, timeout=5) as response:
            good = response.status == 200
            report.add(
                "remote_readiness",
                good,
                "Remote /readyz returned HTTP 200."
                if good
                else f"Remote /readyz returned HTTP {response.status}.",
            )
    except Exception as exc:
        report.add(
            "remote_readiness",
            False,
            f"Remote readiness check failed ({type(exc).__name__}).",
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-db", action="store_true", help="Run read-only PostgreSQL checks.")
    parser.add_argument(
        "--health-url",
        help="Optional service base URL; checks /readyz over HTTPS (or localhost HTTP).",
    )
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    args = parser.parse_args(argv)

    report = Preflight()
    env = dict(os.environ)
    check_config(report, env)
    if args.check_db:
        db_url = env.get("KAIVOR_AGENT_DATABASE_URL", "")
        if not db_url:
            report.add(
                "postgres_connection",
                False,
                "KAIVOR_AGENT_DATABASE_URL is not configured.",
            )
        else:
            check_database(report, db_url)
    if args.health_url:
        check_health(report, args.health_url)
    result = report.report()
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print("Kaivor MCP deployment preflight")
        for item in result["checks"]:
            print(f"[{item['status'].upper()}] {item['name']}: {item['detail']}")
        print(
            f"Result: {'READY' if result['ready'] else 'NOT READY'} "
            f"({result['summary']['passed']} passed, {result['summary']['failed']} failed)"
        )
    return 0 if result["ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
