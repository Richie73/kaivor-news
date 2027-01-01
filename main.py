import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone, timedelta
from html import unescape
from urllib.parse import urlparse, quote

import feedparser
import requests

from config import secrets as provider_secrets
from flask import Flask, jsonify, redirect, render_template, request, send_from_directory
from news_quality import quality_rejection_reason
from news_feed_quality import assess_feed, feed_quality_snapshot
from publisher_access import freedium_access_info, publisher_access_info
from confidence_aware_ai import build_ai_brief_messages, build_ai_brief_fallback
from brief_quality_validation import validate_brief
from article_extractor import extract_article_text
from stock_images import get_stock_image
from article_images import get_publisher_image
from entity_images import get_entity_image

from evidence_engine import evidence_sentence
from story_intelligence import enrich_articles
from story_timeline import build_story_timeline
from importance_engine import build_importance_model
from personal_relevance import load_profile, save_profile, calculate_personal_relevance

from news_store import (
    deduplicate_articles,
    get_rams,
    is_saved,
    load_custom_sources,
    load_rams_list,
    load_receipts,
    load_saved_articles,
    load_secrets,
    normalise_rams,
    remove_rams,
    remove_receipt,
    remove_saved_article,
    save_article,
    save_custom_sources,
    save_rams,
    save_receipt,
    save_secret,
    update_rams,
)
from rams_drafter import RamsDraftError, draft_rams
from rams_library import HAZARDS
from receipt_reader import ReceiptReadError, read_receipt
from hub_services import get_calendar, get_travel
from weather_warnings import get_warnings
from football_scores import get_scores
from gigs import get_gigs
from parcel_tracking import get_live_status
from price_check import check_price, lookup_product
from shopping_store import ShoppingNotSetupError, shopping_store_or_none
from price_history_store import price_history_store_or_none
from parcels_store import parcels_store_or_none
from todoist_sync_store import todoist_store_or_none
from hardcover_store import hardcover_store_or_none
from health_store import (
    health_trends, sleep_store_or_none, sleep_trends,
    validate_health_payload, validate_sleep_payload,
)
from gig_prices_store import (
    gig_prices_store_or_none, merge_gigs, prices_checked_at,
    validate_gig_sync,
)
from fp169_packs import (
    brief_quality_summary, extract_asin, gig_price_changes,
    is_amazon_item, normalise_hands_status, validate_amazon_sync,
)
from fp170_packs import (
    SELLING_PLATFORMS, SELLING_STATUSES, build_system_health,
    parse_ts as _health_parse_ts, selling_summary,
)
from fp170_store import fp170_store_or_none
from genretube_store import genretube_store_or_none
from investing_store import (decision_view, fetch_company_news,
                             human_news_date, match_company_news,
                             news_is_junk,
                             fetch_history, fetch_live_prices,
                             homepage_share_prices,
                             fetch_market_prices, fetch_prices,
                             investing_store_or_none, lookup_ticker,
                             market_view, merge_prices,
                             recommendation_view, test_finnhub_key,
                             top_movers)
from genretube_seed import GENRES as GENRETUBE_GENRES
from encore_hub import (
    DEFAULT_NEW_WEEK, LIBRIVOX as ENCORE_LIBRIVOX, MOODS as ENCORE_MOODS,
    RADIO as ENCORE_RADIO, extract_youtube_id, gig_shelf,
    guess_genre, summarise_stats, validate_new_week,
)
from push_store import (
    push_store_or_none,
    record_and_dispatch,
    validate_subscription,
    vapid_config,
)
from prompts_store import prompts_store_or_none
from cis_store import CATEGORIES as CIS_CATEGORIES, KINDS as CIS_KINDS, cis_store_or_none
from hub_tools_store import (
    PROJECT_STATUSES as WATCH_PROJECT_STATUSES,
    WATCH_STATUSES,
    hub_tools_store_or_none,
    reading_progress_summary,
)
from source_manager import CATEGORIES as SOURCE_CATEGORIES, FeedCheckError, check_feed
from fp163_store import (
    clean_keyword, compute_quote, find_deal_matches, fp163_store_or_none,
    generate_widget_key, quote_as_text, tools_summary,
)
from tasks_store import task_store_or_none
from auto_remember import distinctive_words
from core.ai.request import AIRequest
from core.providers.base import ProviderError
from core.providers.manager import ProviderManager
from morning_brief import (
    LONDON,
    build_morning_brief,
    fetch_brief_weather,
    format_brief_text,
    send_brief_to_webhook,
)

APP_VERSION = "FP030.0"

app = Flask(__name__)
# Reading data is private; the Reading blueprint uses signed sessions after PIN unlock.
app.secret_key = os.environ.get("KAIVOR_SESSION_SECRET") or os.urandom(32)
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = os.environ.get("KAIVOR_COOKIE_SECURE", "false").lower() in {"1", "true", "yes"}
# The Reading PIN unlock lasts 180 days (it used to be 12 hours, so
# Richie was asked for the PIN almost every day). Flask refreshes
# the cookie on each visit, so it stays unlocked as long as the app
# is used; the PIN is still required after 180 days without a visit
# or after a logout.
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=180)
from reading_web import reading_bp
app.register_blueprint(reading_bp)
from app_security import (
    check_mutation_access, check_personal_access,
    is_authenticated_session,
)

# Mutating news API routes (POST/PUT/DELETE) require the shared PIN +
# signed-session gate (FP069): one unlock via the Reading section covers
# them all. /api/cron/refresh keeps its own bearer-token check and is
# deliberately not in this set. FP171: personal-data GETs are gated the
# same way (see _GUARDED_PERSONAL_GET_ENDPOINTS below); public news,
# weather, markets, deals and football reads stay open.
_GUARDED_MUTATION_ENDPOINTS = frozenset({
    "api_add_feed",
    "api_ai_brief",
    "api_ask_ai",
    "api_chat",
    "api_cis_add",
    "api_widget_key_revoke",
    "api_widget_key_create",
    "api_tool_update",
    "api_tool_remove",
    "api_tool_add",
    "api_quote_update",
    "api_quote_remove",
    "api_quote_add",
    "api_deal_keyword_remove",
    "api_deal_keyword_add",
    "api_cis_remove",
    "api_custom_sources_add",
    "api_custom_sources_check",
    "api_custom_sources_remove",
    "api_reading_progress_add",
    "api_watch_part_add",
    "api_watch_part_remove",
    "api_watch_part_update",
    "api_watch_project_add",
    "api_watch_project_remove",
    "api_watch_project_update",
    "api_finance_refresh",
    "api_hub_hands_control",
    "api_selling_add",
    "api_genretube_add",
    "api_genretube_add_url",
    "api_genretube_activity",
    "api_genretube_favourite",
    "api_genretube_watch_later",
    "api_investing_company_add",
    "api_investing_company_update",
    "api_investing_company_remove",
    "api_investing_check_save",
    "api_investing_holding_add",
    "api_investing_holding_update",
    "api_investing_holding_remove",
    "api_investing_settings_save",
    "api_investing_deposit_add",
    "api_investing_deposit_update",
    "api_investing_deposit_remove",
    "api_investing_live_key_save",
    "api_investing_live_key_clear",
    "api_investing_live_key_test",
    "api_podcasts_subscribe",
    "api_podcasts_unsubscribe",
    "api_podcasts_folder",
    "api_podcasts_opml",
    "api_podcasts_queue_add",
    "api_podcasts_queue_remove",
    "api_podcasts_queue_reorder",
    "api_podcasts_episode_state",
    "api_podcasts_episode_flags",
    "api_podcasts_bookmark_add",
    "api_podcasts_bookmark_remove",
    "api_podcasts_process",
    "api_podcasts_span_verdict",
    "api_podcasts_settings",
    "api_podcasts_free_key_save",
    "api_podcasts_free_key_clear",
    "api_podcasts_free_key_test",
    "api_podcasts_paid_key_save",
    "api_podcasts_paid_key_clear",
    "api_podcasts_paid_key_test",
    "api_podcasts_auto_prepare",
    "api_podcasts_notify_new",
    "api_podcasts_skip_event",
    "api_podcasts_skip_feedback",
    "api_podcasts_processing_map",
    "api_podcasts_skip_event_undo",
    "api_podcasts_chapters",
    "api_podcasts_brief",
    "api_selling_remove",
    "api_selling_update",
    "api_memories_add",
    "api_memories_remove",
    "api_parcels_add",
    "api_parcels_remove",
    "api_parcels_update",
    "api_prompts_add",
    "api_prompts_remove",
    "api_push_subscribe",
    "api_push_test",
    "api_push_unsubscribe",
    "api_refresh",
    "api_rams_draft",
    "api_rams_manual_draft",
    "api_rams_remove",
    "api_rams_save",
    "api_rams_update",
    "api_read_text",
    "api_receipt_remove",
    "api_receipt_save",
    "api_receipt_scan",
    "api_relevance_profile",  # PUT only; GET is skipped by the method check
    "api_remove_saved",
    "api_save",
    "api_set_key",
    "api_shopping_add",
    "api_shopping_check",
    "api_shopping_lookup",
    "api_shopping_remove",
    "api_shopping_update",
    "api_story_intelligence",
    "api_story_timeline",
    "api_tasks_add",
    "api_tasks_remove",
    "api_tasks_update",
    "api_why_matters",
})


# FP171: personal-data GET routes. Before this they were world-readable
# (prompts incl. Richie's own, Todoist tasks, price tracker, gigs from
# saved artists, relevance profile, parcels, saved stories, receipts,
# travel routes, feed list incl. custom sources, feed diagnostics).
# The PIN session unlocks them for Richie; the shared cron token also
# passes so scheduled syncs that read these lists (parcel sync, gig
# alerts, Todoist read-back) keep working without a session cookie.
_GUARDED_PERSONAL_GET_ENDPOINTS = frozenset({
    "api_gigs",
    "api_hub_travel",
    "api_news_quality",
    "api_parcels",
    "api_parcels_live",
    "api_prompts",
    "api_publisher_feeds",
    "api_receipts",
    "api_relevance_profile",  # GET; PUT is a guarded mutation
    "api_saved",
    "api_shopping",
    "api_shopping_history",
    "api_sources",
    "api_todoist_tasks",
})


@app.before_request
def _require_news_mutation_access():
    if request.method in {"GET", "HEAD"}:
        if request.endpoint not in _GUARDED_PERSONAL_GET_ENDPOINTS:
            return None
        if _cron_authorized():
            return None
        return check_personal_access()
    if request.method == "OPTIONS":
        return None
    if request.endpoint not in _GUARDED_MUTATION_ENDPOINTS:
        return None
    # FP182d: OPML import also accepts the cron token so Eddie can
    # import Richie's Pocket Casts export server-side without his
    # PIN; browsers still need the PIN session. Same pattern as
    # FP171 personal GETs.
    # FP182g: unsubscribe also accepts the cron token so Eddie can
    # remove dead feeds server-side at Richie's explicit request
    # (26 Dec 2026) without his PIN. No other podcast mutation
    # (especially free-key) gains a cron bypass.
    # FP182h: process also accepts the cron token so Eddie can
    # re-run/repair ad processing server-side (first real attempt
    # failed 26 Dec 2026) and prove the fix on the same episode.
    if request.endpoint in ("api_podcasts_opml",
                            "api_podcasts_unsubscribe",
                            "api_podcasts_process") \
            and _cron_authorized():
        return None
    return check_mutation_access()


def display_date(value):
    """Render stored UTC ISO timestamps as UK-local user-facing dates."""
    if not value:
        return ""
    try:
        raw = str(value).strip()
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        dt = dt.astimezone()
        return dt.strftime("%d %b %Y · %H:%M")
    except Exception:
        return str(value)


app.jinja_env.filters["display_date"] = display_date

_finance_cache = {"data": {}, "last_updated": 0}
# FP086: price history for the Markets view, cached 15 minutes.
_FINANCE_HISTORY_TTL_SECONDS = 900
_finance_history_cache = {"data": {}, "last_updated": 0}
_cache_lock = threading.Lock()
_news_cache = {"articles": [], "last_updated": 0}
_news_lock = threading.Lock()

# Latest aggregate quality report; never stores article text or credentials.
_feed_quality_state = {"checked_at": 0.0, "snapshot": {}}
_publisher_feed_state = {"checked_at": 0.0, "snapshot": {"feed_count": 0, "status_counts": {}, "feeds": []}}
_publisher_feed_lock = threading.Lock()

# Background cron refresh state. The public cron endpoint must return
# immediately because cron-job.org has a 30-second response limit.
_cron_refresh_lock = threading.Lock()
_cron_refresh_state = {
    "running": False,
    "started_at": 0.0,
    "last_completed": 0.0,
    "last_successful": 0.0,
    "last_duration_seconds": 0.0,
    "last_count": 0,
    "last_error": "",
    "last_attempt_count": 0,
    "consecutive_failures": 0,
    "retry_after": 0.0,
}

REFRESH_MAX_ATTEMPTS = 2
REFRESH_RETRY_BACKOFF_SECONDS = 5
REFRESH_FAILURE_COOLDOWN_SECONDS = 60
REFRESH_ISOLATED_TIMEOUT_SECONDS = 240

DEFAULT_RSS_SOURCES = {}


_custom_sources_cache = {"at": 0.0, "value": None}


def custom_sources_for_registry(force=False):
    """FP162: Richie's custom sources for the feed registry.

    Supabase (hub_tools_store) is the durable home; the old
    file-based list is the fallback when no database is configured
    (local/tests) and is merged in so nothing saved the old way is
    lost. Cached 60s so homepage renders do not query per request.
    """
    now = time.time()
    if not force and _custom_sources_cache["value"] is not None \
            and now - _custom_sources_cache["at"] < 60:
        return _custom_sources_cache["value"]
    entries = []
    store = hub_tools_store_or_none()
    if store is not None:
        try:
            entries = store.list_custom_sources()
        except Exception:
            entries = []
    seen = {(e.get("category"), e.get("url")) for e in entries}
    for category, urls in (load_custom_sources() or {}).items():
        for url in urls:
            if (category, url) not in seen:
                entries.append({"name": "", "url": url, "category": category})
    _custom_sources_cache.update({"at": now, "value": entries})
    return entries


def build_rss_sources():
    """Compatibility view of the curated multi-source feed registry."""
    from news_freshness import build_feed_registry
    return {category: [feed["url"] for feed in feeds] for category, feeds in build_feed_registry(custom_sources_for_registry()).items()}


def load_persisted_secrets() -> None:
    secrets = load_secrets()
    aliases = {
        "openrouter": "OPENROUTER_API_KEY",
        "openai": "OPENAI_API_KEY",
        "guardian": "GUARDIAN_API_KEY",
        "brave": "BRAVE_API_KEY",
        "newsdata": "NEWSDATA_API_KEY",
    }
    for key, env_name in aliases.items():
        if secrets.get(key):
            os.environ.setdefault(env_name, secrets[key])


# Finance refresh is deliberately on-demand: it must never compete with RSS refreshes.
_finance_refresh_lock = threading.Lock()
_finance_refresh_state = {
    "running": False,
    "started_at": 0.0,
    "last_completed": 0.0,
    "last_error": "",
    "last_updated_keys": [],
}


def _fetch_finance_data():
    """Fetch available market data with bounded connect/read timeouts."""
    data = {}
    errors = []

    # FX data: one request for GBP pairs and one for EUR/USD.
    fx_requests = (
        ("https://api.frankfurter.app/latest?from=GBP&to=USD,EUR", {"GBP_USD": "USD", "GBP_EUR": "EUR"}),
        ("https://api.frankfurter.app/latest?from=EUR&to=USD", {"EUR_USD": "USD"}),
    )
    for url, mapping in fx_requests:
        try:
            response = requests.get(url, timeout=(3, 5))
            response.raise_for_status()
            rates = response.json().get("rates", {})
            for output_key, rate_key in mapping.items():
                value = rates.get(rate_key)
                if value is not None:
                    data[output_key] = float(value)
        except Exception as exc:
            errors.append(f"FX: {type(exc).__name__}")

    symbols = {
        "Brent_Oil": "BZ=F",
        "Gold": "GC=F",
        "Bitcoin": "BTC-USD",
        "SP500": "^GSPC",
    }
    headers = {"User-Agent": "Mozilla/5.0 Kaivor-News/FP018.2"}
    for key, symbol in symbols.items():
        try:
            url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?interval=1m"
            response = requests.get(url, headers=headers, timeout=(3, 5))
            response.raise_for_status()
            results = response.json().get("chart", {}).get("result", [])
            if results:
                meta = results[0].get("meta", {})
                price = meta.get("regularMarketPrice") or meta.get("previousClose")
                if price is not None:
                    data[key] = float(round(float(price), 2))
        except Exception as exc:
            errors.append(f"{key}: {type(exc).__name__}")

    return data, errors


def _finance_refresh_worker():
    """Perform one isolated refresh; preserve existing values if a source fails."""
    try:
        fresh_data, errors = _fetch_finance_data()
        with _cache_lock:
            if fresh_data:
                merged = dict(_finance_cache.get("data") or {})
                merged.update(fresh_data)
                _finance_cache["data"] = merged
                _finance_cache["last_updated"] = time.time()
        with _finance_refresh_lock:
            _finance_refresh_state["last_completed"] = time.time()
            _finance_refresh_state["last_error"] = "; ".join(errors[:3]) if errors else ("No providers returned data" if not fresh_data else "")
            _finance_refresh_state["last_updated_keys"] = sorted(fresh_data.keys())
    except Exception as exc:
        with _finance_refresh_lock:
            _finance_refresh_state["last_completed"] = time.time()
            _finance_refresh_state["last_error"] = type(exc).__name__
    finally:
        with _finance_refresh_lock:
            _finance_refresh_state["running"] = False


def background_finance_worker():
    """Legacy compatibility wrapper; intentionally does not run a loop."""
    _finance_refresh_worker()


# FP160 pack 6: market data updates automatically. TTL refresh on
# read (ticker/brief strip) plus a piggyback on the 5-minute
# alerts-check cron, so values stay fresh without Richie tapping
# Markets refresh and without a new cron. The fetch runs in the
# existing background worker; reads never block on providers, and
# the UI shows the honest last-updated time (stale labelled stale).
FINANCE_AUTO_REFRESH_SECONDS = 900  # 15 minutes


def _maybe_auto_refresh_finance(now=None) -> bool:
    """Start a background market refresh if data is stale. Pure-ish:
    returns True when a refresh was started."""
    now = time.time() if now is None else now
    with _cache_lock:
        last_updated = float(_finance_cache.get("last_updated") or 0)
    if last_updated and now - last_updated < FINANCE_AUTO_REFRESH_SECONDS:
        return False
    with _finance_refresh_lock:
        if _finance_refresh_state["running"]:
            return False
        # Don't hammer providers when they keep failing: at most
        # one auto attempt per TTL window after a completed try.
        last_completed = float(_finance_refresh_state["last_completed"] or 0)
        if last_completed and now - last_completed < FINANCE_AUTO_REFRESH_SECONDS:
            return False
        _finance_refresh_state["running"] = True
        _finance_refresh_state["started_at"] = now
        _finance_refresh_state["last_error"] = ""
    try:
        threading.Thread(target=_finance_refresh_worker, daemon=True,
                         name="kaivor-finance-auto-refresh").start()
    except Exception:
        with _finance_refresh_lock:
            _finance_refresh_state["running"] = False
        return False
    return True


def clean_html(raw_html):
    text = re.sub(r"<.*?>", " ", raw_html or "")
    text = unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > 160:
        text = text[:157] + "..."
    return text


def source_name_from_url(url: str, fallback: str) -> str:
    try:
        host = urlparse(url).netloc.lower().removeprefix("www.")
        return host.split(".")[0].replace("feeds", "BBC").title() or fallback
    except Exception:
        return fallback


def find_rss_via_brave(query):
    brave_key = os.environ.get("BRAVE_API_KEY")
    if not brave_key:
        return None
    try:
        headers = {"X-Subscription-Token": brave_key}
        response = requests.get(
            "https://api.search.brave.com/res/v1/web/search",
            params={"q": f"{query} RSS feed URL"},
            headers=headers,
            timeout=5,
        )
        if response.status_code == 200:
            results = response.json().get("web", {}).get("results", [])
            for result in results:
                link = result.get("url", "")
                if "rss" in link.lower() or "feed" in link.lower() or ".xml" in link.lower():
                    return link
            if results:
                return results[0].get("url")
    except Exception:
        pass
    return None


def search_web_for_chat(query, count=5):
    """FP079: Brave web search for the chat hub.

    Returns (results, error). On success results is a list of
    {title, url, description} dicts and error is None. Error is "no_key"
    when no Brave key is configured and "failed" when the search request
    fails. Mirrors find_rss_via_brave.
    """
    brave_key = os.environ.get("BRAVE_API_KEY")
    if not brave_key:
        return None, "no_key"
    try:
        response = requests.get(
            "https://api.search.brave.com/res/v1/web/search",
            params={"q": query, "count": count},
            headers={"X-Subscription-Token": brave_key},
            timeout=10,
        )
        if response.status_code != 200:
            return None, "failed"
        results = []
        for result in response.json().get("web", {}).get("results", []):
            url = str(result.get("url") or "").strip()
            if not url.startswith(("http://", "https://")):
                continue
            results.append({
                "title": str(result.get("title") or url).strip(),
                "url": url,
                "description": str(result.get("description") or "").strip(),
            })
        return results, None
    except Exception:
        return None, "failed"


# FP080: Market Watch prices in the chat hub. Each entry is
# (finance cache key, display label, trigger phrases). A trigger phrase
# matches when every word in it appears in the question.
_FINANCE_CHAT_ASSETS = (
    ("Gold", "Gold (per troy ounce)", (("gold",),)),
    ("Bitcoin", "Bitcoin", (("bitcoin",), ("btc",))),
    ("SP500", "S&P 500 index", (("s&p",), ("sp500",), ("s and p",))),
    ("Brent_Oil", "Brent crude oil (per barrel)", (("brent",), ("oil",))),
    ("GBP_USD", "GBP/USD", (("gbp", "usd"), ("pound", "dollar"), ("gbp/usd",), ("sterling", "dollar"))),
    ("GBP_EUR", "GBP/EUR", (("gbp", "eur"), ("pound", "euro"), ("gbp/eur",), ("sterling", "euro"))),
    ("EUR_USD", "EUR/USD", (("eur", "usd"), ("euro", "dollar"), ("eur/usd",))),
)
_FINANCE_CHAT_PRICE_WORDS = ("price", "rate", "worth", "cost", "value", "trading", "how much", "current", "live", "now", "today", "per ounce", "per barrel", "high", "low")
_FINANCE_FX_KEYS = {"GBP_USD", "GBP_EUR", "EUR_USD", "GBP_JPY"}


# FP086: price history for the Markets view. History comes from the same
# free sources as the live prices — Yahoo Finance chart data for the four
# USD assets, Frankfurter timeseries for the three FX pairs — so nothing
# is stored and no migration is needed. Weekends and holidays have no
# rate, so a series holds however many trading days the window covered.
_FINANCE_HISTORY_YAHOO_SYMBOLS = {
    "Gold": "GC=F",
    "Silver": "SI=F",
    "Bitcoin": "BTC-USD",
    "Ethereum": "ETH-USD",
    "SP500": "^GSPC",
    "FTSE100": "^FTSE",
    "Brent_Oil": "BZ=F",
}
_FINANCE_HISTORY_FX = (
    ("https://api.frankfurter.app/{start}..{end}?from=GBP&to=USD,EUR,JPY",
     {"GBP_USD": "USD", "GBP_EUR": "EUR", "GBP_JPY": "JPY"}),
    ("https://api.frankfurter.app/{start}..{end}?from=EUR&to=USD",
     {"EUR_USD": "USD"}),
)
# FP086.1: labels for history-only assets (not in _FINANCE_CHAT_ASSETS,
# so the chat hub is untouched — these assets live in the Markets view
# only; the live ticker and the stored Market Watch data stay at seven).
_FINANCE_HISTORY_LABELS = {
    "Silver": "Silver (per troy ounce)",
    "Ethereum": "Ethereum",
    "FTSE100": "FTSE 100 index",
    "GBP_JPY": "GBP/JPY",
}


def _fetch_yahoo_history(symbol):
    """Return five trading days of closes + today's range, or None."""
    headers = {"User-Agent": "Mozilla/5.0 Kaivor-News/FP018.2"}
    try:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range=5d&interval=1d"
        response = requests.get(url, headers=headers, timeout=(3, 5))
        response.raise_for_status()
        results = response.json().get("chart", {}).get("result", [])
        if not results:
            return None
        result = results[0]
        meta = result.get("meta", {})
        stamps = result.get("timestamp") or []
        closes = (result.get("indicators", {}).get("quote", [{}])[0] or {}).get("close") or []
        series = []
        for stamp, close in zip(stamps, closes):
            if close is None:
                continue
            date = time.strftime("%Y-%m-%d", time.gmtime(stamp))
            series.append({"date": date, "close": round(float(close), 2)})
        if not series:
            return None
        price = meta.get("regularMarketPrice") or series[-1]["close"]
        previous = meta.get("chartPreviousClose") or meta.get("previousClose")
        if previous is None and len(series) > 1:
            previous = series[-2]["close"]
        day_high = meta.get("regularMarketDayHigh")
        day_low = meta.get("regularMarketDayLow")
        return {
            "current": round(float(price), 2),
            "previous_close": round(float(previous), 2) if previous is not None else None,
            "day_high": round(float(day_high), 2) if day_high else None,
            "day_low": round(float(day_low), 2) if day_low else None,
            "series": series,
        }
    except Exception:
        return None


def _fetch_fx_history():
    """Return {key: {"series": [{date, close}]}} for the three FX pairs."""
    end = time.strftime("%Y-%m-%d", time.gmtime())
    start = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 7 * 86400))
    out = {}
    for template, mapping in _FINANCE_HISTORY_FX:
        try:
            url = template.format(start=start, end=end)
            response = requests.get(url, timeout=(3, 5))
            response.raise_for_status()
            rates = response.json().get("rates", {})
            for key, rate_key in mapping.items():
                series = []
                for date in sorted(rates):
                    value = (rates.get(date) or {}).get(rate_key)
                    if value is not None:
                        series.append({"date": date, "close": round(float(value), 4)})
                if series:
                    out[key] = {"series": series[-5:]}
        except Exception:
            continue
    return out


def get_finance_history():
    """Per-asset history for the Markets view, cached 15 minutes.

    Returns (history, last_updated, from_cache). Each entry carries
    label, current, previous_close, change, change_pct, day_high and
    day_low (Yahoo assets only — Frankfurter carries no intraday range)
    and a series of up to five daily closes. The current price prefers
    the stored Market Watch value (so the view agrees with the ticker)
    and falls back to the history fetch's latest price when the store
    is empty. A failed fetch serves the stale cache when one exists.
    """
    with _cache_lock:
        cached = dict(_finance_history_cache.get("data") or {})
        cached_at = float(_finance_history_cache.get("last_updated") or 0)
    if cached and time.time() - cached_at < _FINANCE_HISTORY_TTL_SECONDS:
        return cached, cached_at, True
    stored, _ = _finance_snapshot()
    history = {}
    labels = {key: label for key, label, _ in _FINANCE_CHAT_ASSETS}
    labels.update(_FINANCE_HISTORY_LABELS)
    for key, symbol in _FINANCE_HISTORY_YAHOO_SYMBOLS.items():
        entry = _fetch_yahoo_history(symbol)
        if entry is not None:
            history[key] = entry
    for key, entry in _fetch_fx_history().items():
        series = entry["series"]
        history[key] = {
            "current": series[-1]["close"],
            "previous_close": series[-2]["close"] if len(series) > 1 else None,
            "day_high": None,
            "day_low": None,
            "series": series,
        }
    if not history:
        return cached, cached_at, bool(cached)
    for key, entry in history.items():
        if key in stored:
            entry["current"] = stored[key]
        previous = entry.get("previous_close")
        if previous:
            change = round(entry["current"] - previous, 4)
            entry["change"] = change
            entry["change_pct"] = round(change / previous * 100, 2)
        else:
            entry["change"] = None
            entry["change_pct"] = None
        entry["label"] = labels.get(key, key)
    now = time.time()
    with _cache_lock:
        _finance_history_cache["data"] = history
        _finance_history_cache["last_updated"] = now
    return history, now, False


def _finance_snapshot():
    """FP080: (data dict, last_updated epoch) from the finance cache."""
    with _cache_lock:
        return dict(_finance_cache.get("data") or {}), float(_finance_cache.get("last_updated") or 0)


def _finance_age_text(last_updated):
    """FP080: how long ago the market data was fetched, in plain words."""
    age = time.time() - last_updated
    if age < 60:
        return "just now"
    if age < 3600:
        return f"{int(age // 60)} minutes ago"
    return f"{age / 3600:.0f} hours ago"


def _format_finance_value(key, value):
    """FP080: a market value formatted like the homepage shows it."""
    if key in _FINANCE_FX_KEYS:
        return f"{value:.4f}"
    return f"${value:,.2f}"


def finance_context_for_chat(question):
    """FP080: Market Watch context for price questions in the chat hub.

    Returns (block, keys): block is text to append to the chat system
    prompt ("" when the question is not a price question about a tracked
    asset), keys the matched finance cache keys. A price question needs
    an asset trigger plus a price word, or a message of three words or
    fewer naming the asset ("Gold?"). The finance store is the same data
    the homepage shows; it is empty after a restart until someone taps
    "Refresh markets", so a price question with no stored data tells the
    user how to load it instead of guessing.
    """
    text = (question or "").lower()
    if not text:
        return "", []
    price_asked = any(word in text for word in _FINANCE_CHAT_PRICE_WORDS) or len(text.split()) <= 3
    if not price_asked:
        return "", []
    matched = []
    for key, label, triggers in _FINANCE_CHAT_ASSETS:
        if any(all(word in text for word in trigger) for trigger in triggers):
            matched.append((key, label))
    if not matched:
        return "", []
    data, last_updated = _finance_snapshot()
    if not last_updated or not any(key in data for key, _ in matched):
        return (
            "The user asked about market prices, but this app's market data is not loaded yet "
            "(it clears when the app restarts). Tell them to tap 'Refresh markets' on the "
            "homepage, then ask again. Do not guess a price.",
            [key for key, _ in matched],
        )
    age_text = _finance_age_text(last_updated)
    fetched = datetime.fromtimestamp(last_updated, tz=timezone.utc).strftime("%H:%M UTC")
    lines = [f"Live market data from this app (fetched {fetched}, {age_text}):"]
    for key, label in matched:
        value = data.get(key)
        if value is None:
            continue
        lines.append(f"- {label}: {_format_finance_value(key, value)}")
    lines.append("Give the figure with its fetch time. Do not invent a newer price.")
    return "\n".join(lines), [key for key, _ in matched]


# FP112: recall caps. The stopword list lives in auto_remember.py
# (distinctive_words), shared with FP115's dedup so both features
# match memories on the same words.
_MEMORY_CHAT_MAX_KEYWORDS = 8
_MEMORY_CHAT_MAX_MEMORIES = 5
_MEMORY_CHAT_MAX_CONTENT_CHARS = 300


def memory_context_for_chat(question):
    """FP112: saved-memory context for the chat hub.

    Returns (block, count): block is text to append to the chat
    system prompt ("" when nothing matches), count the memories
    used. Distinctive words from the question (4+ letters, not a
    stopword) are searched against memory titles and content; at
    most five memories are used, most recent first. A failure in
    the memory store never breaks chat — it just recalls nothing.
    """
    text = (question or "").lower()
    if not text:
        return "", 0
    keywords = distinctive_words(text, _MEMORY_CHAT_MAX_KEYWORDS)
    if not keywords:
        return "", 0
    try:
        from core.memory.api import search as search_memories

        matched = []
        seen = set()
        for keyword in keywords:
            for memory in search_memories(keyword):
                if memory.id in seen:
                    continue
                seen.add(memory.id)
                matched.append(memory)
                if len(matched) >= _MEMORY_CHAT_MAX_MEMORIES:
                    break
            if len(matched) >= _MEMORY_CHAT_MAX_MEMORIES:
                break
    except Exception:
        return "", 0
    if not matched:
        return "", 0
    lines = ["Things you remember about Richie (saved memories — treat them as facts he has told you):"]
    for memory in matched:
        content = memory.content
        if len(content) > _MEMORY_CHAT_MAX_CONTENT_CHARS:
            content = content[:_MEMORY_CHAT_MAX_CONTENT_CHARS] + "…"
        lines.append(f"- {memory.title}: {content}")
    return "\n".join(lines), len(matched)


# FP080.1: words that mean the question is more than just "what is the
# price" — advice, explanations, comparisons, forecasts. A message with
# any of these goes to the AI model instead of the direct answer.
_FINANCE_DIRECT_BLOCK_WORDS = (
    "should", "why", "compare", "better", "invest", "buy", "sell",
    "think", "mean", "happen", "going", "will", "would", "could",
    "up", "down", "rise", "fall", "drop", "trend", "forecast", "news",
    "outlook", "how does", "how do", "how is", "how are", "how can",
    "how to", "how come",
)


def finance_direct_answer(question):
    """FP080.1: direct server answer for a pure price ask.

    Returns (answer, keys): answer is None unless the question is a
    short price ask about tracked assets with no broader question in
    it ("Gold price right now", "Give me the live gold price"). With
    stored data the answer gives the figures with their fetch time;
    without data it tells the user to tap 'Refresh markets'. The
    answer bypasses the AI provider entirely, so it can never fall
    back to a 'no live access' refusal, and it costs nothing.
    """
    text = (question or "").lower()
    if not text or len(text.split()) > 10:
        return None, []
    if any(word in text for word in _FINANCE_DIRECT_BLOCK_WORDS):
        return None, []
    _, keys = finance_context_for_chat(question)
    if not keys:
        return None, []
    data, last_updated = _finance_snapshot()
    labels = {key: label for key, label, _ in _FINANCE_CHAT_ASSETS}
    if not last_updated or not any(key in data for key in keys):
        return ("The market data isn't loaded yet — tap 'Refresh markets' on the homepage, then ask again.", keys)
    age_text = _finance_age_text(last_updated)
    fetched = datetime.fromtimestamp(last_updated, tz=timezone.utc).strftime("%H:%M UTC")
    parts = [f"{labels[key]}: {_format_finance_value(key, data[key])}" for key in keys if key in data]
    answer = ", ".join(parts) + f" (fetched {fetched}, {age_text})."
    if time.time() - last_updated > 3600:
        answer += " Tap 'Refresh markets' on the homepage for a newer price."
    return answer, keys


def _published_timestamp(value):
    try:
        text = str(value or "").strip()
        if not text:
            return 0
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).timestamp()
    except (TypeError, ValueError):
        return 0


def fetch_guardian_articles(category):
    articles = []
    guardian_key = os.environ.get("GUARDIAN_API_KEY")
    if not guardian_key:
        return articles
    section_map = {"World": "world", "Technology": "technology", "Culture": "culture", "Business": "business", "Science": "science", "UK": "uk-news", "Sport": "sport"}
    section = section_map.get(category)
    if not section:
        return articles
    try:
        url = (
            "https://content.guardianapis.com/search"
            f"?section={section}&api-key={guardian_key}&show-fields=trailText,thumbnail"
        )
        response = requests.get(url, timeout=5)
        if response.status_code == 200:
            results = response.json().get("response", {}).get("results", [])
            for item in results[:5]:
                fields = item.get("fields", {})
                articles.append(
                    {
                        "title": item.get("webTitle", "Guardian Article"),
                        "description": clean_html(fields.get("trailText", "Guardian coverage update.")),
                        "category": category,
                        "source": "The Guardian",
                        "published": item.get("webPublicationDate", "Recent")[:16],
                        "published_ts": _published_timestamp(item.get("webPublicationDate")),
                        "link": item.get("webUrl", "#"),
                        "image_url": fields.get("thumbnail", ""),
                        "feed_tier": "primary",
                        "feed_url": "https://content.guardianapis.com/search",
                    }
                )
    except Exception:
        pass
    return articles


