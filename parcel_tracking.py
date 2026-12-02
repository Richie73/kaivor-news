"""Live parcel status via the 17TRACK Tracking API (v2).

Free tier: a new 17TRACK API account gets a one-time allocation of
200 tracking numbers; checking a registered number again is free.
Registering a number and then reading its tracking info gives the
carrier's latest scan, so one pair of calls per number per cache
window is enough. Results are cached in memory for 30 minutes.
Without an API key every call returns None and the Hub falls back
to the manual status stored on each parcel.
"""

import time

import requests

_API_BASE = "https://api.17track.net/track/v2"
_CACHE_TTL_SECONDS = 30 * 60
_CACHE = {}  # tracking_number -> (fetched_at, live dict or None)

_STATUS_LABELS = {
    "NotFound": "Not found yet",
    "InfoReceived": "Label created",
    "InTransit": "In transit",
    "Expired": "No updates — expired",
    "AvailableForPickup": "Ready to collect",
    "OutForDelivery": "Out for delivery",
    "DeliveryFailure": "Delivery failed",
    "Delivered": "Delivered",
    "Exception": "Exception — check tracking",
}


def _call(api_key, endpoint, numbers):
    try:
        response = requests.post(
            _API_BASE + endpoint,
            headers={"17token": api_key, "Content-Type": "application/json"},
            json=[{"number": number} for number in numbers],
            timeout=10,
        )
    except Exception:
        return None
    if response.status_code != 200:
        return None
    try:
        payload = response.json()
    except Exception:
        return None
    if payload.get("code") != 0:
        return None
    return payload.get("data") or []


def _parse(entry):
    track_info = (entry or {}).get("track_info") or {}
    latest_status = track_info.get("latest_status") or {}
    status = latest_status.get("status") or ""
    latest_event = track_info.get("latest_event") or {}
    description = latest_event.get("description") or ""
    event_time = latest_event.get("time_utc") or latest_event.get("time_raw") or ""
    label = _STATUS_LABELS.get(status, status or "Unknown")
    detail = label
    if description and description != label:
        detail = label + " — " + description
    return {"status": label, "detail": detail, "event_time": event_time}


def get_live_status(api_key, tracking_number):
    """Current live status for one tracking number, or None."""
    number = (tracking_number or "").strip()
    if not api_key or not number:
        return None
    now = time.time()
    cached = _CACHE.get(number)
    if cached and now - cached[0] < _CACHE_TTL_SECONDS:
        return cached[1]
    live = None
    # Registering is idempotent for an already-tracked number and
    # costs nothing extra; the read afterwards returns the scans.
    _call(api_key, "/register", [number])
    entries = _call(api_key, "/gettrackinfo", [number])
    if entries:
        live = _parse(entries[0])
    _CACHE[number] = (now, live)
    return live
