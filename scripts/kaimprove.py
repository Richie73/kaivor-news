#!/usr/bin/env python3
"""Kaivor Improvement Engine — FP034 scoped, read-only project audit."""
from __future__ import annotations

import argparse
import ast
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

VERSION = "FP035.1"
DEFAULT_EXCLUDES = {
    ".git", ".venv", "venv", "env", "__pycache__", ".pytest_cache",
    ".mypy_cache", ".ruff_cache", ".tox", "node_modules", "dist", "build",
    "coverage", "htmlcov", "safety-backups", "backups", "backup",
    "releases", "release", "reports", "kaivor_fp0172", ".idea", ".vscode",
}
HISTORY_ROOTS = {"Kaivor", "kaivor", "kaivor_fp0172", "releases", "release", "backups", "backup", "safety-backups"}
SECRET_NAME_RE = re.compile(r"(?i)(api[_-]?key|secret|password|token|private[_-]?key)\s*[:=]\s*['\"]([^'\"]{8,})['\"]")
SECRET_VALUE_RE = re.compile(r"(?i)\b(sk-[A-Za-z0-9_-]{20,}|AIza[0-9A-Za-z_-]{30,}|gh[pousr]_[A-Za-z0-9]{25,})\b")
VALID_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_. -]*\.py$")


def _is_history_path(rel: Path) -> bool:
    return any(part in HISTORY_ROOTS for part in rel.parts)


def _iter_files(root: Path, include_history: bool = False) -> Iterable[Path]:
    """Yield files in the active project scope, without changing the tree."""
    root = root.resolve()
    for current, dirs, files in os.walk(root):
        current_path = Path(current)
        rel_dir = current_path.relative_to(root)
        dirs[:] = sorted(
            d for d in dirs
            if (d not in DEFAULT_EXCLUDES or (include_history and d in HISTORY_ROOTS))
            and not d.startswith(".")
            and (include_history or not _is_history_path(rel_dir / d))
        )
        for filename in sorted(files):
            path = current_path / filename
            rel = path.relative_to(root)
            if not include_history and _is_history_path(rel):
                continue
            if any(part in DEFAULT_EXCLUDES and not (include_history and part in HISTORY_ROOTS) for part in rel.parts):
                continue
            if filename.endswith((".pyc", ".pyo", ".zip", ".log")):
                continue
            yield path


def _suspicious_python_name(path: Path) -> bool:
    # Shell-command fragments and names beginning with '-' are not treated as source.
    return path.name.startswith("-") or not VALID_NAME_RE.match(path.name) or "\n" in path.name


def _non_source_artifact_reason(path: Path) -> str | None:
    """Recognize non-source artifacts by their opening content, without editing them."""
    if _suspicious_python_name(path):
        return "Unusual Python filename; excluded from syntax and compile checks for safety."
    if path.suffix.lower() != ".py":
        return None
    try:
        # Restrict signature detection to the file's opening, so this detector's own
        # implementation and tests that mention the signature are not misclassified.
        sample = path.read_bytes()[:1800].decode("utf-8", errors="ignore")
    except OSError:
        return None
    normalized = re.sub(r".\x08", "", sample).upper()
    opening = normalized[:700]
    has_header = re.search(r"^\s*SUMMARY OF LESS COMMANDS", opening) is not None
    # Real `less` help may have terminal overstrike formatting and its SEARCHING
    # section can occur beyond the 1,800-byte signature sample. The normalized
    # opening plus the characteristic MOVING section is sufficient; requiring
    # SEARCHING caused the known artifact to be parsed as Python again.
    has_sections = "MOVING" in normalized
    if has_header and has_sections:
        return "Terminal help text from the `less` pager appears at the start of a .py file; excluded from Python syntax and compile checks. File left untouched."
    return None


def _is_test_fixture_path(rel_path: str) -> bool:
    """Test files commonly contain intentionally fake token-shaped fixtures."""
    parts = Path(rel_path).parts
    return any(part.lower() in {"test", "tests", "testing", "fixtures"} for part in parts) or Path(rel_path).name.lower().startswith("test_")


