"""FP037 tests: consistent provider credential migration and source reporting."""
import json
import os
from pathlib import Path

import config.secrets as secrets


def set_files(tmp_path, monkeypatch, private=None, legacy=None):
    private_path = tmp_path / ".config" / "kaivor" / "news_secrets.json"
    legacy_path = tmp_path / "project" / "config" / "news_secrets.json"
    private_path.parent.mkdir(parents=True)
    legacy_path.parent.mkdir(parents=True)
    if private is not None:
        private_path.write_text(json.dumps(private), encoding="utf-8")
    if legacy is not None:
        legacy_path.write_text(json.dumps(legacy), encoding="utf-8")
    monkeypatch.setattr(secrets, "_PRIVATE_FILE", private_path)
    for env_name in secrets._PROVIDER_ENV.values():
        monkeypatch.delenv(env_name, raising=False)
    return private_path, legacy_path


def test_all_news_providers_support_environment_and_private_store(tmp_path, monkeypatch):
    _, _ = set_files(
        tmp_path, monkeypatch,
        private={"openrouter": "private-router", "guardian": "private-guardian",
                 "brave": "private-brave", "newsdata": "private-newsdata",
                 "deepseek": "private-deepseek"},
        legacy={"openrouter": "legacy-router", "guardian": "legacy-guardian"},
    )
    expected = {
        "openrouter": "private-router",
        "guardian": "private-guardian",
        "brave": "private-brave",
        "newsdata": "private-newsdata",
        "deepseek": "private-deepseek",
    }
    for provider, value in expected.items():
        assert secrets.get_provider_key(provider) == value
        assert secrets.credential_source(provider) == "private"


def test_environment_overrides_private_and_legacy(tmp_path, monkeypatch):
    set_files(tmp_path, monkeypatch,
              private={"guardian": "private-value"},
              legacy={"guardian": "legacy-value"})
    monkeypatch.setenv("GUARDIAN_API_KEY", "environment-value")
    assert secrets.get_provider_key("guardian") == "environment-value"
    assert secrets.credential_source("guardian") == "environment"


def test_private_store_supplies_key(tmp_path, monkeypatch):
    set_files(tmp_path, monkeypatch,
              private={"openrouter": "private-value"},
              legacy={"openrouter": "legacy-value"})
    assert secrets.get_provider_key("openrouter") == "private-value"
    assert secrets.credential_source("openrouter") == "private"


def test_legacy_file_is_not_used(tmp_path, monkeypatch):
    _, legacy_path = set_files(tmp_path, monkeypatch, legacy={"brave": "legacy-value"})
    assert legacy_path.exists()
    assert secrets.get_provider_key("brave") == ""
    assert secrets.credential_source("brave") == "missing"


def test_unknown_and_missing_providers_are_safe(tmp_path, monkeypatch):
    set_files(tmp_path, monkeypatch)
    assert secrets.get_provider_key("not-a-provider") == ""
    assert secrets.credential_source("not-a-provider") == "unsupported"
    assert secrets.get_provider_key("guardian") == ""
    assert secrets.credential_source("guardian") == "missing"


def test_secret_module_exports_guardian_brave_newsdata(monkeypatch):
    monkeypatch.setenv("GUARDIAN_API_KEY", "synthetic-guardian")
    monkeypatch.setenv("BRAVE_API_KEY", "synthetic-brave")
    monkeypatch.setenv("NEWSDATA_API_KEY", "synthetic-newsdata")
    assert secrets.get_provider_key("guardian") == "synthetic-guardian"
    assert secrets.get_provider_key("brave") == "synthetic-brave"
    assert secrets.get_provider_key("newsdata") == "synthetic-newsdata"