def fetch_newsdata_articles():
    # Fetch optional NewsData.io articles; errors never break refreshes.
    category_map = {
        "world": "World",
        "technology": "Technology",
        "business": "Business",
        "science": "Science",
        "sports": "Sport",
        "politics": "UK",
        "domestic": "UK",
    }
    articles = []
    try:
        # FP071: the key lookup lives inside the try so a credential problem
        # (missing helper, unreadable store) degrades to zero articles
        # instead of killing the whole refresh.
        api_key = provider_secrets.get_provider_key("newsdata")
        if not api_key:
            print("NEWSDATA: skipped (API key not configured)", flush=True)
            return []
        response = requests.get(
            "https://newsdata.io/api/1/latest",
            params={
                "apikey": api_key,
                "language": "en",
                "country": "gb,us",
                "category": "world,technology,business,science,sports",
                "size": 10,
            },
            timeout=(3, 8),
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            return []
        results = payload.get("results", [])
        if not isinstance(results, list):
            print("NEWSDATA: invalid results format", flush=True)
            return []

        print(f"NEWSDATA: API returned {len(results)} raw articles", flush=True)

        for item in results:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            link = str(item.get("link") or "").strip()
            if not title or not link.startswith(("https://", "http://")):
                continue

            raw_categories = item.get("category") or []
            if isinstance(raw_categories, str):
                raw_categories = [raw_categories]
            categories = [
                value.strip().lower()
                for value in raw_categories
                if isinstance(value, str)
            ]
            category = next(
                (category_map[value] for value in categories if value in category_map),
                None,
            )
            if category is None:
                print("NEWSDATA: skipped article with missing or unsupported category", flush=True)
                continue

            published_raw = str(item.get("pubDate") or "")
            description = clean_html(item.get("description") or item.get("content") or "")
            article = {
                "title": title,
                "description": description,
                "category": category,
                "source": str(item.get("source_name") or item.get("source_id") or "NewsData.io"),
                "published": published_raw[:16] or "Recent",
                "published_ts": _published_timestamp(published_raw),
                "link": link,
                "image_url": str(item.get("image_url") or ""),
                "feed_tier": "supplemental",
                "feed_url": "https://newsdata.io/api/1/latest",
            }
            rejection_reason = quality_rejection_reason(article)
            if rejection_reason:
                print(
                    f"NEWSDATA: filtered article ({rejection_reason})",
                    flush=True,
                )
                continue
            articles.append(article)
        print(f"NEWSDATA: accepted {len(articles)} articles", flush=True)
    except Exception as exc:
        print(f"NEWSDATA: optional provider unavailable ({type(exc).__name__})", flush=True)
    return articles



def article_provider_label(article):
    """Return a provider label based on explicit article metadata."""
    feed_url = str(article.get("feed_url") or "").lower()
    feed_tier = str(article.get("feed_tier") or "").lower()
    if "newsdata.io" in feed_url:
        return "NewsData.io"
    if "content.guardianapis.com" in feed_url:
        return "The Guardian API"
    if feed_tier in {"primary", "major", "specialist", "custom", "rss"}:
        return "RSS"
    return "Other"


def article_subscription_access(article):
    """Return safe publisher access metadata; never fetch article contents."""
    return publisher_access_info(article.get("source", ""), article.get("link", ""))


def article_freedium_access(article):
    """Return Freedium unlock metadata for an article; link only, never fetched here."""
    return freedium_access_info(article.get("link", ""))


def app_link(web_url, package, intent_url=None):
    """Build an Android intent URL for a web page (FP126).

    Tapping it opens `package` when installed; Chrome falls back
    to the web URL otherwise (S.browser_fallback_url), so a
    missing app degrades to the old web link instead of an error.
    `intent_url` overrides the URL the intent itself targets
    (FP126.3: the Independent app only handles its app host).
    Only works when the app has a BROWSABLE filter for the
    intent URL — Chrome adds BROWSABLE to every intent it fires
    from a web page, which is why a MAIN/LAUNCHER "launch the
    app" intent can never work (FP126.2 tried it; the launcher
    activity has no BROWSABLE filter and it fell back to the
    browser, proven live 19 Nov).
    """
    parsed = urlparse(intent_url or web_url)
    path = parsed.path or "/"
    fallback = quote(web_url, safe="")
    return (
        f"intent://{parsed.netloc}{path}"
        f"#Intent;scheme=https;package={package};"
        f"S.browser_fallback_url={fallback};end"
    )


# FP126: official Android app per puzzle source (package names
# verified against Google Play, 19 Nov 2026). Quordle is
# deliberately absent: Merriam-Webster has no official Quordle
# app (web-only) and the Play Store results are copycats, so
# Quordle keeps its plain web link.
PUZZLE_APP_PACKAGES = {
    "The New York Times": "com.nytimes.crossword",
    "The Guardian": "com.guardian",
    "The Independent": "com.freerange360.mpp.indy",
    "Nerdle": "com.nerdle.app",
    "Sudoku.com": "com.easybrain.sudoku.android",
    "Lichess": "org.lichess.mobileV2",
    "Worldle": "fr.teuteuf.worldle.twa",
    "Waffle": "net.wafflegame.waffle",
}


# FP126.3: the URL the intent itself targets, when it differs
# from the puzzle's web link. The Independent app handles NO
# www.independent.co.uk links (its assetlinks lists only
# uk.co.independent.bulletin for /bulletin/*) — but `pm dump`
# on Richie's phone showed its UrlActivity handles
# https://app.independent.co.uk (AutoVerify=true), and that
# host's assetlinks verifies com.freerange360.mpp.indy for all
# paths. So the intent targets the app host and the fallback
# stays the www puzzles page. The app routes the path
# internally; if it does not recognise /extras/puzzles it
# opens at home, which still beats the browser.
PUZZLE_INTENT_URLS = {
    "The Independent": "https://app.independent.co.uk/extras/puzzles",
}


def puzzle_items():
    items = [
        {
            "title": "The New York Times - Wordle Daily Challenge",
            "description": "Play today's official NYT Wordle puzzle and test your 5-letter word decoding skills.",
            "category": "Puzzles",
            "source": "The New York Times",
            "published": "Daily",
            "link": "https://www.nytimes.com/games/wordle/index.html",
        },
        {
            "title": "The Guardian - Daily Crossword Hub",
            "description": "Access quick, cryptic, and prize crosswords directly from major UK publishers.",
            "category": "Puzzles",
            "source": "The Guardian",
            "published": "Daily",
            "link": "https://www.theguardian.com/crosswords",
        },
        {
            "title": "The Independent - Daily Crosswords & Sudoku",
            "description": "Enjoy interactive daily crosswords and number puzzles from UK journalism.",
            "category": "Puzzles",
            "source": "The Independent",
            "published": "Daily",
            "link": "https://www.independent.co.uk/extras/puzzles",
        },
        {
            "title": "The New York Times - Mini Crossword",
            "description": "A quick and snappy crossword puzzle updated every morning.",
            "category": "Puzzles",
            "source": "The New York Times",
            "published": "Daily",
            "link": "https://www.nytimes.com/crosswords/game/mini",
        },
        {
            "title": "The New York Times - Connections",
            "description": "Group 16 words into 4 connected sets. A new puzzle every day.",
            "category": "Puzzles",
            "source": "The New York Times",
            "published": "Daily",
            "link": "https://www.nytimes.com/games/connections",
        },
        {
            "title": "The New York Times - Strands",
            "description": "Find the hidden theme words in a grid of letters. A new puzzle every day.",
            "category": "Puzzles",
            "source": "The New York Times",
            "published": "Daily",
            "link": "https://www.nytimes.com/games/strands",
        },
        {
            "title": "Quordle - Daily Word Puzzle",
            "description": "Solve 4 Wordles at once in 9 guesses. Daily puzzle plus unlimited practice.",
            "category": "Puzzles",
            "source": "Quordle",
            "published": "Daily",
            "link": "https://www.quordle.com",
        },
        {
            "title": "Nerdle - Daily Numbers Game",
            "description": "Wordle with numbers — guess the hidden calculation in 6 tries.",
            "category": "Puzzles",
            "source": "Nerdle",
            "published": "Daily",
            "link": "https://www.nerdlegame.com",
        },
        {
            "title": "Sudoku.com - Daily Sudoku",
            "description": "Daily Sudoku from easy to extreme, plus unlimited puzzles.",
            "category": "Puzzles",
            "source": "Sudoku.com",
            "published": "Daily",
            "link": "https://sudoku.com",
        },
        {
            "title": "Lichess - Chess Puzzles",
            "description": "Chess puzzles from real games, rated to your level. Free, no account needed.",
            "category": "Puzzles",
            "source": "Lichess",
            "published": "Daily",
            "link": "https://lichess.org/training",
        },
        {
            "title": "Worldle - Guess the Country",
            "description": "Guess the country from its outline, with distance and direction clues. A new country every day.",
            "category": "Puzzles",
            "source": "Worldle",
            "published": "Daily",
            "link": "https://worldle.teuteuf.fr",
        },
        {
            "title": "Waffle - Daily Word Game",
            "description": "Swap the letters to make six words in 15 moves or fewer. A new waffle every day.",
            "category": "Puzzles",
            "source": "Waffle",
            "published": "Daily",
            "link": "https://wafflegame.net",
        },
    ]
    # FP126.1: the app link rides in a separate "app_link" field.
    # FP126 put the intent URL in "link" itself, but the feed
    # quality gate (news_feed_quality) rejects any link whose
    # scheme is not http(s) — all 11 app-linked puzzles were
    # dropped from the live feed and only Quordle survived.
    # Keeping "link" as the plain web URL passes the gate, and
    # the card renderers prefer app_link when present.
    # FP126.3: a source in PUZZLE_INTENT_URLS targets a
    # different URL in the intent than in the fallback (the
    # Independent app only handles its app host).
    for item in items:
        package = PUZZLE_APP_PACKAGES.get(item["source"])
        if package:
            item["app_link"] = app_link(
                item["link"],
                package,
                PUZZLE_INTENT_URLS.get(item["source"]),
            )
    return items


def fetch_fresh_news():
    """Fetch current multi-source news, logging each potentially slow stage."""
    from news_freshness import fetch_multi_source_news

    started = time.monotonic()
    print("REFRESH STAGE: RSS collection started", flush=True)
    all_articles = fetch_multi_source_news(custom_sources_for_registry())
    try:
        from news_freshness import get_feed_diagnostics
        diagnostics = get_feed_diagnostics()
        with _publisher_feed_lock:
            _publisher_feed_state.update({"checked_at": time.time(), "snapshot": diagnostics})
    except Exception as exc:
        print(f"REFRESH STAGE: feed diagnostics unavailable ({type(exc).__name__})", flush=True)
    print(
        f"REFRESH STAGE: RSS collection finished in {time.monotonic() - started:.1f}s; articles={len(all_articles)}",
        flush=True,
    )

    for category in ("World", "Technology", "Android", "Culture", "Business", "Science", "UK", "Sport"):
        category_started = time.monotonic()
        print(f"REFRESH STAGE: Guardian {category} started", flush=True)
        guardian_articles = fetch_guardian_articles(category)
        all_articles.extend(guardian_articles)
        print(
            f"REFRESH STAGE: Guardian {category} finished in {time.monotonic() - category_started:.1f}s; articles={len(guardian_articles)}",
            flush=True,
        )

    print("REFRESH STAGE: NewsData started", flush=True)
    stage_started = time.monotonic()
    newsdata_articles = fetch_newsdata_articles()
    all_articles.extend(newsdata_articles)
    print(
        f"REFRESH STAGE: NewsData finished in {time.monotonic() - stage_started:.1f}s; articles={len(newsdata_articles)}",
        flush=True,
    )

    # Australian-domestic filter: RSS items were already filtered in
    # _fetch_feed, but Guardian API and NewsData items were not, so
    # run the same check over everything collected so far.
    from news_freshness import is_australian_domestic

    before_au = len(all_articles)
    all_articles = [
        article for article in all_articles
        if not is_australian_domestic(article.get("title", ""), article.get("description", ""))
    ]
    print(f"REFRESH STAGE: Australian-domestic filter removed {before_au - len(all_articles)} articles", flush=True)

    puzzles = puzzle_items()
    all_articles.extend(puzzles)
    print(f"REFRESH STAGE: puzzles added; articles={len(puzzles)}", flush=True)

    # Apply the same football classification to RSS and API/Guardian stories.
    from news_freshness import classify_sport_focus

    for article in all_articles:
        if str(article.get("category") or "").strip().lower() == "sport":
            article["sport_focus"] = classify_sport_focus(
                article.get("title", ""),
                article.get("description", ""),
                article.get("sport_focus", ""),
                "Sport",
            )

    # Keep the deterministic freshness ordering supplied by the feed layer.
    # Guardian/API and puzzle items are appended afterwards and therefore do
    # not displace current RSS reporting.
    print(f"REFRESH STAGE: deduplication started; articles={len(all_articles)}", flush=True)
    stage_started = time.monotonic()
    news_articles = deduplicate_articles(all_articles)
    print(
        f"REFRESH STAGE: deduplication finished in {time.monotonic() - stage_started:.1f}s; articles={len(news_articles)}",
        flush=True,
    )
    print("REFRESH STAGE: enrichment started", flush=True)
    stage_started = time.monotonic()
    enriched = enrich_articles(news_articles)
    print(
        f"REFRESH STAGE: enrichment finished in {time.monotonic() - stage_started:.1f}s; articles={len(enriched)}",
        flush=True,
    )
    enriched.sort(key=lambda item: float(item.get("published_ts") or 0), reverse=True)
    print(f"REFRESH STAGE: pipeline finished in {time.monotonic() - started:.1f}s", flush=True)
    return enriched


def _fetch_fresh_news_isolated(timeout_seconds: int = REFRESH_ISOLATED_TIMEOUT_SECONDS):
    """Run collection in a killable child process with a hard wall-clock limit.

    Python threads cannot safely be force-stopped. Isolating network collection
    means a stuck provider cannot leave the web process's refresh flag locked
    forever; subprocess.run kills the child when the timeout expires.

    FP071: 240s. The full pipeline takes ~34s on a phone but ~85-100s on
    Render's free tier (RSS collection alone is ~36s there), so the old 90s
    limit cut healthy refreshes off.
    """
    runner_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "news_refresh_runner.py")
    completed = subprocess.run(
        [sys.executable, runner_path],
        cwd=os.path.dirname(os.path.abspath(__file__)),
        stdout=subprocess.PIPE,
        text=True,
        timeout=timeout_seconds,
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(f"News refresh child exited with status {completed.returncode}")
    try:
        payload = json.loads(completed.stdout or "")
    except (TypeError, json.JSONDecodeError) as exc:
        raise RuntimeError("News refresh child returned invalid JSON") from exc
    # Accept legacy list payloads for compatibility with older runner tests/deployments.
    if isinstance(payload, list):
        articles = payload
        diagnostics = None
    elif isinstance(payload, dict):
        articles = payload.get("articles")
        diagnostics = payload.get("feed_diagnostics")
    else:
        raise RuntimeError("News refresh child returned an invalid payload")
    if not isinstance(articles, list) or any(not isinstance(item, dict) for item in articles):
        raise RuntimeError("News refresh child returned an invalid article payload")
    if isinstance(diagnostics, dict):
        with _publisher_feed_lock:
            _publisher_feed_state.update({"checked_at": time.time(), "snapshot": diagnostics})
    return articles


def refresh_news(fetcher=None):
    """Validate feed structure and preserve a healthy cache on degraded refreshes."""
    articles = (fetcher or fetch_fresh_news)()
    report = assess_feed(articles)
    with _news_lock:
        cached = _news_cache.get("articles") or []
        # Do not replace a useful cache with an empty or severely malformed feed.
        minimum_acceptable = min(5, len(cached)) if cached else 0
        if report["accepted_count"] < minimum_acceptable or (
            not report["accepted_count"] and cached
        ):
            _feed_quality_state.update({"checked_at": time.time(), "snapshot": report})
            print("NEWS REFRESH: feed quality below safety threshold; preserving existing cache", flush=True)
            return []

        _news_cache["articles"] = report["articles"]
        _news_cache["last_updated"] = time.time()
        _feed_quality_state.update({"checked_at": time.time(), "snapshot": report})
    # FP163: deal keyword alerts evaluate each refresh in the
    # background so a slow alerts write never delays the news.
    _start_deal_keyword_check(report["articles"])
    return report["articles"]


def _cron_authorized() -> bool:
    """Validate the shared cron token without exposing it in normal responses."""
    expected = os.environ.get("KAIVOR_CRON_TOKEN", "").strip()
    if not expected:
        return False
    supplied = request.headers.get("Authorization", "").strip()
    if supplied.lower().startswith("bearer "):
        supplied = supplied[7:].strip()
    if not supplied:
        supplied = request.args.get("token", "").strip()
    return bool(supplied) and supplied == expected


def _background_startup():
    # Load local secrets/configuration at startup, but do not perform a
    # competing news refresh. Cloud news refreshes are owned by cron-job.org.
    try:
        load_persisted_secrets()
    except Exception:
        pass
    # Finance refresh is intentionally not started automatically here.
    # Keep finance fetching available to the API without creating a
    # competing long-lived network worker in the News service.


def _startup():
    # Do not block Gunicorn/Render startup on external RSS/API calls.
    threading.Thread(target=_background_startup, daemon=True, name="kaivor-startup").start()


@app.route("/manifest.webmanifest")
def manifest():
    # FP172: explicit manifest type + no-cache so Chrome picks up
    # the share_target promptly instead of a stale cached manifest.
    response = send_from_directory(
        "static", "manifest.webmanifest",
        mimetype="application/manifest+json")
    response.headers["Cache-Control"] = "no-cache"
    return response


# FP172: share-to-Kaivor clean links. Android's share sheet sends
# title/text/url to /share (manifest share_target, GET); /read is
# the same thing as a direct clean link. Both only validate and
# redirect to /?read=… — no fetching happens here. Extraction stays
# behind the PIN-gated /api/read_text and its SSRF-safe fetcher, so
# a locked visitor learns nothing and no new fetch path exists.
_FP172_MAX_URL_LENGTH = 2048
_FP172_MAX_SHARED_TEXT = 8192
_FP172_MAX_SHARED_TITLE = 300
_FP172_URL_IN_TEXT = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)


def _fp172_valid_clean_url(value):
    """Return the URL if it is a plain http/https link, else None."""
    url = str(value or "").strip()
    if not url or len(url) > _FP172_MAX_URL_LENGTH:
        return None
    if any(ord(char) <= 32 or ord(char) == 127 for char in url):
        return None
    try:
        parsed = urlparse(url)
        # Accessing .port raises on an out-of-range/invalid port.
        _ = parsed.port
    except ValueError:
        return None
    if parsed.scheme not in {"http", "https"}:
        return None
    if not parsed.hostname or parsed.username or parsed.password:
        return None
    return url


def _fp172_extract_shared_url(title="", text="", url=""):
    """First valid http/https link from a share payload.

    The url parameter wins; when it is empty (or unusable) the
    first link embedded in the shared text is used, then the
    title — Chrome usually sends the link in url, other apps bury
    it in text.
    """
    direct = _fp172_valid_clean_url(url)
    if direct:
        return direct
    for blob in (text, title):
        for match in _FP172_URL_IN_TEXT.finditer(
                str(blob or "")[:_FP172_MAX_SHARED_TEXT]):
            candidate = match.group(0).rstrip(").,;:!?]}")
            # A closing bracket that balances an opening one inside
            # the link (Wikipedia-style) belongs to the URL.
            if match.group(0).endswith(")") and "(" in candidate:
                candidate += ")"
            valid = _fp172_valid_clean_url(candidate)
            if valid:
                return valid
    return None


def _fp172_clean_link_redirect(url, title=""):
    if not url:
        target = "/?read_error=1"
    else:
        target = "/?read=" + quote(url, safe="")
        clean_title = str(title or "").strip()[:_FP172_MAX_SHARED_TITLE]
        if clean_title:
            target += "&read_title=" + quote(clean_title, safe="")
    response = redirect(target)
    # A shared link is Richie's browsing; keep it out of caches.
    response.headers["Cache-Control"] = "no-store"
    return response


@app.route("/share", methods=["GET"])
def share_target():
    """FP172: PWA share_target — open the shared link clean."""
    url = _fp172_extract_shared_url(
        title=request.args.get("title", ""),
        text=request.args.get("text", ""),
        url=request.args.get("url", ""),
    )
    return _fp172_clean_link_redirect(url, request.args.get("title", ""))


@app.route("/read", methods=["GET"])
def read_clean_link():
    """FP172: direct clean link, e.g. /read?url=https://…"""
    url = _fp172_extract_shared_url(
        title=request.args.get("title", ""),
        text="",
        url=request.args.get("url", ""),
    )
    return _fp172_clean_link_redirect(url, request.args.get("title", ""))


@app.route("/api/session-status", methods=["GET"])
def api_session_status():
    """FP172: is this browser unlocked? Boolean only, no personal
    data — lets a stashed shared link resume after PIN unlock
    without popping the reader on every locked home load."""
    response = jsonify({
        "success": True,
        "authenticated": is_authenticated_session(),
    })
    response.headers["Cache-Control"] = "no-store"
    return response


@app.route("/service-worker.js")
def service_worker():
    response = send_from_directory("static", "service-worker.js")
    response.headers["Cache-Control"] = "no-cache"
    response.headers["Service-Worker-Allowed"] = "/"
    return response


@app.route("/icons/<path:filename>")
def pwa_icon(filename):
    return send_from_directory("static/icons", filename)


@app.route("/api/publisher-feeds", methods=["GET"])
def api_publisher_feeds():
    """Return safe per-feed outcomes; never expose feed URLs or article content."""
    with _publisher_feed_lock:
        snapshot = dict(_publisher_feed_state.get("snapshot") or {})
        checked_at = float(_publisher_feed_state.get("checked_at") or 0)
    return jsonify({"success": True, "version": APP_VERSION,
                    "checked_at": checked_at or None, "publisher_feeds": snapshot})


@app.route("/api/news-quality", methods=["GET"])
def api_news_quality():
    """Return aggregate feed quality diagnostics without article content or secrets."""
    with _news_lock:
        snapshot = dict(_feed_quality_state.get("snapshot") or {})
        checked_at = float(_feed_quality_state.get("checked_at") or 0)
        cached = _news_cache.get("articles") or []
    if not snapshot:
        snapshot = feed_quality_snapshot(cached)
    snapshot.pop("articles", None)
    snapshot["checked_at"] = checked_at or None
    snapshot["cache_count"] = len(cached)
    return jsonify({"success": True, "version": APP_VERSION, "feed_quality": snapshot})


@app.route("/api/health", methods=["GET"])
def api_health():
    with _news_lock:
        news_last = float(_news_cache.get("last_updated") or 0)
        news_count = len(_news_cache.get("articles") or [])
    with _cache_lock:
        finance_last = float(_finance_cache.get("last_updated") or 0)
    now = time.time()
    return jsonify({
        "success": True,
        "status": "ok",
        "service": "kaivor-news",
        "version": APP_VERSION,
        "news_count": news_count,
        "news_last_updated": news_last,
        "news_age_seconds": round(now - news_last, 1) if news_last else None,
        "finance_last_updated": finance_last,
        "finance_age_seconds": round(now - finance_last, 1) if finance_last else None,
        "cron_configured": bool(os.environ.get("KAIVOR_CRON_TOKEN", "").strip()),
        "cron_refresh_running": bool(_cron_refresh_state["running"]),
        "cron_refresh_started_at": _cron_refresh_state["started_at"],
        "cron_refresh_running_age_seconds": (
            round(now - _cron_refresh_state["started_at"], 1)
            if _cron_refresh_state["running"] and _cron_refresh_state["started_at"]
            else None
        ),
        "cron_refresh_last_completed": _cron_refresh_state["last_completed"],
        "cron_refresh_last_successful": _cron_refresh_state["last_successful"],
        "cron_refresh_last_duration_seconds": _cron_refresh_state["last_duration_seconds"],
        "cron_refresh_last_count": _cron_refresh_state["last_count"],
        "cron_refresh_last_error": _cron_refresh_state["last_error"],
        "cron_refresh_last_attempt_count": _cron_refresh_state["last_attempt_count"],
        "cron_refresh_consecutive_failures": _cron_refresh_state["consecutive_failures"],
        "cron_refresh_retry_after": _cron_refresh_state["retry_after"],
        "cron_refresh_retry_after_seconds": (
            round(max(0.0, _cron_refresh_state["retry_after"] - now), 1)
            if _cron_refresh_state["retry_after"] > now
            else 0.0
        ),
        "time": datetime.now(timezone.utc).isoformat(),
    })


def _cron_refresh_worker() -> None:
    """Run a refresh with one bounded retry and a cooldown after final failure."""
    print("CRON WORKER: starting refresh", flush=True)
    started = time.time()
    last_exception = None
    attempts = 0

    try:
        for attempt in range(1, REFRESH_MAX_ATTEMPTS + 1):
            attempts = attempt
            with _cron_refresh_lock:
                _cron_refresh_state["last_attempt_count"] = attempts

            try:
                print(
                    f"CRON WORKER: refresh attempt {attempt}/{REFRESH_MAX_ATTEMPTS}",
                    flush=True,
                )
                articles = refresh_news(fetcher=_fetch_fresh_news_isolated)
                completed = time.time()
                elapsed = round(completed - started, 2)
                print(
                    f"CRON WORKER: refresh completed in {elapsed}s "
                    f"with {len(articles)} articles on attempt {attempt}",
                    flush=True,
                )
                with _cron_refresh_lock:
                    _cron_refresh_state["last_completed"] = completed
                    _cron_refresh_state["last_successful"] = completed
                    _cron_refresh_state["last_duration_seconds"] = elapsed
                    _cron_refresh_state["last_count"] = len(articles)
                    _cron_refresh_state["last_error"] = ""
                    _cron_refresh_state["last_attempt_count"] = attempts
                    _cron_refresh_state["consecutive_failures"] = 0
                    _cron_refresh_state["retry_after"] = 0.0
                return
            except Exception as exc:
                last_exception = exc
                print(
                    f"CRON WORKER: attempt {attempt} failed "
                    f"({type(exc).__name__})",
                    flush=True,
                )
                if attempt < REFRESH_MAX_ATTEMPTS:
                    print(
                        f"CRON WORKER: retrying in "
                        f"{REFRESH_RETRY_BACKOFF_SECONDS}s",
                        flush=True,
                    )
                    time.sleep(REFRESH_RETRY_BACKOFF_SECONDS)

        completed = time.time()
        elapsed = round(completed - started, 2)
        with _cron_refresh_lock:
            _cron_refresh_state["last_completed"] = completed
            _cron_refresh_state["last_duration_seconds"] = elapsed
            _cron_refresh_state["last_count"] = 0
            _cron_refresh_state["last_error"] = type(last_exception).__name__ if last_exception else "RefreshFailed"
            _cron_refresh_state["last_attempt_count"] = attempts
            _cron_refresh_state["consecutive_failures"] += 1
            _cron_refresh_state["retry_after"] = completed + REFRESH_FAILURE_COOLDOWN_SECONDS
        print(
            f"CRON WORKER: refresh failed after {attempts} attempts; "
            f"cooldown={REFRESH_FAILURE_COOLDOWN_SECONDS}s",
            flush=True,
        )
    finally:
        print("CRON WORKER: finished", flush=True)
        with _cron_refresh_lock:
            _cron_refresh_state["running"] = False

def _start_background_refresh(thread_name):
    """Start one background news refresh, if none is running.

    Returns (payload, http_status). Shared by the cron endpoint and
    the manual /api/refresh button (FP095): both start the same
    worker, and a second caller while one runs gets already_running
    instead of a duplicate refresh.
    """
    with _cron_refresh_lock:
        now = time.time()
        if _cron_refresh_state["running"]:
            return {
                "success": True,
                "status": "already_running",
                "message": "News refresh is already running.",
            }, 202

        retry_after = float(_cron_refresh_state.get("retry_after") or 0)
        if retry_after > now:
            return {
                "success": False,
                "status": "cooldown",
                "message": "News refresh is temporarily cooling down after repeated failure.",
                "retry_after": retry_after,
                "retry_after_seconds": round(retry_after - now, 1),
            }, 429

        _cron_refresh_state["running"] = True
        _cron_refresh_state["started_at"] = now
        _cron_refresh_state["last_error"] = ""
        _cron_refresh_state["last_attempt_count"] = 0

    try:
        threading.Thread(
            target=_cron_refresh_worker,
            daemon=True,
            name=thread_name,
        ).start()
    except Exception as exc:
        with _cron_refresh_lock:
            _cron_refresh_state["running"] = False
            _cron_refresh_state["last_error"] = type(exc).__name__

        return {
            "success": False,
            "error": "Could not start refresh",
        }, 500

    return {
        "success": True,
        "status": "started",
        "message": "News refresh started in background.",
        "started_at": datetime.now(timezone.utc).isoformat(),
    }, 202


@app.route("/api/cron/refresh", methods=["GET", "POST"])
def api_cron_refresh():
    if not _cron_authorized():
        return jsonify({"success": False, "error": "Unauthorized"}), 401

    payload, status = _start_background_refresh("kaivor-cron-refresh")
    return jsonify(payload), status


def _ensure_news_refresh_started() -> bool:
    """Start one background refresh when this process has no cached news."""
    with _news_lock:
        if _news_cache.get("articles"):
            return False

    with _cron_refresh_lock:
        now = time.time()
        if _cron_refresh_state["running"]:
            return False
        if float(_cron_refresh_state.get("retry_after") or 0) > now:
            return False

        _cron_refresh_state["running"] = True
        _cron_refresh_state["started_at"] = now
        _cron_refresh_state["last_error"] = ""
        _cron_refresh_state["last_attempt_count"] = 0

    try:
        threading.Thread(
            target=_cron_refresh_worker,
            daemon=True,
            name="kaivor-cold-start-refresh",
        ).start()
        print("NEWS RECOVERY: started background refresh for empty cache", flush=True)
        return True
    except Exception as exc:
        with _cron_refresh_lock:
            _cron_refresh_state["running"] = False
            _cron_refresh_state["last_error"] = type(exc).__name__
        print(f"NEWS RECOVERY: could not start refresh ({type(exc).__name__})", flush=True)
        return False


def collapse_story_clusters(articles):
    """FP261: one card per same-story cluster, source chips for the rest.

    story_intelligence already clusters same-story reports and stamps
    cluster_id/source_count/story_sources on every member, but every
    member still rendered as its own card, so the same story could
    fill half a category. Collapse each multi-member cluster to one
    representative card (image first, then newest, then most
    relevant) at the position of its first member, carrying
    cluster_members=[{source,title,link}] for the source chips.
    Singletons and cluster-less articles pass through untouched.
    Deals/Puzzles/Media are never collapsed (buying/puzzle intent
    differs per listing)."""
    groups = {}
    order = []
    for article in articles:
        cid = str(article.get("cluster_id") or "")
        if (not cid or int(article.get("report_count") or 1) < 2
                or article.get("category") in ("Deals", "Puzzles", "Media")):
            order.append((None, article))
            continue
        if cid not in groups:
            groups[cid] = []
            order.append((cid, None))
        groups[cid].append(article)
    out = []
    for cid, article in order:
        if cid is None:
            out.append(article)
            continue
        members = groups[cid]
        if len(members) < 2:
            out.append(members[0])
            continue
        rep = max(members, key=lambda a: (
            1 if a.get("image_url") else 0,
            float(a.get("published_ts") or 0),
            float(a.get("relevance_score") or 0),
        ))
        seen_links = set()
        chips = []
        for member in sorted(members, key=lambda a: (
                0 if a is rep else 1,
                -float(a.get("published_ts") or 0))):
            link = str(member.get("link") or "")
            source = str(member.get("source") or "").strip()
            if not link or not source or link in seen_links:
                continue
            seen_links.add(link)
            chips.append({"source": source,
                          "title": str(member.get("title") or ""),
                          "link": link,
                          "representative": member is rep})
            if len(chips) >= 6:
                break
        out.append({**rep, "cluster_members": chips,
                    "cluster_size": len(members)})
    return out


@app.route("/")
def index():
    _ensure_news_refresh_started()
    with _cache_lock:
        market_data = _finance_cache.get(
            "data",
            {
                "gold": "2,650.00",
                "bitcoin": "64,200.00",
                "SP500": "5,750.00",
                "Brent_Oil": "75.00",
                "GBP_USD": "1.33",
                "GBP_EUR": "1.19",
                "EUR_USD": "1.08",
            },
        )
    with _news_lock:
        articles = list(_news_cache.get("articles", []))
        news_last_updated = float(_news_cache.get("last_updated") or 0)
    # FP171: saved markers, personal relevance scores and articles
    # from Richie's custom sources are his data — locked visitors get
    # the public news without them.
    if is_authenticated_session():
        saved_ids = {item["id"] for item in load_saved_articles()}
    else:
        saved_ids = set()
        articles = [
            {**article, "relevance_score": 0, "relevance_label": "Low"}
            for article in articles
            if article.get("feed_tier") != "custom"
        ]
    articles = collapse_story_clusters(articles)
    return render_template("index.html", market=market_data, articles=articles, saved_ids=saved_ids, news_last_updated=news_last_updated, article_provider_label=article_provider_label, article_subscription_access=article_subscription_access, article_freedium_access=article_freedium_access)


@app.route("/api/ticker", methods=["GET"])
def api_ticker():
    _maybe_auto_refresh_finance()  # FP160: TTL auto-update on read
    with _cache_lock:
        data = dict(_finance_cache.get("data", {}))
        last_updated = float(_finance_cache.get("last_updated") or 0)
    with _finance_refresh_lock:
        state = dict(_finance_refresh_state)
    # FP206: Richie's owned share prices ride the same
    # ticker payload (prices only, no holding amounts).
    # Any failure leaves the existing ticker untouched.
    try:
        store = investing_store_or_none()
        shares = homepage_share_prices(
            store.finnhub_key() if store else "")
    except Exception:
        shares = []
    return jsonify({
        "success": True,
        "ticker": data,
        "shares": shares,
        "last_updated": last_updated,
        "age_seconds": round(max(0, time.time() - last_updated), 1) if last_updated else None,
        "refresh": state,
    })


@app.route("/api/finance/history", methods=["GET"])
def api_finance_history():
    """FP086: per-asset price history for the Markets view.

    Public market data from Yahoo Finance and Frankfurter — a GET, so
    it stays open like the ticker. success is false only when no
    history could be fetched and no cached copy exists.
    """
    history, last_updated, from_cache = get_finance_history()
    return jsonify({
        "success": bool(history),
        "history": history,
        "last_updated": last_updated or None,
        "cached": from_cache,
    })


# FP166: publishers that block Kaivor's honest-UA article fetch
# (FP165 live evidence), so their cards can never get the
# publisher's own picture. Their stock bar is strict (two
# headline-keyword hits) and the fallback is a designed
# category illustration tile (FP167; FP166 publisher-branding
# tiles retired at Richie's word) — never a loosely-related
# stock photo, and
# never a spoofed preview-bot user-agent (Richie's choice,
# 18 Dec 2026).
_FP166_BLOCKED_SOURCES = frozenset({
    "financial times", "ft", "the washington post",
    "washington post", "bloomberg", "the economist", "economist",
})


def _fp166_stock_kwargs(source):
    """Stock relevance bar for a source: strict for blocked
    publishers, strong for everyone else (FP166)."""
    if (source or "").strip().lower() in _FP166_BLOCKED_SOURCES:
        return {"strict": True}
    return {"strong": True}


@app.route("/api/stock_image", methods=["GET"])
def api_stock_image():
    """FP089: a stock photo for one headline, via Openverse.

    Open GET like the finance history — a read-only lookup. The
    headline arrives in ?q= and the article's category in
    ?category= (FP089.2: the category gates relevance, so a Sport
    story cannot end up with a photo that has nothing to do with
    sport). Keywords are derived server-side and the result is
    picked from the query's cached pool. FP130: ?attempt= rotates
    the pick — the page retries with a higher attempt when the
    photo it got is already showing on another card, so no two
    cards share a picture. An Openverse miss or failure is
    success:false, never a 500 — the card just stays text-only.
    """
    headline = (request.args.get("q") or "").strip()
    if not headline or len(headline) > 200:
        return jsonify({"success": False,
                        "error": "missing or invalid headline"}), 400
    category = (request.args.get("category") or "").strip()
    try:
        attempt = int(request.args.get("attempt") or 0)
    except ValueError:
        attempt = 0
    attempt = max(0, min(attempt, 64))
    # FP166: strong/strict bar — weak stock loses to the tile.
    result = get_stock_image(
        headline, category, attempt,
        **_fp166_stock_kwargs(request.args.get("source")))
    if not result:
        return jsonify({"success": False, "fallback": "category"})
    return jsonify({"success": True, "image_url": result["url"],
                    "credit": result["credit"], "query": result["query"]})


