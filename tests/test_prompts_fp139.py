"""FP139: prompt library — seed data and store helpers.

The seed is the library's rebuildable source of truth (prompts.chat
curated set + Richie's own prompts + official Gemini examples), so
these tests guard it: shape, size, uniqueness, the 4000-char chat
limit, and no secrets or personal identifiers smuggled in. The store
itself is exercised against the live database after deploy (this VM
cannot reach Supabase Postgres directly); here we cover the pure
helpers and the not-configured paths.
"""
import json
import re
from pathlib import Path

import pytest

import prompts_store
from prompts_store import clean_text, prompts_store_or_none, slugify

REPO_ROOT = Path(__file__).resolve().parent.parent
SEED_PATH = REPO_ROOT / "prompts_seed.json"

SECRET_RE = re.compile(r"(?i)(sk-[A-Za-z0-9]{10,}|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{20,})")
PHONE_RE = re.compile(r"\+\d[\d ]{7,}\d")


@pytest.fixture(scope="module")
def seed():
    with open(SEED_PATH, encoding="utf-8") as handle:
        return json.load(handle)


def test_seed_loads_with_all_three_sources(seed):
    assert isinstance(seed, list)
    assert len(seed) == 140
    counts = {}
    for item in seed:
        counts[item["source"]] = counts.get(item["source"], 0) + 1
    assert counts == {
        "prompts_chat": 91,
        "mine": 34,
        "official_gemini": 15,
    }


def test_seed_entries_are_well_formed(seed):
    ids = set()
    for item in seed:
        assert set(item) == {"id", "title", "prompt", "category", "source"}
        assert item["id"] and item["id"] not in ids
        ids.add(item["id"])
        assert item["title"].strip()
        assert item["prompt"].strip()
        assert item["category"].strip()
        assert item["source"] in prompts_store.SOURCES
        # The chat box and /api/chat cap messages at 4000 chars.
        assert len(item["prompt"]) <= 4000
        # No secrets, email addresses or phone numbers in the library.
        assert not SECRET_RE.search(item["prompt"])
        assert "@" not in item["prompt"]
        assert not PHONE_RE.search(item["prompt"])


def test_slugify():
    assert slugify("My Morning Briefing") == "my-morning-briefing"
    assert slugify("  RAMS & CIS — 2026! ") == "rams-cis-2026"
    assert slugify("") == "prompt"
    assert len(slugify("x" * 100)) == 60


def test_clean_text_trims_and_caps():
    assert clean_text("  hello  ", 100) == "hello"
    assert clean_text(None, 100) == ""
    assert clean_text(123, 100) == "123"
    assert len(clean_text("y" * 500, 4000)) == 500
    assert len(clean_text("y" * 5000, 4000)) == 4000


def test_store_is_none_without_database_url(monkeypatch):
    monkeypatch.delenv("KAIVOR_READING_DATABASE_URL", raising=False)
    assert prompts_store_or_none() is None


def test_store_rejects_a_non_postgres_url():
    with pytest.raises(ValueError):
        prompts_store.PostgresPromptsStore("https://example.com/db")


def test_upsert_never_replaces_custom_prompts():
    # The seed endpoint must upsert by id, never DELETE — re-seeding
    # must not wipe a prompt Richie saved himself. (delete_custom is
    # the only DELETE in the store, and it is restricted to
    # source='custom' rows.)
    import inspect

    upsert_source = inspect.getsource(prompts_store.PostgresPromptsStore.upsert_many)
    assert "ON CONFLICT (id) DO UPDATE" in upsert_source
    assert "DELETE" not in upsert_source
    delete_source = inspect.getsource(prompts_store.PostgresPromptsStore.delete_custom)
    assert "source = 'custom'" in delete_source
