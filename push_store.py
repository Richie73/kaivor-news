"""
Kaivor Web Push + alert centre store (FP149).

Transport is deliberately dependency-free. requirements.txt has no
pywebpush/cryptography, so VAPID (RFC 8292) ES256 JWT signing is
implemented here in pure stdlib (P-256 arithmetic + hashlib). Pushes
are sent with NO payload: the service worker wakes, fetches the
latest alert from the PIN-gated /api/alerts route (same-origin, so
the session cookie rides along) and shows the notification. That
avoids RFC 8291 payload encryption entirely while keeping the
notification text private to Richie's unlocked session.

Keys come from the environment (Cloud Run secret env):
  KAIVOR_VAPID_PRIVATE_KEY  base64url 32-byte P-256 scalar
  KAIVOR_VAPID_PUBLIC_KEY   base64url 65-byte uncompressed point
  KAIVOR_VAPID_SUBJECT      mailto: or https: contact (optional)
The private key is never logged or returned by any route.

Storage is public.push_subscriptions + public.alerts in the same
Supabase database as Reading (KAIVOR_READING_DATABASE_URL), created
on first use with row-level security enabled and no policies,
matching every other KaivorDatabase table.
"""
from __future__ import annotations

from db_ensure import advisory_lock_sql, ensure_once

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from contextlib import contextmanager
from datetime import datetime, time as dtime
from typing import Iterator
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

LONDON = ZoneInfo("Europe/London")

ALERT_TYPES = ("price", "lfc", "parcel", "brief", "gig", "deals", "encore", "test")
# FP163: deal keyword alerts collect in the alert centre by
# default but only buzz if Richie turns "deals" on.
DEFAULT_PREFS = {name: name != "deals"
                 for name in ALERT_TYPES if name != "test"}
DEFAULT_QUIET_START = "21:30"
DEFAULT_QUIET_END = "05:00"
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")

# ------------------------------------------------------------------
# base64url helpers
# ------------------------------------------------------------------

def b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def b64url_decode(text: str) -> bytes:
    text = str(text or "").strip()
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


# ------------------------------------------------------------------
# P-256 arithmetic (pure stdlib) for VAPID ES256 signing
# ------------------------------------------------------------------

_P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
_A = _P - 3
_B = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B
_GX = 0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296
_GY = 0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5
_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
_G = (_GX, _GY)


def _inv(value: int, modulus: int) -> int:
    return pow(value % modulus, -1, modulus)


def _point_add(p1, p2):
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    x1, y1 = p1
    x2, y2 = p2
    if x1 == x2 and (y1 + y2) % _P == 0:
        return None
    if p1 == p2:
        slope = (3 * x1 * x1 + _A) * _inv(2 * y1, _P) % _P
    else:
        slope = (y2 - y1) * _inv(x2 - x1, _P) % _P
    x3 = (slope * slope - x1 - x2) % _P
    y3 = (slope * (x1 - x3) - y1) % _P
    return (x3, y3)


def _scalar_mult(scalar: int, point=_G):
    result = None
    addend = point
    k = scalar % _N
    while k:
        if k & 1:
            result = _point_add(result, addend)
        addend = _point_add(addend, addend)
        k >>= 1
    return result


def generate_vapid_keypair() -> tuple[str, str]:
    """(private_b64url, public_b64url) for a fresh P-256 keypair."""
    while True:
        private = secrets.randbelow(_N - 1) + 1
        point = _scalar_mult(private)
        if point is not None:
            break
    public_raw = b"\x04" + point[0].to_bytes(32, "big") + point[1].to_bytes(32, "big")
    return b64url_encode(private.to_bytes(32, "big")), b64url_encode(public_raw)


def public_from_private(private_b64url: str) -> str:
    private = int.from_bytes(b64url_decode(private_b64url), "big")
    point = _scalar_mult(private)
    if point is None:
        raise ValueError("Invalid VAPID private key.")
    raw = b"\x04" + point[0].to_bytes(32, "big") + point[1].to_bytes(32, "big")
    return b64url_encode(raw)


def _ecdsa_sign(private: int, digest: bytes) -> bytes:
    """ES256 signature as raw r||s (JOSE form), random k."""
    z = int.from_bytes(digest, "big")
    while True:
        k = secrets.randbelow(_N - 1) + 1
        point = _scalar_mult(k)
        if point is None:
            continue
        r = point[0] % _N
        if r == 0:
            continue
        s = (_inv(k, _N) * (z + r * private)) % _N
        if s == 0:
            continue
        return r.to_bytes(32, "big") + s.to_bytes(32, "big")


