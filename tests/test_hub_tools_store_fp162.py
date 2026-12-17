"""FP162 hub tools store: pure-function tests only, no database.

Covers reading_progress_summary (empty / one entry / pace + finish /
same-day / finished / no total pages) and HubToolsStore constructor
validation, which must match cis_store.py.
"""
import pytest

from hub_tools_store import (
    PROJECT_STATUSES,
    WATCH_STATUSES,
    HubToolsStore,
    hub_tools_store_or_none,
    reading_progress_summary,
)


def _entry(page, day):
    return {"current_page": page, "entry_date": day}


# -- reading_progress_summary ---------------------------------------

def test_summary_empty_entries_is_honest():
    summary = reading_progress_summary([], 300, today="2026-12-17")
    assert summary["current_page"] is None
    assert summary["total_pages"] == 300
    assert summary["percent"] is None
    assert summary["pages_left"] is None
    assert summary["pace_pages_per_day"] is None
    assert summary["finish_date"] is None
    assert summary["entries_count"] == 0
    assert "No pages logged yet" in summary["note"]


def test_summary_none_entries():
    summary = reading_progress_summary(None, None, today="2026-12-17")
    assert summary["current_page"] is None
    assert summary["entries_count"] == 0


def test_summary_one_entry_has_no_pace_yet():
    summary = reading_progress_summary(
        [_entry(60, "2026-12-17")], 300, today="2026-12-17")
    assert summary["current_page"] == 60
    assert summary["percent"] == 20.0
    assert summary["pages_left"] == 240
    assert summary["pace_pages_per_day"] is None
    assert summary["finish_date"] is None
    assert summary["entries_count"] == 1
    assert summary["note"] == (
        "Log your page again tomorrow for a pace estimate.")


def test_summary_two_entries_pace_and_finish_date():
    # 40 pages in 4 days = 10/day; 100 left from 2026-12-05 -> +10 days.
    summary = reading_progress_summary(
        [_entry(50, "2026-12-01"), _entry(90, "2026-12-05")],
        190, today="2026-12-05")
    assert summary["current_page"] == 90
    assert summary["percent"] == 47.4
    assert summary["pages_left"] == 100
    assert summary["pace_pages_per_day"] == 10.0
    assert summary["finish_date"] == "2026-12-15"
    assert summary["entries_count"] == 2


def test_summary_finish_date_rounds_up_partial_days():
    # 30 pages in 3 days = 10/day; 95 left -> ceil(9.5) = 10 days.
    summary = reading_progress_summary(
        [_entry(10, "2026-12-01"), _entry(40, "2026-12-04")],
        135, today="2026-12-04")
    assert summary["pace_pages_per_day"] == 10.0
    assert summary["pages_left"] == 95
    assert summary["finish_date"] == "2026-12-14"


def test_summary_same_day_entries_have_no_pace():
    summary = reading_progress_summary(
        [_entry(50, "2026-12-17"), _entry(80, "2026-12-17")],
        300, today="2026-12-17")
    assert summary["current_page"] == 80
    assert summary["pace_pages_per_day"] is None
    assert summary["finish_date"] is None
    assert summary["entries_count"] == 2
    assert summary["note"] == (
        "Log your page again tomorrow for a pace estimate.")


def test_summary_page_not_moved_has_no_pace():
    summary = reading_progress_summary(
        [_entry(80, "2026-12-14"), _entry(80, "2026-12-17")],
        300, today="2026-12-17")
    assert summary["pace_pages_per_day"] is None
    assert summary["finish_date"] is None
    assert "hasn't moved" in summary["note"]


def test_summary_finished_book():
    summary = reading_progress_summary(
        [_entry(250, "2026-12-14"), _entry(300, "2026-12-17")],
        300, today="2026-12-17")
    assert summary["current_page"] == 300
    assert summary["percent"] == 100.0
    assert summary["pages_left"] == 0
    assert summary["finish_date"] is None
    assert "Finished" in summary["note"]


def test_summary_past_the_end_is_still_finished():
    summary = reading_progress_summary(
        [_entry(320, "2026-12-17")], 300, today="2026-12-17")
    assert summary["percent"] == 100.0
    assert summary["pages_left"] == 0
    assert "Finished" in summary["note"]


def test_summary_no_total_pages_still_gives_pace():
    summary = reading_progress_summary(
        [_entry(50, "2026-12-01"), _entry(90, "2026-12-05")],
        None, today="2026-12-05")
    assert summary["current_page"] == 90
    assert summary["total_pages"] is None
    assert summary["percent"] is None
    assert summary["pages_left"] is None
    assert summary["pace_pages_per_day"] == 10.0
    assert summary["finish_date"] is None
    assert "total pages" in summary["note"]


def test_summary_zero_total_pages_treated_as_unknown():
    summary = reading_progress_summary(
        [_entry(50, "2026-12-17")], 0, today="2026-12-17")
    assert summary["total_pages"] is None
    assert summary["percent"] is None
    assert summary["pages_left"] is None


def test_summary_unsorted_entries_use_latest_page():
    summary = reading_progress_summary(
        [_entry(90, "2026-12-05"), _entry(50, "2026-12-01")],
        190, today="2026-12-05")
    assert summary["current_page"] == 90
    assert summary["pace_pages_per_day"] == 10.0


# -- constructor validation (cis_store pattern) ----------------------

def test_status_constants():
    assert WATCH_STATUSES == ("wanted", "ordered", "fitted")
    assert PROJECT_STATUSES == ("planning", "in progress", "done", "paused")


@pytest.mark.parametrize("url", ["", "   ", None])
def test_constructor_requires_url(url):
    with pytest.raises(ValueError, match="KAIVOR_READING_DATABASE_URL"):
        HubToolsStore(url)


@pytest.mark.parametrize("url", ["mysql://host/db", "https://host/db",
                                 "sqlite:///tmp/x.db"])
def test_constructor_rejects_non_postgres_url(url):
    with pytest.raises(ValueError, match="postgresql://"):
        HubToolsStore(url)


def test_constructor_appends_sslmode_require():
    store = HubToolsStore("postgresql://user:pass@host:5432/db")
    assert store.database_url == (
        "postgresql://user:pass@host:5432/db?sslmode=require")


def test_constructor_appends_sslmode_with_ampersand():
    store = HubToolsStore("postgres://user:pass@host/db?connect_timeout=5")
    assert store.database_url.endswith("&sslmode=require")


def test_constructor_keeps_existing_sslmode():
    url = "postgresql://user:pass@host/db?sslmode=verify-full"
    assert HubToolsStore(url).database_url == url


def test_constructor_trims_whitespace():
    store = HubToolsStore("  postgresql://user:pass@host/db  ")
    assert store.database_url.startswith("postgresql://")
    assert " " not in store.database_url


def test_factory_returns_none_without_env(monkeypatch):
    monkeypatch.delenv("KAIVOR_READING_DATABASE_URL", raising=False)
    assert hub_tools_store_or_none() is None


def test_factory_builds_store_from_env(monkeypatch):
    monkeypatch.setenv("KAIVOR_READING_DATABASE_URL",
                       "postgresql://user:pass@host/db")
    store = hub_tools_store_or_none()
    assert isinstance(store, HubToolsStore)
    assert store.database_url.endswith("sslmode=require")
