#!/usr/bin/env python3
"""Kaivor Improvement Engine — FP033 read-only audit foundation.

Scans a project, optionally runs safe quality checks, and writes a JSON backlog
plus a Markdown report. It never edits application files, stages Git changes,
commits, pushes, or deploys.
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

VERSION = "FP033.0"
DEFAULT_EXCLUDES = {
    ".git", ".venv", "venv", "env", "node_modules", "__pycache__",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", "dist", "build",
    "coverage", ".idea", ".vscode", "backups", "safety-backups",
}
SECRET_NAME_RE = re.compile(r"(^|[_-])(secret|secrets|credential|credentials|token|password|passwd|private[_-]?key)([_-]|$)", re.I)
SECRET_VALUE_PATTERNS = [
    re.compile(r"(?i)\b(api[_-]?key|access[_-]?token|client[_-]?secret|password)\b\s*[:=]\s*['\"]?([A-Za-z0-9_./+=-]{12,})"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
]


def _run(command: list[str], cwd: Path, timeout: int = 90) -> dict[str, Any]:
    try:
        completed = subprocess.run(command, cwd=cwd, text=True, capture_output=True,
                                   timeout=timeout, check=False)
        return {"command": command, "returncode": completed.returncode,
                "passed": completed.returncode == 0,
                "stdout": completed.stdout[-12000:], "stderr": completed.stderr[-6000:]}
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"command": command, "returncode": None, "passed": False,
                "stdout": "", "stderr": f"{type(exc).__name__}: {exc}"}


def _git(root: Path, args: list[str]) -> str | None:
    result = _run(["git", *args], root, timeout=15)
    return result["stdout"].strip() if result["passed"] else None


def _iter_files(root: Path):
    for current, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in DEFAULT_EXCLUDES and not d.startswith("."))
        base = Path(current)
        for filename in sorted(files):
            path = base / filename
            try:
                if path.is_symlink() or not path.is_file():
                    continue
                if path.stat().st_size > 2_000_000:
                    continue
            except OSError:
                continue
            yield path


def audit_project(root: Path) -> dict[str, Any]:
    root = root.resolve()
    findings: list[dict[str, Any]] = []
    files = list(_iter_files(root))
    py_files = [p for p in files if p.suffix == ".py"]
    tests_dir = root / "tests"
    test_files = [p for p in files if p.name.startswith("test_") and p.suffix == ".py"]
    source_files = [p for p in py_files if "tests" not in p.relative_to(root).parts]

    def add(fid: str, severity: str, category: str, title: str, evidence: str,
            recommendation: str, effort: str = "small", confidence: str = "high"):
        findings.append({"id": fid, "severity": severity, "category": category,
                         "title": title, "evidence": evidence,
                         "recommendation": recommendation, "estimated_effort": effort,
                         "confidence": confidence})

    if not (root / ".git").exists():
        add("GIT001", "medium", "workflow", "Git metadata not found",
            "The selected project root has no .git directory.",
            "Run this audit from the actual repository root to enable commit and working-tree checks.")

    if not tests_dir.exists() or not test_files:
        add("TEST001", "high", "testing", "Automated tests not detected",
            f"Detected {len(test_files)} Python test files.",
            "Add repeatable unit and integration tests for critical user workflows.", "medium")
    elif len(test_files) < 5:
        add("TEST002", "low", "testing", "Small test suite detected",
            f"Detected {len(test_files)} Python test files.",
            "Review critical paths and add regression tests where behavior is not covered.", "medium")

    empty_py = []
    syntax_errors = []
    for path in py_files:
        rel = path.relative_to(root).as_posix()
        try:
            content = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if not content.strip():
            empty_py.append(rel)
            continue
        try:
            ast.parse(content, filename=rel)
        except SyntaxError as exc:
            syntax_errors.append({"file": rel, "line": exc.lineno, "message": exc.msg})
        if SECRET_NAME_RE.search(path.name) and path.name not in {".env.example", "secrets.example.py"}:
            add(f"SEC-{len(findings)+1:03}", "high", "security", "Secret-named file requires review",
                f"File path is {rel}; file contents are not included in this report.",
                "Confirm this file contains no live credentials; move secrets to environment variables and rotate any exposed keys.", "small", "medium")
        for pattern in SECRET_VALUE_PATTERNS:
            if pattern.search(content):
                add(f"SEC-{len(findings)+1:03}", "high", "security", "Possible hard-coded credential pattern",
                    f"A credential-like pattern was detected in {rel}; matched values are deliberately not reported.",
                    "Manually verify the finding, remove real credentials from source/history, and use environment variables or a secret manager.", "medium", "medium")
                break

    if empty_py:
        add("CODE001", "medium", "maintainability", "Empty Python files detected",
            f"{len(empty_py)} empty files, including: {', '.join(empty_py[:8])}.",
            "Confirm whether each file is an intentional package marker or unfinished implementation; document or remove only after review.", "small", "high")
    if syntax_errors:
        add("CODE002", "critical", "correctness", "Python syntax errors detected",
            json.dumps(syntax_errors[:10], ensure_ascii=False),
            "Fix syntax errors before any release or deployment.", "small", "high")

    if not any(p.name in {"requirements.txt", "pyproject.toml", "Pipfile", "poetry.lock"} for p in files):
        add("DEP001", "medium", "reproducibility", "Dependency manifest not detected",
            "No common Python dependency manifest was found.",
            "Add a maintained dependency manifest and document the supported Python version.", "small")
    if not any(p.name in {"README.md", "README.rst", "README.txt"} for p in files):
        add("DOC001", "low", "documentation", "Project README not detected",
            "No common README file was found at the project root or scanned paths.",
            "Document setup, tests, configuration, deployment, and recovery procedures.", "small")

    git_status = _git(root, ["status", "--short"])
    if git_status:
        lines = [line for line in git_status.splitlines() if line.strip()]
        if lines:
            add("GIT002", "info", "workflow", "Working tree has local changes",
                f"Git reports {len(lines)} changed/untracked entries. Paths are omitted to avoid overwhelming the report.",
                "Preserve unrelated work; inspect and stage only explicitly intended files before committing.", "small")

    # Rank by severity, then confidence. No AI judgement or external network is used.
    severity_order = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}
    findings.sort(key=lambda x: (severity_order.get(x["severity"], 9), x["category"], x["id"]))
    for index, finding in enumerate(findings, 1):
        finding["priority_rank"] = index

    return {
        "schema_version": 1,
        "engine_version": VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "project_root": str(root),
        "summary": {"files_scanned": len(files), "python_files": len(py_files),
                    "source_python_files": len(source_files), "test_files": len(test_files),
                    "findings": len(findings),
                    "critical": sum(f["severity"] == "critical" for f in findings),
                    "high": sum(f["severity"] == "high" for f in findings),
                    "medium": sum(f["severity"] == "medium" for f in findings)},
        "checks": {"python_syntax_parse": "completed", "git_status_available": git_status is not None,
                   "network_access": "not used", "files_modified_by_audit": False},
        "findings": findings,
        "next_actions": [f["id"] for f in findings if f["severity"] in {"critical", "high", "medium"}][:10],
    }


def run_quality_checks(root: Path) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    if (root / "pytest.ini").exists() or (root / "pyproject.toml").exists() or any((root / d).is_dir() for d in ("tests",)):
        checks.append(_run([sys.executable, "-m", "pytest", "-q"], root, timeout=300))
    else:
        checks.append({"command": [sys.executable, "-m", "pytest", "-q"], "returncode": None,
                       "passed": False, "stdout": "", "stderr": "Skipped: no tests directory detected."})
    # Compile without importing application modules; Python writes __pycache__, so run this only when requested.
    py_files = [str(p.relative_to(root)) for p in _iter_files(root) if p.suffix == ".py"]
    if py_files:
        # Batch to avoid exceeding command-line limits on large projects.
        chunks = [py_files[i:i + 100] for i in range(0, len(py_files), 100)]
        for chunk in chunks:
            checks.append(_run([sys.executable, "-m", "py_compile", *chunk], root, timeout=120))
    return checks


def write_report(report: dict[str, Any], out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "kaimprove-plan.json"
    md_path = out_dir / "kaimprove-report.md"
    json_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    summary = report["summary"]
    lines = ["# Kaivor Improvement Engine — Audit Report", "",
             f"- Engine: `{report['engine_version']}`",
             f"- Generated: `{report['generated_at']}`",
             f"- Project root: `{report['project_root']}`", "",
             "## Summary", "",
             f"- Files scanned: {summary['files_scanned']}",
             f"- Python files: {summary['python_files']}",
             f"- Test files detected: {summary['test_files']}",
             f"- Findings: {summary['findings']} (critical {summary['critical']}, high {summary['high']}, medium {summary['medium']})", "",
             "## Prioritized findings", ""]
    if not report["findings"]:
        lines.append("No findings were detected by the current rule set. This is not a guarantee of security or correctness.")
    for item in report["findings"]:
        lines += [f"### {item['priority_rank']}. [{item['severity'].upper()}] {item['title']} (`{item['id']}`)", "",
                  f"**Category:** {item['category']} · **Effort:** {item['estimated_effort']} · **Confidence:** {item['confidence']}", "",
                  f"**Evidence:** {item['evidence']}", "", f"**Recommendation:** {item['recommendation']}", ""]
    lines += ["## Safety boundary", "", "This is a read-only audit. It does not edit application source, install packages, stage files, commit, push, or deploy.",
              "Findings are heuristic and require human review. No credentials or matched secret values are included in the report.", ""]
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return json_path, md_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audit", nargs="?", default="audit", choices=["audit"], help="run read-only project audit")
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="project root (default: current directory)")
    parser.add_argument("--output", type=Path, default=Path("reports/kaimprove"), help="report directory, relative to root unless absolute")
    parser.add_argument("--run-checks", action="store_true", help="also run pytest and Python compilation; may create __pycache__")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    if not root.is_dir():
        print(f"ERROR: project root is not a directory: {root}", file=sys.stderr)
        return 2
    report = audit_project(root)
    if args.run_checks:
        report["quality_checks"] = run_quality_checks(root)
        report["summary"]["quality_checks_passed"] = sum(c["passed"] for c in report["quality_checks"])
        report["summary"]["quality_checks_total"] = len(report["quality_checks"])
    out_dir = args.output if args.output.is_absolute() else root / args.output
    json_path, md_path = write_report(report, out_dir)
    print(f"Kaivor Improvement Engine {VERSION}")
    print(f"Scanned {report['summary']['files_scanned']} files; found {report['summary']['findings']} findings.")
    print(f"JSON plan: {json_path}")
    print(f"Markdown report: {md_path}")
    if args.run_checks:
        failed = [c for c in report["quality_checks"] if not c["passed"]]
        print(f"Quality checks: {len(report['quality_checks']) - len(failed)}/{len(report['quality_checks'])} passed")
        if failed:
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
