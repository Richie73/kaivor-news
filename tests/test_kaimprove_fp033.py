import json
from pathlib import Path

from scripts.kaimprove import audit_project, write_report


def make_project(tmp_path: Path):
    (tmp_path / ".git").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "main.py").write_text("def hello():\n    return 'hello'\n", encoding="utf-8")
    (tmp_path / "tests" / "test_main.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    (tmp_path / "requirements.txt").write_text("pytest\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("# Demo\n", encoding="utf-8")
    return tmp_path


def test_audit_returns_machine_readable_plan_and_does_not_edit_source(tmp_path):
    root = make_project(tmp_path)
    before = (root / "main.py").read_bytes()
    report = audit_project(root)
    assert report["schema_version"] == 1
    assert report["checks"]["files_modified_by_audit"] is False
    assert report["summary"]["python_files"] == 2
    assert (root / "main.py").read_bytes() == before


def test_audit_flags_syntax_errors_without_crashing(tmp_path):
    root = make_project(tmp_path)
    (root / "broken.py").write_text("def broken(:\n", encoding="utf-8")
    report = audit_project(root)
    assert any(item["id"] == "CODE002" for item in report["findings"])


def test_audit_never_includes_detected_secret_value(tmp_path):
    root = make_project(tmp_path)
    (root / "settings.py").write_text("api_key = 'sk-ABCDEFGHIJKLMNOPQRSTUVWXYZ123456789'\n", encoding="utf-8")
    report = audit_project(root)
    serialized = json.dumps(report)
    assert "sk-ABCDEFGHIJKLMNOPQRSTUVWXYZ123456789" not in serialized
    assert "Possible hard-coded credential pattern" in serialized


def test_findings_are_ranked_by_severity(tmp_path):
    root = make_project(tmp_path)
    (root / "broken.py").write_text("def broken(:\n", encoding="utf-8")
    report = audit_project(root)
    ranks = [item["priority_rank"] for item in report["findings"]]
    assert ranks == sorted(ranks)
    if report["findings"]:
        assert report["findings"][0]["severity"] == "critical"


def test_report_writer_creates_json_and_markdown(tmp_path):
    root = make_project(tmp_path)
    report = audit_project(root)
    json_path, md_path = write_report(report, tmp_path / "reports")
    assert json.loads(json_path.read_text(encoding="utf-8"))["schema_version"] == 1
    assert "Prioritized findings" in md_path.read_text(encoding="utf-8")
