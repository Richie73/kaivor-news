"""FP170 pack helpers (pure logic, unit-tested).

Pack 3: system-health aggregation. The route in main.py gathers
raw facts from the real stores/proxies (brief quality FP169, gig
prices, Hardcover shelves, push/alerts, shopping watchlist) and
this module turns them into one green/amber verdict with honest
per-check detail. Nothing is invented: a source that cannot be
read, or has no timestamp, reports "unknown" — never a made-up
freshness. SerpApi credits have no source inside Kaivor (the key
is held by Muse, FP169), so the Amazon check says so plainly.

Pack 4: selling-tracker cleaning/summary. Storage lives in
fp170_store.py (Supabase, RLS on, no policies, create-on-first-use
like FP162/FP163).
"""
from __future__ import annotations

import math
from datetime import datetime, timezone

# Freshness windows. Brief lands ~06:00 daily; gig sync and the
# Amazon auto-check run daily; Hardcover shelves sync every few
# minutes, so a day-old shelf sync is already stale.
BRIEF_MAX_AGE_HOURS = 36
GIG_MAX_AGE_HOURS = 48
READING_MAX_AGE_HOURS = 24
AMAZON_MAX_AGE_HOURS = 48


def parse_ts(value):
    """Parse an ISO timestamp, or the naive 'YYYY-MM-DD HH:MM:SS'
    strings the shopping/Hardcover stores return (treated as UTC,
    matching the Cloud Run server clock). None when unusable."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(
                str(value).strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _age_hours(value, now):
    parsed = parse_ts(value)
    if parsed is None:
        return None
    return (now - parsed).total_seconds() / 3600.0


def _check(key, label, state, detail, at=None):
    parsed = parse_ts(at)
    return {
        "key": key,
        "label": label,
        "state": state,  # "ok" | "warn" | "unknown"
        "detail": detail,
        "at": parsed.isoformat() if parsed is not None else None,
    }


def _brief_check(brief, now):
    if not isinstance(brief, dict):
        return _check("brief", "Morning brief", "unknown",
                      "Brief quality unavailable — the brief "
                      "service did not answer.")
    count = brief.get("count") or 0
    if not count:
        return _check("brief", "Morning brief", "unknown",
                      "No saved briefs found yet.")
    latest_at = brief.get("latest_at")
    age = _age_hours(latest_at, now)
    warnings = brief.get("latest_warnings") or []
    base = ("Last brief: {} of {} clean over the last {}."
            .format(brief.get("clean", 0), count, count))
    if warnings:
        return _check("brief", "Morning brief", "warn",
                      base + " Latest carries warnings: "
                      + "; ".join(str(w) for w in warnings) + ".",
                      latest_at)
    if age is None:
        return _check("brief", "Morning brief", "unknown",
                      base + " Latest brief time unknown.", latest_at)
    if age > BRIEF_MAX_AGE_HOURS:
        return _check("brief", "Morning brief", "warn",
                      base + " Latest brief is over {} hours old — "
                      "today's may not have landed."
                      .format(BRIEF_MAX_AGE_HOURS), latest_at)
    return _check("brief", "Morning brief", "ok",
                  base + " Latest is clean.", latest_at)


def _gigs_check(gigs, now):
    if not isinstance(gigs, dict):
        return _check("gigs", "Gig sync", "unknown",
                      "Gig sync state unavailable.")
    synced = gigs.get("synced_count") or 0
    priced = gigs.get("priced_count") or 0
    last_synced = gigs.get("last_synced_at")
    prices_at = gigs.get("prices_checked_at")
    if not synced:
        return _check("gigs", "Gig sync", "unknown",
                      "No synced gigs yet — freshness unknown.")
    age = _age_hours(last_synced, now)
    if age is None:
        return _check("gigs", "Gig sync", "unknown",
                      "{} synced gig(s); last sync time unknown."
                      .format(synced), last_synced)
    if age > GIG_MAX_AGE_HOURS:
        return _check("gigs", "Gig sync", "warn",
                      "{} synced gig(s), but the last sync is over "
                      "{} hours old.".format(synced, GIG_MAX_AGE_HOURS),
                      last_synced)
    if not priced or not prices_at:
        return _check("gigs", "Gig sync", "warn",
                      "{} synced gig(s); ticket prices not checked "
                      "yet.".format(synced), last_synced)
    price_age = _age_hours(prices_at, now)
    if price_age is None or price_age > GIG_MAX_AGE_HOURS:
        return _check("gigs", "Gig sync", "warn",
                      "{} synced gig(s), {} priced; prices last "
                      "checked over {} hours ago."
                      .format(synced, priced, GIG_MAX_AGE_HOURS),
                      prices_at)
    return _check("gigs", "Gig sync", "ok",
                  "{} synced gig(s), {} with prices checked."
                  .format(synced, priced), prices_at)


def _reading_check(reading, now):
    if not isinstance(reading, dict):
        return _check("reading", "Reading sync", "unknown",
                      "Reading sync state unavailable.")
    synced_at = reading.get("synced_at")
    total = reading.get("total_books")
    pending = reading.get("pending") or 0
    if not synced_at:
        return _check("reading", "Reading sync", "unknown",
                      "Hardcover shelves have not synced yet — "
                      "freshness unknown.")
    age = _age_hours(synced_at, now)
    books = ("{} book(s) on shelves".format(total)
             if isinstance(total, int) else "Shelves synced")
    extra = (" · {} add(s) queued".format(pending)) if pending else ""
    if age is None:
        return _check("reading", "Reading sync", "unknown",
                      books + "; sync time unknown." + extra, synced_at)
    if age > READING_MAX_AGE_HOURS:
        return _check("reading", "Reading sync", "warn",
                      books + ", but the last Hardcover sync is over "
                      "{} hours old.".format(READING_MAX_AGE_HOURS)
                      + extra, synced_at)
    return _check("reading", "Reading sync", "ok",
                  books + "." + extra, synced_at)


def _alerts_check(alerts, now):
    if not isinstance(alerts, dict) or alerts.get("unavailable"):
        return _check("alerts", "Alerts", "unknown",
                      "Alert centre state unavailable.")
    subscriptions = alerts.get("subscriptions")
    count = alerts.get("alert_count")
    last_at = alerts.get("last_alert_at")
    last_type = alerts.get("last_alert_type")
    if not alerts.get("configured"):
        return _check("alerts", "Alerts", "warn",
                      "Push is not configured on the server; the "
                      "alert centre still records alerts.", last_at)
    if not subscriptions:
        return _check("alerts", "Alerts", "warn",
                      "No phone is subscribed to push yet — alerts "
                      "are recorded but nothing buzzes. Enable "
                      "notifications in Settings.", last_at)
    detail = "{} phone subscription(s)".format(subscriptions)
    if isinstance(count, int):
        detail += " · {} recent alert(s)".format(count)
    if last_at:
        detail += " · last alert{}".format(
            " ({})".format(last_type) if last_type else "")
    else:
        detail += " · no alerts recorded yet"
    return _check("alerts", "Alerts", "ok", detail + ".", last_at)


def _amazon_check(amazon, now):
    credits_note = ("SerpApi credits are not visible in Kaivor "
                    "(the key is held by Muse).")
    if not isinstance(amazon, dict):
        return _check("amazon", "Amazon tracker", "unknown",
                      "Amazon tracker state unavailable. "
                      + credits_note)
    tracked = amazon.get("tracked") or 0
    last_checked = amazon.get("last_checked_at")
    if not tracked:
        return _check("amazon", "Amazon tracker", "ok",
                      "No Amazon items tracked yet — add an Amazon "
                      "link to the watchlist to start auto-checks. "
                      + credits_note)
    age = _age_hours(last_checked, now)
    if age is None:
        return _check("amazon", "Amazon tracker", "warn",
                      "{} Amazon item(s) tracked, none checked yet. "
                      .format(tracked) + credits_note, last_checked)
    if age > AMAZON_MAX_AGE_HOURS:
        return _check("amazon", "Amazon tracker", "warn",
                      "{} Amazon item(s) tracked; last auto-check "
                      "is over {} hours old. "
                      .format(tracked, AMAZON_MAX_AGE_HOURS)
                      + credits_note, last_checked)
    return _check("amazon", "Amazon tracker", "ok",
                  "{} Amazon item(s) tracked and auto-checked. "
                  .format(tracked) + credits_note, last_checked)


def build_system_health(parts, now=None) -> dict:
    """One green/amber verdict from raw per-source facts.

    ``parts`` values are dicts gathered by the route, or None when
    that source could not be read. The notifications row is added
    client-side (permission + subscription live on the phone); the
    server facts for it ride along under ``notifications``.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    parts = parts if isinstance(parts, dict) else {}
    checks = [
        _brief_check(parts.get("brief"), now),
        _gigs_check(parts.get("gigs"), now),
        _reading_check(parts.get("reading"), now),
        _alerts_check(parts.get("alerts"), now),
        _amazon_check(parts.get("amazon"), now),
    ]
    attention = [c["label"] for c in checks if c["state"] != "ok"]
    alerts = parts.get("alerts") if isinstance(
        parts.get("alerts"), dict) else {}
    return {
        "overall": "green" if not attention else "amber",
        "attention": attention,
        "checks": checks,
        "notifications": {
            "vapid_configured": bool(alerts.get("configured")),
            "subscriptions": alerts.get("subscriptions"),
        },
        "generated_at": now.isoformat(),
    }