def vapid_jwt(endpoint: str, private_b64url: str, subject: str,
              now: int | None = None) -> str:
    """Signed VAPID JWT for one push endpoint origin (RFC 8292)."""
    parsed = urlparse(endpoint)
    audience = f"{parsed.scheme}://{parsed.netloc}"
    issued = int(now if now is not None else time.time())
    header = {"typ": "JWT", "alg": "ES256"}
    claims = {"aud": audience, "exp": issued + 12 * 3600, "sub": subject}
    signing_input = ".".join(
        b64url_encode(json.dumps(part, separators=(",", ":")).encode())
        for part in (header, claims)
    )
    private = int.from_bytes(b64url_decode(private_b64url), "big")
    signature = _ecdsa_sign(private, hashlib.sha256(signing_input.encode()).digest())
    return signing_input + "." + b64url_encode(signature)


def vapid_config() -> dict:
    private = os.environ.get("KAIVOR_VAPID_PRIVATE_KEY", "").strip()
    public = os.environ.get("KAIVOR_VAPID_PUBLIC_KEY", "").strip()
    if private and not public:
        try:
            public = public_from_private(private)
        except Exception:
            public = ""
    subject = os.environ.get("KAIVOR_VAPID_SUBJECT", "").strip() or \
        "https://kaivor-news-394400160142.europe-west2.run.app"
    return {"private": private, "public": public, "subject": subject,
            "configured": bool(private and public)}


def send_empty_push(endpoint: str, ttl: int = 3600) -> dict:
    """POST a payload-free push. Returns {ok, status} — never raises."""
    config = vapid_config()
    if not config["configured"]:
        return {"ok": False, "status": 0, "error": "vapid_not_configured"}
    try:
        import requests
        token = vapid_jwt(endpoint, config["private"], config["subject"])
        response = requests.post(
            endpoint,
            data=b"",
            headers={
                "Authorization": f"vapid t={token}, k={config['public']}",
                "TTL": str(max(0, int(ttl))),
                "Urgency": "normal",
                "Content-Length": "0",
            },
            timeout=15,
        )
        return {"ok": response.status_code in (200, 201, 202),
                "status": response.status_code,
                "gone": response.status_code in (404, 410)}
    except Exception as exc:  # network, signing, anything — report, don't raise
        return {"ok": False, "status": 0, "error": type(exc).__name__}


# ------------------------------------------------------------------
# Validation + quiet hours (pure, unit-tested)
# ------------------------------------------------------------------

def validate_subscription(data) -> dict:
    if not isinstance(data, dict):
        raise ValueError("Subscription must be an object.")
    sub = data.get("subscription") if isinstance(data.get("subscription"), dict) else data
    endpoint = str(sub.get("endpoint") or "").strip()
    parsed = urlparse(endpoint)
    if parsed.scheme != "https" or not parsed.netloc or len(endpoint) > 2000:
        raise ValueError("A valid https push endpoint is required.")
    keys = sub.get("keys") if isinstance(sub.get("keys"), dict) else {}
    p256dh = str(keys.get("p256dh") or "").strip()[:200]
    auth = str(keys.get("auth") or "").strip()[:100]
    prefs_in = data.get("prefs") if isinstance(data.get("prefs"), dict) else {}
    prefs = {name: bool(prefs_in.get(name, DEFAULT_PREFS[name]))
             for name in DEFAULT_PREFS}
    quiet_start = str(data.get("quiet_start") or DEFAULT_QUIET_START).strip()
    quiet_end = str(data.get("quiet_end") or DEFAULT_QUIET_END).strip()
    if not _TIME_RE.match(quiet_start) or not _TIME_RE.match(quiet_end):
        raise ValueError("Quiet hours must be HH:MM.")
    return {
        "endpoint": endpoint, "p256dh": p256dh, "auth": auth,
        "prefs": prefs, "quiet_start": quiet_start, "quiet_end": quiet_end,
    }


def _parse_hhmm(text: str) -> dtime:
    hour, minute = str(text).split(":")
    return dtime(int(hour), int(minute))


def in_quiet_hours(now: datetime, quiet_start: str, quiet_end: str) -> bool:
    """True when London wall-clock `now` sits inside the quiet window.

    Windows may wrap midnight (21:30-05:00). Equal start/end means
    quiet hours are effectively off.
    """
    start = _parse_hhmm(quiet_start)
    end = _parse_hhmm(quiet_end)
    if start == end:
        return False
    current = now.astimezone(LONDON).time()
    if start < end:
        return start <= current < end
    return current >= start or current < end


