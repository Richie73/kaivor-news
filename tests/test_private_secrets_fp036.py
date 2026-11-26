"""FP036 regression tests for private credential storage."""
import json
import os
from pathlib import Path
import news_store


def setup_paths(tmp_path, monkeypatch):
    private = tmp_path / ".config" / "kaivor" / "news_secrets.json"
    monkeypatch.setattr(news_store, "PRIVATE_SECRETS_FILE", private)
    return private


def test_save_secret_writes_only_private_store(tmp_path, monkeypatch):
    private = setup_paths(tmp_path, monkeypatch)
    assert news_store.save_secret("guardian", "synthetic-test-key") is True
    assert json.loads(private.read_text()) == {"guardian": "synthetic-test-key"}
    if os.name == "posix":
        assert private.stat().st_mode & 0o777 == 0o600
        assert private.parent.stat().st_mode & 0o777 == 0o700


def test_environment_takes_priority_over_private(tmp_path, monkeypatch):
    private = setup_paths(tmp_path, monkeypatch)
    private.parent.mkdir(parents=True)
    private.write_text(json.dumps({"openrouter": "private-key"}))
    monkeypatch.setenv("OPENROUTER_API_KEY", "environment-key")
    assert news_store.load_secrets()["openrouter"] == "environment-key"


def test_private_store_supplies_key(tmp_path, monkeypatch):
    private = setup_paths(tmp_path, monkeypatch)
    private.parent.mkdir(parents=True)
    private.write_text(json.dumps({"guardian": "private-key"}))
    monkeypatch.delenv("GUARDIAN_API_KEY", raising=False)
    assert news_store.load_secrets()["guardian"] == "private-key"


def test_load_supports_deepseek_and_other_provider_aliases(tmp_path, monkeypatch):
    private = setup_paths(tmp_path, monkeypatch)
    private.parent.mkdir(parents=True)
    private.write_text(json.dumps({"deepseek": "deepseek-test", "google": "google-test"}))
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    values = news_store.load_secrets()
    assert values["deepseek"] == "deepseek-test"
    assert values["google"] == "google-test"


def test_rejects_unknown_provider_and_blank_key(tmp_path, monkeypatch):
    setup_paths(tmp_path, monkeypatch)
    assert news_store.save_secret("unknown", "some-key") is False
    assert news_store.save_secret("openrouter", "   ") is False