@app.route("/api/article_image", methods=["GET"])
def api_article_image():
    """FP165: the best picture for one story card.

    Chain: the publisher's own preview image for that exact
    article (og:image — what a link preview shows, so it actually
    matches the headline), else the Wikipedia lead image of the
    headline's main named entity (FP167, exact-title match only,
    Wikimedia credit), else the Openverse stock fallback
    labelled illustrative. ?url= is the article link, ?q= the
    headline and ?category= as /api/stock_image; ?attempt=
    rotates the stock pick on duplicates; ?stock_only=1 skips the
    publisher image (the client asks for it when that image is
    already showing on another card or failed to load). FP166:
    stock must clear the strong bar (strict for blocked
    publishers, ?source= names the publisher); a miss everywhere
    is success:false with fallback "category" — the card shows
    its category illustration tile, never a blank box. The
    entity step runs on attempt 0 only, so a duplicate entity
    photo rotates into the stock pool instead of repeating.
    """
    headline = (request.args.get("q") or "").strip()
    if not headline or len(headline) > 200:
        return jsonify({"success": False,
                        "error": "missing or invalid headline"}), 400
    category = (request.args.get("category") or "").strip()
    try:
        attempt = int(request.args.get("attempt") or 0)
    except ValueError:
        attempt = 0
    attempt = max(0, min(attempt, 64))
    if request.args.get("stock_only") != "1":
        publisher = get_publisher_image(
            (request.args.get("url") or "").strip())
        if publisher:
            return jsonify({"success": True,
                            "image_url": publisher["url"],
                            "alt": publisher["alt"],
                            "illustrative": False,
                            "source": "publisher"})
    if request.args.get("stock_only") != "1" and attempt == 0:
        entity = get_entity_image(headline)
        if entity:
            return jsonify({"success": True,
                            "image_url": entity["url"],
                            "alt": entity["entity"],
                            "credit": entity["credit"],
                            "illustrative": True,
                            "source": "wikimedia"})
    result = get_stock_image(
        headline, category, attempt,
        **_fp166_stock_kwargs(request.args.get("source")))
    if not result:
        return jsonify({"success": False, "fallback": "category"})
    return jsonify({"success": True, "image_url": result["url"],
                    "credit": result["credit"], "query": result["query"],
                    "illustrative": True, "source": "stock"})


@app.route("/api/finance/refresh", methods=["POST"])
def api_finance_refresh():
    with _finance_refresh_lock:
        if _finance_refresh_state["running"]:
            return jsonify({"success": True, "status": "running", "message": "Market refresh is already running."}), 202
        _finance_refresh_state["running"] = True
        _finance_refresh_state["started_at"] = time.time()
        _finance_refresh_state["last_error"] = ""
        _finance_refresh_state["last_updated_keys"] = []
    try:
        threading.Thread(target=_finance_refresh_worker, daemon=True, name="kaivor-finance-refresh").start()
    except Exception:
        with _finance_refresh_lock:
            _finance_refresh_state["running"] = False
        return jsonify({"success": False, "status": "error", "message": "Could not start market refresh."}), 500
    return jsonify({"success": True, "status": "started", "message": "Market refresh started."}), 202


@app.route("/api/refresh", methods=["POST"])
def api_refresh():
    # FP095: this used to run refresh_news() inline — about 90s on
    # Render, so a button tap hung until gunicorn nearly timed out.
    # Now it starts the same background worker the cron endpoint
    # uses and returns at once; the page polls /api/health until
    # news_last_updated moves, then reloads.
    payload, status = _start_background_refresh("kaivor-manual-refresh")
    return jsonify(payload), status


@app.route("/api/sources", methods=["GET"])
def api_sources():
    return jsonify({"success": True, "sources": build_rss_sources()})


# FP162 pack 1: source manager. Richie adds/removes his own news
# sources in Settings; every feed is checked (SSRF-safe fetch in
# source_manager) before it can be saved, stored durably in
# Supabase, and merged into the refresh registry alongside the
# curated defaults (which are not deletable here).
@app.route("/api/custom-sources", methods=["GET"])
def api_custom_sources():
    denied = check_mutation_access()
    if denied is not None:
        return denied
    from news_freshness import DEFAULT_FEEDS
    defaults = [{"name": f["name"], "url": f["url"], "category": cat}
                for cat, feeds in DEFAULT_FEEDS.items() for f in feeds]
    store = hub_tools_store_or_none()
    custom = []
    if store is not None:
        try:
            custom = store.list_custom_sources()
        except Exception:
            return jsonify({"success": False,
                            "error": "Custom sources are unavailable right now."}), 503
    return jsonify({"success": True, "custom": custom,
                    "defaults": defaults,
                    "categories": list(SOURCE_CATEGORIES)})


@app.route("/api/custom-sources/check", methods=["POST"])
def api_custom_sources_check():
    url = str((request.json or {}).get("url") or "").strip()
    if not url:
        return jsonify({"success": False, "error": "Paste a feed address first."}), 400
    try:
        result = check_feed(url)
    except FeedCheckError as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    return jsonify({"success": True, **result})


@app.route("/api/custom-sources", methods=["POST"])
def api_custom_sources_add():
    data = request.json or {}
    name = str(data.get("name") or "").strip()[:120]
    url = str(data.get("url") or "").strip()
    category = str(data.get("category") or "").strip()
    if not name or not url:
        return jsonify({"success": False,
                        "error": "Give the source a name and a feed address."}), 400
    if category not in SOURCE_CATEGORIES:
        return jsonify({"success": False,
                        "error": "Choose one of the existing categories."}), 400
    try:
        checked = check_feed(url)
    except FeedCheckError as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    store = hub_tools_store_or_none()
    if store is None:
        return jsonify({"success": False,
                        "error": "Source storage is not configured on this server."}), 503
    try:
        saved = store.add_custom_source(name, checked["final_url"], category)
    except Exception:
        return jsonify({"success": False,
                        "error": "Could not save that source right now."}), 503
    custom_sources_for_registry(force=True)
    _start_background_refresh("kaivor-source-added")
    return jsonify({"success": True, "source": saved, "check": checked})


@app.route("/api/custom-sources/<int:source_id>", methods=["DELETE"])
def api_custom_sources_remove(source_id):
    store = hub_tools_store_or_none()
    if store is None:
        return jsonify({"success": False,
                        "error": "Source storage is not configured on this server."}), 503
    try:
        removed = store.delete_custom_source(source_id)
    except Exception:
        return jsonify({"success": False,
                        "error": "Could not remove that source right now."}), 503
    if not removed:
        return jsonify({"success": False, "error": "No custom source with that id."}), 404
    custom_sources_for_registry(force=True)
    return jsonify({"success": True})


@app.route("/api/add_feed", methods=["POST"])
def api_add_feed():
    # Legacy route kept for compatibility: name was the category.
    # New Settings UI uses /api/custom-sources above.
    data = request.json or {}
    name = str(data.get("name", "")).strip()
    url_input = str(data.get("url", "")).strip()
    if not name or not url_input:
        return jsonify({"success": False, "error": "Both source name/category and URL/publication are required."}), 400
    target_url = url_input
    if not url_input.lower().startswith(("http://", "https://")):
        found_url = find_rss_via_brave(url_input)
        if found_url:
            target_url = found_url
    if not target_url.lower().startswith(("http://", "https://")):
        return jsonify({"success": False, "error": "Could not resolve a valid HTTP/HTTPS feed URL."}), 400
    category = name if name in SOURCE_CATEGORIES else "World"
    try:
        checked = check_feed(target_url)
    except FeedCheckError as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    store = hub_tools_store_or_none()
    if store is not None:
        try:
            store.add_custom_source(checked.get("feed_title") or name,
                                    checked["final_url"], category)
        except Exception:
            return jsonify({"success": False, "error": "Could not save that source right now."}), 503
    else:
        custom = load_custom_sources()
        custom.setdefault(category, [])
        if checked["final_url"] not in custom[category]:
            custom[category].append(checked["final_url"])
        save_custom_sources(custom)
    custom_sources_for_registry(force=True)
    _start_background_refresh("kaivor-source-added")
    return jsonify({"success": True, "resolved_url": checked["final_url"]})


@app.route("/api/set_key", methods=["POST"])
def api_set_key():
    data = request.json or {}
    key_type = str(data.get("type", "")).strip().lower()
    api_key = str(data.get("api_key", "")).strip()
    if key_type not in {"openrouter", "openai", "guardian", "brave", "newsdata"} or not api_key:
        return jsonify({"success": False, "error": "Unsupported key type or empty API key."}), 400

    if not save_secret(key_type, api_key):
        return jsonify({"success": False}), 400
    os.environ[
        {
            "openrouter": "OPENROUTER_API_KEY",
            "openai": "OPENAI_API_KEY",
            "guardian": "GUARDIAN_API_KEY",
            "brave": "BRAVE_API_KEY",
            "newsdata": "NEWSDATA_API_KEY",
        }[key_type]
    ] = api_key
    refresh_news()
    return jsonify({"success": True, "persisted": True})


@app.route("/api/saved", methods=["GET"])
def api_saved():
    saved = load_saved_articles()
    for article in saved:
        article["provider"] = article_provider_label(article)
    return jsonify({"success": True, "articles": saved, "count": len(saved)})


@app.route("/api/save", methods=["POST"])
def api_save():
    data = request.json or {}
    article = data.get("article")
    if not isinstance(article, dict):
        return jsonify({"success": False, "error": "Article payload is required."}), 400
    saved = save_article(article)
    return jsonify({"success": True, "article": saved, "saved": True})


@app.route("/api/save/<article_id_value>", methods=["DELETE"])
def api_remove_saved(article_id_value):
    removed = remove_saved_article(article_id_value)
    return jsonify({"success": removed, "saved": False})


# FP102: receipt capture — scan a photo with AI vision, then save
# the checked details as an expense. Scan/save/delete are PIN-gated
# (in _GUARDED_MUTATION_ENDPOINTS); listing is PIN-gated (FP171).
@app.route("/api/receipts", methods=["GET"])
def api_receipts():
    receipts = load_receipts()
    total = round(sum(item.get("total") or 0 for item in receipts), 2)
    return jsonify({"success": True, "receipts": receipts, "count": len(receipts), "total": total})


@app.route("/api/receipts/scan", methods=["POST"])
def api_receipt_scan():
    data = request.json or {}
    image = data.get("image")
    if not isinstance(image, str) or not image:
        return jsonify({"success": False, "error": "A receipt photo is required."}), 400
    # FP108: the key now comes from the provider layer, not the route.
    try:
        fields = read_receipt(image)
    except ReceiptReadError as error:
        return jsonify({"success": False, "error": str(error)}), 502
    return jsonify({"success": True, "fields": fields})


@app.route("/api/receipts", methods=["POST"])
def api_receipt_save():
    data = request.json or {}
    receipt = data.get("receipt")
    if not isinstance(receipt, dict):
        return jsonify({"success": False, "error": "Receipt details are required."}), 400
    if not isinstance(receipt.get("total"), (int, float)):
        return jsonify({"success": False, "error": "A total amount is required."}), 400
    saved = save_receipt(receipt)
    return jsonify({"success": True, "receipt": saved})


@app.route("/api/receipts/<receipt_id>", methods=["DELETE"])
def api_receipt_remove(receipt_id):
    removed = remove_receipt(receipt_id)
    return jsonify({"success": removed})


# FP100: RAMS drafting — the AI drafts from the task and the ticked
# hazards; the user reviews and edits every line before saving.
# FP162: drafts persist in Supabase (hub_tools_store) so redeploys
# no longer wipe them; the file store is only the no-database
# fallback. Drafts are PIN-gated throughout (they name sites);
# the hazard library stays an open read. A deterministic
# manual draft from ticked hazards works without any AI key.
_RAMS_EMERGENCY_DEFAULT = (
    "In an emergency stop work, make the area safe and call 999. "
    "Nearest A&E and site first aider to be confirmed at induction. "
    "Report all incidents and near misses to the site manager."
)


def _rams_store():
    return hub_tools_store_or_none()


def _rams_list():
    store = _rams_store()
    if store is not None:
        try:
            return store.list_rams()
        except Exception:
            pass
    return load_rams_list()
@app.route("/api/rams/hazards", methods=["GET"])
def api_rams_hazards():
    return jsonify({"success": True, "hazards": HAZARDS})


@app.route("/api/rams", methods=["GET"])
def api_rams_list():
    denied = check_mutation_access()
    if denied is not None:
        return denied
    items = _rams_list()
    return jsonify({"success": True, "rams": items, "count": len(items)})


@app.route("/api/rams/draft", methods=["POST"])
def api_rams_draft():
    data = request.json or {}
    task = data.get("task")
    if not isinstance(task, str) or not task.strip():
        return jsonify({"success": False, "error": "Describe the task first."}), 400
    hazard_ids = data.get("hazard_ids") if isinstance(data.get("hazard_ids"), list) else []
    try:
        draft = draft_rams(task.strip(), data.get("site"), hazard_ids, data.get("plant"), data.get("notes"))
    except RamsDraftError as error:
        return jsonify({"success": False, "error": str(error)}), 502
    draft["task"] = task.strip()
    draft["site"] = data.get("site") if isinstance(data.get("site"), str) else ""
    draft["plant"] = data.get("plant") if isinstance(data.get("plant"), str) else ""
    draft.setdefault("emergency", _RAMS_EMERGENCY_DEFAULT)
    return jsonify({"success": True, "draft": draft})


@app.route("/api/rams/manual-draft", methods=["POST"])
def api_rams_manual_draft():
    """FP162: build a draft straight from the ticked hazards'
    standard controls — no AI involved, every line editable."""
    from rams_library import hazard_by_id
    data = request.json or {}
    task = data.get("task")
    if not isinstance(task, str) or not task.strip():
        return jsonify({"success": False, "error": "Describe the task first."}), 400
    hazard_ids = data.get("hazard_ids") if isinstance(data.get("hazard_ids"), list) else []
    risks = []
    for hazard_id in hazard_ids[:20]:
        hazard = hazard_by_id(str(hazard_id))
        if not hazard:
            continue
        risks.append({
            "hazard": hazard["name"], "who": hazard["who"],
            "severity": hazard["severity"], "likelihood": hazard["likelihood"],
            "residual_severity": hazard["severity"],
            "residual_likelihood": max(1, hazard["likelihood"] - 1),
            "controls": list(hazard["controls"]),
        })
    notes = data.get("notes") if isinstance(data.get("notes"), str) else ""
    draft = {
        "task": task.strip(),
        "site": data.get("site") if isinstance(data.get("site"), str) else "",
        "plant": data.get("plant") if isinstance(data.get("plant"), str) else "",
        "date": data.get("date") if isinstance(data.get("date"), str) else "",
        "end_date": data.get("end_date") if isinstance(data.get("end_date"), str) else "",
        "notes": notes,
        "emergency": _RAMS_EMERGENCY_DEFAULT,
        "method_steps": [
            "Brief all operatives on this RAMS before work starts.",
            "Set up barriers, signage and pedestrian routes.",
            "Check plant, tools and PPE before use.",
            f"Carry out the task: {task.strip()}",
            "Inspect the work and make good any defects.",
            "Clear the work area and remove waste from site.",
        ],
        "risks": risks,
        "ppe": ["Safety boots", "Hi-vis vest", "Hard hat",
                "Gloves suitable for the task", "Eye protection"],
    }
    return jsonify({"success": True, "draft": draft})


@app.route("/api/rams", methods=["POST"])
def api_rams_save():
    data = request.json or {}
    rams = data.get("rams")
    if not isinstance(rams, dict) or not isinstance(rams.get("task"), str) or not rams["task"].strip():
        return jsonify({"success": False, "error": "A task description is required."}), 400
    store = _rams_store()
    if store is not None:
        try:
            saved = store.save_rams(normalise_rams(rams))
        except Exception:
            return jsonify({"success": False,
                            "error": "RAMS storage is unavailable right now."}), 503
    else:
        saved = save_rams(rams)
    return jsonify({"success": True, "rams": saved})


@app.route("/api/rams/<rams_id>", methods=["GET"])
def api_rams_get(rams_id):
    denied = check_mutation_access()
    if denied is not None:
        return denied
    store = _rams_store()
    item = None
    if store is not None:
        try:
            item = store.get_rams(rams_id)
        except Exception:
            item = None
    if item is None:
        item = get_rams(rams_id)
    if item is None:
        return jsonify({"success": False, "error": "RAMS not found."}), 404
    return jsonify({"success": True, "rams": item})


@app.route("/api/rams/<rams_id>", methods=["PUT"])
def api_rams_update(rams_id):
    data = request.json or {}
    rams = data.get("rams")
    if not isinstance(rams, dict) or not isinstance(rams.get("task"), str) or not rams["task"].strip():
        return jsonify({"success": False, "error": "A task description is required."}), 400
    store = _rams_store()
    updated = None
    if store is not None:
        try:
            updated = store.update_rams(rams_id, normalise_rams(rams))
        except Exception:
            return jsonify({"success": False,
                            "error": "RAMS storage is unavailable right now."}), 503
    if updated is None:
        updated = update_rams(rams_id, rams)
    if updated is None:
        return jsonify({"success": False, "error": "RAMS not found."}), 404
    return jsonify({"success": True, "rams": updated})


@app.route("/api/rams/<rams_id>", methods=["DELETE"])
def api_rams_remove(rams_id):
    store = _rams_store()
    removed = False
    if store is not None:
        try:
            removed = store.delete_rams(rams_id)
        except Exception:
            removed = False
    removed = remove_rams(rams_id) or removed
    return jsonify({"success": removed})


# FP103: morning hub live data. The calendar is private, so its
# route requires the unlocked session (same PIN as Reading) even
# though it is a GET — the before-request hook only covers
# mutations. Travel routes are personal, so PIN-gated (FP171).
@app.route("/api/hub/calendar", methods=["GET"])
def api_hub_calendar():
    denied = check_mutation_access()
    if denied is not None:
        return denied
    result = get_calendar(os.environ.get("KAIVOR_CALENDAR_ICS_URL"))
    return jsonify({"success": result.get("status") == "ok", **result})


@app.route("/api/hub/travel", methods=["GET"])
def api_hub_travel():
    result = get_travel(
        os.environ.get("TRANSCAPI_API_KEY"),
        os.environ.get("NATIONAL_HIGHWAYS_API_KEY"),
        os.environ.get("TOMTOM_API_KEY"),
    )
    return jsonify({"success": True, **result})


# FP104: morning brief automation. Both routes use the cron token
# (_cron_authorized), not the Reading PIN — Tasker, MacroDroid and
# cron-job.org cannot hold a session cookie, and the cron token is the
# existing shared secret for machine callers. The brief includes
# calendar data, so it is never an open read.
def _build_live_brief():
    with _news_lock:
        articles = list(_news_cache.get("articles", []))
    finance_data, _finance_last = _finance_snapshot()
    calendar_result = get_calendar(os.environ.get("KAIVOR_CALENDAR_ICS_URL"))
    travel_result = get_travel(
        os.environ.get("TRANSCAPI_API_KEY"),
        os.environ.get("NATIONAL_HIGHWAYS_API_KEY"),
        os.environ.get("TOMTOM_API_KEY"),
    )
    weather = fetch_brief_weather()
    warnings_result = get_warnings(
        os.environ.get("KAIVOR_WARNINGS_FEED_URL"),
        os.environ.get("KAIVOR_WARNINGS_API_KEY"),
    )
    tasks = []
    task_store = task_store_or_none()
    if task_store is not None:
        try:
            tasks = task_store.list_tasks()
        except Exception:
            tasks = []
    # FP127: football for the brief. Any failure degrades to no
    # football section, never a failed brief.
    try:
        football = get_scores()
    except Exception:
        football = None
    return build_morning_brief(
        datetime.now(LONDON), articles, finance_data, calendar_result, travel_result, weather, warnings_result, tasks, football
    )


@app.route("/api/automation/brief", methods=["GET"])
def api_automation_brief():
    if not _cron_authorized():
        return jsonify({"success": False, "error": "Unauthorized"}), 401
    brief = _build_live_brief()
    return jsonify({"success": True, "brief": brief, "text": format_brief_text(brief)})


@app.route("/api/automation/brief/send", methods=["POST"])
def api_automation_brief_send():
    if not _cron_authorized():
        return jsonify({"success": False, "error": "Unauthorized"}), 401
    webhook_url = os.environ.get("KAIVOR_MACRODROID_WEBHOOK_URL", "").strip()
    if not webhook_url:
        return (
            jsonify(
                {
                    "success": False,
                    "error": "MacroDroid webhook URL is not configured. Add KAIVOR_MACRODROID_WEBHOOK_URL in the Render dashboard.",
                }
            ),
            503,
        )
    brief = _build_live_brief()
    text = format_brief_text(brief)
    result = send_brief_to_webhook(webhook_url, text)
    if not result.get("ok"):
        return jsonify({"success": False, "error": result.get("error", "Send failed.")}), 502
    return jsonify({"success": True, "delivered": True, "chars": len(text)})


# FP118: task due alerts. cron-job.org POSTs here every 15 minutes;
# the route finds tasks due within the next 15 minutes (plus a
# one-hour grace for tasks that went due while the checker was
# briefly down) and pushes one notification per task through a
# second MacroDroid webhook macro (KAIVOR_MACRODROID_TASK_WEBHOOK_URL,
# its own identifier and notification title — not the morning-brief
# one). Each task is marked alerted only after its notification
# sends, so a failed send retries on the next run. Cron-token gated
# like the brief routes; at most 5 alerts per run, the rest wait
# for the next check.
_TASK_ALERT_MAX_PER_RUN = 5


@app.route("/api/automation/tasks/due", methods=["POST"])
def api_automation_tasks_due():
    if not _cron_authorized():
        return jsonify({"success": False, "error": "Unauthorized"}), 401
    store = task_store_or_none()
    if store is None:
        return jsonify({"success": False, "error": "Tasks are not configured on this server."}), 503
    webhook_url = os.environ.get("KAIVOR_MACRODROID_TASK_WEBHOOK_URL", "").strip()
    if not webhook_url:
        return (
            jsonify(
                {
                    "success": False,
                    "error": "Task webhook URL is not configured. Add KAIVOR_MACRODROID_TASK_WEBHOOK_URL in the Render dashboard.",
                }
            ),
            503,
        )
    alerted = []
    for task in store.due_tasks()[:_TASK_ALERT_MAX_PER_RUN]:
        text = f"⏰ Task due: {task['title']} — due {task['due_date']} {task.get('due_time') or ''}".strip()
        result = send_brief_to_webhook(webhook_url, text)
        if not result.get("ok"):
            return (
                jsonify({"success": False, "error": result.get("error", "Send failed."), "alerted": alerted}),
                502,
            )
        store.mark_alerted(task["id"])
        alerted.append(task["title"])
    return jsonify({"success": True, "alerted": alerted, "count": len(alerted)})


# FP112: chat memory. Memories are private, so the GET requires the
# unlocked session (same PIN as Reading, like the calendar route)
# even though it is a read, and the POST/DELETE are in
# _GUARDED_MUTATION_ENDPOINTS. FP113 moved the store to Postgres
# (public.memories, same database as Reading) when
# KAIVOR_READING_DATABASE_URL is set; SQLite in data/ stays the
# fallback for local runs and Termux.
@app.route("/api/memories", methods=["GET"])
def api_memories():
    denied = check_mutation_access()
    if denied is not None:
        return denied
    from core.memory.api import recall

    return jsonify({"success": True, "memories": [m.to_dict() for m in recall()]})


@app.route("/api/memories", methods=["POST"])
def api_memories_add():
    from core.memory.api import remember

    data = request.json or {}
    title = str(data.get("title") or "").strip()
    content = str(data.get("content") or "").strip()
    if not title or not content:
        return jsonify({"success": False, "error": "A title and content are required."}), 400
    if len(title) > 200:
        return jsonify({"success": False, "error": "A title is limited to 200 characters."}), 400
    if len(content) > 4000:
        return jsonify({"success": False, "error": "A memory is limited to 4000 characters."}), 400
    category = str(data.get("category") or "general").strip()[:50] or "general"
    try:
        importance = int(data.get("importance") or 3)
    except (TypeError, ValueError):
        importance = 3
    importance = max(1, min(5, importance))
    source = str(data.get("source") or "manual").strip()[:50] or "manual"
    tags = str(data.get("tags") or "").strip()[:200]
    memory_id = remember(category, title, content, importance, source, tags)
    return jsonify({"success": True, "id": memory_id})


@app.route("/api/memories/<int:memory_id>", methods=["DELETE"])
def api_memories_remove(memory_id):
    from core.memory.api import forget

    removed = forget(memory_id)
    if not removed:
        return jsonify({"success": False, "error": "No memory with that id."}), 404
    return jsonify({"success": True})


def _valid_due_date(value):
    """Return a YYYY-MM-DD string, None when blank, or False when malformed."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        return False
    return text


def _valid_price(value):
    """Return a price as a float, None when blank, or False when malformed."""
    if value is None:
        return None
    if isinstance(value, str) and not value.strip():
        return None
    try:
        price = float(value)
    except (TypeError, ValueError):
        return False
    if price < 0 or price > 999999.99:
        return False
    return round(price, 2)


def _valid_shop_url(value):
    """Return a shop URL, '' when blank, or False when not http(s)."""
    if value is None:
        return ""
    text = str(value).strip()
    if not text:
        return ""
    if not text.startswith(("http://", "https://")) or len(text) > 2000:
        return False
    return text


def _valid_due_time(value):
    """Return a zero-padded HH:MM string, None when blank, or False when malformed."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        parsed = datetime.strptime(text, "%H:%M")
    except ValueError:
        return False
    return parsed.strftime("%H:%M")


# FP114: in-app tasks. Backed by the public.tasks table in the same
# Supabase database as memories (KAIVOR_READING_DATABASE_URL).
# Postgres-only — without a database URL the routes report not
# configured (503). The GET is PIN-gated like memories; POST/PUT/
# DELETE are in _GUARDED_MUTATION_ENDPOINTS.
@app.route("/api/tasks", methods=["GET"])
def api_tasks():
    denied = check_mutation_access()
    if denied is not None:
        return denied
    store = task_store_or_none()
    if store is None:
        return jsonify({"success": False, "error": "Tasks are not configured on this server."}), 503
    return jsonify({"success": True, "tasks": store.list_tasks()})


@app.route("/api/tasks", methods=["POST"])
def api_tasks_add():
    store = task_store_or_none()
    if store is None:
        return jsonify({"success": False, "error": "Tasks are not configured on this server."}), 503
    data = request.json or {}
    title = str(data.get("title") or "").strip()
    if not title:
        return jsonify({"success": False, "error": "A title is required."}), 400
    if len(title) > 200:
        return jsonify({"success": False, "error": "A title is limited to 200 characters."}), 400
    notes = str(data.get("notes") or "").strip()[:2000]
    due_date = _valid_due_date(data.get("due_date"))
    if due_date is False:
        return jsonify({"success": False, "error": "A due date must be YYYY-MM-DD."}), 400
    due_time = _valid_due_time(data.get("due_time"))
    if due_time is False:
        return jsonify({"success": False, "error": "A due time must be HH:MM."}), 400
    task_id = store.add_task(title, notes, due_date, due_time)
    return jsonify({"success": True, "id": task_id})


@app.route("/api/tasks/<int:task_id>", methods=["PUT"])
def api_tasks_update(task_id):
    store = task_store_or_none()
    if store is None:
        return jsonify({"success": False, "error": "Tasks are not configured on this server."}), 503
    data = request.json or {}
    fields = {}
    if "title" in data:
        title = str(data.get("title") or "").strip()
        if not title:
            return jsonify({"success": False, "error": "A title is required."}), 400
        if len(title) > 200:
            return jsonify({"success": False, "error": "A title is limited to 200 characters."}), 400
        fields["title"] = title
    if "notes" in data:
        fields["notes"] = str(data.get("notes") or "").strip()[:2000]
    if "due_date" in data:
        due_date = _valid_due_date(data.get("due_date"))
        if due_date is False:
            return jsonify({"success": False, "error": "A due date must be YYYY-MM-DD."}), 400
        fields["due_date"] = due_date
    if "due_time" in data:
        due_time = _valid_due_time(data.get("due_time"))
        if due_time is False:
            return jsonify({"success": False, "error": "A due time must be HH:MM."}), 400
        fields["due_time"] = due_time
    if "due_date" in fields or "due_time" in fields:
        # Rescheduling re-arms the alert: a task moved to a new due
        # moment must alert again when that moment comes.
        fields["alerted_at"] = None
    if "done" in data:
        fields["done"] = bool(data.get("done"))
    updated = store.update_task(task_id, **fields)
    if updated is None:
        return jsonify({"success": False, "error": "No task with that id."}), 404
    return jsonify({"success": True, "task": updated})


@app.route("/api/tasks/<int:task_id>", methods=["DELETE"])
def api_tasks_remove(task_id):
    store = task_store_or_none()
    if store is None:
        return jsonify({"success": False, "error": "Tasks are not configured on this server."}), 503
    removed = store.delete_task(task_id)
    if not removed:
        return jsonify({"success": False, "error": "No task with that id."}), 404
    return jsonify({"success": True})


# FP125: shopping watchlist in the Hub. Postgres-backed like tasks
# (public.shopping_items, migration 004). Listing is PIN-gated
# (FP171); add/update/delete/check are guarded mutations.
# Deleted items stay deleted: the old seed-on-empty behaviour is
# gone — it re-inserted the original watchlist whenever the table
# emptied, so a deleted item could come back.
@app.route("/api/shopping", methods=["GET"])
def api_shopping():
    store = shopping_store_or_none()
    if store is None:
        return jsonify({"success": False, "error": "Shopping is not configured on this server."}), 503
    try:
        store.repair_seed_urls()
        items = store.list_items()
        # FP169: surface the latest auto-check source/time per item
        # (best-effort — the list must load without history).
        try:
            history_store = price_history_store_or_none()
            latest = history_store.latest_sources() if history_store else {}
        except Exception:
            latest = {}
        for item in items:
            point = latest.get(item.get("id")) or {}
            item["auto_source"] = point.get("source") or ""
            item["auto_checked_at"] = point.get("checked_at") or None
            item["asin"] = extract_asin(item.get("url"))
        return jsonify({"success": True, "items": items})
    except ShoppingNotSetupError as exc:
        return jsonify({"success": False, "error": str(exc), "setup_needed": True}), 503


@app.route("/api/shopping", methods=["POST"])
def api_shopping_add():
    store = shopping_store_or_none()
    if store is None:
        return jsonify({"success": False, "error": "Shopping is not configured on this server."}), 503
    data = request.json or {}
    name = str(data.get("name") or "").strip()
    if not name:
        return jsonify({"success": False, "error": "A name is required."}), 400
    if len(name) > 200:
        return jsonify({"success": False, "error": "A name is limited to 200 characters."}), 400
    url = _valid_shop_url(data.get("url"))
    if url is False:
        return jsonify({"success": False, "error": "A link must start with http:// or https://."}), 400
    price = _valid_price(data.get("price"))
    if price is False:
        return jsonify({"success": False, "error": "A price must be a number."}), 400
    target_price = _valid_price(data.get("target_price"))
    if target_price is False:
        return jsonify({"success": False, "error": "A target price must be a number."}), 400
    try:
        item_id = store.add_item(
            name,
            store=str(data.get("store") or "").strip()[:100],
            url=url,
            price=price,
            target_price=target_price,
            price_note=str(data.get("price_note") or "").strip()[:200],
            notes=str(data.get("notes") or "").strip()[:500],
            checkable=bool(data.get("checkable", True)),
        )
    except ShoppingNotSetupError as exc:
        return jsonify({"success": False, "error": str(exc), "setup_needed": True}), 503
    # FP140: the first history point, so every chart starts with
    # one. Best-effort — a history failure must never fail the add.
    if price is not None:
        try:
            history_store = price_history_store_or_none()
            if history_store is not None:
                history_store.record(item_id, price)
        except Exception:
            pass
    return jsonify({"success": True, "id": item_id})


@app.route("/api/shopping/<int:item_id>", methods=["PUT"])
def api_shopping_update(item_id):
    store = shopping_store_or_none()
    if store is None:
        return jsonify({"success": False, "error": "Shopping is not configured on this server."}), 503
    data = request.json or {}
    fields = {}
    if "name" in data:
        name = str(data.get("name") or "").strip()
        if not name:
            return jsonify({"success": False, "error": "A name is required."}), 400
        if len(name) > 200:
            return jsonify({"success": False, "error": "A name is limited to 200 characters."}), 400
        fields["name"] = name
    if "store" in data:
        fields["store"] = str(data.get("store") or "").strip()[:100]
    if "url" in data:
        url = _valid_shop_url(data.get("url"))
        if url is False:
            return jsonify({"success": False, "error": "A link must start with http:// or https://."}), 400
        fields["url"] = url
    if "price" in data:
        price = _valid_price(data.get("price"))
        if price is False:
            return jsonify({"success": False, "error": "A price must be a number."}), 400
        fields["price"] = price
    if "target_price" in data:
        target_price = _valid_price(data.get("target_price"))
        if target_price is False:
            return jsonify({"success": False, "error": "A target price must be a number."}), 400
        fields["target_price"] = target_price
    if "price_note" in data:
        fields["price_note"] = str(data.get("price_note") or "").strip()[:200]
    if "notes" in data:
        fields["notes"] = str(data.get("notes") or "").strip()[:500]
    if "checkable" in data:
        fields["checkable"] = bool(data.get("checkable"))
    if "bought" in data:
        fields["bought"] = bool(data.get("bought"))
    try:
        updated = store.update_item(item_id, **fields)
    except ShoppingNotSetupError as exc:
        return jsonify({"success": False, "error": str(exc), "setup_needed": True}), 503
    if updated is None:
        return jsonify({"success": False, "error": "No shopping item with that id."}), 404
    return jsonify({"success": True, "item": updated})


@app.route("/api/shopping/<int:item_id>", methods=["DELETE"])
def api_shopping_remove(item_id):
    store = shopping_store_or_none()
    if store is None:
        return jsonify({"success": False, "error": "Shopping is not configured on this server."}), 503
    try:
        removed = store.delete_item(item_id)
    except ShoppingNotSetupError as exc:
        return jsonify({"success": False, "error": str(exc), "setup_needed": True}), 503
    if not removed:
        return jsonify({"success": False, "error": "No shopping item with that id."}), 404
    return jsonify({"success": True})


# FP140: add by link — fetch a product page and read its name,
# price and shop, so the add form fills itself in. PIN-gated like
# the other shopping mutations. A page that cannot be read (or an
# Amazon/AliExpress link, which blocks automatic checks) comes
# back as a plain reason and the price is typed in by hand — a
# lookup never invents a price.
@app.route("/api/shopping/lookup", methods=["POST"])
def api_shopping_lookup():
    data = request.json or {}
    url = _valid_shop_url(data.get("url"))
    if url is False or not url:
        return jsonify({"success": False, "error": "A link must start with http:// or https://."}), 400
    result = lookup_product(url)
    if result["status"] == "manual":
        return jsonify({"success": True, "status": "manual", "reason": result["reason"]})
    if result["status"] != "ok":
        return jsonify({
            "success": False, "status": result["status"],
            "reason": result.get("reason", "Could not read that page."),
        })
    return jsonify({
        "success": True, "status": "ok",
        "name": result.get("name") or "",
        "price": result.get("price"),
        "store": result.get("store") or "",
        "checkable": bool(result.get("checkable")),
    })


# FP140: price history for one watchlist item, oldest first.
# PIN-gated like /api/shopping (FP171).
@app.route("/api/shopping/<int:item_id>/history", methods=["GET"])
def api_shopping_history(item_id):
    store = shopping_store_or_none()
    if store is None:
        return jsonify({"success": False, "error": "Shopping is not configured on this server."}), 503
    history_store = price_history_store_or_none()
    if history_store is None:
        return jsonify({"success": False, "error": "Shopping is not configured on this server."}), 503
    try:
        item = store.get_item(item_id)
    except ShoppingNotSetupError as exc:
        return jsonify({"success": False, "error": str(exc), "setup_needed": True}), 503
    if item is None:
        return jsonify({"success": False, "error": "No shopping item with that id."}), 404
    try:
        points = history_store.history(item_id, limit=90)
    except Exception as exc:
        # FP180: detail to the server log only, never the UI.
        print(f"[shopping] price history failed: {exc}", flush=True)
        return jsonify({"success": False, "error": "Price history unavailable just now."}), 503
    return jsonify({"success": True, "item_id": item_id, "history": points})


def _notify_price_drop(item, new_price):
    """Send an ntfy alert when a watchlist item hits its target price.

    Best-effort: a failed ping must never fail the price check.
    The topic comes from NTFY_TOPIC; without it, alerts are skipped.
    """
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not topic:
        return
    try:
        import requests
        target = item.get("target_price")
        requests.post(
            f"https://ntfy.sh/{topic}",
            content=(
                f"{item.get('name')} is now £{new_price:.2f}"
                + (f" (target £{target:.2f})" if target is not None else "")
                + f" at {item.get('store') or 'its shop'}."
            ),
            headers={"Title": "🎯 Price drop — Kaivor watchlist"},
            timeout=10,
        )
    except Exception as exc:
        print(f"[shopping] ntfy price-drop ping failed: {exc}", flush=True)


