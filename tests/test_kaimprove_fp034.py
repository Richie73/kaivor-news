from pathlib import Path
import importlib.util
import json

MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "kaimprove.py"
spec = importlib.util.spec_from_file_location("kaimprove_fp034", MODULE_PATH)
kaimprove = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(kaimprove)


def test_default_scope_excludes_nested_project_archives_and_reports(tmp_path):
    for rel in ["main.py", "tests/test_main.py", "Kaivor/main.py", "releases/old.py",
                "backups/main.py", "reports/old.py", "__pycache__/cache.py"]:
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("print('ok')\n", encoding="utf-8")
    active = {p.relative_to(tmp_path).as_posix() for p in kaimprove._iter_files(tmp_path)}
    assert "main.py" in active
    assert "tests/test_main.py" in active
    assert not any(name.startswith(("Kaivor/", "releases/", "backups/", "reports/", "__pycache__/")) for name in active)
    history = {p.relative_to(tmp_path).as_posix() for p in kaimprove._iter_files(tmp_path, include_history=True)}
    assert "Kaivor/main.py" in history
    assert "releases/old.py" in history


def test_suspicious_dash_filename_is_reported_not_parsed(tmp_path):
    bad_name = tmp_path / "-n 1,240p news_refresh_runner.py"
    bad_name.write_text("not python syntax !!!\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("test\n", encoding="utf-8")
    report = kaimprove.audit_project(tmp_path)
    assert any(item["code"] == "CODE003" and item["path"] == bad_name.name for item in report["findings"])
    assert not any(item["code"] == "CODE002" and item["path"] == bad_name.name for item in report["findings"])


def test_quality_checks_are_named_scoped_and_root_tests_only(tmp_path, monkeypatch):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_main.py").write_text("def test_ok(): pass\n", encoding="utf-8")
    (tmp_path / "main.py").write_text("print('ok')\n", encoding="utf-8")
    (tmp_path / "Kaivor").mkdir()
    (tmp_path / "Kaivor" / "nested.py").write_text("print('nested')\n", encoding="utf-8")
    (tmp_path / "-n 1,240p news_refresh_runner.py").write_text("bad\n", encoding="utf-8")
    calls = []
    def fake_run(name, scope, command, root, timeout=180):
        calls.append((name, scope, command))
        return {"name": name, "scope": scope, "command": command, "passed": True,
                "returncode": 0, "duration_seconds": 0, "output": "ok"}
    monkeypatch.setattr(kaimprove, "_run", fake_run)
    checks = kaimprove.run_quality_checks(tmp_path)
    assert [check["name"] for check in checks] == ["Root test suite", "Python compilation"]
    assert calls[0][2][-2:] == ["-q", "tests"]
    compile_args = calls[1][2]
    assert "main.py" in compile_args
    assert not any("Kaivor" in arg for arg in compile_args)
    assert not any(arg.startswith("-") for arg in compile_args[4:])
    assert all("scope" in check and "returncode" in check for check in checks)


def test_quality_check_failure_detail_is_preserved_in_markdown(tmp_path):
    report = {"engine_version": "FP034.0", "findings": [], "findings_count": 0,
              "files_scanned": 1, "python_files_checked": 1, "scope": "active", "git_status": "unavailable"}
    checks = [{"name": "Root test suite", "scope": "tests/ only", "command": ["python", "-m", "pytest", "-q", "tests"],
               "passed": False, "returncode": 2, "duration_seconds": 0.2, "output": "ERROR: collection failed: duplicate test module"}]
    _, md_path = kaimprove.write_report(tmp_path, report, checks)
    content = md_path.read_text(encoding="utf-8")
    assert "FAIL — Root test suite" in content
    assert "tests/ only" in content
    assert "duplicate test module" in content


def test_audit_reports_historical_scope_and_counts_active_python(tmp_path):
    (tmp_path / "README.md").write_text("docs\n", encoding="utf-8")
    (tmp_path / "main.py").write_text("print('ok')\n", encoding="utf-8")
    (tmp_path / "Kaivor").mkdir()
    (tmp_path / "Kaivor" / "nested.py").write_text("bad syntax !\n", encoding="utf-8")
    report = kaimprove.audit_project(tmp_path)
    assert report["python_files_checked"] == 1
    assert not any(item["path"] == "Kaivor/nested.py" for item in report["findings"])
    historical = kaimprove.audit_project(tmp_path, include_history=True)
    assert historical["python_files_checked"] == 2
    assert any(item["path"] == "Kaivor/nested.py" and item["code"] == "CODE002" for item in historical["findings"])


def test_report_json_includes_quality_checks(tmp_path):
    report = {"engine_version": "FP034.0", "findings": [], "findings_count": 0, "files_scanned": 0,
              "python_files_checked": 0, "scope": "active", "git_status": "unavailable"}
    checks = [{"name": "Compile", "scope": "active files", "command": ["python", "-m", "py_compile"],
               "passed": True, "returncode": 0, "duration_seconds": 0.1, "output": "compiled"}]
    json_path, _ = kaimprove.write_report(tmp_path, report, checks)
    saved = json.loads(json_path.read_text(encoding="utf-8"))
    assert saved["quality_checks_total"] == 1
    assert saved["quality_checks_passed"] == 1
    assert saved["quality_checks"][0]["name"] == "Compile"



def test_less_help_saved_as_python_is_flagged_but_not_parsed_or_compiled(tmp_path, monkeypatch):
    (tmp_path / "README.md").write_text("test\n", encoding="utf-8")
    artifact = tmp_path / "her_access.py"
    artifact.write_text(
        "                   SUMMARY OF LESS COMMANDS\n"
        "                           MOVING\n"
        "                           SEARCHING\n"
        "      q  :q  Q  :Q  ZZ     Exit.\n",
        encoding="utf-8",
    )
    report = kaimprove.audit_project(tmp_path)
    assert report["summary"]["python_files"] == 0
    assert any(
        item["code"] == "CODE003" and item["path"] == "her_access.py"
        and "less" in item["message"]
        for item in report["findings"]
    )
    assert not any(item["code"] == "CODE002" and item["path"] == "her_access.py"
                   for item in report["findings"])

    def fake_run(name, scope, command, root, timeout=180):
        return {"name": name, "scope": scope, "command": command, "passed": True,
                "returncode": 0, "duration_seconds": 0, "output": "ok"}
    monkeypatch.setattr(kaimprove, "_run", fake_run)
    checks = kaimprove.run_quality_checks(tmp_path)
    compile_check = next(check for check in checks if check["name"] == "Python compilation")
    assert compile_check["passed"] is True
    assert "her_access.py" not in compile_check["command"]
    assert artifact.exists()
