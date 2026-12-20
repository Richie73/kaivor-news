"""FP169 pack helpers (pure logic, unit-tested).

Pack 1: Amazon price sync validation (Muse runs SerpApi on its side
and posts results here; the SerpApi key never enters Kaivor).
Pack 2: brief-quality analysis over assistant /briefs payloads.
Pack 3: gig price-change detection for the alert centre.
Pack 4: defensive normalisation of the assistant Hands status.
Pack 5: Christmas tile date gate (visible through 26 Dec 2026,
auto-expires 27 Dec 2026).
"""
from __future__ import annotations

import re
from datetime import date, datetime, timezone
from urllib.parse import urlparse

_ASIN_RE = re.compile(r"\b([A-Z0-9]{10})\b")
_ASIN_PATH_RE = re.compile(
    r"/(?:dp|gp/product|gp/aw/d|product|exec/obidos/ASIN)/([A-Z0-9]{10})(?:[/?#]|$)",
    re.IGNORECASE,
)


def extract_asin(url):
    """ASIN from an Amazon product URL, or None (search links etc.)."""
    text = str(url or "")
    match = _ASIN_PATH_RE.search(text)
    if match:
        return match.group(1).upper()
    # ?asin=XXXXXXXXXX form
    match = re.search(r"[?&]asin=([A-Z0-9]{10})(?:&|$)", text, re.IGNORECASE)
    if match:
        return match.group(1).upper()
    return None


def is_amazon_item(item) -> bool:
    store = str((item or {}).get("store") or "").lower()
    host = urlparse(str((item or {}).get("url") or "")).netloc.lower()
    return "amazon" in store or "amazon." in host or host.startswith("amzn.")


def _parse_checked_at(value, now=None):
    """Parse an ISO checked_at; None when unusable or implausible."""
    now = now or datetime.now(timezone.utc)
    if value is None or value == "":
        return now
    try:
        parsed = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    # A check from the future (beyond clock skew) or over a year old
    # is a bad payload, not a price: never let it overwrite.
    if (parsed - now).total_seconds() > 86400:
        return None
    if (now - parsed).total_seconds() > 366 * 86400:
        return None
    return parsed


def validate_amazon_sync(data, now=None):
    """Split a sync payload into (accepted, rejected) result dicts.

    Accepted entries carry item_id (or None), asin, price, currency,
    checked_at (datetime) and source. Anything failed, malformed,
    non-GBP or implausibly dated is rejected with a reason and must
    never overwrite a stored price.
    """
    if isinstance(data, dict):
        raw_list = data.get("results")
        if raw_list is None:
            raw_list = data.get("items")
        if raw_list is None and ("price" in data or "asin" in data):
            raw_list = [data]
    elif isinstance(data, list):
        raw_list = data
    else:
        raw_list = None
    if not isinstance(raw_list, list):
        raise ValueError("Sync payload must carry a results list.")
    accepted, rejected = [], []
    for raw in raw_list[:50]:
        if not isinstance(raw, dict):
            rejected.append({"reason": "not_an_object"})
            continue
        status = str(raw.get("status") or "ok").strip().lower()
        if status not in ("ok", "success", "found"):
            rejected.append({"item_id": raw.get("item_id") or raw.get("id"),
                             "asin": raw.get("asin"),
                             "reason": f"status_{status or 'unknown'}"})
            continue
        try:
            price = float(raw.get("price"))
        except (TypeError, ValueError):
            price = None
        if price is None or price <= 0 or price > 999999.99:
            rejected.append({"item_id": raw.get("item_id") or raw.get("id"),
                             "asin": raw.get("asin"), "reason": "bad_price"})
            continue
        currency = str(raw.get("currency") or "GBP").strip().upper()
        if currency not in ("GBP", "£"):
            rejected.append({"item_id": raw.get("item_id") or raw.get("id"),
                             "asin": raw.get("asin"),
                             "reason": f"currency_{currency}"})
            continue
        checked_at = _parse_checked_at(raw.get("checked_at"), now=now)
        if checked_at is None:
            rejected.append({"item_id": raw.get("item_id") or raw.get("id"),
                             "asin": raw.get("asin"),
                             "reason": "bad_checked_at"})
            continue
        item_id = raw.get("item_id", raw.get("id"))
        try:
            item_id = int(item_id) if item_id is not None else None
        except (TypeError, ValueError):
            item_id = None
        asin = str(raw.get("asin") or "").strip().upper() or None
        if asin and not _ASIN_RE.fullmatch(asin):
            asin = None
        if item_id is None and not asin:
            rejected.append({"reason": "no_item_id_or_asin"})
            continue
        accepted.append({
            "item_id": item_id,
            "asin": asin,
            "price": round(price, 2),
            "currency": "GBP",
            "checked_at": checked_at,
            "source": str(raw.get("source") or "serpapi-amazon").strip()[:60]
                      or "serpapi-amazon",
        })
    return accepted, rejected