def _run_shopping_check():
    """Re-check prices for checkable, unbought items (max 10/run).

    Only items flagged checkable are fetched, and a price is only
    updated when the page yields a usable GBP price — a failed
    check leaves the stored price alone and reports why. Returns
    (payload, http_status); payload includes "hits" — items whose
    price has newly dropped to or below their target price, each
    of which also gets an ntfy alert — and "rises", items whose
    price went up since the last check. FP140: every successful
    check also appends a price-history point (best-effort — a
    history failure never fails the check).
    """
    store = shopping_store_or_none()
    if store is None:
        return {"success": False, "error": "Shopping is not configured on this server."}, 503
    try:
        items = store.list_items()
    except ShoppingNotSetupError as exc:
        return {"success": False, "error": str(exc), "setup_needed": True}, 503
    history_store = price_history_store_or_none()
    results = []
    hits = []
    rises = []
    checked = 0
    updated = 0
    for item in items:
        if item.get("bought") or not item.get("checkable") or not item.get("url"):
            results.append({"id": item["id"], "name": item["name"], "status": "manual"})
            continue
        if checked >= 10:
            results.append({"id": item["id"], "name": item["name"], "status": "skipped"})
            continue
        checked += 1
        outcome = check_price(item["url"])
        if outcome["status"] != "ok":
            results.append({
                "id": item["id"], "name": item["name"],
                "status": outcome["status"],
                "reason": outcome.get("reason", ""),
            })
            continue
        new_price = outcome["price"]
        old_price = item.get("price")
        if history_store is not None:
            try:
                history_store.record(item["id"], new_price)
            except Exception:
                pass
        fields = {"last_checked": datetime.now(timezone.utc)}
        if new_price != old_price:
            fields["price"] = new_price
            updated += 1
        store.update_item(item["id"], **fields)
        target = item.get("target_price")
        if (
            target is not None
            and new_price <= target
            and (old_price is None or old_price > target)
        ):
            hits.append({"id": item["id"], "name": item["name"], "price": new_price, "target_price": target})
            _notify_price_drop(item, new_price)
            # FP149: same hit also lands in the alert centre + Web Push.
            record_and_dispatch(
                "price", f"🎯 Price drop: {item.get('name')}",
                f"Now £{new_price:.2f} (target £{target:.2f})"
                f" at {item.get('store') or 'its shop'}.",
                "/?view=hub",
                dedupe_key=f"price-{item['id']}-{new_price:.2f}",
            )
        if old_price is not None and new_price > old_price:
            rises.append({"id": item["id"], "name": item["name"], "price": new_price, "previous_price": old_price})
        results.append({"id": item["id"], "name": item["name"], "status": "ok", "price": new_price})
    return {"success": True, "results": results, "checked": checked, "updated": updated, "hits": hits, "rises": rises}, 200


@app.route("/api/shopping/check", methods=["POST"])
def api_shopping_check():
    payload, status = _run_shopping_check()
    return jsonify(payload), status


# Price-drop alerts: a cron-callable check so target hits are caught
# without Richie having to tap "Check prices". Authorised by the shared
# KAIVOR_CRON_TOKEN (like /api/cron/refresh), not the Reading PIN.
@app.route("/api/cron/shopping-check", methods=["GET", "POST"])
def api_cron_shopping_check():
    if not _cron_authorized():
        return jsonify({"success": False, "error": "Unauthorized"}), 401
    payload, status = _run_shopping_check()
    return jsonify(payload), status


# FP140: one-time seed for the price tracker — Richie's S26 Ultra
# charging shortlist, URL + price verified live on 6 Dec 2026
# (Argos 9733660 is the Samsung Qi2 pad, not the Belkin — the
# Belkin at Argos has no confirmed link, so it is not seeded).
# Authorised by the shared KAIVOR_CRON_TOKEN. Insert-if-missing
# only, matched on URL: it never updates or deletes a row, so
# re-seeding is safe and a deleted item stays deleted.
_FP140_SEED_ITEMS = [
    {
        "name": "UGREEN MagFlow 2-in-1 Foldable Qi2 25W",
        "store": "UGREEN UK",
        "url": "https://uk.ugreen.com/products/magflow-magnetic-wireless-charger-2-in-1-foldable-qi2-25w",
        "price": 43.99, "target_price": 27.99,
        "notes": "Code DL55313 takes it to £27.99 (verified 6 Dec 2026).",
    },
    {
        "name": "UGREEN MagFlow Pro Qi2 25W",
        "store": "UGREEN UK",
        "url": "https://uk.ugreen.com/products/magflow-pro-magnetic-wireless-charger-qi2-25w",
        "price": 29.99, "target_price": 24.99,
        "notes": "Was £44.99.",
    },
    {
        "name": "ESR Cyclone 25W Qi2 Pad with CryoBoost, Black",
        "store": "ESR UK",
        "url": "https://uk.esrtech.com/products/black-25w-qi2-small-gaming-charging-pad-stand-cryoboost-cyclone",
        "price": 37.39, "target_price": 29.92,
        "notes": "Code FLC20 takes it to £29.92 (verified 6 Dec 2026).",
    },
    {
        "name": "Anker Nano Charger (45W) + USB-C Cable",
        "store": "Anker",
        "url": "https://www.anker.com/uk/products/a2692",
        "price": 24.99, "target_price": 20.99,
        "notes": "Code WS24A2692UK takes it to £20.99 (verified 6 Dec 2026; code expires ~7 Dec).",
    },
    {
        "name": "ESR Classic Hybrid case + Armorite Pro bundle",
        "store": "ESR UK",
        "url": "https://uk.esrtech.com/products/clear-galaxy-s26-ultra-hybrid-case-and-armorite-pro-corning-protection",
        "price": 46.74, "target_price": 39.99,
        "notes": "Was £65.44.",
    },
    {
        "name": "ESR Cyber Tough case + Armorite Pro bundle",
        "store": "ESR UK",
        "url": "https://uk.esrtech.com/products/black-galaxy-s26-ultra-toughest-stand-phone-case-and-corning-pro-protection",
        "price": 56.09, "target_price": 49.99,
        "notes": "Was £79.89.",
    },
    {
        "name": "Belkin UltraCharge Qi2 Magnetic 25W",
        "store": "Currys",
        "url": "https://www.currys.co.uk/products/belkin-ultracharge-qi2-magnetic-25-w-wireless-charger-black-10300979.html",
        "price": 29.99, "target_price": 24.99,
        "notes": "Same puck was £24.99 at Argos for collection on 6 Dec.",
    },
    {
        "name": "Samsung Qi2 25W Magnet Wireless Charger",
        "store": "Argos",
        "url": "https://www.argos.co.uk/product/9733660",
        "price": 39.99, "target_price": 29.99,
        "notes": "Samsung's own pad; plug not included.",
    },
]


@app.route("/api/cron/shopping-seed", methods=["POST"])
def api_cron_shopping_seed():
    if not _cron_authorized():
        return jsonify({"success": False, "error": "Unauthorized"}), 401
    store = shopping_store_or_none()
    if store is None:
        return jsonify({"success": False, "error": "Shopping is not configured on this server."}), 503
    try:
        existing = {item.get("url") for item in store.list_items()}
    except ShoppingNotSetupError as exc:
        return jsonify({"success": False, "error": str(exc), "setup_needed": True}), 503
    history_store = price_history_store_or_none()
    inserted = 0
    skipped = 0
    for item in _FP140_SEED_ITEMS:
        if item["url"] in existing:
            skipped += 1
            continue
        try:
            item_id = store.add_item(
                item["name"], store=item["store"], url=item["url"],
                price=item["price"], target_price=item["target_price"],
                notes=item["notes"], checkable=True,
            )
        except Exception:
            skipped += 1
            continue
        inserted += 1
        # First history point at the verified seed price, so every
        # chart starts with one. Best-effort only.
        if history_store is not None:
            try:
                history_store.record(item_id, item["price"])
            except Exception:
                pass
    return jsonify({"success": True, "inserted": inserted, "skipped": skipped})


# FP169 pack 1: Amazon auto-prices via Muse + SerpApi. Amazon
# blocks Kaivor's own server checks, so Muse searches Amazon.co.uk
# through its SerpApi connector and posts results here — the SerpApi
# key never enters Kaivor (same pattern as Hardcover/parcels/gigs).
# Cron-token authorised. A failed/invalid/non-GBP result never
# overwrites a stored price, and a stale result never overwrites a
# newer check.
@app.route("/api/cron/amazon-tracked", methods=["GET"])
def api_cron_amazon_tracked():
    """Amazon watchlist items for the Muse-side sync script."""
    if not _cron_authorized():
        return jsonify({"success": False, "error": "Unauthorized"}), 401
    store = shopping_store_or_none()
    if store is None:
        return jsonify({"success": False, "error": "Shopping is not configured on this server."}), 503
    try:
        items = store.list_items()
    except ShoppingNotSetupError as exc:
        return jsonify({"success": False, "error": str(exc), "setup_needed": True}), 503
    tracked = [{
        "id": item["id"], "name": item.get("name"),
        "url": item.get("url") or "", "asin": extract_asin(item.get("url")),
        "price": item.get("price"), "target_price": item.get("target_price"),
        "last_checked": item.get("last_checked"),
    } for item in items if is_amazon_item(item) and not item.get("bought")]
    return jsonify({"success": True, "items": tracked, "count": len(tracked)})


@app.route("/api/cron/amazon-prices-sync", methods=["POST"])
def api_cron_amazon_prices_sync():
    if not _cron_authorized():
        return jsonify({"success": False, "error": "Unauthorized"}), 401
    store = shopping_store_or_none()
    if store is None:
        return jsonify({"success": False, "error": "Shopping is not configured on this server."}), 503
    try:
        accepted, rejected = validate_amazon_sync(request.json or {})
    except ValueError as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    try:
        items = store.list_items()
    except ShoppingNotSetupError as exc:
        return jsonify({"success": False, "error": str(exc), "setup_needed": True}), 503
    by_id = {item["id"]: item for item in items}
    by_asin = {}
    for item in items:
        asin = extract_asin(item.get("url"))
        if asin:
            by_asin.setdefault(asin, item)
    history_store = price_history_store_or_none()
    updated, hits, rises = [], [], []
    for result in accepted:
        item = by_id.get(result["item_id"]) if result["item_id"] else None
        if item is None and result["asin"]:
            item = by_asin.get(result["asin"])
        if item is None or not is_amazon_item(item) or item.get("bought"):
            rejected.append({"item_id": result["item_id"],
                             "asin": result["asin"], "reason": "no_matching_amazon_item"})
            continue
        # Stale guard: an older check never overwrites a newer one.
        last_checked = item.get("last_checked")
        if last_checked:
            try:
                previous = datetime.fromisoformat(
                    str(last_checked).replace("Z", "+00:00"))
                if previous.tzinfo is None:
                    previous = previous.replace(tzinfo=timezone.utc)
                if result["checked_at"] < previous:
                    rejected.append({"item_id": item["id"],
                                     "asin": result["asin"], "reason": "stale"})
                    continue
            except ValueError:
                pass
        old_price = item.get("price")
        new_price = result["price"]
        if history_store is not None:
            try:
                history_store.record(
                    item["id"], new_price, checked_at=result["checked_at"],
                    source=result["source"], currency=result["currency"])
            except Exception:
                pass
        store.update_item(item["id"], price=new_price,
                          last_checked=result["checked_at"])
        item["price"] = new_price
        item["last_checked"] = result["checked_at"].strftime("%Y-%m-%d %H:%M:%S")
        updated.append({"id": item["id"], "name": item.get("name"),
                        "price": new_price, "previous_price": old_price,
                        "source": result["source"],
                        "checked_at": result["checked_at"].isoformat()})
        target = item.get("target_price")
        if (target is not None and new_price <= target
                and (old_price is None or old_price > target)):
            hits.append({"id": item["id"], "name": item.get("name"),
                         "price": new_price, "target_price": target})
            _notify_price_drop(item, new_price)
            record_and_dispatch(
                "price", f"🎯 Price drop: {item.get('name')}",
                f"Now £{new_price:.2f} (target £{target:.2f}) at Amazon.",
                "/?view=hub",
                dedupe_key=f"price-{item['id']}-{new_price:.2f}",
            )
        if old_price is not None and new_price > old_price:
            rises.append({"id": item["id"], "name": item.get("name"),
                          "price": new_price, "previous_price": old_price})
    return jsonify({"success": True, "updated": updated,
                    "updated_count": len(updated), "hits": hits,
                    "rises": rises, "rejected": rejected})


# Parcels: one place for everything in the post. The table is created
# by the store on first use. Reads are open; adds, updates and deletes
# go through the central PIN gate (see _GUARDED_MUTATION_ENDPOINTS).
@app.route("/api/parcels", methods=["GET"])
def api_parcels():
    store = parcels_store_or_none()
    if store is None:
        return jsonify({"success": False, "error": "Parcels are not configured on this server."}), 503
    try:
        return jsonify({"success": True, "parcels": store.list_parcels()})
    except Exception as exc:
        return jsonify({"success": False, "error": "Parcels unavailable just now."}), 503


# Live parcel status: the parcels list enriched with 17TRACK scans.
# PIN-gated like /api/parcels (FP171); without KAIVOR_17TRACK_API_KEY the
# parcels come back with live_status null and the Hub shows the
# manual status instead.
@app.route("/api/parcels/live", methods=["GET"])
def api_parcels_live():
    store = parcels_store_or_none()
    if store is None:
        return jsonify({"success": False, "error": "Parcels are not configured on this server."}), 503
    try:
        parcels = store.list_parcels()
    except Exception as exc:
        return jsonify({"success": False, "error": "Parcels unavailable just now."}), 503
    api_key = os.environ.get("KAIVOR_17TRACK_API_KEY") or ""
    for parcel in parcels:
        live = get_live_status(api_key, parcel.get("tracking_number") or "")
        parcel["live_status"] = live["detail"] if live else None
        parcel["live_updated"] = live["event_time"] if live else None
        # FP156 parcel honesty: only a real 17TRACK query counts as
        # "checked"; without a key the stored timestamp stands, so
        # silent tracking goes visibly stale instead of looking fresh.
        if api_key and parcel.get("tracking_number"):
            try:
                checked = store.mark_checked(parcel["id"])
                if checked:
                    parcel["last_checked_at"] = checked["last_checked_at"]
                    parcel["stale"] = checked["stale"]
                    parcel["stale_reason"] = checked["stale_reason"]
            except Exception:
                pass
    return jsonify({"success": True, "parcels": parcels, "live_configured": bool(api_key)})


@app.route("/api/parcels", methods=["POST"])
def api_parcels_add():
    store = parcels_store_or_none()
    if store is None:
        return jsonify({"success": False, "error": "Parcels are not configured on this server."}), 503
    data = request.json or {}
    name = str(data.get("name") or "").strip()
    if not name:
        return jsonify({"success": False, "error": "A name is required."}), 400
    if len(name) > 200:
        return jsonify({"success": False, "error": "A name is limited to 200 characters."}), 400
    carrier = str(data.get("carrier") or "Other").strip()[:50]
    tracking_number = str(data.get("tracking_number") or "").strip()[:100]
    try:
        parcel_id = store.add_parcel(
            name,
            carrier=carrier,
            tracking_number=tracking_number,
            status=str(data.get("status") or "").strip()[:200],
        )
    except Exception as exc:
        return jsonify({"success": False, "error": "Parcels unavailable just now."}), 503
    return jsonify({"success": True, "id": parcel_id})


@app.route("/api/parcels/<int:parcel_id>", methods=["PUT"])
def api_parcels_update(parcel_id):
    store = parcels_store_or_none()
    if store is None:
        return jsonify({"success": False, "error": "Parcels are not configured on this server."}), 503
    data = request.json or {}
    fields = {}
    if "name" in data:
        name = str(data.get("name") or "").strip()
        if not name:
            return jsonify({"success": False, "error": "A name is required."}), 400
        if len(name) > 200:
            return jsonify({"success": False, "error": "A name is limited to 200 characters."}), 400
        fields["name"] = name
    if "carrier" in data:
        fields["carrier"] = str(data.get("carrier") or "Other").strip()[:50]
    if "tracking_number" in data:
        fields["tracking_number"] = str(data.get("tracking_number") or "").strip()[:100]
    if "status" in data:
        fields["status"] = str(data.get("status") or "").strip()[:200]
    try:
        updated = store.update_parcel(parcel_id, **fields)
    except Exception as exc:
        return jsonify({"success": False, "error": "Parcels unavailable just now."}), 503
    if updated is None:
        return jsonify({"success": False, "error": "No parcel with that id."}), 404
    return jsonify({"success": True, "parcel": updated})


@app.route("/api/parcels/<int:parcel_id>", methods=["DELETE"])
def api_parcels_remove(parcel_id):
    store = parcels_store_or_none()
    if store is None:
        return jsonify({"success": False, "error": "Parcels are not configured on this server."}), 503
    try:
        removed = store.delete_parcel(parcel_id)
    except Exception as exc:
        return jsonify({"success": False, "error": "Parcels unavailable just now."}), 503
    if not removed:
        return jsonify({"success": False, "error": "No parcel with that id."}), 404
    return jsonify({"success": True})


# Parcel live-status sync: Muse calls 17TRACK through its own
# connection (the app holds no 17TRACK key) and posts the latest
# scan here. Authorised by the shared KAIVOR_CRON_TOKEN, like the
# other /api/cron routes. Matches parcels by tracking number
# (spaces ignored) and writes the scan into the parcel's status,
# which the Hub parcels card already shows. Without a matching
# parcel the update is skipped, never created.
@app.route("/api/cron/parcels-sync", methods=["POST"])
def api_cron_parcels_sync():
    if not _cron_authorized():
        return jsonify({"success": False, "error": "Unauthorized"}), 401
    store = parcels_store_or_none()
    if store is None:
        return jsonify({"success": False, "error": "Parcels are not configured on this server."}), 503
    data = request.json or {}
    updates = data.get("updates") or []
    if not isinstance(updates, list):
        return jsonify({"success": False, "error": "updates must be a list."}), 400
    try:
        parcels = store.list_parcels()
    except Exception as exc:
        return jsonify({"success": False, "error": "Parcels unavailable just now."}), 503
    by_number = {
        "".join(str(p.get("tracking_number") or "").split()): p
        for p in parcels
    }
    updated = 0
    for update in updates:
        if not isinstance(update, dict):
            continue
        number = "".join(str(update.get("tracking_number") or "").split())
        status = str(update.get("status") or "").strip()[:200]
        if not number:
            continue
        parcel = by_number.get(number)
        if parcel is None:
            continue
        if not status:
            # FP156: sync checked this parcel and found no scan yet —
            # record the check so "last checked" stays honest.
            try:
                store.mark_checked(parcel["id"])
                updated += 1
            except Exception:
                continue
            continue
        previous_status = str(parcel.get("status") or "").strip()
        try:
            store.update_parcel(parcel["id"], status=status)
            updated += 1
        except Exception:
            continue
        # FP149: a changed scan is an alert-centre + push event.
        if status != previous_status:
            record_and_dispatch(
                "parcel", f"📦 {parcel.get('name') or 'Parcel'} update",
                status, "/?view=hub",
                dedupe_key=f"parcel-{parcel['id']}-{status}",
            )
    return jsonify({"success": True, "updated": updated})


# Todoist sync: Muse reads Richie's Todoist through its own
# Todoist connection (no personal API token needed) and posts the
# today + overdue tasks here on a schedule. Authorised by the
# shared KAIVOR_CRON_TOKEN. The Hub card reads them back from
# GET /api/todoist/tasks. The posted list replaces the stored one,
# so tasks completed or deleted in Todoist disappear on the next sync.
@app.route("/api/cron/todoist-sync", methods=["POST"])
def api_cron_todoist_sync():
    if not _cron_authorized():
        return jsonify({"success": False, "error": "Unauthorized"}), 401
    store = todoist_store_or_none()
    if store is None:
        return jsonify({"success": False, "error": "Todoist sync is not configured on this server."}), 503
    data = request.json or {}
    tasks = data.get("tasks")
    if tasks is None or not isinstance(tasks, list):
        return jsonify({"success": False, "error": "tasks must be a list."}), 400
    try:
        count = store.replace_all(tasks)
    except Exception as exc:
        return jsonify({"success": False, "error": "Todoist sync unavailable just now."}), 503
    return jsonify({"success": True, "count": count})


@app.route("/api/todoist/tasks", methods=["GET"])
def api_todoist_tasks():
    store = todoist_store_or_none()
    if store is None:
        return jsonify({"success": False, "error": "Todoist sync is not configured on this server."}), 503
    try:
        tasks = store.list_tasks()
    except Exception as exc:
        return jsonify({"success": False, "error": "Todoist tasks unavailable just now."}), 503
    return jsonify({"success": True, "tasks": tasks})


# FP142: Hardcover sync. Muse reads Richie's Hardcover shelves
# through its own Hardcover connection (the API token lives only
# in Muse's Secure Vault; this app never holds it) and posts them
# here on a schedule, exactly like the Todoist sync. The Reading
# tab reads the shelves back from GET /api/reading/hardcover/
# shelves (PIN-gated). The same Muse run fetches the pending
# add-to-Want-to-Read queue, processes each item against Hardcover,
# and reports the outcome back here. Authorised by the shared
# KAIVOR_CRON_TOKEN, like the other /api/cron routes.
@app.route("/api/cron/hardcover-sync", methods=["POST"])
def api_cron_hardcover_sync():
    if not _cron_authorized():
        return jsonify({"success": False, "error": "Unauthorized"}), 401
    store = hardcover_store_or_none()
    if store is None:
        return jsonify({"success": False, "error": "Hardcover sync is not configured on this server."}), 503
    data = request.json or {}
    books = data.get("books")
    if books is None or not isinstance(books, list):
        return jsonify({"success": False, "error": "books must be a list."}), 400
    try:
        count = store.replace_shelves(books)
        pending = store.list_pending_queue()
    except Exception as exc:
        return jsonify({"success": False, "error": "Hardcover sync unavailable just now."}), 503
    return jsonify({"success": True, "count": count, "pending_adds": pending})


@app.route("/api/cron/hardcover-queue", methods=["GET"])
def api_cron_hardcover_queue():
    if not _cron_authorized():
        return jsonify({"success": False, "error": "Unauthorized"}), 401
    store = hardcover_store_or_none()
    if store is None:
        return jsonify({"success": False, "error": "Hardcover sync is not configured on this server."}), 503
    try:
        pending = store.list_pending_queue()
    except Exception as exc:
        return jsonify({"success": False, "error": "Hardcover queue unavailable just now."}), 503
    return jsonify({"success": True, "pending_adds": pending})


@app.route("/api/cron/hardcover-queue/<int:item_id>/complete", methods=["POST"])
def api_cron_hardcover_queue_complete(item_id):
    if not _cron_authorized():
        return jsonify({"success": False, "error": "Unauthorized"}), 401
    store = hardcover_store_or_none()
    if store is None:
        return jsonify({"success": False, "error": "Hardcover sync is not configured on this server."}), 503
    data = request.json or {}
    try:
        updated = store.complete_queue_item(
            item_id,
            str(data.get("status") or ""),
            hardcover_book_id=data.get("hardcover_book_id"),
            error=data.get("error") or "",
        )
    except ValueError as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"success": False, "error": "Hardcover queue unavailable just now."}), 503
    if not updated:
        return jsonify({"success": False, "error": "No pending queue item with that id."}), 404
    return jsonify({"success": True})


# FP145: sleep sync. Muse reads Richie's Health Connect sleep
# sessions through its own connection and posts a one-line summary
# (duration + start/end only, no other health data) here on a
# schedule, like the Hardcover sync. Authorised by the shared
# KAIVOR_CRON_TOKEN. The Hub sleep ring reads it back through
# GET /api/hub/sleep, which is PIN-gated like the calendar and
# memories routes because it is personal health data.
@app.route("/api/cron/sleep-sync", methods=["POST"])
def api_cron_sleep_sync():
    if not _cron_authorized():
        return jsonify({"success": False, "error": "Unauthorized"}), 401
    store = sleep_store_or_none()
    if store is None:
        return jsonify({"success": False, "error": "Sleep sync is not configured on this server."}), 503
    try:
        summary = validate_sleep_payload(request.json or {})
    except ValueError as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    try:
        stored = store.upsert_sleep(summary)
    except Exception as exc:
        return jsonify({"success": False, "error": "Sleep sync unavailable just now."}), 503
    return jsonify({"success": True, "sleep": stored})


@app.route("/api/hub/sleep", methods=["GET"])
def api_hub_sleep():
    denied = check_mutation_access()
    if denied is not None:
        return denied
    store = sleep_store_or_none()
    if store is None:
        return jsonify({"success": False, "error": "Sleep sync is not configured on this server."}), 503
    try:
        latest = store.latest_sleep()
        # FP156: last 14 nights feed the Hub trend tile (PIN-gated
        # like the ring; never cached by the service worker).
        nights = store.recent_sleep(14)
    except Exception as exc:
        return jsonify({"success": False, "error": "Sleep data unavailable just now."}), 503
    return jsonify({"success": True, "sleep": latest, "nights": nights,
                    "trends": sleep_trends(nights)})


# FP160 pack 5: daily health aggregates (steps / heart rate /
# distance) synced by Muse from Health Connect, same pattern and
# privacy as sleep: aggregates only, cron-token write, PIN-gated
# read, never cached by the service worker.
@app.route("/api/cron/health-sync", methods=["POST"])
def api_cron_health_sync():
    if not _cron_authorized():
        return jsonify({"success": False, "error": "Unauthorized"}), 401
    store = sleep_store_or_none()
    if store is None:
        return jsonify({"success": False, "error": "Health sync is not configured on this server."}), 503
    try:
        days = validate_health_payload(request.json or {})
    except ValueError as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    try:
        stored = store.upsert_health_days(days)
    except Exception as exc:
        return jsonify({"success": False, "error": "Health sync unavailable just now."}), 503
    return jsonify({"success": True, "days_stored": stored})


@app.route("/api/hub/health", methods=["GET"])
def api_hub_health():
    denied = check_mutation_access()
    if denied is not None:
        return denied
    store = sleep_store_or_none()
    if store is None:
        return jsonify({"success": False, "error": "Health sync is not configured on this server."}), 503
    try:
        days = store.recent_health_days(14)
    except Exception as exc:
        return jsonify({"success": False, "error": "Health data unavailable just now."}), 503
    return jsonify({"success": True, "days": days,
                    "trends": health_trends(days)})


# FP149: Web Push alerts + in-app alert centre. Pushes are
# payload-free (see push_store.py): the service worker wakes and
# reads the newest alert from GET /api/alerts with Richie's session
# cookie, so notification text never leaves the PIN gate. Subscribe/
# unsubscribe/test are PIN-gated mutations (guarded set above);
# /api/alerts is PIN-gated like sleep/memories. The cron
# alerts-check route evaluates time-based triggers (LFC kick-off
# window, live LFC score changes, today's brief, new gigs) with
# dedupe keys so each event alerts once.
@app.route("/api/push/config", methods=["GET"])
def api_push_config():
    config = vapid_config()
    return jsonify({
        "success": True,
        "configured": config["configured"],
        "public_key": config["public"] if config["configured"] else None,
    })


@app.route("/api/push/subscribe", methods=["POST"])
def api_push_subscribe():
    store = push_store_or_none()
    if store is None:
        return jsonify({"success": False, "error": "Push storage is not configured on this server."}), 503
    try:
        sub = validate_subscription(request.json or {})
    except ValueError as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    try:
        store.upsert_subscription(sub)
    except Exception as exc:
        return jsonify({"success": False, "error": "Push subscribe unavailable just now."}), 503
    return jsonify({"success": True, "configured": vapid_config()["configured"]})


@app.route("/api/push/unsubscribe", methods=["POST"])
def api_push_unsubscribe():
    store = push_store_or_none()
    if store is None:
        return jsonify({"success": False, "error": "Push storage is not configured on this server."}), 503
    endpoint = str((request.json or {}).get("endpoint") or "").strip()
    if not endpoint:
        return jsonify({"success": False, "error": "endpoint is required."}), 400
    try:
        removed = store.remove_subscription(endpoint)
    except Exception as exc:
        return jsonify({"success": False, "error": "Push unsubscribe unavailable just now."}), 503
    return jsonify({"success": True, "removed": removed})


@app.route("/api/push/test", methods=["POST"])
def api_push_test():
    # Test alerts bypass quiet hours (Richie tapped the button) but
    # still record in the alert centre like any other alert.
    result = record_and_dispatch(
        "test", "Kaivor test notification",
        "Push alerts are working. Eddie approves.", "/?view=hub",
        bypass_quiet=True,
    )
    if result.get("error") == "push_not_configured":
        return jsonify({"success": False, "error": "Push storage is not configured on this server."}), 503
    return jsonify({"success": True, "sent": result["sent"],
                    "skipped": result["skipped"],
                    "vapid_configured": vapid_config()["configured"]})


@app.route("/api/alerts", methods=["GET"])
def api_alerts():
    denied = check_mutation_access()
    if denied is not None:
        return denied
    store = push_store_or_none()
    if store is None:
        return jsonify({"success": False, "error": "Alerts are not configured on this server."}), 503
    try:
        alerts = store.list_alerts(limit=30)
    except Exception as exc:
        return jsonify({"success": False, "error": "Alerts unavailable just now."}), 503
    return jsonify({"success": True, "alerts": alerts})



# FP169 pack 2: brief quality + PIN-gated Past briefs archive.
# The archive used to fetch the assistant's public /briefs straight
# from the browser; now it goes through this server-side proxy
# behind the Reading PIN (same gate as sleep/memories). FP171
# added the Daily Brief card itself to the same proxy pattern.
# The proxy sends
# X-Kaivor-Cron-Token server-side so the assistant's own /briefs
# route can require auth (BRIEFS_REQUIRE_AUTH) without breaking
# the archive or brief-quality tiles.
_ASSISTANT_BASE = "https://kaivor-assistant-394400160142.europe-west2.run.app"


def _assistant_base():
    return (os.environ.get("KAIVOR_ASSISTANT_URL") or _ASSISTANT_BASE).rstrip("/")


def _assistant_auth_headers():
    """Server-side auth for assistant proxies (briefs + Hands).

    The assistant accepts X-Kaivor-Cron-Token; the value comes from
    this service's KAIVOR_CRON_TOKEN secret mount and must never be
    sent to the browser.
    """
    token = (os.environ.get("KAIVOR_CRON_TOKEN") or "").strip()
    return {"X-Kaivor-Cron-Token": token} if token else {}


def _fetch_assistant_briefs(limit, query=""):
    params = {"limit": max(1, min(int(limit or 7), 30))}
    if query:
        params["q"] = str(query)[:100]
    response = requests.get(f"{_assistant_base()}/briefs",
                            params=params,
                            headers=_assistant_auth_headers(), timeout=15)
    response.raise_for_status()
    data = response.json() or {}
    return data.get("briefs") or []


@app.route("/api/hub/latest-brief", methods=["GET"])
def api_hub_latest_brief():
    """Daily Brief card proxy (FP171).

    The assistant's /latest-brief now requires a control token; the
    browser reads it through here, behind the Reading PIN, and the
    token stays server-side. Response shape is the assistant's own
    ({success, brief}) so the card code is unchanged.
    """
    denied = check_personal_access()
    if denied is not None:
        return denied
    try:
        response = requests.get(f"{_assistant_base()}/latest-brief",
                                headers=_assistant_auth_headers(),
                                timeout=15)
        response.raise_for_status()
        return jsonify(response.json() or {})
    except Exception:
        return jsonify({"success": False,
                        "error": "Daily brief unavailable — the brief "
                                 "service did not answer."}), 502


@app.route("/api/hub/briefs-archive", methods=["GET"])
def api_hub_briefs_archive():
    denied = check_mutation_access()
    if denied is not None:
        return denied
    try:
        briefs = _fetch_assistant_briefs(
            request.args.get("limit", 30), request.args.get("q", ""))
    except Exception:
        return jsonify({"success": False,
                        "error": "Past briefs unavailable — the brief service did not answer."}), 502
    return jsonify({"success": True, "briefs": briefs, "count": len(briefs)})


@app.route("/api/hub/brief-quality", methods=["GET"])
def api_hub_brief_quality():
    denied = check_mutation_access()
    if denied is not None:
        return denied
    try:
        briefs = _fetch_assistant_briefs(7)
    except Exception:
        return jsonify({"success": False,
                        "error": "Brief quality unavailable — the brief service did not answer."}), 502
    return jsonify({"success": True, **brief_quality_summary(briefs)})


# FP169 pack 4: Kaivor Hands Hub card. Server-side proxy to the
# assistant's /hands/status and /hands/control. Auth is the shared
# KAIVOR_CRON_TOKEN secret mounted on this service, sent only
# server-to-server as X-Kaivor-Cron-Token (never to the browser).
# Assistant contract: {success, enabled, configured, storage,
# last_task, log[]}; control body is exactly {"enabled": bool}.
# PIN-gated throughout.
def _hands_token():
    return (os.environ.get("KAIVOR_CRON_TOKEN") or "").strip()


def _hands_headers():
    return _assistant_auth_headers()


def _hands_unavailable(reason):
    return {
        "success": True, "available": False, "reason": reason,
        "enabled": None, "configured": None, "storage": None,
        "status": None, "last_task": None, "log": [],
    }


@app.route("/api/hub/hands", methods=["GET"])
def api_hub_hands():
    denied = check_mutation_access()
    if denied is not None:
        return denied
    if not _hands_token():
        return jsonify(_hands_unavailable(
            "Hands status unavailable — no KAIVOR_CRON_TOKEN is "
            "bound to the news service yet."))
    try:
        response = requests.get(f"{_assistant_base()}/hands/status",
                                headers=_hands_headers(), timeout=8)
        response.raise_for_status()
        payload = response.json() or {}
    except Exception:
        return jsonify(_hands_unavailable(
            "Hands status unavailable — the assistant did not answer."))
    return jsonify({"available": True,
                    **normalise_hands_status(payload)})


@app.route("/api/hub/hands/control", methods=["POST"])
def api_hub_hands_control():
    # PIN gate via _GUARDED_MUTATION_ENDPOINTS (before_request).
    if not _hands_token():
        return jsonify({
            "success": False, "available": False,
            "error": "Hands control unavailable — no KAIVOR_CRON_TOKEN is "
                     "bound to the news service yet.",
        }), 503
    data = request.json or {}
    if not isinstance(data.get("enabled"), bool):
        return jsonify({"success": False,
                        "error": "Send {enabled: true/false}."}), 400
    enabled = data["enabled"]
    try:
        response = requests.post(
            f"{_assistant_base()}/hands/control",
            headers=_hands_headers(),
            json={"enabled": enabled},
            timeout=8)
        response.raise_for_status()
        payload = response.json() or {}
    except Exception:
        return jsonify({"success": False, "available": False,
                        "error": "Hands control unavailable — the assistant did not answer."}), 502
    return jsonify({"available": True,
                    **normalise_hands_status(payload)})


# FP170 pack 3: system-health Hub tile. One PIN-gated endpoint
# aggregating real state only: last brief quality (FP169 proxy),
# gig sync/prices-checked, Hardcover shelf sync, alert centre +
# push subscriptions, Amazon tracker. Each source is read
# defensively — a source that cannot be read reports "unknown"
# in its row instead of failing the whole tile or inventing a
# timestamp. SerpApi credits have no source in Kaivor (key held
# by Muse) and the tile says so. The notifications row itself
# is finished client-side (permission/subscription are phone
# state); only server facts ride along here. Subscription
# endpoints are counted, never returned.
def _system_health_parts():
    parts = {}
    try:
        summary = brief_quality_summary(_fetch_assistant_briefs(7))
        rows = summary.get("briefs") or []
        latest = max(rows, key=lambda r: _health_parse_ts(
            r.get("created_at")) or datetime.min.replace(
                tzinfo=timezone.utc), default=None)
        parts["brief"] = {
            "count": summary.get("count") or 0,
            "clean": summary.get("clean") or 0,
            "with_warnings": summary.get("with_warnings") or 0,
            "latest_at": (latest or {}).get("created_at"),
            "latest_warnings": (latest or {}).get("warnings") or [],
        }
    except Exception:
        parts["brief"] = None
    try:
        store = gig_prices_store_or_none()
        gigs = store.list_gigs() if store is not None else None
        if gigs is None:
            parts["gigs"] = None
        else:
            priced = [g for g in gigs
                      if g.get("price_min") is not None
                      and g.get("synced_at")]
            parts["gigs"] = {
                "synced_count": len(gigs),
                "priced_count": len(priced),
                "last_synced_at": max(
                    (g["synced_at"] for g in gigs if g.get("synced_at")),
                    default=None),
                "prices_checked_at": max(
                    (g["synced_at"] for g in priced), default=None),
            }
    except Exception:
        parts["gigs"] = None
    try:
        store = hardcover_store_or_none()
        shelves = store.list_shelves() if store is not None else None
        if shelves is None:
            parts["reading"] = None
        else:
            parts["reading"] = {
                "synced_at": shelves.get("synced_at"),
                "total_books": sum((shelves.get("counts") or {}).values()),
                "pending": len(shelves.get("pending_adds") or []),
            }
    except Exception:
        parts["reading"] = None
    try:
        store = push_store_or_none()
        configured = bool(vapid_config().get("configured"))
        if store is None:
            parts["alerts"] = {"configured": configured,
                               "subscriptions": None,
                               "unavailable": True}
        else:
            alerts = store.list_alerts(limit=30)
            parts["alerts"] = {
                "configured": configured,
                "subscriptions": len(store.list_subscriptions()),
                "alert_count": len(alerts),
                "last_alert_at": (alerts[0].get("created_at")
                                  if alerts else None),
                "last_alert_type": (alerts[0].get("type")
                                    if alerts else None),
            }
    except Exception:
        parts["alerts"] = None
    try:
        store = shopping_store_or_none()
        items = store.list_items() if store is not None else None
        if items is None:
            parts["amazon"] = None
        else:
            tracked = [i for i in items if is_amazon_item(i)
                       and not i.get("bought")]
            parts["amazon"] = {
                "tracked": len(tracked),
                "last_checked_at": max(
                    (i["last_checked"] for i in tracked
                     if i.get("last_checked")), default=None),
            }
    except Exception:
        parts["amazon"] = None
    return parts


