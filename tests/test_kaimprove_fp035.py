"""Regression tests for FP035 secret triage and artifact signature accuracy."""
from pathlib import Path
import json
import importlib.util

MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "kaimprove.py"
spec = importlib.util.spec_from_file_location("kaimprove_fp035", MODULE_PATH)
kaimprove = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(kaimprove)


def make_project(tmp_path: Path) -> Path:
    (tmp_path / "README.md").write_text("# Test project\n", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    return tmp_path


def test_less_signature_in_detector_source_does_not_flag_detector(tmp_path):
    root = make_project(tmp_path)
    script = root / "scripts" / "kaimprove.py"
    script.parent.mkdir()
    script.write_text(
        'def looks_like_artifact(sample):\n'
        '    return "SUMMARY OF LESS COMMANDS" in sample and "MOVING" in sample and "SEARCHING" in sample\n'
        'print("normal source")\n', encoding="utf-8"
    )
    report = kaimprove.audit_project(root)
    assert not any(item["code"] == "CODE003" and item["path"] == "scripts/kaimprove.py"
                   for item in report["findings"])
    assert any(p.name == "kaimprove.py" for p in (root / "scripts").glob("*.py"))


def test_less_help_at_file_opening_is_still_detected(tmp_path):
    root = make_project(tmp_path)
    (root / "her_access.py").write_text(
        "SUMMARY OF LESS COMMANDS\nMOVING\nSEARCHING\nq Exit\n", encoding="utf-8"
    )
    report = kaimprove.audit_project(root)
    assert any(item["code"] == "CODE003" and item["path"] == "her_access.py"
               for item in report["findings"])
    assert not any(item["code"] == "CODE002" and item["path"] == "her_access.py"
                   for item in report["findings"])


def test_token_like_article_slug_is_not_reported_as_credential(tmp_path):
    root = make_project(tmp_path)
    (root / "database").mkdir()
    (root / "database" / "articles.json").write_text(
        json.dumps([{"link": "https://example.test/story/market-sk-something-long-enough-to-match-123456789"}]),
        encoding="utf-8"
    )
    report = kaimprove.audit_project(root)
    assert not any(item["code"] == "SEC002" and item["path"] == "database/articles.json"
                   for item in report["findings"])


def test_test_fixture_secret_pattern_is_downgraded_and_redacted(tmp_path):
    root = make_project(tmp_path)
    fixture = root / "tests" / "test_secrets.py"
    fixture.write_text("api_key = 'sk-ABCDEFGHIJKLMNOPQRSTUVWXYZ123456789'\n", encoding="utf-8")
    report = kaimprove.audit_project(root)
    matches = [item for item in report["findings"] if item["path"] == "tests/test_secrets.py"
               and item["code"] in {"SEC001", "SEC002"}]
    assert matches
    assert all(item["severity"] == "low" for item in matches)
    assert all(item.get("triage_status") == "likely_test_fixture" for item in matches)
    serialized = json.dumps(report)
    assert "sk-ABCDEFGHIJKLMNOPQRSTUVWXYZ123456789" not in serialized
    assert "Possible hard-coded credential pattern" in serialized


def test_non_test_secret_file_remains_high_priority_without_value_leak(tmp_path):
    root = make_project(tmp_path)
    (root / "config").mkdir()
    secret = "sk-or-v1-THIS_IS_A_SYNTHETIC_TEST_SECRET_123456789"
    (root / "config" / "news_secrets.json").write_text(
        json.dumps({"openrouter": secret}), encoding="utf-8"
    )
    report = kaimprove.audit_project(root)
    match = next(item for item in report["findings"]
                 if item["code"] == "SEC002" and item["path"] == "config/news_secrets.json")
    assert match["severity"] == "high"
    assert match["triage_status"] == "review_required"
    assert secret not in json.dumps(report)


def test_real_overstrike_less_artifact_is_detected_with_truncated_signature_sample(tmp_path):
    root = make_project(tmp_path)
    artifact = root / "her_access.py"
    # Representative pager output: bold characters are encoded with backspace
    # overstrikes; SEARCHING is deliberately beyond the detector's 1,800-byte sample.
    opening = ("\n                   S\x08SU\x08UM\x08MM\x08MA\x08AR\x08RY\x08Y O\x08OF\x08F "
               "L\x08LE\x08ES\x08SS\x08S C\x08CO\x08OM\x08MM\x08MA\x08AN\x08ND\x08DS\x08S\n"
               "      C\x08CO\x08OM\x08MM\x08MA\x08AN\x08ND\x08DS\x08S M\x08MA\x08AR\x08RK\x08KE\x08ED "
               "W\x08WI\x08IT\x08TH\x08H *\n")
    opening += "\n                           MOVING\n"
    filler = "ordinary pager help text\n" * 100
    artifact.write_text(opening + filler + "SEARCHING\n", encoding="utf-8")
    report = kaimprove.audit_project(root)
    assert any(item["code"] == "CODE003" and item["path"] == "her_access.py"
               for item in report["findings"])
    assert not any(item["code"] == "CODE002" and item["path"] == "her_access.py"
                   for item in report["findings"])
    assert kaimprove._non_source_artifact_reason(artifact) is not None