def _token_match_is_plain_url(content: str, match: re.Match[str]) -> bool:
    """Ignore token-like text inside ordinary article URLs unless it looks like an auth parameter."""
    start = max(content.rfind("http://", 0, match.start()), content.rfind("https://", 0, match.start()))
    if start < 0:
        return False
    end_candidates = [pos for pos in (content.find('"', match.end()), content.find("'", match.end()), content.find(" ", match.end()), content.find("\n", match.end())) if pos >= 0]
    end = min(end_candidates) if end_candidates else len(content)
    if match.start() > end:
        return False
    url_prefix = content[start:match.start()].lower()
    return not re.search(r"(?:[?&]|%3f|%26)(?:api[_-]?key|access[_-]?token|auth(?:orization)?|token|secret|key)=?$", url_prefix)


def _finding(findings: list[dict[str, Any]], severity: str, code: str, path: str, message: str) -> None:
    """Append a finding with both FP034 and FP033-compatible field names."""
    rank = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}.get(severity, 9)
    findings.append({
        "severity": severity,
        "code": code,
        "id": code,
        "priority_rank": rank,
        "path": path,
        "message": message,
    })


def audit_project(root: Path, include_history: bool = False) -> dict[str, Any]:
    root = root.resolve()
    files = list(_iter_files(root, include_history=include_history))
    findings: list[dict[str, Any]] = []
    active_python: list[Path] = []

    for path in files:
        rel = path.relative_to(root).as_posix()
        if path.suffix == ".py":
            artifact_reason = _non_source_artifact_reason(path)
            if artifact_reason:
                _finding(findings, "medium", "CODE003", rel, f"{artifact_reason} Review manually.")
            else:
                active_python.append(path)
                source = ""
                try:
                    source = path.read_text(encoding="utf-8")
                    ast.parse(source, filename=rel)
                except (SyntaxError, UnicodeDecodeError) as exc:
                    detail = f"line {exc.lineno}: {exc.msg}" if isinstance(exc, SyntaxError) else "not valid UTF-8 text"
                    _finding(findings, "critical", "CODE002", rel, f"Python syntax/source error: {detail}")
                if path.name != "__init__.py" and not source.strip():
                    _finding(findings, "low", "CODE001", rel, "Empty Python file; confirm it is intentional.")
        try:
            if path.stat().st_size == 0 and path.suffix not in {".pyc"}:
                _finding(findings, "low", "FILE001", rel, "Empty file; confirm it is intentional.")
        except OSError:
            pass
        if path.suffix.lower() in {".py", ".txt", ".toml", ".ini", ".cfg", ".yaml", ".yml", ".json", ".env", ".md"}:
            try:
                content = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            fixture_path = _is_test_fixture_path(rel)
            for match in SECRET_NAME_RE.finditer(content):
                severity = "low" if fixture_path else "high"
                confidence = "low" if fixture_path else "medium"
                triage = "likely_test_fixture" if fixture_path else "review_required"
                _finding(findings, severity, "SEC001", rel,
                         f"Possible hard-coded credential pattern: assignment for {match.group(1)} detected; value withheld. "
                         + ("Classified as likely test-fixture data; confirm it is synthetic." if fixture_path else "Verify whether this is a real credential; use environment variables or a secret manager."))
                findings[-1].update({"confidence": confidence, "triage_status": triage})
            token_matches = [m for m in SECRET_VALUE_RE.finditer(content) if not _token_match_is_plain_url(content, m)]
            if token_matches:
                severity = "low" if fixture_path else "high"
                _finding(findings, severity, "SEC002", rel,
                         "Token-shaped value detected; value withheld. "
                         + ("Likely test-fixture data; confirm it is synthetic." if fixture_path else "Verify whether it is a real credential and rotate it if exposed."))
                findings[-1].update({"confidence": "low" if fixture_path else "medium",
                                     "triage_status": "likely_test_fixture" if fixture_path else "review_required"})

    if not any(p.name.lower().startswith("readme") for p in files):
        _finding(findings, "medium", "DOC001", "README", "No README file found in the active project scope.")

    git_status = "unavailable"
    try:
        proc = subprocess.run(["git", "status", "--short"], cwd=root, capture_output=True, text=True, timeout=10)
        if proc.returncode == 0:
            lines = [line for line in proc.stdout.splitlines() if line.strip()]
            git_status = {"changed_path_count": len(lines), "sample": lines[:30]}
    except (OSError, subprocess.TimeoutExpired):
        pass

    severity_rank = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}
    findings.sort(key=lambda item: (severity_rank.get(item["severity"], 9), item["code"], item["path"]))
    return {
        "schema_version": 1,
        "checks": {"files_modified_by_audit": False},
        "engine_version": VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "project_root": str(root),
        "scope": "active project plus root tests; history included" if include_history else "active project; historical projects and generated folders excluded",
        "files_scanned": len(files),
        # Preserve the FP033 report contract while keeping FP034's explicit counters.
        "summary": {
            "files_scanned": len(files),
            "python_files": len(active_python),
            "findings": len(findings),
        },
        "python_files_checked": len(active_python),
        "findings_count": len(findings),
        "findings": findings,
        "git_status": git_status,
    }