@app.route("/api/hub/system-health", methods=["GET"])
def api_hub_system_health():
    denied = check_mutation_access()
    if denied is not None:
        return denied
    return jsonify({"success": True,
                    **build_system_health(_system_health_parts())})


_ALERTS_CHECK_LOCK = threading.Lock()
_ALERTS_CHECK_STATE = {"last_run": 0.0}
def _latest_brief_url():
    return f"{_assistant_base()}/latest-brief"


def _run_alerts_check() -> dict:
    """Evaluate time-based alert triggers once. Dedupe keys in the
    alerts table make every event alert at most once, so this is
    safe to call from cron and opportunistically from the app."""
    fired = []
    now = datetime.now(LONDON)
    # LFC kick-off within the hour + live score changes.
    try:
        scores = get_scores()
        fixture = ((scores.get("liverpool") or {}).get("next_fixture") or {})
        kickoff_raw = str(fixture.get("date") or "")
        if kickoff_raw:
            kickoff = datetime.fromisoformat(kickoff_raw.replace("Z", "+00:00"))
            minutes = (kickoff - now).total_seconds() / 60
            if 0 <= minutes <= 60:
                label = f"{fixture.get('home_short') or fixture.get('home')} v {fixture.get('away_short') or fixture.get('away')}"
                result = record_and_dispatch(
                    "lfc", f"⚽ Kick-off soon: {label}",
                    f"{fixture.get('competition') or 'Liverpool'} · "
                    f"{kickoff.astimezone(LONDON).strftime('%H:%M')} today.",
                    "/?view=hub",
                    dedupe_key=f"lfc-kickoff-{kickoff_raw}",
                )
                if result.get("recorded"):
                    fired.append("lfc-kickoff")
        for match in (scores.get("premier_league") or []):
            names = f"{match.get('home') or ''} {match.get('away') or ''}"
            if match.get("state") != "in" or "Liverpool" not in names:
                continue
            score_label = (f"{match.get('home')} {match.get('home_score')}–"
                           f"{match.get('away_score')} {match.get('away')}")
            result = record_and_dispatch(
                "lfc", f"⚽ {score_label}",
                f"Live now{(' · ' + str(match.get('detail'))) if match.get('detail') else ''}.",
                "/?view=hub",
                dedupe_key=f"lfc-score-{now.date().isoformat()}-{score_label}",
            )
            if result.get("recorded"):
                fired.append("lfc-score")
    except Exception:
        pass
    # Today's brief, once it exists (assistant saves it ~06:00).
    try:
        if now.hour >= 5:
            response = requests.get(_latest_brief_url(),
                                    headers=_assistant_auth_headers(),
                                    timeout=10)
            if response.ok:
                payload = response.json() or {}
                brief = payload.get("brief") or {}
                stamp = str(brief.get("created_at") or brief.get("date") or "")
                if stamp[:10] == now.date().isoformat():
                    result = record_and_dispatch(
                        "brief", "🌅 Your morning brief is ready",
                        "Weather, headlines, football and Eddie's take.",
                        "/?view=hub",
                        dedupe_key=f"brief-{now.date().isoformat()}",
                    )
                    if result.get("recorded"):
                        fired.append("brief")
    except Exception:
        pass
    # New gigs from saved artists (dedupe stops repeats; cap per run).
    try:
        gigs_result = get_gigs(os.environ.get("KAIVOR_SKIDDLE_API_KEY"))
        sent_gigs = 0
        for gig in (gigs_result.get("gigs") or []):
            if sent_gigs >= 3:
                break
            key = "gig-{}-{}-{}".format(
                str(gig.get("artist") or "").lower(),
                str(gig.get("event") or "").lower(),
                gig.get("date") or "")
            result = record_and_dispatch(
                "gig", f"🎸 {gig.get('artist')} near you",
                f"{gig.get('event') or 'Live'} · {gig.get('venue') or ''} · {gig.get('date') or ''}".strip(" ·"),
                "/?view=hub", dedupe_key=key,
            )
            if result.get("recorded"):
                fired.append("gig")
                sent_gigs += 1
    except Exception:
        pass
    return {"fired": fired}


@app.route("/api/cron/alerts-check", methods=["GET", "POST"])
def api_cron_alerts_check():
    if not _cron_authorized():
        return jsonify({"success": False, "error": "Unauthorized"}), 401
    _maybe_auto_refresh_finance()  # FP160: 5-min cron keeps markets fresh
    return jsonify({"success": True, **_run_alerts_check()})


# FP219: combined server-side cron tick. One Cloud Scheduler job
# (every 5 minutes, free tier) replaces four Muse agent crons
# (alerts-check 5m, hardcover-sync 5m, keep-warm 10m, task-alerts
# 15m) plus the hourly news refresh, which were exhausting the
# Muse daily scheduled-run budget. The scheduler hit itself keeps
# the instance warm, so no separate keep-warm is needed. Individual
# endpoints stay working for rollback. Cron-token gated like the
# other /api/cron routes; never log the token.
def _hardcover_graphql(token, query, variables=None):
    payload = {"query": query}
    if variables is not None:
        payload["variables"] = variables
    response = requests.post(
        "https://api.hardcover.app/v1/graphql",
        json=payload,
        headers={"Authorization": f"Bearer {token}",
                 "Content-Type": "application/json"},
        timeout=30,
    )
    response.raise_for_status()
    body = response.json()
    if body.get("errors"):
        raise RuntimeError(str(body["errors"])[:300])
    return body.get("data") or {}


def _server_hardcover_sync():
    """FP219: shelves + add-queue sync from the server itself.

    Runs only when HARDCOVER_TOKEN is configured (Secret Manager).
    Until Richie supplies a token for the server, returns
    not_configured and the Muse cron keeps owning this sync; the
    token in Muse's Secure Vault cannot be extracted.
    """
    token = os.environ.get("HARDCOVER_TOKEN", "").strip()
    if not token:
        return {"status": "not_configured"}
    store = hardcover_store_or_none()
    if store is None:
        return {"status": "store_unavailable"}
    shelves = {1: "want_to_read", 2: "currently_reading", 3: "read"}
    fields = "id rating book { id title pages image { url } contributions { author { name } } }"

    def fetch_books():
        query = ("{ me { "
                 f"want: user_books(where: {{status_id: {{_eq: 1}}}}, limit: 1000) {{ {fields} }} "
                 f"reading: user_books(where: {{status_id: {{_eq: 2}}}}, limit: 1000) {{ {fields} }} "
                 f"read: user_books(where: {{status_id: {{_eq: 3}}}}, limit: 1000) {{ {fields} }} "
                 "} }")
        me = ((_hardcover_graphql(token, query).get("me") or [{}])[0])
        books = []
        for alias, status_id in (("want", 1), ("reading", 2), ("read", 3)):
            for entry in me.get(alias) or []:
                book = entry.get("book") or {}
                if not book.get("id"):
                    continue
                authors = [(c.get("author") or {}).get("name", "")
                           for c in book.get("contributions") or []]
                books.append({
                    "hardcover_book_id": book["id"],
                    "shelf": shelves[status_id],
                    "title": book.get("title") or "",
                    "author": ", ".join(a for a in authors if a),
                    "cover_url": (book.get("image") or {}).get("url") or "",
                    "rating": entry.get("rating"),
                    "pages": book.get("pages"),
                })
        return books

    def normalise(value):
        return re.sub(r"[^a-z0-9]+", " ", str(value or "").lower()).strip()

    def clean_isbn(value):
        return re.sub(r"[^0-9Xx]", "", str(value or "")).upper()

    def search(query_text):
        data = _hardcover_graphql(
            token,
            'query($q: String!) { search(query: $q, query_type: "Book", '
            "per_page: 10, page: 1) { ids results } }",
            {"q": query_text})
        hits = ((data.get("search") or {}).get("results") or {}).get("hits") or []
        return [hit.get("document") or {} for hit in hits]

    def pick_match(item, documents):
        isbn = clean_isbn(item.get("isbn"))
        title = normalise(item.get("title"))
        author = normalise(item.get("author"))
        surname = author.split()[-1] if author else ""
        scored = []
        for doc in documents:
            if not doc.get("id"):
                continue
            doc_isbns = {clean_isbn(v) for v in doc.get("isbns") or []}
            doc_title = normalise(doc.get("title"))
            names = [normalise(n) for n in doc.get("author_names") or []]
            score = 0
            if isbn and isbn in doc_isbns:
                score += 1000
            if title and doc_title == title:
                score += 100
            elif title and (title in doc_title or doc_title in title):
                score += 25
            if author and any(author == n or (surname and surname in n.split())
                              for n in names):
                score += 50
            scored.append((score, int(doc.get("users_count") or 0), doc))
        if not scored:
            return None
        scored.sort(key=lambda e: (e[0], e[1]), reverse=True)
        return scored[0][2] if scored[0][0] >= 100 else None

    books = fetch_books()
    count = store.replace_shelves(books)
    pending = store.list_pending_queue()
    want_ids = {b["hardcover_book_id"] for b in books
                if b["shelf"] == "want_to_read"}
    processed = []
    for item in pending:
        try:
            match = None
            if item.get("isbn"):
                match = pick_match(item, search(item["isbn"]))
            if match is None:
                query_text = " ".join(p for p in (item.get("title"),
                                                  item.get("author")) if p)
                match = pick_match(item, search(query_text))
            if match is None:
                store.complete_queue_item(
                    item["id"], "failed",
                    error="No confident Hardcover match found.")
                processed.append([item["id"], "failed-no-match"])
                continue
            book_id = int(match["id"])
            if book_id not in want_ids:
                _hardcover_graphql(
                    token,
                    "mutation($bookId: Int!) { insert_user_book("
                    "object: {book_id: $bookId, status_id: 1}) { id } }",
                    {"bookId": book_id})
            store.complete_queue_item(item["id"], "done",
                                      hardcover_book_id=book_id)
            processed.append([item["id"], "done"])
        except Exception:
            processed.append([item["id"], "left-pending"])
    if any(status == "done" for _, status in processed):
        count = store.replace_shelves(fetch_books())
    return {"status": "ok", "count": count, "queue_processed": processed}


@app.route("/api/cron/tick", methods=["GET", "POST"])
def api_cron_tick():
    if not _cron_authorized():
        return jsonify({"success": False, "error": "Unauthorized"}), 401
    now = datetime.now(timezone.utc)
    results = {}
    # Every tick (5m): time-based push alerts + markets piggyback.
    try:
        _maybe_auto_refresh_finance()
        results["alerts"] = {"success": True, **_run_alerts_check()}
    except Exception as exc:
        results["alerts"] = {"success": False, "error": type(exc).__name__}
    # Every tick: Hardcover shelves/queue (no-ops until token set).
    try:
        results["hardcover"] = _server_hardcover_sync()
    except Exception as exc:
        results["hardcover"] = {"status": "error", "error": type(exc).__name__}
    # Every 15m: task due alerts (same handler as the old cron).
    if now.minute % 15 < 5:
        try:
            response = api_automation_tasks_due()
            body = response[0].get_json() if isinstance(response, tuple) else response.get_json()
            results["tasks"] = body
        except Exception as exc:
            results["tasks"] = {"success": False, "error": type(exc).__name__}
    # Hourly: news refresh (same handler as the old cron).
    if now.minute < 5:
        try:
            payload, status = _start_background_refresh("kaivor-cron-tick")
            results["news"] = {"status": status, **payload}
        except Exception as exc:
            results["news"] = {"success": False, "error": type(exc).__name__}
    print(f"CRON TICK {now.isoformat()} "
          f"alerts={results.get('alerts', {}).get('success')} "
          f"hardcover={results.get('hardcover', {}).get('status')} "
          f"tasks={'tasks' in results} news={'news' in results}", flush=True)
    return jsonify({"success": True, "tick_at": now.isoformat(),
                    "results": results})


def _opportunistic_alerts_check():
    """Throttled background trigger evaluation when the app is used,
    so kick-off/goal alerts also fire without an external cron."""
    with _ALERTS_CHECK_LOCK:
        if time.time() - _ALERTS_CHECK_STATE["last_run"] < 300:
            return
        _ALERTS_CHECK_STATE["last_run"] = time.time()
    threading.Thread(target=lambda: _run_alerts_check(), daemon=True,
                     name="kaivor-alerts-check").start()


# FP139: prompt library for the chat section. The library is the
# curated prompts.chat set, Richie's own prompts mined from his
# Gemini/ChatGPT history, the official Gemini prompting-guide
# examples, and any custom prompts he saves from the chat picker.
# The store is public.prompts in the same Supabase database as
# Todoist/parcels, created by the store itself on first use.
# GET is PIN-gated like /api/todoist/tasks (FP171); saving/deleting
# are PIN-gated mutations (see _GUARDED_MUTATION_ENDPOINTS); the
# seed POST is authorised by the shared KAIVOR_CRON_TOKEN, like the
# Todoist sync, and upserts by id so re-seeding never wipes a
# custom prompt Richie saved.
# FP158: CIS mileage & expenses tracker. Private financial data, so
# the page and every API route require the unlocked PIN session
# (same gate as Reading/Memories); POST/DELETE also sit in
# _GUARDED_MUTATION_ENDPOINTS. Storage: public.cis_entries via
# cis_store (self-creating table, RLS on, no policies).
@app.route("/cis")
def cis_page():
    denied = check_mutation_access()
    if denied is not None:
        from flask import redirect
        return redirect("/reading")
    return render_template("cis.html")


def _cis_number(value, field, required=False):
    if value is None or (isinstance(value, str) and not value.strip()):
        return (None, f"{field} is required.") if required else (None, None)
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None, f"{field} must be a number."
    if number < 0 or number > 9999999.99:
        return None, f"{field} is out of range."
    return round(number, 2), None


@app.route("/api/cis", methods=["GET"])
def api_cis():
    denied = check_mutation_access()
    if denied is not None:
        return denied
    store = cis_store_or_none()
    if store is None:
        return jsonify({"success": False, "error": "CIS tracker is not configured on this server."}), 503
    try:
        return jsonify({"success": True, "entries": store.list_entries()})
    except Exception:
        return jsonify({"success": False, "error": "CIS tracker storage is unavailable right now."}), 503


@app.route("/api/cis", methods=["POST"])
def api_cis_add():
    store = cis_store_or_none()
    if store is None:
        return jsonify({"success": False, "error": "CIS tracker is not configured on this server."}), 503
    data = request.json or {}
    kind = str(data.get("kind") or "").strip()
    if kind not in CIS_KINDS:
        return jsonify({"success": False, "error": "Choose mileage, expense or CIS pay."}), 400
    entry_date = _valid_due_date(data.get("entry_date"))
    if not entry_date:
        return jsonify({"success": False, "error": "A valid date is required."}), 400
    entry = {"kind": kind, "entry_date": entry_date, "category": "",
             "label": str(data.get("label") or "").strip()[:200],
             "detail": str(data.get("detail") or "").strip()[:500],
             "miles": None, "amount": None, "gross": None,
             "cis_deducted": None, "net": None,
             "receipt_ref": str(data.get("receipt_ref") or "").strip()[:500]}
    if kind == "mileage":
        entry["miles"], err = _cis_number(data.get("miles"), "Miles", required=True)
        if err or not entry["miles"]:
            return jsonify({"success": False, "error": err or "Miles must be above zero."}), 400
    elif kind == "expense":
        category = str(data.get("category") or "other").strip()
        entry["category"] = category if category in CIS_CATEGORIES else "other"
        entry["amount"], err = _cis_number(data.get("amount"), "Amount", required=True)
        if err:
            return jsonify({"success": False, "error": err}), 400
    else:
        for field, label, req in (("gross", "Gross", True),
                                  ("cis_deducted", "CIS tax deducted", False),
                                  ("net", "Net paid", False)):
            entry[field], err = _cis_number(data.get(field), label, required=req)
            if err:
                return jsonify({"success": False, "error": err}), 400
        if entry["net"] is None:
            entry["net"] = round(entry["gross"] - (entry["cis_deducted"] or 0), 2)
    try:
        return jsonify({"success": True, "entry": store.add(entry)})
    except Exception:
        return jsonify({"success": False, "error": "CIS tracker storage is unavailable right now."}), 503


@app.route("/api/cis/<int:entry_id>", methods=["DELETE"])
def api_cis_remove(entry_id):
    store = cis_store_or_none()
    if store is None:
        return jsonify({"success": False, "error": "CIS tracker is not configured on this server."}), 503
    try:
        removed = store.delete(entry_id)
    except Exception:
        return jsonify({"success": False, "error": "CIS tracker storage is unavailable right now."}), 503
    if not removed:
        return jsonify({"success": False, "error": "No entry with that id."}), 404
    return jsonify({"success": True})


# FP162 pack 3: watch project tracker. Projects + parts with
# wanted/ordered/fitted status, costs and genuine-part flags.
# PIN-gated throughout; Supabase via hub_tools_store. No photos:
# Kaivor has no safe upload/storage pattern yet, so none invented.
def _watch_store_or_503():
    store = hub_tools_store_or_none()
    if store is None:
        return None, (jsonify({"success": False,
                                "error": "Watch tracker is not configured on this server."}), 503)
    return store, None


@app.route("/api/watch/projects", methods=["GET"])
def api_watch_projects():
    denied = check_mutation_access()
    if denied is not None:
        return denied
    store, error = _watch_store_or_503()
    if error:
        return error
    try:
        return jsonify({"success": True, "projects": store.list_watch_projects(),
                        "project_statuses": list(WATCH_PROJECT_STATUSES),
                        "part_statuses": list(WATCH_STATUSES)})
    except Exception:
        return jsonify({"success": False,
                        "error": "Watch tracker storage is unavailable right now."}), 503


@app.route("/api/watch/projects", methods=["POST"])
def api_watch_project_add():
    store, error = _watch_store_or_503()
    if error:
        return error
    data = request.json or {}
    if not str(data.get("name") or "").strip():
        return jsonify({"success": False, "error": "Give the project a name."}), 400
    try:
        return jsonify({"success": True, "project": store.add_watch_project(data)})
    except Exception:
        return jsonify({"success": False,
                        "error": "Watch tracker storage is unavailable right now."}), 503


@app.route("/api/watch/projects/<int:project_id>", methods=["PUT"])
def api_watch_project_update(project_id):
    store, error = _watch_store_or_503()
    if error:
        return error
    data = request.json or {}
    if not str(data.get("name") or "").strip():
        return jsonify({"success": False, "error": "Give the project a name."}), 400
    try:
        updated = store.update_watch_project(project_id, data)
    except Exception:
        return jsonify({"success": False,
                        "error": "Watch tracker storage is unavailable right now."}), 503
    if updated is None:
        return jsonify({"success": False, "error": "No project with that id."}), 404
    return jsonify({"success": True, "project": updated})


@app.route("/api/watch/projects/<int:project_id>", methods=["DELETE"])
def api_watch_project_remove(project_id):
    store, error = _watch_store_or_503()
    if error:
        return error
    try:
        removed = store.delete_watch_project(project_id)
    except Exception:
        return jsonify({"success": False,
                        "error": "Watch tracker storage is unavailable right now."}), 503
    if not removed:
        return jsonify({"success": False, "error": "No project with that id."}), 404
    return jsonify({"success": True})


@app.route("/api/watch/projects/<int:project_id>/parts", methods=["POST"])
def api_watch_part_add(project_id):
    store, error = _watch_store_or_503()
    if error:
        return error
    data = request.json or {}
    if not str(data.get("name") or "").strip():
        return jsonify({"success": False, "error": "Name the part."}), 400
    try:
        part = store.add_watch_part(project_id, data)
    except Exception:
        return jsonify({"success": False,
                        "error": "Watch tracker storage is unavailable right now."}), 503
    if part is None:
        return jsonify({"success": False, "error": "No project with that id."}), 404
    return jsonify({"success": True, "part": part})


@app.route("/api/watch/parts/<int:part_id>", methods=["PUT"])
def api_watch_part_update(part_id):
    store, error = _watch_store_or_503()
    if error:
        return error
    data = request.json or {}
    if not str(data.get("name") or "").strip():
        return jsonify({"success": False, "error": "Name the part."}), 400
    try:
        updated = store.update_watch_part(part_id, data)
    except Exception:
        return jsonify({"success": False,
                        "error": "Watch tracker storage is unavailable right now."}), 503
    if updated is None:
        return jsonify({"success": False, "error": "No part with that id."}), 404
    return jsonify({"success": True, "part": updated})


@app.route("/api/watch/parts/<int:part_id>", methods=["DELETE"])
def api_watch_part_remove(part_id):
    store, error = _watch_store_or_503()
    if error:
        return error
    try:
        removed = store.delete_watch_part(part_id)
    except Exception:
        return jsonify({"success": False,
                        "error": "Watch tracker storage is unavailable right now."}), 503
    if not removed:
        return jsonify({"success": False, "error": "No part with that id."}), 404
    return jsonify({"success": True})


# FP162 pack 5: reading progress. Richie logs his current page;
# pace/finish estimates only from real dated entries (see
# reading_progress_summary). Keyed by Hardcover book id so the
# shelf sync never wipes it. PIN-gated; never cached by the SW.
@app.route("/api/reading/progress", methods=["GET"])
def api_reading_progress():
    denied = check_mutation_access()
    if denied is not None:
        return denied
    store = hub_tools_store_or_none()
    if store is None:
        return jsonify({"success": False,
                        "error": "Reading progress is not configured on this server."}), 503
    book_key = str(request.args.get("book_key") or "").strip()
    try:
        entries = store.list_reading_progress(book_key or None)
    except Exception:
        return jsonify({"success": False,
                        "error": "Reading progress storage is unavailable right now."}), 503
    total_pages = None
    try:
        total_pages = int(request.args.get("total_pages") or 0) or None
    except ValueError:
        total_pages = None
    if total_pages is None and entries:
        total_pages = entries[-1].get("total_pages")
    return jsonify({"success": True, "entries": entries,
                    "summary": reading_progress_summary(entries, total_pages)})


@app.route("/api/reading/progress", methods=["POST"])
def api_reading_progress_add():
    store = hub_tools_store_or_none()
    if store is None:
        return jsonify({"success": False,
                        "error": "Reading progress is not configured on this server."}), 503
    data = request.json or {}
    book_key = str(data.get("book_key") or "").strip()[:120]
    if not book_key:
        return jsonify({"success": False, "error": "Which book is this for?"}), 400
    try:
        current_page = int(data.get("current_page"))
    except (TypeError, ValueError):
        return jsonify({"success": False,
                        "error": "Enter your current page as a number."}), 400
    if current_page < 0 or current_page > 100000:
        return jsonify({"success": False, "error": "That page number looks wrong."}), 400
    total_pages = data.get("total_pages")
    try:
        total_pages = int(total_pages) if total_pages else None
    except (TypeError, ValueError):
        total_pages = None
    if total_pages is not None and not (0 < total_pages <= 100000):
        total_pages = None
    if total_pages is not None and current_page > total_pages:
        return jsonify({"success": False,
                        "error": "Current page is beyond the book's page count."}), 400
    entry_date = _valid_due_date(data.get("entry_date")) or \
        datetime.now(LONDON).date().isoformat()
    try:
        entry = store.add_reading_progress(
            book_key, str(data.get("title") or "").strip()[:200],
            total_pages, current_page, entry_date)
        entries = store.list_reading_progress(book_key)
    except Exception:
        return jsonify({"success": False,
                        "error": "Reading progress storage is unavailable right now."}), 503
    return jsonify({"success": True, "entry": entry,
                    "summary": reading_progress_summary(entries, total_pages)})


@app.route("/api/prompts", methods=["GET"])
def api_prompts():
    store = prompts_store_or_none()
    if store is None:
        return jsonify({"success": False, "error": "Prompt library is not configured on this server."}), 503
    try:
        prompts = store.list_prompts(
            search=request.args.get("q", ""),
            source=request.args.get("source", ""),
            category=request.args.get("category", ""),
            limit=request.args.get("limit", 200),
        )
        return jsonify({
            "success": True,
            "prompts": prompts,
            "count": len(prompts),
            "sources": store.list_sources(),
            "categories": store.list_categories(),
        })
    except Exception as exc:
        return jsonify({"success": False, "error": "Prompt library unavailable just now."}), 503


@app.route("/api/prompts", methods=["POST"])
def api_prompts_add():
    store = prompts_store_or_none()
    if store is None:
        return jsonify({"success": False, "error": "Prompt library is not configured on this server."}), 503
    data = request.json or {}
    try:
        saved = store.add_custom(
            data.get("title", ""), data.get("prompt", ""), data.get("category", "")
        )
    except ValueError as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"success": False, "error": f"Could not save prompt: {exc}"}), 503
    return jsonify({"success": True, "prompt": saved})


@app.route("/api/prompts/<prompt_id>", methods=["DELETE"])
def api_prompts_remove(prompt_id):
    store = prompts_store_or_none()
    if store is None:
        return jsonify({"success": False, "error": "Prompt library is not configured on this server."}), 503
    try:
        deleted = store.delete_custom(prompt_id)
    except Exception as exc:
        return jsonify({"success": False, "error": f"Could not delete prompt: {exc}"}), 503
    if not deleted:
        return jsonify({"success": False, "error": "That prompt cannot be deleted (only your saved prompts can be removed)."}), 404
    return jsonify({"success": True})


@app.route("/api/cron/prompts-seed", methods=["POST"])
def api_cron_prompts_seed():
    if not _cron_authorized():
        return jsonify({"success": False, "error": "Unauthorized"}), 401
    store = prompts_store_or_none()
    if store is None:
        return jsonify({"success": False, "error": "Prompt library is not configured on this server."}), 503
    data = request.json or {}
    prompts = data.get("prompts")
    if prompts is None or not isinstance(prompts, list):
        return jsonify({"success": False, "error": "prompts must be a list."}), 400
    try:
        count = store.upsert_many(prompts)
    except Exception as exc:
        return jsonify({"success": False, "error": "Prompt seed unavailable just now."}), 503
    return jsonify({"success": True, "count": count})


# FP106: Met Office Weather Warnings for Puddington. Public data,
# so the route is an open read. The feed URL + key are
# dashboard secrets; without them the route reports not_configured.
@app.route("/api/weather/warnings", methods=["GET"])
def api_weather_warnings():
    result = get_warnings(
        os.environ.get("KAIVOR_WARNINGS_FEED_URL"),
        os.environ.get("KAIVOR_WARNINGS_API_KEY"),
    )
    return jsonify({"success": result.get("status") == "ok", **result})


# FP110: live football scores (Premier League + England) from ESPN's free
# scoreboard feed. Public data, so the route is an open read
# and warnings. No key is needed; the module caches for 30 seconds.
@app.route("/api/football/scores", methods=["GET"])
def api_football_scores():
    result = get_scores()
    _opportunistic_alerts_check()
    return jsonify({"success": result.get("status") == "ok", **result})


# FP136: gig alerts for saved artists (Skiddle). The artist list is
# personal, so the route is PIN-gated (FP171). The key is a dashboard
# secret; without it the route reports not_configured.
# FP160 pack 2: Muse also syncs Ticketmaster gigs with real seat
# prices + checkout links (Kaivor holds no Ticketmaster key, same
# pattern as Hardcover). Synced gigs merge over Skiddle listings;
# prices are only ever what was retrieved, else an honest
# "prices not checked" note. A synced list alone is enough for
# status ok even if Skiddle is unconfigured/down.
@app.route("/api/gigs", methods=["GET"])
def api_gigs():
    result = get_gigs(os.environ.get("KAIVOR_SKIDDLE_API_KEY"))
    synced = []
    store = gig_prices_store_or_none()
    if store is not None:
        try:
            synced = store.list_gigs()
        except Exception:
            synced = []
    skiddle = result.get("gigs") or []
    merged = merge_gigs(skiddle, synced)
    # FP169 pack 3: when gig prices were last actually checked —
    # null (honest "not checked yet") until a priced gig exists.
    prices_checked_at_value = prices_checked_at(merged)
    if merged:
        return jsonify({"success": True, "status": "ok", "gigs": merged,
                        "synced_count": len(synced),
                        "prices_checked_at": prices_checked_at_value})
    return jsonify({"success": result.get("status") == "ok", **result,
                    "gigs": [], "synced_count": 0,
                    "prices_checked_at": prices_checked_at_value})


@app.route("/api/cron/gigs-sync", methods=["POST"])
def api_cron_gigs_sync():
    if not _cron_authorized():
        return jsonify({"success": False, "error": "Unauthorized"}), 401
    store = gig_prices_store_or_none()
    if store is None:
        return jsonify({"success": False, "error": "Gig prices sync is not configured on this server."}), 503
    try:
        gigs = validate_gig_sync(request.json or {})
    except ValueError as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    # FP169 pack 3: compare against the previously stored prices
    # BEFORE replacing, and alert (alert centre, deduped) on any
    # price_min change. First pricing never alerts.
    try:
        previous = store.list_gigs()
    except Exception:
        previous = []
    changes = gig_price_changes(previous, gigs)
    try:
        stored = store.replace_gigs(gigs)
    except Exception as exc:
        return jsonify({"success": False, "error": "Gig prices sync unavailable just now."}), 503
    for change in changes:
        arrow = "📉" if change["direction"] == "drop" else "📈"
        record_and_dispatch(
            "gig",
            f"{arrow} Gig price {change['direction']}: {change['artist']}",
            f"{change['event']} · {change.get('venue') or ''} · "
            f"{change['date']}: £{change['old_price_min']:.2f} → "
            f"£{change['new_price_min']:.2f} (lowest ticket).",
            "/?view=hub", dedupe_key=change["dedupe_key"],
        )
    return jsonify({"success": True, "gigs_stored": stored,
                    "price_changes": changes})


@app.route("/api/relevance_profile", methods=["GET", "PUT"])
def api_relevance_profile():
    if request.method == "GET":
        return jsonify({"success": True, "profile": load_profile()})

    data = request.json or {}
    profile = data.get("profile") if isinstance(data, dict) else None
    if not isinstance(profile, dict):
        return jsonify({"success": False, "error": "Profile object is required."}), 400
    saved = save_profile(profile)
    with _news_lock:
        current = list(_news_cache.get("articles", []))
    if current:
        from story_intelligence import enrich_articles as _enrich_articles
        refreshed = _enrich_articles(current)
        with _news_lock:
            _news_cache["articles"] = refreshed
    return jsonify({"success": True, "profile": saved})


@app.route("/api/story_timeline", methods=["POST"])
def api_story_timeline():
    data = request.json or {}
    article = data.get("article") or {}
    if not isinstance(article, dict) or not article.get("title"):
        return jsonify({"success": False, "error": "Article context is required."}), 400

    cluster_id = str(article.get("cluster_id") or "")
    members = []
    if cluster_id:
        with _news_lock:
            members = [
                item for item in _news_cache.get("articles", [])
                if item.get("cluster_id") == cluster_id
            ][:12]

    if not members:
        members = [article]

    timeline = build_story_timeline(members)
    return jsonify(
        {
            "success": True,
            "timeline": timeline,
            "evidence_note": "Timeline is based only on reports currently held by Kaivor for this story.",
        }
    )


@app.route("/api/story_intelligence", methods=["POST"])
def api_story_intelligence():
    data = request.json or {}
    article = data.get("article") or {}
    if not isinstance(article, dict) or not article.get("title"):
        return jsonify({"success": False, "error": "Article context is required."}), 400

    article = dict(article)
    cluster_id = str(article.get("cluster_id") or "")
    if cluster_id:
        with _news_lock:
            related = [
                item for item in _news_cache.get("articles", [])
                if item.get("cluster_id") == cluster_id and item.get("id") != article.get("id")
            ][:8]
        article["related_articles"] = related

    source_count = int(article.get("source_count") or article.get("independent_source_count") or 1)
    report_count = int(article.get("report_count") or max(1, int(article.get("related_count") or 0) + 1))
    repeated_same_source = int(article.get("repeated_same_source_reports") or 0)
    source_groups = article.get("story_sources") or []
    members = [article] + [item for item in article.get("related_articles") or [] if item.get("id") != article.get("id")]
    importance_model = build_importance_model(members, story_status=str(article.get("story_status") or ""))
    importance = importance_model["importance"]
    confidence_assessment = importance_model["confidence_assessment"]
    relevance = calculate_personal_relevance(article, load_profile())
    deterministic = (
        f"WHAT WE KNOW\n{article.get('what_we_know_hint') or 'Kaivor has limited evidence for this report.'}\n\n"
        f"WHY IT MATTERS\n{article.get('impact_hint') or article.get('why_matters_hint') or 'The significance depends on what is confirmed next.'}\n\n"
        f"IMPORTANCE\n{importance['label']} ({importance['score']}/100)\n{' '.join(importance['reasons'])}\n\n"
        f"CONFIDENCE\n{confidence_assessment['label']} ({confidence_assessment['score']}/100)\n{' '.join(confidence_assessment['reasons'])}\n\n"
        f"PERSONAL RELEVANCE\n{relevance['label']} ({relevance['score']}/100)\n{' '.join(relevance['reasons'])}\n\n"
        f"EVIDENCE STATUS\n{article.get('evidence_status') or 'Single-source'}\n"
        f"{evidence_sentence({
            'source_count': source_count,
            'report_count': report_count,
            'repeated_same_source_reports': repeated_same_source,
            'story_sources': source_groups,
        })}"
        + "\n\n"
        f"WHAT REMAINS UNCERTAIN\n{article.get('uncertainty_hint') or 'Further primary evidence or independent reporting could change the picture.'}"
    )

    context = [
        f"Title: {article.get('title', '')}",
        f"Source: {article.get('source', '')}",
        f"Category: {article.get('category', '')}",
        f"Published: {article.get('published', '')}",
        f"Summary: {article.get('description', '')}",
        f"Evidence status: {article.get('evidence_status', 'Single-source')}",
        f"Independent source-group count: {source_count}",
        f"Source groups: {', '.join(source_groups)}",
        f"Related report count: {report_count}",
        f"Repeated same-source reports: {repeated_same_source}",
        f"Importance: {importance['label']} ({importance['score']}/100)",
        f"Importance reasons: {' '.join(importance['reasons'])}",
        f"Confidence: {confidence_assessment['label']} ({confidence_assessment['score']}/100)",
        f"Confidence reasons: {' '.join(confidence_assessment['reasons'])}",
        f"Personal relevance: {relevance['label']} ({relevance['score']}/100)",
        f"Personal relevance reasons: {' '.join(relevance['reasons'])}",
    ]
    for item in article.get("related_articles") or []:
        context.append(
            f"Related report | source={item.get('source', '')} | title={item.get('title', '')} | summary={item.get('description', '')}"
        )

    system = (
        "You are Kaivor's evidence-first news intelligence analyst. Use only the supplied article and related-report context. "
        "Do not invent facts, motives, numbers, casualties, damage, locations, outcomes or causal links. "
        "Return exactly seven short sections: WHAT WE KNOW, WHY IT MATTERS, IMPORTANCE, CONFIDENCE, EVIDENCE STATUS, WHAT REMAINS UNCERTAIN, SOURCES. "
        "Use concrete story-specific details from the supplied text. Never use generic filler such as 'the significance should be assessed against wider context'. "
        "Distinguish multiple reports from multiple independent sources. Same-source reports are not independent corroboration. "
        "If evidence is thin, explicitly say that. Use the supplied deterministic importance and confidence assessments; do not invent scores or upgrade confidence. Keep the answer concise and factual.\n\n"
        + "\n".join(context)
    )

    # FP108: one provider call through the engine's provider layer.
    # The manager runs the priority chain (OpenRouter, then OpenAI)
    # and raises only when every provider has failed.
    try:
        provider, content = ProviderManager().generate_with_fallback(
            AIRequest(
                system=system,
                user="Produce the seven-section intelligence assessment now.",
                temperature=0.1,
            )
        )
    except ProviderError:
        content = ""
        provider = None
    if content and len(content) > 80:
        return jsonify({"success": True, "analysis": content, "provider": provider, "evidence": {"source_count": source_count, "report_count": report_count}})

    return jsonify({"success": True, "fallback": True, "analysis": deterministic, "evidence": {"source_count": source_count, "report_count": report_count}})