_LINK_RE = re.compile(r"\[[^\]]*\]\((https?://[^)\s]+)\)")
_HEADING_RE = re.compile(r"^##\s+(.+?)\s*$", re.MULTILINE)
_WARNING_MARKERS = ("⚠", "warning", "could not be verified",
                    "unverified", "no source links", "links could not")


def analyse_brief(brief) -> dict:
    """Quality summary for one saved brief (links/sections/warnings)."""
    content = str((brief or {}).get("content_markdown") or "")
    links = _LINK_RE.findall(content)
    unique_links = list(dict.fromkeys(links))
    sections = [s.strip() for s in _HEADING_RE.findall(content)]
    warnings = []
    if not links:
        warnings.append("No source links")
    if len(links) != len(unique_links):
        warnings.append(f"{len(links) - len(unique_links)} duplicate link(s)")
    if any("vertexaisearch" in link for link in links):
        warnings.append("Expiring grounding links present")
    lowered = content.lower()
    if any(marker in lowered for marker in _WARNING_MARKERS):
        warnings.append("Brief carries a warning note")
    if len(sections) < 3:
        warnings.append(f"Only {len(sections)} section(s)")
    return {
        "id": (brief or {}).get("id"),
        "title": (brief or {}).get("title") or "Daily Brief",
        "created_at": (brief or {}).get("created_at"),
        "links": len(links),
        "unique_links": len(unique_links),
        "sections": sections,
        "section_count": len(sections),
        "warnings": warnings,
        "ok": not warnings,
    }


def brief_quality_summary(briefs) -> dict:
    rows = [analyse_brief(b) for b in (briefs or [])[:7]]
    return {
        "briefs": rows,
        "count": len(rows),
        "clean": sum(1 for r in rows if r["ok"]),
        "with_warnings": sum(1 for r in rows if not r["ok"]),
        "total_links": sum(r["unique_links"] for r in rows),
    }


def _gig_key(gig):
    return (str(gig.get("artist") or "").lower(),
            str(gig.get("event") or "").lower(),
            str(gig.get("date") or ""))


def gig_price_changes(previous, incoming) -> list:
    """price_min changes vs the previously stored list.

    Only a move between two real prices counts (first pricing and
    losing a price are not changes, so the first priced sync never
    spams alerts). Matched on artist+event+date, falling back to
    artist+date.
    """
    prev_by_key = {_gig_key(g): g for g in previous or []}
    prev_by_artist_date = {}
    for gig in previous or []:
        prev_by_artist_date.setdefault(
            (str(gig.get("artist") or "").lower(), str(gig.get("date") or "")),
            gig)
    changes = []
    for gig in incoming or []:
        old = prev_by_key.get(_gig_key(gig)) or prev_by_artist_date.get(
            (str(gig.get("artist") or "").lower(), str(gig.get("date") or "")))
        if not old:
            continue
        old_price, new_price = old.get("price_min"), gig.get("price_min")
        if old_price is None or new_price is None:
            continue
        old_price, new_price = float(old_price), float(new_price)
        if old_price == new_price:
            continue
        changes.append({
            "artist": gig.get("artist"), "event": gig.get("event"),
            "venue": gig.get("venue"), "date": gig.get("date"),
            "link": gig.get("link") or "",
            "old_price_min": old_price, "new_price_min": new_price,
            "direction": "drop" if new_price < old_price else "rise",
            "dedupe_key": "gig-price-{}-{}-{:.2f}-{:.2f}".format(
                re.sub(r"[^a-z0-9]+", "-", str(gig.get("artist") or "").lower()).strip("-"),
                gig.get("date"), old_price, new_price),
        })
    return changes