def _run(name: str, scope: str, command: list[str], root: Path, timeout: int = 180) -> dict[str, Any]:
    started = time.monotonic()
    try:
        proc = subprocess.run(command, cwd=root, capture_output=True, text=True, timeout=timeout)
        output = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
        return {
            "name": name, "scope": scope, "command": command,
            "passed": proc.returncode == 0, "returncode": proc.returncode,
            "duration_seconds": round(time.monotonic() - started, 3),
            "output": output[-6000:],
        }
    except subprocess.TimeoutExpired as exc:
        output = (exc.stdout or "") + ("\n" + exc.stderr if exc.stderr else "")
        if isinstance(output, bytes):
            output = output.decode("utf-8", errors="replace")
        return {"name": name, "scope": scope, "command": command, "passed": False,
                "returncode": None, "duration_seconds": round(time.monotonic() - started, 3),
                "output": f"Timed out after {timeout}s.\n{output[-6000:]}"}
    except OSError as exc:
        return {"name": name, "scope": scope, "command": command, "passed": False,
                "returncode": None, "duration_seconds": round(time.monotonic() - started, 3),
                "output": f"Could not start check: {exc}"}


def run_quality_checks(root: Path) -> list[dict[str, Any]]:
    """Run tests and compilation only against active root-project files."""
    root = root.resolve()
    checks: list[dict[str, Any]] = []
    tests_dir = root / "tests"
    if tests_dir.is_dir():
        checks.append(_run("Root test suite", "tests/ only; excludes nested projects and archives",
                           [sys.executable, "-m", "pytest", "-q", "tests"], root))
    else:
        checks.append({"name": "Root test suite", "scope": "tests/", "command": [], "passed": False,
                       "returncode": None, "duration_seconds": 0,
                       "output": "Skipped: root tests/ directory does not exist."})

    files = [p for p in _iter_files(root) if p.suffix == ".py" and not _non_source_artifact_reason(p)]
    if not files:
        checks.append({"name": "Python compilation", "scope": "active root-project Python files",
                       "command": [], "passed": True, "returncode": 0, "duration_seconds": 0,
                       "output": "No eligible Python files found."})
    else:
        # Passing paths after the module name is safe because dash-prefixed files are excluded.
        command = [sys.executable, "-m", "py_compile", *[str(p.relative_to(root)) for p in files]]
        checks.append(_run("Python compilation", f"{len(files)} active Python files; archives and suspicious filenames excluded",
                           command, root))
    return checks


def _rank(findings: list[dict[str, Any]]) -> dict[str, int]:
    return {level: sum(1 for item in findings if item["severity"] == level)
            for level in ("critical", "high", "medium", "low", "info")}