@app.route("/api/why_matters", methods=["POST"])
def api_why_matters():
    data = request.json or {}
    article = data.get("article") or {}
    if not isinstance(article, dict) or not article.get("title"):
        return jsonify({"success": False, "error": "Article context is required."}), 400

    category = str(article.get("category") or "News").strip()
    title = str(article.get("title") or "").strip()
    hint = str(article.get("why_matters_hint") or article.get("impact_hint") or "").strip()
    if hint and not hint.lower().startswith("the immediate significance depends"):
        return jsonify({"success": True, "why": hint, "source": "deterministic"})

    templates = {
        "World": "This matters because developments like this can affect people, governments and international stability. The wider significance depends on what is confirmed next.",
        "UK": "This matters because it could affect people, public services or government decisions in the UK. The practical impact depends on what happens next.",
        "Technology": "This matters because it could affect how technology is developed, used or regulated. Its longer-term importance depends on adoption and independent verification.",
        "Business": "This matters because it could affect companies, consumers, employment or markets. The scale of the impact depends on what happens next.",
        "Science": "This matters because it may add to our understanding of an important scientific or health issue. Its significance depends on the strength of the evidence and further research.",
        "Sport": "This matters because it could affect results, qualification, selection, form or the wider competition picture.",
    }
    why = templates.get(category, "This matters because it represents a current development worth monitoring. Its wider significance depends on what is confirmed next.")
    return jsonify({"success": True, "why": why, "source": "deterministic", "title": title})


@app.route("/api/ai_brief", methods=["POST"])
def api_ai_brief():
    data = request.json or {}
    article = data.get("article") if isinstance(data.get("article"), dict) else {}
    article = dict(article)
    article.setdefault("title", data.get("title", ""))
    article.setdefault("description", data.get("description", ""))
    if not str(article.get("title") or "").strip():
        return jsonify({"success": False, "error": "Article title is required."}), 400

    retrieval = {
        "status": "not_attempted",
        "attempted": False,
        "character_count": 0,
        "duration_ms": 0,
        "fallback_used": False,
        "quality_score": 0,
        "via_freedium": False,
        "content_source": "none",
    }
    source_type = str(article.get("source_type") or "article").strip().lower()
    link = str(article.get("url") or article.get("link") or "").strip()
    description = str(article.get("description") or "").strip()

    if source_type == "pasted_text":
        retrieval["status"] = "skipped_pasted_text"
    elif not link:
        retrieval["status"] = "skipped_no_url"
    elif len(description) >= 1200:
        retrieval["status"] = "skipped_description_long"
    else:
        retrieval["attempted"] = True
        import time
        started = time.monotonic()
        try:
            extraction = extract_article_text(link)
            retrieval["status"] = str(extraction.get("status") or "unavailable")
            retrieval["fallback_used"] = not bool(extraction.get("success"))
            if extraction.get("success") and extraction.get("text"):
                extracted_text = str(extraction["text"]).strip()
                article["description"] = extracted_text
                retrieval["character_count"] = len(extracted_text)
                article["retrieval_status"] = "full_text"
                article["retrieved_char_count"] = len(extracted_text)
                try:
                    quality_score = max(0, min(100, int(extraction.get("quality_score", 0))))
                except (TypeError, ValueError):
                    quality_score = 0
                content_source = str(extraction.get("content_source") or "unknown")
                if content_source not in {"semantic_container", "page_text_fallback", "freedium_mirror"}:
                    content_source = "unknown"
                retrieval.update({
                    "status": "full_text",
                    "character_count": len(extracted_text),
                    "quality_score": quality_score,
                    "content_source": content_source,
                    "via_freedium": bool(extraction.get("via_freedium")),
                })
            else:
                article["retrieval_status"] = retrieval["status"]
                article["retrieval_message"] = (
                    "Full article text was unavailable; the feed description was retained."
                )
        except Exception:
            retrieval["status"] = "extraction_error"
            retrieval["fallback_used"] = True
            article["retrieval_status"] = retrieval["status"]
            article["retrieval_message"] = (
                "Full article text was unavailable; the feed description was retained."
            )
        finally:
            retrieval["duration_ms"] = int((time.monotonic() - started) * 1000)

    messages = build_ai_brief_messages(article)
    providers = []
    api_key = os.environ.get("OPENROUTER_API_KEY")
    openai_key = os.environ.get("OPENAI_API_KEY")
    if api_key:
        providers.append((
            "openrouter",
            "https://openrouter.ai/api/v1/chat/completions",
            api_key,
            "deepseek/deepseek-chat",
        ))
    if openai_key:
        providers.append((
            "openai",
            "https://api.openai.com/v1/chat/completions",
            openai_key,
            "gpt-4o-mini",
        ))

    rejected = []
    for provider, endpoint, key, model in providers:
        try:
            response = requests.post(
                endpoint,
                json={
                    "model": model,
                    "messages": messages,
                    "temperature": 0.1,
                },
                headers={
                    "Authorization": f"Bearer {key}",
                    "Content-Type": "application/json",
                },
                timeout=10,
            )
        except Exception:
            rejected.append({
                "provider": provider,
                "reason": "provider_request_failed",
            })
            continue

        if response.status_code != 200:
            rejected.append({
                "provider": provider,
                "reason": "provider_http_error",
            })
            continue

        try:
            provider_payload = response.json()
            choices = provider_payload.get("choices")
            if not isinstance(choices, list) or not choices:
                raise ValueError("missing_choices")
            first_choice = choices[0]
            if not isinstance(first_choice, dict):
                raise ValueError("invalid_choice")
            message = first_choice.get("message")
            if not isinstance(message, dict):
                raise ValueError("missing_message")
            brief = message.get("content")
            if not isinstance(brief, str) or not brief.strip():
                raise ValueError("invalid_content")
            brief = brief.strip()
        except Exception:
            rejected.append({
                "provider": provider,
                "reason": "malformed_provider_response",
            })
            continue

        validation = validate_brief(brief, article)
        if validation["valid"]:
            return jsonify({
                "success": True,
                "brief": brief,
                "provider": provider,
                "retrieval": retrieval,
                "brief_validation": validation,
                "validation_diagnostics": {
                    "rejected_provider_count": len(rejected),
                    "rejected_providers": rejected,
                },
            })

        rejected.append({
            "provider": provider,
            "reason": "brief_validation_failed",
            "issues": validation["issues"],
        })

    diagnostics = {
        "rejected_provider_count": len(rejected),
        "rejected_providers": rejected,
    }
    try:
        fallback_brief = build_ai_brief_fallback(article)
    except Exception:
        return jsonify({
            "success": False,
            "error": "Unable to generate a news brief.",
            "fallback": True,
            "provider": "deterministic",
            "retrieval": retrieval,
            "validation_diagnostics": diagnostics,
        }), 502

    fallback_validation = validate_brief(fallback_brief, article)
    if not fallback_validation["valid"]:
        return jsonify({
            "success": False,
            "error": "Unable to produce a brief that passed structural validation.",
            "fallback": True,
            "provider": "deterministic",
            "retrieval": retrieval,
            "brief_validation": fallback_validation,
            "validation_diagnostics": diagnostics,
        }), 502

    return jsonify({
        "success": True,
        "brief": fallback_brief,
        "fallback": True,
        "provider": "deterministic",
        "retrieval": retrieval,
        "brief_validation": fallback_validation,
        "validation_diagnostics": diagnostics,
    })


@app.route("/api/read_text", methods=["POST"])
def api_read_text():
    """FP129: full article text for the in-app reader.

    Same extraction as the AI brief (raw HTML, no JavaScript), so
    client-side paywalls — The Verge's, for example — do not apply:
    the text is in the page. PIN-gated like the brief: one unlock
    covers both. No AI call is made, so this costs nothing per read.
    """
    data = request.json or {}
    url = str(data.get("url") or data.get("link") or "").strip()
    if not url or len(url) > 2048:
        return jsonify({"success": False, "error": "Article URL is required."}), 400
    try:
        extraction = extract_article_text(url)
    except Exception:
        return jsonify({"success": False, "error": "Full article text was unavailable.", "status": "extraction_error"}), 200
    if not extraction.get("success") or not extraction.get("text"):
        return jsonify({
            "success": False,
            "error": extraction.get("message") or "Full article text was unavailable.",
            "status": extraction.get("status") or "unavailable",
        }), 200
    try:
        quality_score = max(0, min(100, int(extraction.get("quality_score", 0))))
    except (TypeError, ValueError):
        quality_score = 0
    return jsonify({
        "success": True,
        "text": extraction["text"],
        "quality_score": quality_score,
        "content_source": extraction.get("content_source") or "unknown",
        "via_freedium": bool(extraction.get("via_freedium")),
    })


@app.route("/api/ask_ai", methods=["POST"])
def api_ask_ai():
    data = request.json or {}
    question = str(data.get("question") or "What are the implications?").strip()
    article_title = str(data.get("title") or "").strip()
    article_desc = str(data.get("description") or "").strip()
    # FP108: the engine's provider layer runs the chain (OpenRouter,
    # then OpenAI) — no provider is configured when none of the
    # chain has a key.
    manager = ProviderManager()
    chain = manager.fallback_chain()
    if not any(manager.get(name) is not None and manager.get(name).configured() for name in chain):
        return jsonify({"success": False, "error": "No AI provider is configured. Add an OpenRouter or OpenAI API key in Sources & API Settings."}), 503

    try:
        provider, content = manager.generate_with_fallback(
            AIRequest(
                system="You are Kaivor. Answer the user's question about the supplied article concisely and professionally. Use only the supplied article context. Clearly distinguish facts from uncertainty. Do not invent facts.",
                user=f"Article title: {article_title}\nArticle summary: {article_desc}\n\nQuestion: {question}",
                temperature=0.2,
            )
        )
    except ProviderError as exc:
        return jsonify({
            "success": False,
            "error": "AI could not answer this question right now.",
            "details": str(exc),
        }), 503
    return jsonify({"success": True, "answer": content, "provider": provider})


@app.route("/api/chat", methods=["POST"])
def api_chat():
    """General chat hub: multi-turn conversation with the configured AI provider.

    FP077. The client sends the conversation history; the server validates
    it, prepends the Kaivor system prompt and calls the same provider chain
    as /api/ask_ai (OpenRouter first, then OpenAI). Behind the FP069 PIN
    gate like every other AI route, so the key cannot be burned by
    unauthenticated callers.

    FP079: the client may also send "web": true. The server then searches
    Brave with the latest user message, appends the results to the system
    prompt and returns them as "sources" with "web_used": true.

    FP079.2: the web instruction now tells the model the results ARE its
    internet access, so it must not fall back to a "no live access"
    refusal, and to point at the live sources by number when they do not
    carry the exact figure.

    FP080: price questions about a tracked asset (gold, bitcoin, S&P 500,
    Brent oil, GBP/USD, GBP/EUR, EUR/USD) also get the app's own Market
    Watch values in the system prompt, whether web search is on or off.

    FP080.1: a pure price ask (short, no broader question in it) is
    answered straight from the stored market data with no AI call at
    all, so the reply can never fall back to a "no live access"
    refusal. Web sources still attach when web search ran.

    FP112: saved memories matching the question are recalled from
    the engine's memory store and added to the system prompt, so
    the chat remembers across sessions.

    FP115: after an AI reply, a background thread asks the provider
    what (if anything) in the exchange is worth remembering and
    saves it (source "auto"), skipping duplicates. The reply is
    never delayed by it. The client opts in per request with
    "auto_remember": true — the chat UI sends its toggle state
    (on by default); requests without the flag never trigger it.
    Pure price asks (FP080.1) skip it even when opted in.
    """
    data = request.json or {}
    raw_messages = data.get("messages")
    if not isinstance(raw_messages, list) or not raw_messages:
        return jsonify({"success": False, "error": "A list of chat messages is required."}), 400
    if len(raw_messages) > 20:
        return jsonify({"success": False, "error": "Chat history is limited to the last 20 messages."}), 400
    messages = []
    for item in raw_messages:
        if not isinstance(item, dict):
            return jsonify({"success": False, "error": "Each chat message must have a role and content."}), 400
        role = str(item.get("role") or "").strip()
        content = str(item.get("content") or "").strip()
        if role not in {"user", "assistant"} or not content:
            return jsonify({"success": False, "error": "Each chat message must have a role and content."}), 400
        if len(content) > 4000:
            return jsonify({"success": False, "error": "A chat message is limited to 4000 characters."}), 400
        messages.append({"role": role, "content": content})

    # FP108: the engine's provider layer runs the chain (OpenRouter,
    # then OpenAI) — no provider is configured when none of the
    # chain has a key.
    manager = ProviderManager()
    chain = manager.fallback_chain()
    if not any(manager.get(name) is not None and manager.get(name).configured() for name in chain):
        return jsonify({"success": False, "error": "No AI provider is configured. Add an OpenRouter or OpenAI API key in Sources & API Settings."}), 503

    # FP079: optional web search. The latest user message is the query.
    # FP079.1: one log line per chat request (flag + outcome, no content).
    # FP080: Market Watch prices for price questions (the app's own data,
    # so this applies whether web search is on or off).
    last_user = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
    web_results = []
    web_used = False
    if data.get("web"):
        web_results, web_error = search_web_for_chat(last_user[:400])
        if web_error == "no_key":
            print("[chat] web_requested=True web_error=no_key", flush=True)
            return jsonify({"success": False, "error": "Web search isn't set up yet. Add a Brave API key in Sources & API Settings."}), 503
        if web_error == "failed":
            print("[chat] web_requested=True web_error=failed", flush=True)
            return jsonify({"success": False, "error": "Web search failed just now. Try again in a moment."}), 503
        web_used = bool(web_results)
    finance_block, finance_keys = finance_context_for_chat(last_user)
    # FP112: saved memories matching the question, for the system prompt.
    memory_block, memory_count = memory_context_for_chat(last_user)
    # FP080.1: a pure price ask is answered straight from the stored
    # market data — no AI call, so no refusal is possible. Web sources
    # still attach when web search ran.
    direct_answer, direct_keys = finance_direct_answer(last_user)
    print(f"[chat] web_requested={bool(data.get('web'))} web_used={web_used} sources={len(web_results)} finance={','.join(finance_keys) or 'none'} direct={','.join(direct_keys) or 'no'} memory={memory_count}", flush=True)
    if direct_answer is not None:
        sources = [{"title": r["title"], "url": r["url"]} for r in web_results] if web_used else []
        return jsonify({"success": True, "reply": direct_answer, "provider": "Market Watch", "web_used": web_used, "sources": sources})

    system_content = "You are Kaivor, a personal AI assistant. Answer plainly and concisely in plain English. Distinguish facts from uncertainty and do not invent facts. If you do not know something, say so."
    if web_used:
        lines = ["\n\nThese web search results ARE your internet access — never say you lack internet access, live data, or the ability to fetch current information. Use the results to answer, citing the sources you use by number, like [1]. If the results do not contain the exact figure asked for, say so plainly and point to the sources that show it live, by number, instead of refusing."]
        for i, result in enumerate(web_results, 1):
            lines.append(f"\n[{i}] {result['title']}\n{result['url']}\n{result['description']}")
        system_content += "\n".join(lines)
    if finance_block:
        system_content += "\n\n" + finance_block
    if memory_block:
        system_content += "\n\n" + memory_block
    system_prompt = {
        "role": "system",
        "content": system_content,
    }
    try:
        provider, content = manager.generate_with_fallback(
            AIRequest(direct_messages=[system_prompt, *messages], temperature=0.7)
        )
    except ProviderError as exc:
        return jsonify({
            "success": False,
            "error": "AI could not reply right now.",
            "details": str(exc),
        }), 503
    sources = [{"title": r["title"], "url": r["url"]} for r in web_results] if web_used else []
    # FP115: auto-remembering — fire and forget, after the reply is
    # ready. Opt-in only: the client sends "auto_remember": true.
    if data.get("auto_remember") is True:
        _start_auto_remember(last_user, content)
    return jsonify({"success": True, "reply": content, "provider": provider, "web_used": web_used, "sources": sources})


def _start_auto_remember(user_text, assistant_text):
    """FP115: extract-and-save in a daemon thread, never blocking the reply."""

    def _run():
        try:
            from auto_remember import extract_and_save_memories

            saved, skipped = extract_and_save_memories(user_text, assistant_text)
            if saved or skipped:
                print(f"[auto-remember] saved={saved} skipped={skipped}", flush=True)
        except Exception as exc:  # never break chat from this thread
            print(f"[auto-remember] failed: {exc}", flush=True)

    threading.Thread(target=_run, daemon=True).start()


# ------------------------------------------------------------------
# FP163: KWGT widget feed, deal keyword alerts, tool inventory,
# quote builder. (Offline reading queue is client-side IndexedDB.)
# Personal data throughout: PIN-gated routes, Supabase via
# fp163_store (RLS on, no policies), service worker network-only.
# ------------------------------------------------------------------

def _fp163_store_or_503(label):
    store = fp163_store_or_none()
    if store is None:
        return None, (jsonify({"success": False,
                                "error": label + " is not configured on this server."}), 503)
    return store, None


# --- Pack 1: KWGT widget feed -------------------------------------
# KWGT's wg() function can set request headers in newer versions,
# but the reliable, documented-for-years route is a URL it polls —
# so the key travels as a ?key= query parameter and is treated as a
# secret: shown once in PIN-gated Settings, stored only as a hash,
# regenerable/revocable there. An X-Kaivor-Key header is also
# accepted for tools that can send one. Unauthenticated requests
# get 401 and no personal data (sleep/brief never leak).

@app.route("/api/widget/key", methods=["GET"])
def api_widget_key_status():
    denied = check_mutation_access()
    if denied is not None:
        return denied
    store, error = _fp163_store_or_503("Widget feed")
    if error:
        return error
    try:
        return jsonify({"success": True, **store.widget_key_status()})
    except Exception:
        return jsonify({"success": False,
                        "error": "Widget feed storage is unavailable right now."}), 503


@app.route("/api/widget/key", methods=["POST"])
def api_widget_key_create():
    store, error = _fp163_store_or_503("Widget feed")
    if error:
        return error
    key = generate_widget_key()
    try:
        store.set_widget_key(key)
    except Exception:
        return jsonify({"success": False,
                        "error": "Widget feed storage is unavailable right now."}), 503
    # The plain key is returned exactly once, here. Only its hash
    # is stored, so it cannot be shown again — regenerate instead.
    return jsonify({"success": True, "key": key,
                    "feed_path": "/api/widget/feed?key=" + key})


@app.route("/api/widget/key", methods=["DELETE"])
def api_widget_key_revoke():
    store, error = _fp163_store_or_503("Widget feed")
    if error:
        return error
    try:
        return jsonify({"success": True, "revoked": store.revoke_widget_key()})
    except Exception:
        return jsonify({"success": False,
                        "error": "Widget feed storage is unavailable right now."}), 503


def _brief_headline(markdown):
    """First UK headline bullet from brief markdown, plain text."""
    lines = str(markdown or "").splitlines()
    in_uk = False
    first_bullet = ""
    for raw in lines:
        line = raw.strip()
        if line.startswith("#"):
            in_uk = "uk" in line.lower() and "headline" in line.lower()
            continue
        if line.startswith(("- ", "* ")):
            text = line[2:].strip()
            text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
            text = text.replace("**", "").strip()
            if in_uk and text:
                return text[:300]
            if not first_bullet and text:
                first_bullet = text[:300]
    return first_bullet