def _hands_log_entry(entry):
    """One sanitised Hands log entry (string or small dict)."""
    if isinstance(entry, str):
        return entry[:200]
    if isinstance(entry, dict):
        out = {}
        for key in ("at", "created_at", "time", "status", "action",
                    "summary", "message", "detail"):
            if entry.get(key) is not None:
                out[key] = str(entry[key])[:200]
        return out or None
    return None


def normalise_hands_status(payload) -> dict:
    """View of the assistant /hands/status contract.

    Contract: {success, enabled, configured, storage, last_task,
    log[]}. Legacy spellings (kill_switch/paused, nested "hands")
    are still accepted defensively, but only fields actually
    present are reported — unknown stays None, never invented.
    last_task is flattened to a display string for the Hub card.
    """
    data = payload if isinstance(payload, dict) else {}
    inner = data.get("hands") if isinstance(data.get("hands"), dict) else data
    enabled = None
    for key in ("enabled", "active", "running"):
        if isinstance(inner.get(key), bool):
            enabled = inner[key]
            break
    if enabled is None:
        for key in ("kill_switch", "kill_switch_on", "paused", "stopped"):
            if isinstance(inner.get(key), bool):
                enabled = not inner[key]
                break
    configured = inner.get("configured")
    if not isinstance(configured, bool):
        configured = None
    storage = inner.get("storage")
    if isinstance(storage, str):
        storage = storage[:80] or None
    elif isinstance(storage, dict):
        storage = {str(k)[:40]: str(v)[:80]
                   for k, v in list(storage.items())[:6]
                   if isinstance(v, (str, int, float, bool))}
        storage = storage or None
    elif not isinstance(storage, bool):
        storage = None
    last_task = inner.get("last_task") or inner.get("lastTask") or \
        inner.get("last_action") or inner.get("task")
    last_task_at = inner.get("last_task_at") or inner.get("updated_at") \
        or inner.get("last_seen_at")
    if isinstance(last_task, dict):
        last_task_at = last_task_at or last_task.get("at") or \
            last_task.get("created_at") or last_task.get("time")
        last_task = (last_task.get("summary") or last_task.get("title")
                     or last_task.get("description")
                     or last_task.get("action")
                     or last_task.get("status"))
    raw_log = inner.get("log")
    log = []
    if isinstance(raw_log, list):
        for entry in raw_log[:20]:
            cleaned = _hands_log_entry(entry)
            if cleaned is not None:
                log.append(cleaned)
    success = inner.get("success")
    return {
        "success": success if isinstance(success, bool) else True,
        "enabled": enabled,
        "configured": configured,
        "storage": storage,
        "status": str(inner.get("status") or inner.get("state") or "")[:80] or None,
        "last_task": str(last_task)[:200] if last_task else None,
        "last_task_at": last_task_at,
        "log": log,
    }


CHRISTMAS_2026 = date(2026, 12, 25)
CHRISTMAS_TILE_LAST_DAY = date(2026, 12, 26)


def christmas_tile_state(today=None):
    """Pack 5 date gate: visible through 26 Dec 2026 only."""
    today = today or date.today()
    if today > CHRISTMAS_TILE_LAST_DAY:
        return {"visible": False, "days_to_christmas": None}
    return {
        "visible": True,
        "days_to_christmas": max(0, (CHRISTMAS_2026 - today).days),
        "is_christmas_day": today == CHRISTMAS_2026,
        "is_boxing_day": today == CHRISTMAS_TILE_LAST_DAY,
    }