def subscription_wants(sub: dict, alert_type: str, now: datetime,
                       bypass_quiet: bool = False) -> bool:
    if alert_type != "test":
        prefs = sub.get("prefs") or {}
        if not prefs.get(alert_type, alert_type != "deals"):
            return False
    if not bypass_quiet and in_quiet_hours(
            now, sub.get("quiet_start") or DEFAULT_QUIET_START,
            sub.get("quiet_end") or DEFAULT_QUIET_END):
        return False
    return True


# ------------------------------------------------------------------
# Postgres store
# ------------------------------------------------------------------

class PostgresPushStore:
    def __init__(self, database_url: str):
        if not database_url:
            raise ValueError("KAIVOR_READING_DATABASE_URL is required.")
        if not database_url.startswith(("postgresql://", "postgres://")):
            raise ValueError("Push database URL must use postgresql://.")
        if "sslmode=" not in database_url.lower():
            separator = "&" if "?" in database_url else "?"
            database_url = database_url + separator + "sslmode=require"
        self.database_url = database_url

    @contextmanager
    def _connection(self) -> Iterator[object]:
        try:
            import psycopg
        except ImportError as exc:
            raise RuntimeError(
                "PostgreSQL push storage requires psycopg. "
                "Install requirements-postgres.txt."
            ) from exc
        conn = psycopg.connect(
            self.database_url, connect_timeout=10, prepare_threshold=None)
        try:
            with conn.transaction():
                yield conn
        finally:
            conn.close()

    def ensure_tables(self):
        # FP180: DDL once per process, not per request (deadlock fix).
        return ensure_once(
            ("push_store-ensure_tables", getattr(self, "database_url", "")),
            self._ensure_tables_once)

    def _ensure_tables_once(self):
        with self._connection() as conn:
            conn.execute(advisory_lock_sql("push_store"))  # FP180
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS public.push_subscriptions (
                    endpoint TEXT PRIMARY KEY,
                    p256dh TEXT NOT NULL DEFAULT '',
                    auth TEXT NOT NULL DEFAULT '',
                    prefs JSONB NOT NULL DEFAULT '{}'::jsonb,
                    quiet_start TEXT NOT NULL DEFAULT '21:30',
                    quiet_end TEXT NOT NULL DEFAULT '05:00',
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )
                """
            )
            conn.execute(
                "ALTER TABLE public.push_subscriptions ENABLE ROW LEVEL SECURITY")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS public.alerts (
                    id BIGSERIAL PRIMARY KEY,
                    type TEXT NOT NULL,
                    title TEXT NOT NULL,
                    body TEXT NOT NULL DEFAULT '',
                    url TEXT NOT NULL DEFAULT '/',
                    dedupe_key TEXT UNIQUE,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )
                """
            )
            conn.execute("ALTER TABLE public.alerts ENABLE ROW LEVEL SECURITY")

    def upsert_subscription(self, sub: dict) -> None:
        self.ensure_tables()
        with self._connection() as conn:
            conn.execute(
                """
                INSERT INTO public.push_subscriptions
                    (endpoint, p256dh, auth, prefs, quiet_start, quiet_end)
                VALUES (%s, %s, %s, %s::jsonb, %s, %s)
                ON CONFLICT (endpoint) DO UPDATE SET
                    p256dh = EXCLUDED.p256dh, auth = EXCLUDED.auth,
                    prefs = EXCLUDED.prefs,
                    quiet_start = EXCLUDED.quiet_start,
                    quiet_end = EXCLUDED.quiet_end,
                    updated_at = now()
                """,
                (sub["endpoint"], sub["p256dh"], sub["auth"],
                 json.dumps(sub["prefs"]), sub["quiet_start"], sub["quiet_end"]),
            )

    def remove_subscription(self, endpoint: str) -> bool:
        self.ensure_tables()
        with self._connection() as conn:
            cursor = conn.execute(
                "DELETE FROM public.push_subscriptions WHERE endpoint = %s",
                (endpoint,))
            return cursor.rowcount > 0

    def list_subscriptions(self) -> list[dict]:
        self.ensure_tables()
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT endpoint, p256dh, auth, prefs, quiet_start, quiet_end "
                "FROM public.push_subscriptions").fetchall()
        return [
            {"endpoint": r[0], "p256dh": r[1], "auth": r[2],
             "prefs": r[3] if isinstance(r[3], dict) else {},
             "quiet_start": r[4], "quiet_end": r[5]}
            for r in rows
        ]

    def add_alert(self, alert_type: str, title: str, body: str = "",
                  url: str = "/", dedupe_key: str | None = None) -> dict | None:
        """Insert an alert; returns it, or None when deduped away."""
        self.ensure_tables()
        with self._connection() as conn:
            row = conn.execute(
                """
                INSERT INTO public.alerts (type, title, body, url, dedupe_key)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (dedupe_key) DO NOTHING
                RETURNING id, type, title, body, url, created_at
                """,
                (alert_type, title[:200], body[:500], url[:500], dedupe_key),
            ).fetchone()
        if row is None:
            return None
        return _alert_row(row)

    def list_alerts(self, limit: int = 30) -> list[dict]:
        self.ensure_tables()
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT id, type, title, body, url, created_at FROM public.alerts "
                "ORDER BY created_at DESC, id DESC LIMIT %s",
                (max(1, min(int(limit), 100)),)).fetchall()
        return [_alert_row(r) for r in rows]