# ------------------------------------------------------------------
# Pack 4: selling tracker cleaning + summary (pure)
# ------------------------------------------------------------------

SELLING_PLATFORMS = ("ebay", "vinted", "other")
SELLING_STATUSES = ("not listed", "listed", "offer", "sold")
SELLING_FIELDS = ("item", "platform", "list_price", "floor_price",
                  "expected_price", "postage", "status",
                  "listing_title", "listing_text", "notes")


def _trim(value, cap):
    if value is None:
        return ""
    return str(value).strip()[:cap]


def _money(value):
    """None, or a non-negative amount rounded to 2dp."""
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        amount = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(amount) or amount < 0 or amount > 999999.99:
        return None
    return round(amount, 2)


def clean_selling_item(data) -> dict:
    data = data if isinstance(data, dict) else {}
    platform = _trim(data.get("platform"), 20).lower()
    if platform not in SELLING_PLATFORMS:
        platform = "other"
    status = _trim(data.get("status"), 20).lower()
    if status not in SELLING_STATUSES:
        status = "not listed"
    return {
        "item": _trim(data.get("item"), 300),
        "platform": platform,
        "list_price": _money(data.get("list_price")),
        "floor_price": _money(data.get("floor_price")),
        "expected_price": _money(data.get("expected_price")),
        "postage": _money(data.get("postage")),
        "status": status,
        "listing_title": _trim(data.get("listing_title"), 300),
        "listing_text": _trim(data.get("listing_text"), 8000),
        "notes": _trim(data.get("notes"), 2000),
    }


def selling_summary(items) -> dict:
    """Counts + money at a glance. Expected total counts unsold
    items only, preferring the expected price and falling back to
    the list price; items with neither contribute nothing."""
    items = [i for i in (items or []) if isinstance(i, dict)]
    by_status = {status: 0 for status in SELLING_STATUSES}
    expected_total = 0.0
    listed_value = 0.0
    for item in items:
        status = item.get("status")
        if status in by_status:
            by_status[status] += 1
        if status != "sold":
            value = item.get("expected_price")
            if value is None:
                value = item.get("list_price")
            if isinstance(value, (int, float)):
                expected_total += float(value)
        if status in ("listed", "offer") and isinstance(
                item.get("list_price"), (int, float)):
            listed_value += float(item["list_price"])
    return {
        "count": len(items),
        "by_status": by_status,
        "expected_total": round(expected_total, 2),
        "listed_value": round(listed_value, 2),
    }