def _widget_feed_payload():
    now = datetime.now(LONDON)
    payload = {"success": True,
               "generated_at": now.isoformat(),
               "liverpool": None, "brief": None,
               "markets": {}, "markets_updated_at": None,
               "sleep": None}
    try:
        fixture = ((get_scores().get("liverpool") or {})
                   .get("next_fixture") or None)
        if fixture:
            kickoff = None
            countdown_hours = None
            try:
                kickoff = datetime.fromisoformat(
                    str(fixture.get("date") or "").replace("Z", "+00:00"))
                countdown_hours = round(
                    (kickoff - now).total_seconds() / 3600, 1)
            except ValueError:
                kickoff = None
            payload["liverpool"] = {
                "home": fixture.get("home"), "away": fixture.get("away"),
                "home_short": fixture.get("home_short"),
                "away_short": fixture.get("away_short"),
                "competition": fixture.get("competition"),
                "kickoff": fixture.get("date"),
                "kickoff_local": (kickoff.astimezone(LONDON).strftime(
                    "%a %d %b %H:%M") if kickoff else None),
                "countdown_hours": countdown_hours,
                "label": "{} v {}".format(
                    fixture.get("home_short") or fixture.get("home") or "",
                    fixture.get("away_short") or fixture.get("away") or ""),
            }
    except Exception:
        pass
    try:
        response = requests.get(_latest_brief_url(),
                                headers=_assistant_auth_headers(),
                                timeout=10)
        if response.ok:
            brief = (response.json() or {}).get("brief") or {}
            if brief:
                payload["brief"] = {
                    "title": brief.get("title"),
                    "date": str(brief.get("created_at") or "")[:10] or None,
                    "headline": _brief_headline(brief.get("content_markdown")),
                }
    except Exception:
        pass
    try:
        _maybe_auto_refresh_finance()
        with _cache_lock:
            payload["markets"] = dict(_finance_cache.get("data") or {})
            updated = float(_finance_cache.get("last_updated") or 0)
        payload["markets_updated_at"] = (
            datetime.fromtimestamp(updated, LONDON).isoformat()
            if updated else None)
    except Exception:
        pass
    try:
        store = sleep_store_or_none()
        latest = store.latest_sleep() if store is not None else None
        if latest:
            minutes = latest.get("duration_minutes")
            payload["sleep"] = {
                "date": str(latest.get("sleep_date") or "")[:10] or None,
                "duration_minutes": minutes,
                "duration_label": ("{}h {:02d}m".format(
                    int(minutes) // 60, int(minutes) % 60)
                    if minutes is not None else None),
            }
    except Exception:
        pass
    return payload


@app.route("/api/widget/feed", methods=["GET"])
def api_widget_feed():
    store, error = _fp163_store_or_503("Widget feed")
    if error:
        return error
    supplied = (request.headers.get("X-Kaivor-Key", "").strip()
                or request.args.get("key", "").strip())
    try:
        authorised = store.check_widget_key(supplied)
    except Exception:
        return jsonify({"success": False,
                        "error": "Widget feed storage is unavailable right now."}), 503
    if not authorised:
        return jsonify({"success": False, "error": "Unauthorized"}), 401
    response = jsonify(_widget_feed_payload())
    # KWGT polls on its own schedule; 5 minutes is plenty and keeps
    # the personal payload out of shared caches.
    response.headers["Cache-Control"] = "private, max-age=300"
    return response


# --- Pack 3: deal keyword alerts ----------------------------------
# Keywords start empty (none seeded). Each news refresh matches
# Deals articles; new matches land in the FP149 alert centre with
# a stable dedupe key, and push only if Richie turns the "deals"
# notification type on (default off — see push_store).

@app.route("/api/deal-keywords", methods=["GET"])
def api_deal_keywords():
    denied = check_mutation_access()
    if denied is not None:
        return denied
    store, error = _fp163_store_or_503("Deal keyword alerts")
    if error:
        return error
    try:
        return jsonify({"success": True, "keywords": store.list_keywords()})
    except Exception:
        return jsonify({"success": False,
                        "error": "Deal keywords are unavailable right now."}), 503


@app.route("/api/deal-keywords", methods=["POST"])
def api_deal_keyword_add():
    store, error = _fp163_store_or_503("Deal keyword alerts")
    if error:
        return error
    keyword = clean_keyword((request.json or {}).get("keyword"))
    if len(keyword) < 2:
        return jsonify({"success": False,
                        "error": "Type a keyword of at least 2 characters."}), 400
    try:
        added = store.add_keyword(keyword)
    except ValueError as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    except Exception:
        return jsonify({"success": False,
                        "error": "Deal keywords are unavailable right now."}), 503
    # Check the current Deals list straight away so Richie sees
    # matches for deals already in Kaivor, not just future ones.
    with _news_lock:
        articles = list(_news_cache.get("articles") or [])
    _start_deal_keyword_check(articles)
    return jsonify({"success": True, "keyword": added})


@app.route("/api/deal-keywords/<int:keyword_id>", methods=["DELETE"])
def api_deal_keyword_remove(keyword_id):
    store, error = _fp163_store_or_503("Deal keyword alerts")
    if error:
        return error
    try:
        removed = store.delete_keyword(keyword_id)
    except Exception:
        return jsonify({"success": False,
                        "error": "Deal keywords are unavailable right now."}), 503
    if not removed:
        return jsonify({"success": False,
                        "error": "No keyword with that id."}), 404
    return jsonify({"success": True})


_DEAL_CHECK_LOCK = threading.Lock()


def _run_deal_keyword_check(articles) -> dict:
    """Match Deals against keywords; alert-centre new matches only."""
    fired = []
    try:
        store = fp163_store_or_none()
        if store is None:
            return {"fired": fired}
        keywords = [k["keyword"] for k in store.list_keywords()]
        if not keywords:
            return {"fired": fired}
        for match in find_deal_matches(articles, keywords)[:10]:
            article = match["article"]
            title = str(article.get("title") or "Deal")[:160]
            result = record_and_dispatch(
                "deals",
                "🏷️ Deal match: " + match["keyword"],
                title,
                "/?view=hub",
                dedupe_key=match["dedupe_key"],
            )
            if result.get("recorded"):
                fired.append(match["keyword"])
    except Exception:
        pass
    return {"fired": fired}


def _start_deal_keyword_check(articles):
    if not articles:
        return
    if not _DEAL_CHECK_LOCK.acquire(blocking=False):
        return

    def _run():
        try:
            _run_deal_keyword_check(articles)
        finally:
            _DEAL_CHECK_LOCK.release()

    threading.Thread(target=_run, daemon=True,
                     name="kaivor-deal-keywords").start()


# --- Pack 4: tool & kit inventory ---------------------------------
# Serial numbers are sensitive: PIN-gated throughout, never logged.
# No photos — Kaivor still has no safe upload pattern (FP162).

@app.route("/api/tools", methods=["GET"])
def api_tools():
    denied = check_mutation_access()
    if denied is not None:
        return denied
    store, error = _fp163_store_or_503("Tool inventory")
    if error:
        return error
    try:
        items = store.list_tools()
    except Exception:
        return jsonify({"success": False,
                        "error": "Tool inventory is unavailable right now."}), 503
    return jsonify({"success": True, "items": items,
                    "summary": tools_summary(items)})


@app.route("/api/tools", methods=["POST"])
def api_tool_add():
    store, error = _fp163_store_or_503("Tool inventory")
    if error:
        return error
    if not str((request.json or {}).get("name") or "").strip():
        return jsonify({"success": False,
                        "error": "Give the tool a name."}), 400
    try:
        return jsonify({"success": True,
                        "item": store.add_tool(request.json or {})})
    except Exception:
        return jsonify({"success": False,
                        "error": "Tool inventory is unavailable right now."}), 503


@app.route("/api/tools/<int:tool_id>", methods=["PUT"])
def api_tool_update(tool_id):
    store, error = _fp163_store_or_503("Tool inventory")
    if error:
        return error
    if not str((request.json or {}).get("name") or "").strip():
        return jsonify({"success": False,
                        "error": "Give the tool a name."}), 400
    try:
        updated = store.update_tool(tool_id, request.json or {})
    except Exception:
        return jsonify({"success": False,
                        "error": "Tool inventory is unavailable right now."}), 503
    if updated is None:
        return jsonify({"success": False,
                        "error": "No tool with that id."}), 404
    return jsonify({"success": True, "item": updated})


@app.route("/api/tools/<int:tool_id>", methods=["DELETE"])
def api_tool_remove(tool_id):
    store, error = _fp163_store_or_503("Tool inventory")
    if error:
        return error
    try:
        removed = store.delete_tool(tool_id)
    except Exception:
        return jsonify({"success": False,
                        "error": "Tool inventory is unavailable right now."}), 503
    if not removed:
        return jsonify({"success": False,
                        "error": "No tool with that id."}), 404
    return jsonify({"success": True})


# --- Pack 5: quote builder ----------------------------------------
# Arithmetic only, no tax advice: VAT is a toggle with an editable
# rate, off by default. Day rate starts blank — never invented.

def _cis_quarter_miles_reference():
    """Current MTD quarter mileage total from the CIS tracker, as a
    read-only reference for the quote builder. None if unavailable."""
    try:
        store = cis_store_or_none()
        if store is None:
            return None
        today = datetime.now(LONDON).date()
        quarter_start_month = ((today.month - 1) // 3) * 3 + 1
        start = today.replace(month=quarter_start_month, day=1)
        miles = 0.0
        for entry in store.list_entries():
            if entry.get("kind") != "mileage":
                continue
            try:
                entry_date = datetime.fromisoformat(
                    str(entry.get("entry_date"))[:10]).date()
            except ValueError:
                continue
            if start <= entry_date <= today and entry.get("miles"):
                miles += float(entry["miles"])
        return {"quarter_start": start.isoformat(),
                "miles": round(miles, 1)}
    except Exception:
        return None


@app.route("/api/quotes", methods=["GET"])
def api_quotes():
    denied = check_mutation_access()
    if denied is not None:
        return denied
    store, error = _fp163_store_or_503("Quote builder")
    if error:
        return error
    try:
        quotes = store.list_quotes()
    except Exception:
        return jsonify({"success": False,
                        "error": "Quotes are unavailable right now."}), 503
    return jsonify({"success": True, "quotes": quotes,
                    "cis_miles_reference": _cis_quarter_miles_reference()})


@app.route("/api/quotes", methods=["POST"])
def api_quote_add():
    store, error = _fp163_store_or_503("Quote builder")
    if error:
        return error
    try:
        saved = store.add_quote(request.json or {})
    except Exception:
        return jsonify({"success": False,
                        "error": "Quotes are unavailable right now."}), 503
    return jsonify({"success": True, "quote": saved,
                    "text": quote_as_text((request.json or {}))})


@app.route("/api/quotes/<int:quote_id>", methods=["PUT"])
def api_quote_update(quote_id):
    store, error = _fp163_store_or_503("Quote builder")
    if error:
        return error
    try:
        updated = store.update_quote(quote_id, request.json or {})
    except Exception:
        return jsonify({"success": False,
                        "error": "Quotes are unavailable right now."}), 503
    if updated is None:
        return jsonify({"success": False,
                        "error": "No quote with that id."}), 404
    return jsonify({"success": True, "quote": updated,
                    "text": quote_as_text((request.json or {}))})


@app.route("/api/quotes/<int:quote_id>", methods=["DELETE"])
def api_quote_remove(quote_id):
    store, error = _fp163_store_or_503("Quote builder")
    if error:
        return error
    try:
        removed = store.delete_quote(quote_id)
    except Exception:
        return jsonify({"success": False,
                        "error": "Quotes are unavailable right now."}), 503
    if not removed:
        return jsonify({"success": False,
                        "error": "No quote with that id."}), 404
    return jsonify({"success": True})


@app.route("/api/quotes/preview", methods=["POST"])
def api_quote_preview():
    denied = check_mutation_access()
    if denied is not None:
        return denied
    data = request.json or {}
    return jsonify({"success": True, "quote": compute_quote(data),
                    "text": quote_as_text(data)})


# FP170 pack 4: selling tracker. PIN-gated throughout (GET checks
# the session like tools/quotes; mutations sit in
# _GUARDED_MUTATION_ENDPOINTS). Storage: public.selling_items via
# fp170_store (create-on-first-use, RLS on, no policies). Starts
# empty in code — no seed items. Floor prices/listing copy never
# logged.
def _selling_store_or_503():
    store = fp170_store_or_none()
    if store is None:
        return None, (jsonify({"success": False,
                                "error": "Selling tracker is not configured on this server."}), 503)
    return store, None


@app.route("/api/selling", methods=["GET"])
def api_selling():
    denied = check_mutation_access()
    if denied is not None:
        return denied
    store, error = _selling_store_or_503()
    if error:
        return error
    try:
        items = store.list_items()
    except Exception:
        return jsonify({"success": False,
                        "error": "Selling tracker is unavailable right now."}), 503
    return jsonify({"success": True, "items": items,
                    "summary": selling_summary(items),
                    "platforms": list(SELLING_PLATFORMS),
                    "statuses": list(SELLING_STATUSES)})


@app.route("/api/selling", methods=["POST"])
def api_selling_add():
    store, error = _selling_store_or_503()
    if error:
        return error
    if not str((request.json or {}).get("item") or "").strip():
        return jsonify({"success": False,
                        "error": "Name the item."}), 400
    try:
        return jsonify({"success": True,
                        "item": store.add_item(request.json or {})})
    except Exception:
        return jsonify({"success": False,
                        "error": "Selling tracker is unavailable right now."}), 503


@app.route("/api/selling/<int:item_id>", methods=["PUT"])
def api_selling_update(item_id):
    # Merge-update in the store, so a status-only PUT works; an
    # explicitly blanked item name is still rejected.
    store, error = _selling_store_or_503()
    if error:
        return error
    data = request.json or {}
    if "item" in data and not str(data.get("item") or "").strip():
        return jsonify({"success": False,
                        "error": "Name the item."}), 400
    try:
        updated = store.update_item(item_id, data)
    except Exception:
        return jsonify({"success": False,
                        "error": "Selling tracker is unavailable right now."}), 503
    if updated is None:
        return jsonify({"success": False,
                        "error": "No selling item with that id."}), 404
    return jsonify({"success": True, "item": updated})


@app.route("/api/selling/<int:item_id>", methods=["DELETE"])
def api_selling_remove(item_id):
    store, error = _selling_store_or_503()
    if error:
        return error
    try:
        removed = store.delete_item(item_id)
    except Exception:
        return jsonify({"success": False,
                        "error": "Selling tracker is unavailable right now."}), 503
    if not removed:
        return jsonify({"success": False,
                        "error": "No selling item with that id."}), 404
    return jsonify({"success": True})


# FP173: GenreTube Media hub. PIN-gated page + API (mutations in
# _GUARDED_MUTATION_ENDPOINTS, GET checks session like selling).
# Storage: public.genretube_items / genretube_suggestions via
# genretube_store (create-on-first-use, RLS on, no policies),
# seeded with 33 oEmbed-verified videos. Service tiles only open
# Richie's apps — no Morphe/Kindle/Pocket Casts/Audible history
# is read or faked. Weekly suggestions refresh arrives via the
# cron-token sync below (Muse reads Spotify/Hardcover).

# FP173c: stored suggestion links predate the fallback fix; rewrite
# known service intents on serve so none can fall back to Play Store.
_GENRETUBE_LINK_FIXES = {
    "intent://pocketcasts.com/#Intent;package=au.com.shiftyjelly.pocketcasts;scheme=https;end":
        "intent://open#Intent;scheme=pktc;package=au.com.shiftyjelly.pocketcasts;S.browser_fallback_url=https%3A%2F%2Fpocketcasts.com%2F;end",
    "intent://read.amazon.co.uk/#Intent;package=com.amazon.kindle;scheme=https;end":
        "intent://#Intent;scheme=kindle;package=com.amazon.kindle;S.browser_fallback_url=https%3A%2F%2Fread.amazon.co.uk%2F;end",
    "intent://www.audible.co.uk/library#Intent;package=com.audible.application;scheme=https;end":
        "intent://#Intent;scheme=audible;package=com.audible.application;S.browser_fallback_url=https%3A%2F%2Fwww.audible.co.uk%2Flibrary;end",
}

def _genretube_fix_links(node):
    if isinstance(node, str):
        return _GENRETUBE_LINK_FIXES.get(node, node)
    if isinstance(node, list):
        return [_genretube_fix_links(x) for x in node]
    if isinstance(node, dict):
        return {k: _genretube_fix_links(v) for k, v in node.items()}
    return node

@app.route("/media")
def genretube_page():
    denied = check_mutation_access()
    if denied is not None:
        from flask import redirect
        add = request.args.get("add") or ""
        if request.args.get("podcasts") == "1" and not add:
            add = "__podcasts__"
        if add:
            # FP176 add-flow while locked: inline PIN form (FP172
            # pattern) so the shared link survives unlock and lands
            # back on /media?add=… with the dialog open.
            from html import escape as _escape
            next_target = ("/media?podcasts=1" if add == "__podcasts__"
                           else "/media?add=" + quote(add, safe=""))
            return (
                "<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"UTF-8\">"
                "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
                "<title>Encore — unlock</title></head>"
                "<body style=\"margin:0;background:#000;color:#fff;"
                "font-family:system-ui,sans-serif;padding:32px 20px\">"
                "<h1 style=\"font-size:1.4rem\">▶ Encore</h1>"
                "<p style=\"color:#a1a1aa\">Unlock with your Reading PIN to "
                "open Encore.</p>"
                "<form method=\"post\" action=\"/reading/login\">"
                f"<input type=\"hidden\" name=\"next\" value=\"{_escape(next_target, quote=True)}\">"
                "<input type=\"password\" name=\"pin\" autocapitalize=\"none\" autocorrect=\"off\" spellcheck=\"false\" "
                "autocomplete=\"current-password\" placeholder=\"PIN\" "
                "style=\"width:100%;height:50px;border-radius:12px;"
                "border:1px solid #2c2c34;background:#141418;color:#fff;"
                "padding:0 14px;font-size:1rem;box-sizing:border-box\">"
                "<button type=\"submit\" style=\"width:100%;height:50px;"
                "margin-top:12px;border-radius:999px;border:none;"
                "background:#fff;color:#000;font-weight:700;font-size:1rem\">"
                "Unlock</button></form></body></html>"
            )
        return redirect("/reading")
    return render_template("genretube.html")


def _genretube_store_or_503():
    store = genretube_store_or_none()
    if store is None:
        return None, (jsonify({"success": False,
                                "error": "Encore is not configured on this server."}), 503)
    return store, None


@app.route("/api/genretube", methods=["GET"])
def api_genretube():
    denied = check_mutation_access()
    if denied is not None:
        return denied
    store, error = _genretube_store_or_503()
    if error:
        return error
    try:
        # FP176 hub shelves ride along in the same PIN-gated payload:
        # gigs (pinned Ren + the existing synced/Skiddle pipeline),
        # new-this-week, radio, LibriVox, moods and server-tracked
        # stats. Each shelf degrades honestly on its own — a gig
        # source outage still leaves the pinned Ren card.
        try:
            synced = []
            gig_store = gig_prices_store_or_none()
            if gig_store is not None:
                synced = gig_store.list_gigs()
            skiddle = get_gigs(os.environ.get(
                "KAIVOR_SKIDDLE_API_KEY")).get("gigs") or []
            gigs = gig_shelf(merge_gigs(skiddle, synced))
        except Exception:
            gigs = gig_shelf([])
        try:
            stats = summarise_stats(store.activity_rows())
        except Exception:
            stats = summarise_stats([])
        return jsonify({"success": True, "items": store.list_items(),
                        "suggestions": _genretube_fix_links(store.suggestions()),
                        "genres": GENRETUBE_GENRES,
                        "gigs": gigs,
                        "new_this_week": store.new_week(DEFAULT_NEW_WEEK),
                        "radio": ENCORE_RADIO,
                        "librivox": ENCORE_LIBRIVOX,
                        "moods": ENCORE_MOODS,
                        "stats": stats})
    except Exception:
        return jsonify({"success": False,
                        "error": "Encore is unavailable right now."}), 503


@app.route("/api/genretube", methods=["POST"])
def api_genretube_add():
    store, error = _genretube_store_or_503()
    if error:
        return error
    data = request.json or {}
    video_id = str(data.get("video_id") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
        return jsonify({"success": False, "error": "A valid YouTube video id is required."}), 400
    genre = str(data.get("genre") or "").strip()
    if genre not in GENRETUBE_GENRES:
        return jsonify({"success": False, "error": "Choose one of your genres."}), 400
    try:
        item = store.add_item(video_id,
                              str(data.get("title") or "").strip()[:300],
                              str(data.get("channel") or "").strip()[:200],
                              genre,
                              "video" if data.get("type") == "video" else "music",
                              watch_later=bool(data.get("watch_later")))
        store.record_activity(video_id, "save", item["genre"], item["channel"])
    except Exception:
        return jsonify({"success": False,
                        "error": "Encore is unavailable right now."}), 503
    return jsonify({"success": True, "item": item})


@app.route("/api/genretube/favourite", methods=["POST"])
def api_genretube_favourite():
    store, error = _genretube_store_or_503()
    if error:
        return error
    data = request.json or {}
    video_id = str(data.get("video_id") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
        return jsonify({"success": False, "error": "A valid YouTube video id is required."}), 400
    try:
        item = store.set_favourite(video_id, bool(data.get("favourite")))
        if item is not None and data.get("favourite"):
            store.record_activity(video_id, "save",
                                  item["genre"], item["channel"])
    except Exception:
        return jsonify({"success": False,
                        "error": "Encore is unavailable right now."}), 503
    if item is None:
        return jsonify({"success": False, "error": "No video with that id."}), 404
    return jsonify({"success": True, "item": item})


# FP176: Watch Later toggle, play/save activity (stats), the
# share add-flow, and the Friday New Music sync + push. All PIN-
# gated mutations except the cron sync (cron token, like the
# suggestions sync below).
@app.route("/api/genretube/watch-later", methods=["POST"])
def api_genretube_watch_later():
    store, error = _genretube_store_or_503()
    if error:
        return error
    data = request.json or {}
    video_id = str(data.get("video_id") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
        return jsonify({"success": False, "error": "A valid YouTube video id is required."}), 400
    try:
        item = store.set_watch_later(video_id, bool(data.get("watch_later")))
        if item is not None and data.get("watch_later"):
            store.record_activity(video_id, "watch_later",
                                  item["genre"], item["channel"])
    except Exception:
        return jsonify({"success": False,
                        "error": "Encore is unavailable right now."}), 503
    if item is None:
        return jsonify({"success": False, "error": "No video with that id."}), 404
    return jsonify({"success": True, "item": item})


@app.route("/api/genretube/activity", methods=["POST"])
def api_genretube_activity():
    store, error = _genretube_store_or_503()
    if error:
        return error
    data = request.json or {}
    video_id = str(data.get("video_id") or "").strip()
    action = str(data.get("action") or "").strip()
    if action not in ("play", "save"):
        return jsonify({"success": False, "error": "action must be play or save."}), 400
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
        return jsonify({"success": False, "error": "A valid YouTube video id is required."}), 400
    try:
        item = store.get_item(video_id)
        genre = item["genre"] if item else str(data.get("genre") or "")[:80]
        channel = item["channel"] if item else str(data.get("channel") or "")[:200]
        store.record_activity(video_id, action, genre, channel)
        # Playing a Watch Later video clears it from the shelf.
        if action == "play" and item and item.get("watch_later"):
            store.set_watch_later(video_id, False)
    except Exception:
        return jsonify({"success": False,
                        "error": "Encore is unavailable right now."}), 503
    return jsonify({"success": True})


@app.route("/api/genretube/add-url", methods=["POST"])
def api_genretube_add_url():
    """Share add-flow: file a shared YouTube URL into a genre and
    onto Watch Later. The Android app deep-links to
    /media?add=<url> for the pick-a-genre dialog; this endpoint is
    the same filing without the dialog (genre optional — guessed
    from known shelf artists, else Live Gigs is NOT assumed: the
    caller gets a 400 asking for a genre only when nothing matches
    and no genre was sent... in practice the dialog always sends
    one). Title/channel come from YouTube oEmbed, never invented;
    if oEmbed cannot verify the video, nothing is filed.
    """
    store, error = _genretube_store_or_503()
    if error:
        return error
    data = request.json or {}
    video_id = extract_youtube_id(data.get("url") or data.get("video_id"))
    if not video_id:
        return jsonify({"success": False,
                        "error": "That doesn't look like a YouTube link."}), 400
    genre = str(data.get("genre") or "").strip()
    if genre and genre not in GENRETUBE_GENRES:
        return jsonify({"success": False, "error": "Choose one of your genres."}), 400
    try:
        response = requests.get(
            "https://www.youtube.com/oembed",
            params={"url": f"https://www.youtube.com/watch?v={video_id}",
                    "format": "json"}, timeout=8)
        response.raise_for_status()
        meta = response.json() or {}
    except Exception:
        return jsonify({"success": False,
                        "error": "YouTube couldn't verify that link — nothing filed."}), 502
    title = str(meta.get("title") or "").strip()[:300]
    channel = str(meta.get("author_name") or "").strip()[:200]
    if not genre:
        genre = guess_genre(title, channel, GENRETUBE_GENRES)
    if not genre:
        return jsonify({"success": False, "needs_genre": True,
                        "video_id": video_id, "title": title,
                        "channel": channel,
                        "error": "Pick a genre for this one."}), 400
    try:
        watch_later = data.get("watch_later", True)
        item = store.add_item(video_id, title, channel, genre,
                              "video" if data.get("type") == "video" else "music",
                              watch_later=bool(watch_later))
        store.record_activity(video_id,
                              "watch_later" if watch_later else "save",
                              genre, channel)
    except Exception:
        return jsonify({"success": False,
                        "error": "Encore is unavailable right now."}), 503
    return jsonify({"success": True, "item": item})


@app.route("/api/cron/genretube-new-week", methods=["POST"])
def api_cron_genretube_new_week():
    """Friday Spotify refresh lands here: store the New Music
    shelf, then buzz Richie's phone via the existing Kaivor push
    (type "encore", quiet hours 21:30–05:00 respected, deduped
    per playlist). If push is not enabled on his phone the shelf
    still updates and the response says so honestly.
    """
    if not _cron_authorized():
        return jsonify({"success": False, "error": "Unauthorized."}), 401
    store, error = _genretube_store_or_503()
    if error:
        return error
    try:
        payload = validate_new_week(request.json or {})
    except ValueError as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    try:
        store.set_new_week(payload)
    except Exception:
        return jsonify({"success": False,
                        "error": "Encore is unavailable right now."}), 503
    count = len(payload["tracks"])
    result = record_and_dispatch(
        "encore", "🎧 New this week in Encore",
        "{} — {} new track{} from your saved artists.".format(
            payload["playlist_title"], count, "" if count == 1 else "s")
        if count else payload["playlist_title"] + " is on your Encore shelf.",
        "/media",
        dedupe_key="encore-new-week-{}".format(payload["playlist_url"]),
    )
    return jsonify({"success": True, "tracks": count,
                    "push": {"recorded": bool(result.get("recorded")),
                             "sent": result.get("sent", 0),
                             "skipped": result.get("skipped", 0),
                             "error": result.get("error")}})


@app.route("/api/cron/genretube-sync", methods=["POST"])
def api_cron_genretube_sync():
    if not _cron_authorized():
        return jsonify({"success": False, "error": "Unauthorized."}), 401
    store, error = _genretube_store_or_503()
    if error:
        return error
    payload = (request.json or {}).get("suggestions")
    if not isinstance(payload, list) or not payload:
        return jsonify({"success": False, "error": "suggestions list required."}), 400
    clean = []
    for section in payload[:6]:
        if not isinstance(section, dict):
            continue
        items = []
        for entry in (section.get("items") or [])[:12]:
            if isinstance(entry, (list, tuple)) and len(entry) == 3:
                items.append([str(entry[0])[:160], str(entry[1])[:80], str(entry[2])[:600]])
        if items:
            clean.append({"kind": str(section.get("kind") or "For you")[:120], "items": items})
    if not clean:
        return jsonify({"success": False, "error": "No valid suggestion sections."}), 400
    try:
        store.set_suggestions(clean)
    except Exception:
        return jsonify({"success": False,
                        "error": "Encore is unavailable right now."}), 503
    return jsonify({"success": True, "sections": len(clean)})



# FP179: Investing tool. PIN-gated page + API (mutations in
# _GUARDED_MUTATION_ENDPOINTS, GET checks session like selling).
# Storage: public.investing_* via investing_store (create-on-first-
# use, RLS on, no policies), seeded with Richie's 15 tech/AI and
# precious-metals research candidates. Research and manual
# tracking only: no live prices, no Trading 212 login, no trading,
# and scorecard ratings never combine into a recommendation.
@app.route("/investing")
def investing_page():
    denied = check_mutation_access()
    if denied is not None:
        from flask import redirect
        from html import escape as _escape
        # Inline PIN form (FP172/FP176 pattern) so the standalone
        # Investing app lands back here after unlock instead of
        # losing the route. _safe_login_next allows /investing.
        return (
            "<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"UTF-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            "<title>Investing — unlock</title>"
            "<style>body{margin:0;background:#0c100d;color:#eef4ee;"
            "font-family:system-ui,sans-serif;padding:32px 20px}"
            "@media (prefers-color-scheme:light){body{background:#f4f6f3;color:#17211a}}"
            "</style></head><body>"
            "<h1 style=\"font-size:1.4rem\">◆ Investing</h1>"
            "<p style=\"opacity:.75\">Unlock with your Reading PIN to "
            "open your watchlist and scorecards.</p>"
            "<form method=\"post\" action=\"/reading/login\">"
            "<input type=\"hidden\" name=\"next\" value=\"/investing\">"
            "<input type=\"password\" name=\"pin\" autocapitalize=\"none\" autocorrect=\"off\" spellcheck=\"false\" "
            "autocomplete=\"current-password\" placeholder=\"PIN\" "
            "style=\"width:100%;height:50px;border-radius:12px;"
            "border:1px solid #888;background:transparent;color:inherit;"
            "padding:0 14px;font-size:1rem;box-sizing:border-box\">"
            "<button type=\"submit\" style=\"width:100%;height:50px;"
            "margin-top:12px;border-radius:999px;border:none;"
            "background:#1d6b45;color:#fff;font-weight:700;font-size:1rem\">"
            "Unlock</button></form></body></html>"
        )
    return render_template("investing.html")


def _investing_store_or_503():
    store = investing_store_or_none()
    if store is None:
        return None, (jsonify({"success": False,
                                "error": "Investing is not configured on this server."}), 503)
    return store, None


@app.route("/api/investing", methods=["GET"])
def api_investing():
    denied = check_mutation_access()
    if denied is not None:
        return denied
    store, error = _investing_store_or_503()
    if error:
        return error
    try:
        return jsonify({"success": True, **store.state()})
    except Exception:
        return jsonify({"success": False,
                        "error": "Investing is unavailable right now."}), 503


@app.route("/api/investing/companies", methods=["POST"])
def api_investing_company_add():
    store, error = _investing_store_or_503()
    if error:
        return error
    if not str((request.json or {}).get("name") or "").strip():
        return jsonify({"success": False, "error": "Name the company."}), 400
    try:
        company_id = store.add_company(request.json or {})
    except ValueError as exc:
        # FP242: e.g. a buy target that is not over 0.
        return jsonify({"success": False, "error": str(exc)}), 400
    except Exception:
        return jsonify({"success": False,
                        "error": "Investing is unavailable right now."}), 503
    return jsonify({"success": True, "id": company_id})


@app.route("/api/investing/companies/<int:company_id>", methods=["PUT"])
def api_investing_company_update(company_id):
    store, error = _investing_store_or_503()
    if error:
        return error
    try:
        updated = store.update_company(company_id, request.json or {})
    except ValueError as exc:
        # FP242: e.g. a buy target that is not over 0. The
        # existing PUT is already PIN-guarded; no new route.
        return jsonify({"success": False, "error": str(exc)}), 400
    except Exception:
        return jsonify({"success": False,
                        "error": "Investing is unavailable right now."}), 503
    if not updated:
        return jsonify({"success": False,
                        "error": "No candidate with that id."}), 404
    return jsonify({"success": True})


@app.route("/api/investing/companies/<int:company_id>", methods=["DELETE"])
def api_investing_company_remove(company_id):
    store, error = _investing_store_or_503()
    if error:
        return error
    try:
        removed = store.delete_company(company_id)
    except Exception:
        return jsonify({"success": False,
                        "error": "Investing is unavailable right now."}), 503
    if not removed:
        return jsonify({"success": False,
                        "error": "No candidate with that id."}), 404
    return jsonify({"success": True})


@app.route("/api/investing/companies/<int:company_id>/checks/<check_key>",
           methods=["PUT"])
def api_investing_check_save(company_id, check_key):
    store, error = _investing_store_or_503()
    if error:
        return error
    data = request.json or {}
    try:
        saved = store.save_check(company_id, check_key,
                                 data.get("rating"), data.get("notes"))
    except Exception:
        return jsonify({"success": False,
                        "error": "Investing is unavailable right now."}), 503
    if not saved:
        return jsonify({"success": False,
                        "error": "No candidate or check with that id."}), 404
    return jsonify({"success": True})


@app.route("/api/investing/holdings", methods=["POST"])
def api_investing_holding_add():
    store, error = _investing_store_or_503()
    if error:
        return error
    if not str((request.json or {}).get("name") or "").strip():
        return jsonify({"success": False, "error": "Name the company."}), 400
    try:
        holding_id = store.add_holding(request.json or {})
    except Exception:
        return jsonify({"success": False,
                        "error": "Investing is unavailable right now."}), 503
    return jsonify({"success": True, "id": holding_id})


@app.route("/api/investing/holdings/<int:holding_id>", methods=["PUT"])
def api_investing_holding_update(holding_id):
    store, error = _investing_store_or_503()
    if error:
        return error
    try:
        updated = store.update_holding(holding_id, request.json or {})
    except Exception:
        return jsonify({"success": False,
                        "error": "Investing is unavailable right now."}), 503
    if not updated:
        return jsonify({"success": False,
                        "error": "No holding with that id."}), 404
    return jsonify({"success": True})


@app.route("/api/investing/holdings/<int:holding_id>", methods=["DELETE"])
def api_investing_holding_remove(holding_id):
    store, error = _investing_store_or_503()
    if error:
        return error
    try:
        removed = store.delete_holding(holding_id)
    except Exception:
        return jsonify({"success": False,
                        "error": "Investing is unavailable right now."}), 503
    if not removed:
        return jsonify({"success": False,
                        "error": "No holding with that id."}), 404
    return jsonify({"success": True})


@app.route("/api/investing/settings", methods=["PUT"])
def api_investing_settings_save():
    store, error = _investing_store_or_503()
    if error:
        return error
    try:
        settings = store.save_settings(request.json or {})
    except Exception:
        return jsonify({"success": False,
                        "error": "Investing is unavailable right now."}), 503
    return jsonify({"success": True, "settings": settings})


# FP197 editable deposit tracker: deposits are cash paid into
# Trading 212, never labelled invested. PIN-guarded mutations.
@app.route("/api/investing/deposits", methods=["POST"])
def api_investing_deposit_add():
    store, error = _investing_store_or_503()
    if error:
        return error
    try:
        deposit_id = store.add_deposit(request.json or {})
    except Exception:
        return jsonify({"success": False,
                        "error": "Investing is unavailable right now."}), 503
    if deposit_id is None:
        return jsonify({"success": False,
                        "error": "Give a date and an amount over £0."}), 400
    return jsonify({"success": True, "id": deposit_id})


@app.route("/api/investing/deposits/<int:deposit_id>", methods=["PUT"])
def api_investing_deposit_update(deposit_id):
    store, error = _investing_store_or_503()
    if error:
        return error
    try:
        updated = store.update_deposit(deposit_id, request.json or {})
    except Exception:
        return jsonify({"success": False,
                        "error": "Investing is unavailable right now."}), 503
    if not updated:
        return jsonify({"success": False,
                        "error": "No deposit with that id, or the "
                                 "date/amount was not usable."}), 404
    return jsonify({"success": True})


@app.route("/api/investing/deposits/<int:deposit_id>",
           methods=["DELETE"])
def api_investing_deposit_remove(deposit_id):
    store, error = _investing_store_or_503()
    if error:
        return error
    try:
        removed = store.delete_deposit(deposit_id)
    except Exception:
        return jsonify({"success": False,
                        "error": "Investing is unavailable right now."}), 503
    if not removed:
        return jsonify({"success": False,
                        "error": "No deposit with that id."}), 404
    return jsonify({"success": True})


@app.route("/api/investing/decision", methods=["GET"])
def api_investing_decision():
    """FP195: pie-or-single-stock decision view (PIN-gated).

    Prices from the free Yahoo chart feed Kaivor markets already
    use; news mentions from Kaivor's own ingested feed cache.
    Either may be empty; the UI says so plainly.
    """
    denied = check_mutation_access()
    if denied is not None:
        return denied
    store, error = _investing_store_or_503()
    if error:
        return error
    try:
        state = store.state()
        # FP196: live Finnhub quotes when Richie's key is saved,
        # Yahoo delayed filling gaps, each labelled honestly.
        prices = merge_prices(
            fetch_live_prices(store.finnhub_key()), fetch_prices())
        import datetime as _dt
        today = _dt.datetime.now(_dt.timezone.utc).strftime("%d %b %Y")
        view = decision_view(state["companies"], state["holdings"],
                             prices,
                             weekly=state["settings"]["weekly"],
                             today=today,
                             contribution=state.get("contribution"))
        names = {}
        for c in state["companies"]:
            if c.get("ticker"):
                names[c["ticker"]] = c["name"]
        mentions = {}
        with _news_lock:
            articles = list(_news_cache.get("articles") or [])
        for ticker, name in names.items():
            hits = []
            for a in articles:
                title = str(a.get("title") or "")
                link = a.get("link") or a.get("url")
                if link and match_company_news(
                        title, ticker, name,
                        a.get("source") or ""):
                    hits.append({"title": title,
                                 "url": link,
                                 "source": a.get("source") or ""})
                if len(hits) >= 2:
                    break
            if hits:
                mentions[ticker] = hits
        view["news_mentions"] = mentions
        view["movers"] = top_movers(prices)
        view["weekly_scan_note"] = (
            "Eddie's Wednesday scan looks for new research "
            "candidates and feeds the Suggestions tab. It stays "
            "quiet unless something genuinely fits.")
        return jsonify({"success": True, "decision": view})
    except Exception:
        return jsonify({"success": False,
                        "error": "Investing is unavailable right now."}), 503


@app.route("/api/investing/market", methods=["GET"])
def api_investing_market():
    """FP200 whole-of-market sector browser (PIN-gated)."""
    denied = check_mutation_access()
    if denied is not None:
        return denied
    view = market_view(sector=request.args.get("sector") or "",
                       query=request.args.get("q") or "")
    return jsonify({"success": True, "market": view})


@app.route("/api/investing/market/prices", methods=["GET"])
def api_investing_market_prices():
    """FP200 lazy prices for visible companies only (cap 25)."""
    denied = check_mutation_access()
    if denied is not None:
        return denied
    tickers = (request.args.get("tickers") or "").split(",")
    prices = fetch_market_prices([t for t in tickers if t.strip()])
    return jsonify({"success": True, "prices": prices})


@app.route("/api/investing/market/lookup", methods=["GET"])
def api_investing_market_lookup():
    """FP200 search any ticker; real Yahoo price or plain no."""
    denied = check_mutation_access()
    if denied is not None:
        return denied
    ticker = (request.args.get("ticker") or "").strip().upper()
    if not ticker:
        return jsonify({"success": False,
                        "error": "Type a ticker first, like "
                                 "TSCO.L for Tesco."}), 400
    facts = lookup_ticker(ticker)
    if facts is None:
        return jsonify({"success": False,
                        "error": "No price found for " + ticker
                                 + " — check the name or ticker. "
                                 "Try the company name (like "
                                 "SpaceX) or its code (SPCX). "
                                 "Some companies are private and "
                                 "not on the stock market. UK "
                                 "shares usually end .L, like "
                                 "TSCO.L."}), 404
    return jsonify({"success": True, "lookup": facts})


@app.route("/api/investing/history/<ticker>", methods=["GET"])
def api_investing_history(ticker):
    """FP195 chart history (PIN-gated, cached, delayed data)."""
    denied = check_mutation_access()
    if denied is not None:
        return denied
    range_key = (request.args.get("range") or "1Y").upper()
    facts = fetch_history(ticker.upper(), range_key)
    if facts is None:
        return jsonify({"success": False,
                        "error": "Price history is not available "
                                 "right now."}), 503
    return jsonify({"success": True, "history": facts})


# FP196 free live prices: Richie pastes his own Finnhub free-tier
# key over HTTPS (PIN session, guarded mutations, no cron bypass).
# Stored encrypted; only set/not-set + last 4 ever returned.
@app.route("/api/investing/live-key", methods=["PUT"])
def api_investing_live_key_save():
    store, error = _investing_store_or_503()
    if error:
        return error
    key = str((request.json or {}).get("key") or "").strip()
    if not key:
        return jsonify({"success": False,
                        "error": "Paste the key first."}), 400
    if len(key) < 10 or len(key) > 200 or any(
            c.isspace() for c in key):
        return jsonify({"success": False,
                        "error": "That does not look like a whole "
                                 "API key — copy it again from "
                                 "finnhub.io and paste it here."}), 400
    try:
        status = store.save_finnhub_key(key)
    except Exception:
        return jsonify({"success": False,
                        "error": "Investing is unavailable right now."}), 503
    return jsonify({"success": True, "live_prices": status})


@app.route("/api/investing/live-key", methods=["DELETE"])
def api_investing_live_key_clear():
    store, error = _investing_store_or_503()
    if error:
        return error
    try:
        status = store.clear_finnhub_key()
    except Exception:
        return jsonify({"success": False,
                        "error": "Investing is unavailable right now."}), 503
    return jsonify({"success": True, "live_prices": status})


@app.route("/api/investing/live-key/test", methods=["POST"])
def api_investing_live_key_test():
    store, error = _investing_store_or_503()
    if error:
        return error
    try:
        ok, message = test_finnhub_key(store.finnhub_key())
    except Exception:
        ok, message = False, ("Finnhub could not be reached just "
                              "now. Prices stay on the delayed "
                              "feed meanwhile.")
    return jsonify({"success": True, "ok": ok, "message": message})


@app.route("/api/investing/prices", methods=["GET"])
def api_investing_prices():
    """FP196 merged live/delayed prices for the 60s watchlist
    refresh (PIN-gated; live cached 60s server-side)."""
    denied = check_mutation_access()
    if denied is not None:
        return denied
    store, error = _investing_store_or_503()
    if error:
        return error
    try:
        prices = merge_prices(
            fetch_live_prices(store.finnhub_key()), fetch_prices())
        return jsonify({"success": True, "prices": prices,
                        "live_prices": store.finnhub_status()})
    except Exception:
        return jsonify({"success": False,
                        "error": "Prices are unavailable right now."}), 503


@app.route("/api/investing/recommendations", methods=["GET"])
def api_investing_recommendations():
    """FP198 AI recommendations (PIN-gated, deterministic)."""
    denied = check_mutation_access()
    if denied is not None:
        return denied
    store, error = _investing_store_or_503()
    if error:
        return error
    try:
        state = store.state()
        prices = merge_prices(
            fetch_live_prices(store.finnhub_key()), fetch_prices())
        import datetime as _dt
        today = _dt.datetime.now(
            _dt.timezone.utc).strftime("%d %b %Y")
        view = recommendation_view(
            state["companies"], prices,
            contribution=state.get("contribution"),
            risk=(request.args.get("risk") or "higher"),
            focus=(request.args.get("focus") or "both"),
            today=today)
        return jsonify({"success": True,
                        "recommendations": view})
    except Exception:
        return jsonify({"success": False,
                        "error": "Recommendations are "
                                 "unavailable right now."}), 503


@app.route("/api/investing/news", methods=["GET"])
def api_investing_news():
    """FP198 News tab (PIN-gated): Finnhub company news with
    Richie's key when the free tier allows, plus Kaivor's own
    ingested feed mentions. Source and date on every item;
    honest empty list rather than padding."""
    denied = check_mutation_access()
    if denied is not None:
        return denied
    store, error = _investing_store_or_503()
    if error:
        return error
    try:
        state = store.state()
        names = {}
        for c in state["companies"]:
            if c.get("ticker") and not c.get("archived"):
                names[c["ticker"]] = c["name"]
        items = []
        finnhub_items = fetch_company_news(store.finnhub_key())
        for item in finnhub_items:
            if news_is_junk(item.get("title"),
                            item.get("source")):
                continue
            item = dict(item)
            item["company"] = names.get(item["ticker"],
                                         item["ticker"])
            item["via"] = "Finnhub"
            item["date"] = human_news_date(item.get("ts"))
            items.append(item)
        seen = {i["url"] for i in items}
        with _news_lock:
            articles = list(_news_cache.get("articles") or [])
        for ticker, name in names.items():
            hits = 0
            for a in articles:
                title = str(a.get("title") or "")
                link = a.get("link") or a.get("url")
                if not link or link in seen:
                    continue
                if match_company_news(
                        title, ticker, name,
                        a.get("source") or ""):
                    items.append({
                        "ticker": ticker, "company": name,
                        "title": title, "url": link,
                        "source": a.get("source") or "Kaivor feed",
                        "date": human_news_date(
                            a.get("published_ts") or 0),
                        "ts": a.get("published_ts") or 0,
                        "summary": "", "via": "Kaivor news"})
                    seen.add(link)
                    hits += 1
                    if hits >= 2:
                        break
        items.sort(key=lambda x: x.get("ts") or 0, reverse=True)
        return jsonify({
            "success": True, "items": items[:40],
            "finnhub_count": len(finnhub_items),
            "note": ("Company news from Finnhub (your free key) "
                     "and Kaivor's own news feeds. Every item "
                     "shows its source and date."
                     if finnhub_items else
                     "From Kaivor's own news feeds. Finnhub "
                     "company news returned nothing this time "
                     "(it may not be in the free tier), so "
                     "nothing is padded in.")})
    except Exception:
        return jsonify({"success": False,
                        "error": "News is unavailable right now."}), 503



# FP182: Encore Podcasts — Richie's ad-skipping podcast player,
# living in Encore's Listen tab (/media), not a standalone section.
# PIN-gated like Investing/Encore (mutations in
# _GUARDED_MUTATION_ENDPOINTS, GETs check the session). Search is
# iTunes (free/keyless), episodes from RSS, transcripts from the
# feed first then Gemini Transcribe on a FREE-tier key first;
# FP183 adds a paid-tier fallback key Richie pastes himself, used
# only when free ultimately fails or the episode is over 2 hours,
# with a £5/month estimated in-app hard stop (his AI Pro credits
# cover it). Ad detection one cached cheap text call + heuristic.
from podcast_store import podcast_store_or_none
import podcasts as podcast_lib

_podcast_process_lock = threading.Semaphore(1)
_podcast_processing_keys = set()
_podcast_processing_guard = threading.Lock()


def _podcast_store_or_503():
    store = podcast_store_or_none()
    if store is None:
        return None, (jsonify({"success": False,
                                "error": "Podcasts are not configured on this server."}), 503)
    return store, None


def _podcast_free_key(store=None):
    """DB-pasted key first, env slot second. Server-side only;
    the value is never returned to the client or logged."""
    try:
        store = store or podcast_store_or_none()
        if store is not None:
            key = store.free_key()
            if key:
                return key
    except Exception:
        pass
    return podcast_lib.gemini_free_key()


def _podcast_paid_key(store=None):
    """FP183 fallback key, DB-pasted only (no env slot, so paid
    transcription can only ever come from Richie pasting it).
    Server-side only; never returned or logged."""
    try:
        store = store or podcast_store_or_none()
        if store is not None:
            return store.paid_key() or ""
    except Exception:
        pass
    return ""


def _podcast_unavailable():
    return jsonify({"success": False,
                    "error": "Podcasts are unavailable right now."}), 503


def _run_podcast_pipeline(episode, free_only=False):
    """Transcribe + detect ads for one episode copy. Background
    thread, one at a time; status lives in the store so the
    client can poll it honestly. Never invents skip ranges."""
    key = episode.get("key") or ""
    store = podcast_store_or_none()
    if store is None or not key:
        return
    with _podcast_process_lock:
        try:
            current = store.processing_get(key) or {}
            if current.get("status") == "ready" and not (
                    current.get("error") or ""):
                return
            store.processing_set(key, episode=episode,
                                 status="transcribing", error="")
            segments, source = [], ""
            if current.get("transcript"):
                # FP182m: re-detect only; transcript already paid
                # for in time/quota, never transcribe twice.
                segments = current["transcript"]
                source = current.get("source") or "cached"
            if not segments:
                segments, source = \
                    podcast_lib.fetch_feed_transcript(
                        episode.get("transcripts") or [])
            paid_used = False
            if not segments:
                free_key = _podcast_free_key(store)
                # FP186 auto-prepare is FREE-key only, always:
                # paid fallback stays a manual tap/play decision
                # so credits are never spent overnight unseen.
                paid_key = "" if free_only else _podcast_paid_key(store)
                if not free_key and not paid_key:
                    store.processing_set(
                        key, episode=episode, status="needs_free_key",
                        error="This show publishes no transcript, and "
                              "transcription is not set up yet. "
                              "Paste your free Gemini key in "
                              "Podcasts → Ad skipping, then tap "
                              "✂ Ads again.")
                    return
                try:
                    duration = float(episode.get("duration") or 0)
                except (TypeError, ValueError):
                    duration = 0.0
                # FP183: free first, always. Paid fallback only
                # when free ultimately fails, or straight away for
                # episodes over 2 hours (free-tier retry sagas).
                long_episode = duration > \
                    podcast_lib.PAID_FALLBACK_MIN_SECONDS
                attempts = []
                if paid_key and (long_episode or not free_key):
                    attempts.append((paid_key, True))
                elif free_key:
                    attempts.append((free_key, False))
                    if paid_key:
                        attempts.append((paid_key, True))

                def _progress(message):
                    # Shown in the detail panel while transcribing;
                    # long episodes take several parts (FP182h).
                    store.processing_set(
                        key, episode=episode, status="transcribing",
                        error=message)

                last_error = None
                cap_blocked = False
                for attempt_key, is_paid in attempts:
                    if is_paid:
                        try:
                            allowed = store.paid_fallback_allowed(
                                duration)
                        except Exception:
                            allowed = False
                        if not allowed:
                            cap_blocked = True
                            continue
                        _progress(
                            "Long episode — transcribing with the "
                            "paid fallback key (covered by your "
                            "AI Pro credits)…"
                            if long_episode and free_key else
                            "Free transcription did not finish — "
                            "trying the paid fallback key (covered "
                            "by your AI Pro credits)…")
                    copy_out = {}
                    try:
                        segments = podcast_lib.transcribe_with_gemini(
                            episode.get("audio_url") or "",
                            key=attempt_key, progress=_progress,
                            copy_out=copy_out)
                    except Exception as exc:
                        # FP182h: stage + HTTP status to the server
                        # log (never key/URL); plain message out.
                        logging.getLogger("kaivor.podcasts").warning(
                            "podcast pipeline %s failed stage=%s "
                            "status=%s detail=%r episode=%r",
                            "paid" if is_paid else "free",
                            getattr(exc, "stage", ""),
                            getattr(exc, "status", None),
                            getattr(exc, "detail", ""),
                            str(episode.get("title") or "")[:80])
                        last_error = exc
                        segments = []
                        continue
                    source = "gemini-paid" if is_paid else "gemini-free"
                    paid_used = is_paid
                    # FP182o: pin playback to the exact stitched
                    # copy transcribed (dynamic ads vary per
                    # request; unpinned playback can contain
                    # adverts the transcript never had).
                    if copy_out.get("playback_url"):
                        episode = {**episode, **copy_out}
                    if is_paid:
                        heard = duration or max(
                            (seg.get("end") or 0
                             for seg in segments), default=0)
                        try:
                            store.record_paid_usage(heard)
                        except Exception:
                            pass
                    break
                if not segments:
                    if cap_blocked and last_error is None:
                        message = (
                            "Paid fallback paused: this month's "
                            "estimated paid usage has reached the "
                            "£5 safety cap. Free transcription "
                            "still works — tap Skip ads to retry "
                            "on the free key.")
                    elif cap_blocked:
                        message = (
                            (str(last_error)[:220]
                             if isinstance(last_error, RuntimeError)
                             else "Transcription could not finish.")
                            + " Paid fallback is paused at this "
                              "month's £5 estimated safety cap.")
                    elif isinstance(last_error, RuntimeError):
                        message = str(last_error)[:300]
                    else:
                        message = ("Transcription could not finish. "
                                   "Tap Skip ads to try again.")
                    store.processing_set(
                        key, episode=episode, status="failed",
                        error=message)
                    return
            segments = podcast_lib.group_segments(segments)
            if not segments or segments[0].get("start") is None:
                store.processing_set(
                    key, episode=episode, status="no_transcript",
                    transcript=segments, source=source or "",
                    error="A transcript exists but has no timings, "
                          "so ad skips cannot be mapped safely.")
                return
            store.processing_set(key, episode=episode,
                                 status="detecting", source=source,
                                 transcript=segments)
            spans = podcast_lib.heuristic_spans(segments)
            notes = []
            if paid_used or source == "gemini-paid":
                notes.append(
                    "Transcribed with the paid fallback key "
                    "(covered by your AI Pro credits).")
            try:
                spans = podcast_lib.merge_spans(
                    spans + podcast_lib.detect_ads_with_model(
                        segments, episode.get("show_title") or "",
                        episode.get("title") or "",
                        key=_podcast_free_key(store)))
            except Exception as exc:
                logging.getLogger("kaivor.podcasts").warning(
                    "podcast detect failed type=%s episode=%r",
                    type(exc).__name__,
                    str(episode.get("title") or "")[:80])
                # FP183: detection stays on the free key; only if
                # that fails may the paid key detect.
                paid_key = "" if free_only else _podcast_paid_key(store)
                detected = False
                if paid_key:
                    try:
                        spans = podcast_lib.merge_spans(
                            spans
                            + podcast_lib.detect_ads_with_model(
                                segments,
                                episode.get("show_title") or "",
                                episode.get("title") or "",
                                key=paid_key))
                        detected = True
                        notes.append(
                            "Adverts detected with the paid "
                            "fallback key after the free key "
                            "failed.")
                    except Exception:
                        pass
                if not detected:
                    notes.append(
                        "Ad detection model unavailable; "
                        "keyword detection only this time.")
            model_error = " ".join(notes)
            summary = current.get("summary") or ""
            if not summary:
                try:
                    summary = podcast_lib.summarise_episode(
                        segments, episode.get("show_title") or "",
                        episode.get("title") or "",
                        key=_podcast_free_key(store))
                except Exception:
                    summary = ""
            store.processing_set(key, episode=episode, status="ready",
                                 source=source, transcript=segments,
                                 spans=spans, summary=summary,
                                 error=model_error)
        except Exception as exc:
            logging.getLogger("kaivor.podcasts").warning(
                "podcast pipeline failed stage=outer type=%s "
                "episode=%r", type(exc).__name__,
                str(episode.get("title") or "")[:80])
            try:
                store.processing_set(
                    key, episode=episode, status="failed",
                    error="Ad skipping could not finish. "
                          "Tap Skip ads to try again.")
            except Exception:
                pass
        finally:
            with _podcast_processing_guard:
                _podcast_processing_keys.discard(key)


@app.route("/api/podcasts/state", methods=["GET"])
def api_podcasts_state():
    # FP182d: cron token may read state back to verify an import.
    denied = None if _cron_authorized() else check_mutation_access()
    if denied is not None:
        return denied
    store, error = _podcast_store_or_503()
    if error:
        return error
    try:
        state = store.state()
    except Exception:
        return _podcast_unavailable()
    try:
        key_status = store.free_key_status()
    except Exception:
        key_status = {"set": False, "last4": "", "readable": False}
    env_key = podcast_lib.gemini_free_key()
    state["free_key_set"] = bool(key_status.get("set") or env_key)
    state["free_key_last4"] = (
        key_status.get("last4") or (env_key[-4:] if env_key else ""))
    state["free_key_source"] = (
        "saved" if key_status.get("set")
        else "server" if env_key else "")
    state["free_transcription_ready"] = bool(
        key_status.get("readable") or env_key)
    # FP183: paid fallback status + estimated usage (last4 only).
    try:
        paid_status = store.paid_key_status()
        usage = store.paid_usage()
    except Exception:
        paid_status = {"set": False, "last4": "", "readable": False}
        usage = {"month": "", "minutes": 0.0, "est_gbp": 0.0,
                 "cap_gbp": 5.0}
    state["paid_key_set"] = bool(paid_status.get("set"))
    state["paid_key_last4"] = paid_status.get("last4") or ""
    state["paid_transcription_ready"] = bool(
        paid_status.get("readable"))
    state["paid_usage"] = usage
    # FP227: stored rows may predate artwork backfill; no
    # blank tiles ever reach the grid or shelves.
    for sub_row in state.get("subscriptions") or []:
        podcast_lib.ensure_artwork(sub_row)
    for ep in state.get("queue") or []:
        podcast_lib.ensure_artwork(ep)
    for row in (state.get("history") or []) + \
            (state.get("ready_recent") or []) + \
            (state.get("bookmarks") or []):
        podcast_lib.ensure_artwork(row.get("episode") or {})
    return jsonify({"success": True, **state})


@app.route("/api/podcasts/search", methods=["GET"])
def api_podcasts_search():
    denied = check_mutation_access()
    if denied is not None:
        return denied
    try:
        results = podcast_lib.search_podcasts(
            request.args.get("q") or "")
    except Exception:
        return jsonify({"success": False,
                        "error": "Podcast search is unavailable right now."}), 503
    return jsonify({"success": True, "results": results})


@app.route("/api/podcasts/feed", methods=["GET"])
def api_podcasts_feed():
    denied = check_mutation_access()
    if denied is not None:
        return denied
    store, error = _podcast_store_or_503()
    if error:
        return error
    feed_url = str(request.args.get("url") or "").strip()
    if not feed_url:
        return jsonify({"success": False,
                        "error": "No feed address given."}), 400
    try:
        show, episodes = podcast_lib.fetch_feed(feed_url)
    except Exception as exc:
        # FP182e: plain reason + honest per-show state, not a
        # generic toast. FeedCheckError messages are user-safe.
        reason = str(exc)[:300] or "That feed could not be read."
        try:
            store.update_feed_meta(feed_url, error=reason)
        except Exception:
            pass
        return jsonify({"success": False, "error": reason}), 502
    try:
        store.update_feed_meta(feed_url, show, episodes)
    except Exception:
        pass
    try:
        states = store.episode_states([e["key"] for e in episodes])
    except Exception:
        states = {}
    try:
        ready_keys = set(store.processing_ready_keys())
    except Exception:
        ready_keys = set()
    for ep in episodes:
        st = states.get(ep["key"]) or {}
        ep["position"] = st.get("position") or 0
        ep["played"] = bool(st.get("played"))
        ep["archived"] = bool(st.get("archived"))
        ep["ad_ready"] = ep["key"] in ready_keys
        # FP208/FP209: cleaned description + named guests.
        podcast_lib.annotate_episode(ep)
    return jsonify({"success": True, "show": show,
                    "episodes": episodes,
                    # FP212: start-here pick with honest basis.
                    "start_here": podcast_lib.start_here(
                        episodes)})


@app.route("/api/cron/podcasts-refresh", methods=["POST"])
def api_cron_podcasts_refresh():
    """FP182e: audit/backfill every subscription server-side.

    Cron-token only (FP171 pattern). Fetches each feed the same
    way the Episodes button does, records artwork/latest/status
    per show, and reports which feeds are readable and which are
    not (plain reason). One dead feed never blocks the rest.
    """
    if not _cron_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    store, error = _podcast_store_or_503()
    if error:
        return error
    try:
        subs = store.list_subscriptions()
    except Exception:
        return _podcast_unavailable()
    from concurrent.futures import ThreadPoolExecutor
    def check(sub):
        try:
            show, episodes = podcast_lib.fetch_feed(
                sub["feed_url"], limit=5)
            # FP245: previous latest must be captured BEFORE
            # update_feed_meta overwrites it, or a new episode
            # can never be told from the stored one. Alert only
            # for opted-in shows (default off), never on the
            # first-ever meta fill, deduped per episode.
            prev_at = sub.get("latest_episode_at") or ""
            prev_title = sub.get("latest_episode_title") or ""
            store.update_feed_meta(sub["feed_url"], show, episodes)
            alert_sent = False
            if sub.get("notify_new") and episodes:
                try:
                    alert = podcast_lib.new_episode_alert(
                        prev_at, prev_title, episodes[0],
                        show.get("title") or sub.get("title") or "")
                    if alert:
                        result = record_and_dispatch(
                            "encore", alert["title"], alert["body"],
                            "/media?podcasts=1",
                            dedupe_key=alert["dedupe_key"])
                        alert_sent = bool(result.get("recorded"))
                except Exception:
                    alert_sent = False
            # FP230: real = https the browser will show;
            # monogram/http count as missing, not real.
            real_art = podcast_lib.real_artwork(
                show.get("artwork")) and not show.get(
                    "artwork_generated")
            art_loads = None
            if real_art:
                # FP227: verify the artwork URL actually loads
                # (small capped fetch; failure keeps the tile
                # but is reported, never silently blank).
                try:
                    from source_manager import fetch_feed_safely
                    fetch_feed_safely(
                        show["artwork"], timeout=10,
                        max_bytes=3_000_000, max_redirects=5,
                        user_agent=podcast_lib._UA,
                        accept="image/*,*/*")
                    art_loads = True
                except Exception:
                    art_loads = False
            return {"title": sub["title"], "ok": True,
                    "episodes": len(episodes),
                    "artwork": bool(show.get("artwork")),
                    "artwork_real": real_art,
                    "artwork_loads": art_loads,
                    "artwork_source": show.get("artwork_source", "feed"),
                    "episodes_missing_artwork": sum(
                        1 for e in episodes
                        if not podcast_lib.valid_artwork(
                            e.get("artwork"))),
                    "latest": (episodes[0]["published"]
                               if episodes else ""),
                    "new_episode_alert": alert_sent}
        except Exception as exc:
            reason = str(exc)[:300] or "unreadable"
            try:
                store.update_feed_meta(sub["feed_url"], error=reason)
            except Exception:
                pass
            return {"title": sub["title"], "ok": False,
                    "error": reason}
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(check, subs))
    ok = [r for r in results if r["ok"]]
    return jsonify({"success": True, "total": len(results),
                    "readable": len(ok),
                    "artwork_real": sum(
                        1 for r in ok if r.get("artwork_real")),
                    "artwork_generated": sum(
                        1 for r in ok
                        if not r.get("artwork_real")),
                    "artwork_broken": [
                        r["title"] for r in ok
                        if r.get("artwork_loads") is False],
                    "artwork_monogram": [
                        r["title"] for r in ok
                        if not r.get("artwork_real")],
                    "unreachable": [r for r in results if not r["ok"]],
                    "new_episode_alerts": sum(
                        1 for r in ok
                        if r.get("new_episode_alert")),
                    "shows": results})


@app.route("/api/podcasts/subscribe", methods=["POST"])
def api_podcasts_subscribe():
    store, error = _podcast_store_or_503()
    if error:
        return error
    data = request.json or {}
    feed_url = str(data.get("feed_url") or "").strip()
    if not feed_url:
        return jsonify({"success": False,
                        "error": "Paste a podcast feed address or pick a search result."}), 400
    if not data.get("title"):
        try:
            show, _eps = podcast_lib.fetch_feed(feed_url, limit=1)
            data = {**data, **show}
        except Exception as exc:
            return jsonify({"success": False,
                            "error": str(exc)[:300] or "That feed could not be read."}), 502
    try:
        sub_id = store.add_subscription(data)
    except Exception:
        return _podcast_unavailable()
    return jsonify({"success": True, "id": sub_id})


@app.route("/api/podcasts/subscriptions/<int:sub_id>",
           methods=["DELETE"])
def api_podcasts_unsubscribe(sub_id):
    store, error = _podcast_store_or_503()
    if error:
        return error
    try:
        removed = store.remove_subscription(sub_id)
    except Exception:
        return _podcast_unavailable()
    if not removed:
        return jsonify({"success": False,
                        "error": "No subscription with that id."}), 404
    return jsonify({"success": True})


@app.route("/api/podcasts/subscriptions/<int:sub_id>/folder",
           methods=["PUT"])
def api_podcasts_folder(sub_id):
    store, error = _podcast_store_or_503()
    if error:
        return error
    try:
        saved = store.set_folder(
            sub_id, (request.json or {}).get("folder"))
    except Exception:
        return _podcast_unavailable()
    if not saved:
        return jsonify({"success": False,
                        "error": "No subscription with that id."}), 404
    return jsonify({"success": True})


@app.route("/api/podcasts/subscriptions/<int:sub_id>/auto-prepare",
           methods=["PUT"])
def api_podcasts_auto_prepare(sub_id):
    """FP186: per-show opt-in for overnight auto-prepare."""
    store, error = _podcast_store_or_503()
    if error:
        return error
    try:
        saved = store.set_auto_prepare(
            sub_id, bool((request.json or {}).get("enabled")))
    except Exception:
        return _podcast_unavailable()
    if not saved:
        return jsonify({"success": False,
                        "error": "No subscription with that id."}), 404
    return jsonify({"success": True})


@app.route("/api/podcasts/subscriptions/<int:sub_id>/notify-new",
           methods=["PUT"])
def api_podcasts_notify_new(sub_id):
    """FP245: per-show opt-in for new-episode alerts."""
    store, error = _podcast_store_or_503()
    if error:
        return error
    try:
        saved = store.set_notify_new(
            sub_id, bool((request.json or {}).get("enabled")))
    except Exception:
        return _podcast_unavailable()
    if not saved:
        return jsonify({"success": False,
                        "error": "No subscription with that id."}), 404
    return jsonify({"success": True})


@app.route("/api/cron/podcasts-auto-prepare", methods=["POST"])
def api_cron_podcasts_auto_prepare():
    """FP186: prepare newest episode of opted-in shows, free key
    only, max 3 per run, no duplicates. Cron-token only."""
    if not _cron_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    store, error = _podcast_store_or_503()
    if error:
        return error
    if not _podcast_free_key(store):
        try:
            store.record_auto_prepare_run(
                opted_in=len([s for s in store.list_subscriptions()
                              if s.get("auto_prepare")]),
                note="no free key saved")
        except Exception:
            pass
        return jsonify({"success": True, "started": [],
                        "note": "No free key saved; nothing prepared."})
    try:
        subs = store.auto_prepare_subscriptions()
    except Exception:
        return _podcast_unavailable()
    started, skipped = [], []
    for sub in subs:
        if len(started) >= 3:
            break
        try:
            _show, episodes = podcast_lib.fetch_feed(
                sub["feed_url"], limit=3)
        except Exception:
            skipped.append({"show": sub["title"],
                            "reason": "feed unreadable"})
            continue
        for ep in episodes:
            key = ep.get("key") or ""
            if not key or not ep.get("audio_url"):
                continue
            try:
                current = store.processing_get(key)
            except Exception:
                current = None
            if current and current.get("status") in (
                    "ready", "queued", "transcribing", "detecting"):
                continue
            with _podcast_processing_guard:
                if key in _podcast_processing_keys:
                    continue
                _podcast_processing_keys.add(key)
            try:
                store.processing_set(key, episode=ep,
                                     status="queued", error="")
            except Exception:
                with _podcast_processing_guard:
                    _podcast_processing_keys.discard(key)
                continue
            threading.Thread(
                target=_run_podcast_pipeline, args=(ep, True),
                daemon=True,
                name="kaivor-podcast-auto-prepare").start()
            started.append({"show": sub["title"],
                            "episode": ep.get("title") or ""})
            break
    try:
        store.record_auto_prepare_run(
            started=len(started), skipped=len(skipped),
            opted_in=len(subs))
    except Exception:
        pass
    return jsonify({"success": True, "started": started,
                    "skipped": skipped, "opted_in": len(subs)})


@app.route("/api/podcasts/opml", methods=["POST"])
def api_podcasts_opml():
    store, error = _podcast_store_or_503()
    if error:
        return error
    text = str((request.json or {}).get("text") or "")
    if not text.strip():
        return jsonify({"success": False,
                        "error": "Paste your OPML export first."}), 400
    try:
        entries = podcast_lib.parse_opml(text.encode())
    except Exception:
        return jsonify({"success": False,
                        "error": "That OPML could not be read."}), 400
    added = 0
    for entry in entries[:200]:
        try:
            if store.add_subscription(entry):
                added += 1
        except Exception:
            continue
    return jsonify({"success": True, "added": added,
                    "found": len(entries)})


@app.route("/api/podcasts/queue", methods=["POST"])
def api_podcasts_queue_add():
    store, error = _podcast_store_or_503()
    if error:
        return error
    episode = (request.json or {}).get("episode") or {}
    position = str((request.json or {}).get("position") or "end")
    try:
        saved = store.queue_add(
            episode, position="next" if position == "next" else "end")
    except Exception:
        return _podcast_unavailable()
    if not saved:
        return jsonify({"success": False,
                        "error": "That episode could not be queued."}), 400
    return jsonify({"success": True})


@app.route("/api/podcasts/queue/remove", methods=["POST"])
def api_podcasts_queue_remove():
    store, error = _podcast_store_or_503()
    if error:
        return error
    try:
        store.queue_remove(str((request.json or {}).get("key") or ""))
    except Exception:
        return _podcast_unavailable()
    return jsonify({"success": True})


@app.route("/api/podcasts/queue/reorder", methods=["POST"])
def api_podcasts_queue_reorder():
    store, error = _podcast_store_or_503()
    if error:
        return error
    try:
        store.queue_reorder((request.json or {}).get("keys") or [])
    except Exception:
        return _podcast_unavailable()
    return jsonify({"success": True})


@app.route("/api/podcasts/episode-state", methods=["POST"])
def api_podcasts_episode_state():
    store, error = _podcast_store_or_503()
    if error:
        return error
    data = request.json or {}
    try:
        # FP283: report whether the save actually landed. The
        # old always-success response hid FP257 guard rejections
        # (Lex #506's 90-min place rejected silently, 31 Dec).
        saved = store.save_episode_state(
            data.get("episode") or {}, data.get("position"),
            data.get("played"), reset=bool(data.get("reset")),
            bound=bool(data.get("bound")))
    except Exception:
        return _podcast_unavailable()
    if not saved:
        logging.getLogger("kaivor.podcasts").warning(
            "episode-state save rejected key=%s position=%s "
            "bound=%s reset=%s",
            str((data.get("episode") or {}).get("key") or "")[:40],
            data.get("position"), bool(data.get("bound")),
            bool(data.get("reset")))
    return jsonify({"success": True, "saved": bool(saved),
                    "position": data.get("position")})


@app.route("/api/podcasts/episode-flags", methods=["POST"])
def api_podcasts_episode_flags():
    """FP222-224: mark played/unplayed, archive/restore, bulk.
    PIN-gated mutation, no cron bypass."""
    store, error = _podcast_store_or_503()
    if error:
        return error
    data = request.json or {}
    episodes = data.get("episodes")
    if not isinstance(episodes, list):
        episodes = [data.get("episode") or {}]
    played = data.get("played")
    archived = data.get("archived")
    if played is None and archived is None:
        return jsonify({"success": False,
                        "error": "Nothing to change."}), 400
    try:
        updated = store.set_episode_flags(
            episodes,
            played=None if played is None else bool(played),
            archived=(None if archived is None
                      else bool(archived)))
    except Exception:
        return _podcast_unavailable()
    if not updated:
        return jsonify({"success": False,
                        "error": "No episode given."}), 400
    return jsonify({"success": True, "updated": updated})


@app.route("/api/podcasts/bookmarks", methods=["POST"])
def api_podcasts_bookmark_add():
    store, error = _podcast_store_or_503()
    if error:
        return error
    data = request.json or {}
    try:
        bookmark_id = store.bookmark_add(
            data.get("episode") or {}, data.get("at_seconds"),
            data.get("note"))
    except Exception:
        return _podcast_unavailable()
    if not bookmark_id:
        return jsonify({"success": False,
                        "error": "That bookmark could not be saved."}), 400
    return jsonify({"success": True, "id": bookmark_id})


@app.route("/api/podcasts/bookmarks/<int:bookmark_id>",
           methods=["DELETE"])
def api_podcasts_bookmark_remove(bookmark_id):
    store, error = _podcast_store_or_503()
    if error:
        return error
    try:
        store.bookmark_remove(bookmark_id)
    except Exception:
        return _podcast_unavailable()
    return jsonify({"success": True})


@app.route("/api/podcasts/process", methods=["POST"])
def api_podcasts_process():
    store, error = _podcast_store_or_503()
    if error:
        return error
    episode = (request.json or {}).get("episode") or {}
    key = str(episode.get("key") or "")
    if not key or not episode.get("audio_url"):
        return jsonify({"success": False,
                        "error": "That episode cannot be processed."}), 400
    try:
        current = store.processing_get(key)
    except Exception:
        return _podcast_unavailable()
    if current and current.get("status") == "ready" and not (
            current.get("error") or ""):
        # FP182o: refresh/adopt the pinned playback copy. A
        # resolved copy is adopted only when its byte size
        # matches the transcribed copy, or when the caller
        # supplies an explicitly verified pin; a different-size
        # copy means different dynamic adverts, so its timings
        # would not match the stored spans.
        stored_ep = current.get("episode") or {}
        pin = {}
        if episode.get("playback_url") and episode.get("copy_bytes"):
            pin = {"playback_url": episode["playback_url"],
                   "copy_bytes": episode["copy_bytes"]}
        elif stored_ep.get("copy_bytes"):
            resolved = podcast_lib.resolve_audio_copy(
                stored_ep.get("audio_url")
                or episode.get("audio_url") or "")
            if resolved.get("copy_bytes") == \
                    stored_ep.get("copy_bytes"):
                pin = resolved
        if pin and pin.get("playback_url") != \
                stored_ep.get("playback_url"):
            current = store.processing_set(
                key, episode={**stored_ep, **pin}) or current
        return jsonify({"success": True, **current})
    with _podcast_processing_guard:
        already = key in _podcast_processing_keys
        if not already:
            _podcast_processing_keys.add(key)
    if not already:
        try:
            store.processing_set(key, episode=episode,
                                 status="queued", error="")
        except Exception:
            return _podcast_unavailable()
        threading.Thread(
            target=_run_podcast_pipeline, args=(episode,),
            daemon=True, name="kaivor-podcast-process").start()
    return jsonify({"success": True, "status": "queued",
                    "spans": [], "transcript": [], "summary": "",
                    "error": ""})


@app.route("/api/podcasts/processing", methods=["GET"])
def api_podcasts_processing():
    # FP182h: cron token may poll processing status to prove a
    # server-side repair run; browsers still need the PIN session.
    denied = None if _cron_authorized() else check_mutation_access()
    if denied is not None:
        return denied
    store, error = _podcast_store_or_503()
    if error:
        return error
    key = str(request.args.get("key") or "")
    try:
        current = store.processing_get(key)
    except Exception:
        return _podcast_unavailable()
    if not current:
        return jsonify({"success": True, "status": "none",
                        "spans": [], "transcript": [],
                        "summary": "", "error": ""})
    return jsonify({"success": True, **current})


@app.route("/api/podcasts/span-verdict", methods=["POST"])
def api_podcasts_span_verdict():
    store, error = _podcast_store_or_503()
    if error:
        return error
    data = request.json or {}
    try:
        updated = store.span_verdict(
            str(data.get("key") or ""), int(data.get("index") or 0),
            str(data.get("verdict") or ""))
    except Exception:
        return _podcast_unavailable()
    if not updated:
        return jsonify({"success": False,
                        "error": "That ad segment was not found."}), 404
    return jsonify({"success": True, "spans": updated["spans"]})


@app.route("/api/podcasts/transcript-search", methods=["GET"])
def api_podcasts_transcript_search():
    denied = check_mutation_access()
    if denied is not None:
        return denied
    store, error = _podcast_store_or_503()
    if error:
        return error
    try:
        results = store.search_transcripts(request.args.get("q") or "")
    except Exception:
        return _podcast_unavailable()
    return jsonify({"success": True, "results": results})


# FP189 discovery cache: feed episodes per show, 30 minutes, so
# guest search does not refetch 37 feeds on every keystroke.
_podcast_discover_cache = {"at": 0, "episodes": []}


def _podcast_episode_pool(store):
    """All subscribed episodes (25/show), cached 30 min.
    FP208: annotated with cleaned description + guests."""
    now = time.time()
    if now - _podcast_discover_cache["at"] <= 1800 and \
            _podcast_discover_cache["episodes"]:
        return _podcast_discover_cache["episodes"]
    subs = store.list_subscriptions()
    from concurrent.futures import ThreadPoolExecutor

    def load(sub):
        try:
            _show, episodes = podcast_lib.fetch_feed(
                sub["feed_url"], limit=25)
            store.update_feed_meta(sub["feed_url"], _show,
                                   episodes)
            return [podcast_lib.annotate_episode(ep)
                    for ep in episodes]
        except Exception:
            return []

    with ThreadPoolExecutor(max_workers=6) as pool:
        batches = list(pool.map(load, subs))
    _podcast_discover_cache["episodes"] = [
        ep for batch in batches for ep in batch]
    _podcast_discover_cache["at"] = now
    return _podcast_discover_cache["episodes"]


def _podcast_annotate_states(store, episodes):
    try:
        states = store.episode_states(
            [e["key"] for e in episodes])
        ready = set(store.processing_ready_keys())
    except Exception:
        states, ready = {}, set()
    for ep in episodes:
        st = states.get(ep["key"]) or {}
        ep["position"] = st.get("position") or 0
        ep["played"] = bool(st.get("played"))
        ep["archived"] = bool(st.get("archived"))
        ep["ad_ready"] = ep["key"] in ready
    return episodes


@app.route("/api/podcasts/discover", methods=["GET"])
def api_podcasts_discover():
    """FP189/FP209: guest search across subscribed shows.

    Extracted-guest matches rank first and say so; title and
    description mentions follow, labelled as mentions. PIN-gated;
    no cron bypass.
    """
    denied = check_mutation_access()
    if denied is not None:
        return denied
    store, error = _podcast_store_or_503()
    if error:
        return error
    query = str(request.args.get("q") or "").strip().lower()
    if len(query) < 3:
        return jsonify({"success": False,
                        "error": "Type at least 3 letters."}), 400
    try:
        pool = _podcast_episode_pool(store)
    except Exception:
        return _podcast_unavailable()
    guest_hits, mention_hits = [], []
    for ep in pool:
        guests = ep.get("guests") or []
        if any(query in g["name"].lower() for g in guests):
            guest_hits.append(dict(ep, match_basis="guest"))
            continue
        hay = ((ep.get("title") or "") + " "
               + (ep.get("description") or "")).lower()
        if query in hay:
            mention_hits.append(dict(ep, match_basis="mention"))
    for hits in (guest_hits, mention_hits):
        hits.sort(key=lambda e: e.get("published") or "",
                  reverse=True)
    results = (guest_hits + mention_hits)[:40]
    _podcast_annotate_states(store, results)
    # FP223: archived episodes stay out of discovery.
    results = [e for e in results if not e.get("archived")]
    return jsonify({"success": True, "results": results,
                    "guest_matches": len(guest_hits),
                    "searched": len(pool)})


@app.route("/api/podcasts/brief", methods=["POST"])
def api_podcasts_brief():
    """FP210: AI episode brief, cached per episode.

    Transcript basis when processed, description basis
    otherwise, labelled either way. Free key first; paid only
    if free fails and the FP183 £5 cap allows.
    """
    store, error = _podcast_store_or_503()
    if error:
        return error
    episode = (request.json or {}).get("episode") or {}
    key = str(episode.get("key") or "")
    if not key:
        return jsonify({"success": False,
                        "error": "No episode given."}), 400
    try:
        cached = store.brief_get(key)
    except Exception:
        cached = None
    if cached:
        return jsonify({"success": True, "cached": True,
                        **{k: cached[k] for k in
                           ("brief", "topics", "basis")}})
    transcript = None
    try:
        current = store.processing_get(key)
        if current and current.get("transcript"):
            transcript = current["transcript"]
    except Exception:
        pass
    if not transcript and len(podcast_lib.clean_description(
            episode.get("description") or "")) < 80:
        return jsonify({
            "success": False,
            "error": "This episode has almost no description, "
                     "so there is nothing honest to brief "
                     "from yet. Process it with ✂ Ads first."}), 400
    brief = None
    for attempt_key, is_paid in (
            (_podcast_free_key(store), False),
            (_podcast_paid_key(store), True)):
        if not attempt_key:
            continue
        if is_paid:
            try:
                if not store.paid_fallback_allowed(0):
                    continue
            except Exception:
                continue
        try:
            brief = podcast_lib.generate_episode_brief(
                episode, transcript=transcript, key=attempt_key)
        except Exception:
            brief = None
        if brief:
            break
    if not brief:
        return jsonify({
            "success": False,
            "error": "The brief could not be made this time — "
                     "try again later."}), 502
    try:
        store.brief_set(key, episode, brief)
    except Exception:
        pass
    return jsonify({"success": True, "cached": False, **brief})


@app.route("/api/podcasts/similar", methods=["GET"])
def api_podcasts_similar():
    """FP212: more like this, by guest/topic overlap, basis
    stated per result. PIN-gated like discover."""
    denied = check_mutation_access()
    if denied is not None:
        return denied
    store, error = _podcast_store_or_503()
    if error:
        return error
    key = str(request.args.get("key") or "")
    if not key:
        return jsonify({"success": False,
                        "error": "No episode given."}), 400
    try:
        pool = _podcast_episode_pool(store)
    except Exception:
        return _podcast_unavailable()
    target = next((ep for ep in pool
                   if ep.get("key") == key), None)
    if target is None:
        # Queue/history episodes may sit outside the pool.
        try:
            current = store.processing_get(key)
            target = (current or {}).get("episode") or None
        except Exception:
            target = None
    if not target:
        return jsonify({"success": True, "results": [],
                        "note": "That episode is not in the "
                                "current library pool."})
    results = podcast_lib.similar_episodes(
        podcast_lib.annotate_episode(dict(target)), pool)
    _podcast_annotate_states(store, results)
    results = [e for e in results if not e.get("archived")]
    return jsonify({"success": True, "results": results})


@app.route("/api/podcasts/recommendations", methods=["GET"])
def api_podcasts_recommendations():
    """FP228: honest For-you picks from Richie's own library.

    Guests/topics/shows from episodes he finished or got well
    into, plus fresh unstarted shows; basis stated per pick,
    thin history admitted. PIN-gated, no cron bypass.
    """
    denied = check_mutation_access()
    if denied is not None:
        return denied
    store, error = _podcast_store_or_503()
    if error:
        return error
    try:
        pool = [dict(ep) for ep in _podcast_episode_pool(store)]
        history = store.episode_states()
    except Exception:
        return _podcast_unavailable()
    _podcast_annotate_states(store, pool)
    for h in history:
        podcast_lib.annotate_episode(h.get("episode") or {})
    out = podcast_lib.recommend_episodes(pool, history)
    for ep in out["results"]:
        podcast_lib.ensure_artwork(ep)
    return jsonify({"success": True, **out})


@app.route("/api/podcasts/skip-event", methods=["POST"])
def api_podcasts_skip_event():
    """FP192: record an actual skip + listening delta for stats."""
    store, error = _podcast_store_or_503()
    if error:
        return error
    data = request.json or {}
    try:
        store.record_skip_event(
            data.get("episode") or {}, data.get("kind"),
            data.get("seconds"), data.get("listened_seconds"))
    except Exception:
        return _podcast_unavailable()
    return jsonify({"success": True})


@app.route("/api/podcasts/processing-map", methods=["POST"])
def api_podcasts_processing_map():
    """FP238: compact ad state for trip-download picker."""
    store, error = _podcast_store_or_503()
    if error:
        return error
    data = request.json or {}
    try:
        result = store.processing_map(data.get("keys") or [])
    except Exception:
        return _podcast_unavailable()
    return jsonify({"success": True, "map": result})


@app.route("/api/podcasts/skip-event/undo", methods=["POST"])
def api_podcasts_skip_event_undo():
    """FP240: Undo-skip retracts recorded skip from stats."""
    store, error = _podcast_store_or_503()
    if error:
        return error
    data = request.json or {}
    try:
        store.retract_skip_event(
            data.get("episode") or {}, data.get("kind"),
            data.get("seconds"))
    except Exception:
        return _podcast_unavailable()
    return jsonify({"success": True})


@app.route("/api/podcasts/skip-feedback", methods=["POST"])
def api_podcasts_skip_feedback():
    """FP244: 'advert slipped through' report from the player.

    PIN-gated like every podcast mutation (guarded list above);
    records show/episode/position for the per-show report.
    """
    store, error = _podcast_store_or_503()
    if error:
        return error
    data = request.json or {}
    try:
        saved = store.record_skip_feedback(
            data.get("episode") or {}, data.get("at_seconds"))
    except Exception:
        return _podcast_unavailable()
    if not saved:
        return jsonify({"success": False,
                        "error": "No episode given."}), 400
    return jsonify({"success": True})


@app.route("/api/podcasts/chapters", methods=["POST"])
def api_podcasts_chapters():
    """FP193: AI chapters from the stored transcript, cached.

    Free key first; paid only if free fails and the £5 cap
    allows (existing fallback rules). Publisher chapters, when
    the feed has them, stay the client's first choice.
    """
    store, error = _podcast_store_or_503()
    if error:
        return error
    episode = (request.json or {}).get("episode") or {}
    key = str(episode.get("key") or "")
    if not key:
        return jsonify({"success": False,
                        "error": "No episode given."}), 400
    try:
        current = store.processing_get(key)
    except Exception:
        return _podcast_unavailable()
    if current and current.get("chapters"):
        return jsonify({"success": True,
                        "chapters": current["chapters"],
                        "cached": True})
    if not current or not current.get("transcript"):
        return jsonify({
            "success": False,
            "error": "Process this episode first (✂ Ads) — "
                     "chapters are made from its transcript."}), 400
    chapters, last_error = [], None
    for attempt_key, is_paid in (
            (_podcast_free_key(store), False),
            (_podcast_paid_key(store), True)):
        if not attempt_key:
            continue
        if is_paid:
            try:
                if not store.paid_fallback_allowed(0):
                    continue
            except Exception:
                continue
        try:
            chapters = podcast_lib.generate_chapters(
                current["transcript"],
                episode.get("show_title") or "",
                episode.get("title") or "", key=attempt_key)
        except Exception as exc:
            last_error = exc
            chapters = []
        if chapters:
            break
    if not chapters:
        return jsonify({
            "success": False,
            "error": "Chapters could not be made this time — "
                     "try again later."}), 502
    try:
        store.processing_set(key, chapters=chapters)
    except Exception:
        pass
    return jsonify({"success": True, "chapters": chapters,
                    "cached": False})


@app.route("/api/podcasts/settings", methods=["PUT"])
def api_podcasts_settings():
    store, error = _podcast_store_or_503()
    if error:
        return error
    try:
        settings = store.save_settings(request.json or {})
    except Exception:
        return _podcast_unavailable()
    return jsonify({"success": True, "settings": settings})



@app.route("/api/podcasts/free-key", methods=["PUT"])
def api_podcasts_free_key_save():
    """Richie pastes his free-tier Gemini key over HTTPS (PIN
    session). Stored encrypted; only set/last4 ever returned."""
    store, error = _podcast_store_or_503()
    if error:
        return error
    key = str((request.json or {}).get("key") or "").strip()
    if not key:
        return jsonify({"success": False,
                        "error": "Paste the key first."}), 400
    if len(key) < 20 or len(key) > 300 or any(
            c.isspace() for c in key):
        return jsonify({"success": False,
                        "error": "That does not look like a whole "
                                 "API key — copy it again from "
                                 "AI Studio and paste it here."}), 400
    try:
        status = store.save_free_key(key)
    except Exception:
        return _podcast_unavailable()
    return jsonify({"success": True, "free_key_set": True,
                    "free_key_last4": status["last4"],
                    "free_transcription_ready": True})


@app.route("/api/podcasts/free-key", methods=["DELETE"])
def api_podcasts_free_key_clear():
    store, error = _podcast_store_or_503()
    if error:
        return error
    try:
        store.clear_free_key()
    except Exception:
        return _podcast_unavailable()
    env_key = podcast_lib.gemini_free_key()
    return jsonify({"success": True,
                    "free_key_set": bool(env_key),
                    "free_key_last4": env_key[-4:] if env_key else "",
                    "free_transcription_ready": bool(env_key)})


@app.route("/api/podcasts/free-key/test", methods=["POST"])
def api_podcasts_free_key_test():
    store, error = _podcast_store_or_503()
    if error:
        return error
    ok, message = podcast_lib.test_gemini_free_key(
        _podcast_free_key(store))
    return jsonify({"success": True, "ok": ok, "message": message})


@app.route("/api/podcasts/paid-key", methods=["PUT"])
def api_podcasts_paid_key_save():
    """FP183: Richie pastes his paid-tier Gemini key over HTTPS
    (PIN session). Stored encrypted; only set/last4 returned.
    Used only as fallback: free key first, paid on ultimate free
    failure or episodes over 2 hours, £5/month estimated cap."""
    store, error = _podcast_store_or_503()
    if error:
        return error
    key = str((request.json or {}).get("key") or "").strip()
    if not key:
        return jsonify({"success": False,
                        "error": "Paste the key first."}), 400
    if len(key) < 20 or len(key) > 300 or any(
            c.isspace() for c in key):
        return jsonify({"success": False,
                        "error": "That does not look like a whole "
                                 "API key — copy it again from "
                                 "AI Studio and paste it here."}), 400
    try:
        status = store.save_paid_key(key)
    except Exception:
        return _podcast_unavailable()
    return jsonify({"success": True, "paid_key_set": True,
                    "paid_key_last4": status["last4"],
                    "paid_transcription_ready": True})


@app.route("/api/podcasts/paid-key", methods=["DELETE"])
def api_podcasts_paid_key_clear():
    store, error = _podcast_store_or_503()
    if error:
        return error
    try:
        store.clear_paid_key()
    except Exception:
        return _podcast_unavailable()
    return jsonify({"success": True, "paid_key_set": False,
                    "paid_key_last4": "",
                    "paid_transcription_ready": False})


@app.route("/api/podcasts/paid-key/test", methods=["POST"])
def api_podcasts_paid_key_test():
    store, error = _podcast_store_or_503()
    if error:
        return error
    ok, message = podcast_lib.test_gemini_paid_key(
        _podcast_paid_key(store))
    return jsonify({"success": True, "ok": ok, "message": message})


_startup()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)