def _alert_row(row) -> dict:
    created = row[5]
    return {
        "id": row[0], "type": row[1], "title": row[2], "body": row[3],
        "url": row[4],
        "created_at": created.isoformat() if hasattr(created, "isoformat") else created,
    }


def push_store_or_none():
    database_url = os.environ.get("KAIVOR_READING_DATABASE_URL", "").strip()
    if not database_url:
        return None
    return PostgresPushStore(database_url)


def record_and_dispatch(alert_type: str, title: str, body: str = "",
                        url: str = "/", dedupe_key: str | None = None,
                        bypass_quiet: bool = False,
                        now: datetime | None = None) -> dict:
    """Record an alert and push it to opted-in subscriptions.

    Best-effort by design: alerting must never break the caller
    (price check, parcel sync). Returns a small status dict.
    """
    result = {"recorded": False, "sent": 0, "skipped": 0, "error": None}
    try:
        store = push_store_or_none()
        if store is None:
            result["error"] = "push_not_configured"
            return result
        alert = store.add_alert(alert_type, title, body, url, dedupe_key)
        if alert is None:
            result["error"] = "duplicate"
            return result
        result["recorded"] = True
        result["alert"] = alert
        moment = now or datetime.now(LONDON)
        for sub in store.list_subscriptions():
            if not subscription_wants(sub, alert_type, moment, bypass_quiet):
                result["skipped"] += 1
                continue
            outcome = send_empty_push(sub["endpoint"])
            if outcome.get("ok"):
                result["sent"] += 1
            elif outcome.get("gone"):
                try:
                    store.remove_subscription(sub["endpoint"])
                except Exception:
                    pass
                result["skipped"] += 1
            else:
                result["skipped"] += 1
    except Exception as exc:
        result["error"] = type(exc).__name__
    return result


def notification_health(subscriptions, vapid_configured: bool,
                        now: datetime | None = None) -> dict:
    """FP234: honest notifications health summary. Pure.

    Counts and settings only — endpoints/keys never leave the store.
    Quiet hours / prefs come from the first subscription; with none,
    the defaults are reported as not-yet-enabled, not as live state.
    """
    subs = list(subscriptions or [])
    moment = now or datetime.now(LONDON)
    first = subs[0] if subs else {}
    quiet_start = first.get("quiet_start") or DEFAULT_QUIET_START
    quiet_end = first.get("quiet_end") or DEFAULT_QUIET_END
    prefs = {name: bool((first.get("prefs") or {}).get(name, DEFAULT_PREFS[name]))
             for name in DEFAULT_PREFS}
    return {
        "vapid_configured": bool(vapid_configured),
        "subscriptions": len(subs),
        "enabled": bool(subs),
        "quiet_start": quiet_start,
        "quiet_end": quiet_end,
        "in_quiet_hours": in_quiet_hours(moment, quiet_start, quiet_end),
        "prefs": prefs,
        "types_on": sorted(name for name, on in prefs.items() if on),
        "types_off": sorted(name for name, on in prefs.items() if not on),
    }


def _self_check() -> bool:
    """Verify sign/verify round-trip locally (used by tests)."""
    private_b64, public_b64 = generate_vapid_keypair()
    assert public_from_private(private_b64) == public_b64
    token = vapid_jwt("https://push.example.com/send/abc", private_b64,
                      "mailto:test@example.com", now=1700000000)
    head, claims, sig = token.split(".")
    private = int.from_bytes(b64url_decode(private_b64), "big")
    digest = hashlib.sha256(f"{head}.{claims}".encode()).digest()
    raw = b64url_decode(sig)
    r, s = int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")
    z = int.from_bytes(digest, "big")
    w = _inv(s, _N)
    point = _point_add(_scalar_mult(z * w % _N),
                       _scalar_mult(r * w % _N, _scalar_mult(private)))
    return point is not None and point[0] % _N == r


if __name__ == "__main__":
    print("vapid self-check:", _self_check())