def write_report(root: Path | dict[str, Any], report: dict[str, Any] | Path,
                 checks: list[dict[str, Any]] | None = None) -> tuple[Path, Path]:
    """Write reports; support both FP033 (report, output_dir) and FP034 (root, report, checks)."""
    if isinstance(root, dict):
        # FP033 API: write_report(report_dict, output_directory)
        report_data = dict(root)
        out_dir = Path(report)
    else:
        # FP034 API: write_report(project_root, report_dict, checks)
        out_dir = Path(root) / "reports" / "kaimprove"
        if not isinstance(report, dict):
            raise TypeError("report must be a dictionary")
        report_data = dict(report)
    out_dir.mkdir(parents=True, exist_ok=True)
    report = report_data
    report["quality_checks"] = checks or []
    report["quality_checks_passed"] = sum(bool(c.get("passed")) for c in report["quality_checks"])
    report["quality_checks_total"] = len(report["quality_checks"])
    json_path = out_dir / "kaimprove-report.json"
    md_path = out_dir / "kaimprove-report.md"
    json_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    lines = ["# Kaivor Improvement Engine Audit", "", f"- Engine: `{report.get('engine_version', VERSION)}`",
             f"- Generated: `{report.get('generated_at', 'unknown')}`", f"- Scope: {report.get('scope', 'active project')}",
             f"- Files scanned: {report.get('files_scanned', 0)}", f"- Python files checked: {report.get('python_files_checked', 0)}",
             f"- Findings: {report.get('findings_count', len(report.get('findings', [])))}", "",
             "## Findings by severity", "", "| Severity | Count |", "|---|---:|"]
    for severity, count in _rank(report.get("findings", [] )).items():
        lines.append(f"| {severity.title()} | {count} |")
    lines.extend(["", "## Prioritized findings", "", "## Findings", ""])
    if report.get("findings"):
        for item in report["findings"]:
            lines.append(f"- **{item['severity'].upper()} `{item['code']}`** `{item['path']}` — {item['message']}")
    else:
        lines.append("No findings.")
    lines.extend(["", "## Quality checks", ""])
    if report["quality_checks"]:
        for check in report["quality_checks"]:
            status = "PASS" if check.get("passed") else "FAIL"
            lines.append(f"### {status} — {check.get('name', 'Unnamed check')}")
            lines.append(f"- Scope: {check.get('scope', 'unspecified')}")
            lines.append(f"- Command: `{ ' '.join(check.get('command', [])) or 'not run' }`")
            lines.append(f"- Return code: `{check.get('returncode', 'n/a')}`; duration: {check.get('duration_seconds', 0)}s")
            output = str(check.get("output", "")).strip()
            if output:
                lines.extend(["", "```text", output[-3000:], "```"])
            lines.append("")
    else:
        lines.append("Not run.")
    if isinstance(report.get("git_status"), dict):
        lines.extend(["", "## Working tree", "", f"Changed paths reported by Git: {report['git_status'].get('changed_path_count', 0)}", ""])
        lines.extend(f"- `{line}`" for line in report["git_status"].get("sample", []))
    md_path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return json_path, md_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only scoped Kaivor project audit")
    parser.add_argument("command", choices=["audit"])
    parser.add_argument("--root", default=".", help="Project root (default: current directory)")
    parser.add_argument("--run-checks", action="store_true", help="Run root tests and compile eligible active Python files")
    parser.add_argument("--include-history", action="store_true", help="Include archived/nested projects in audit scanning only; never changes build-check scope")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    report = audit_project(root, include_history=args.include_history)
    checks = run_quality_checks(root) if args.run_checks else []
    json_path, md_path = write_report(root, report, checks)
    print(f"Kaivor Improvement Engine {VERSION}")
    print(f"Scope: {report['scope']}")
    print(f"Files scanned: {report['files_scanned']}; Python files checked: {report['python_files_checked']}")
    print(f"Findings: {report['findings_count']}")
    for severity, count in _rank(report["findings"]).items():
        if count:
            print(f"  {severity}: {count}")
    if checks:
        print(f"Quality checks: {sum(bool(c['passed']) for c in checks)}/{len(checks)} passed")
        for check in checks:
            print(f"  {'PASS' if check['passed'] else 'FAIL'} — {check['name']} [{check['scope']}]")
            if not check["passed"]:
                excerpt = str(check.get("output", "")).strip().splitlines()
                if excerpt:
                    print("    " + " | ".join(excerpt[-4:])[:600])
    print(f"JSON: {json_path.relative_to(root)}")
    print(f"Markdown: {md_path.relative_to(root)}")
    return 1 if any(not c.get("passed") for c in checks) else 0


if __name__ == "__main__":
    raise SystemExit(main())
