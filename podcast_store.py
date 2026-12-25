"""FP182 Encore Podcasts store.

Create-on-first-use Supabase tables, RLS on, no policies (the
investing/cis pattern). Schema DDL runs once per process under
the FP180 advisory lock. Episode state, queue, bookmarks and
ad-processing results are Richie's personal data; every route
that touches them is PIN-gated in main.py.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
from contextlib import contextmanager
from typing import Iterator

from db_ensure import advisory_lock_sql, ensure_once, with_deadlock_retry

DEFAULT_SETTINGS = {
    "skip_ads": True,
    "skip_self_promo": True,
    "skip_intro_outro": False,
    "speed": 1.0,
    "auto_process": True,
}
PROCESS_STATUSES = (
    "queued", "transcribing", "detecting", "ready", "failed",
    "needs_free_key", "no_transcript",
)


def clean_settings(data):
    data = data or {}
    out = dict(DEFAULT_SETTINGS)
    for key in ("skip_ads", "skip_self_promo", "skip_intro_outro",
                "auto_process"):
        if key in data:
            out[key] = bool(data[key])
    try:
        speed = float(data.get("speed", out["speed"]))
    except (TypeError, ValueError):
        speed = out["speed"]
    out["speed"] = max(0.5, min(3.0, round(speed, 2)))
    return out


def _json(value, fallback):
    if value is None:
        return fallback
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return fallback


# ---- free-key secret (FP182c) -------------------------------------
# Richie pastes his free-tier Gemini key in Encore Podcasts; it is
# stored encrypted (HMAC keystream + encrypt-then-MAC, key derived
# from KAIVOR_SESSION_SECRET) in an RLS-on no-policy table, never
# returned to the client (only set/not-set + last 4), never logged.
def _secret_cipher_key():
    seed = (os.environ.get("KAIVOR_SESSION_SECRET") or "").strip()
    if not seed:
        return None
    return hashlib.sha256(
        ("kaivor-podcast-free-key|" + seed).encode()).digest()


def encrypt_secret(plain):
    key = _secret_cipher_key()
    if key is None:
        raise RuntimeError("Secret storage is not configured.")
    nonce = os.urandom(16)
    data = plain.encode()
    stream = b""
    counter = 0
    while len(stream) < len(data):
        stream += hmac.new(key, nonce + counter.to_bytes(4, "big"),
                           hashlib.sha256).digest()
        counter += 1
    cipher = bytes(a ^ b for a, b in zip(data, stream))
    tag = hmac.new(key, b"tag|" + nonce + cipher,
                   hashlib.sha256).digest()
    return base64.b64encode(nonce + tag + cipher).decode()


def decrypt_secret(blob):
    key = _secret_cipher_key()
    if key is None or not blob:
        return ""
    try:
        raw = base64.b64decode(blob)
        nonce, tag, cipher = raw[:16], raw[16:48], raw[48:]
        expect = hmac.new(key, b"tag|" + nonce + cipher,
                          hashlib.sha256).digest()
        if not hmac.compare_digest(tag, expect):
            return ""
        stream = b""
        counter = 0
        while len(stream) < len(cipher):
            stream += hmac.new(
                key, nonce + counter.to_bytes(4, "big"),
                hashlib.sha256).digest()
            counter += 1
        return bytes(a ^ b for a, b in zip(cipher, stream)).decode()
    except Exception:
        return ""



class PodcastStore:
    def __init__(self, database_url: str):
        if not database_url:
            raise ValueError("KAIVOR_READING_DATABASE_URL is required.")
        if not database_url.startswith(("postgresql://", "postgres://")):
            raise ValueError("Database URL must use postgresql://.")
        if "sslmode=" not in database_url.lower():
            database_url += ("&" if "?" in database_url else "?") \
                + "sslmode=require"
        self.database_url = database_url

    @contextmanager
    def _connection(self) -> Iterator[object]:
        import psycopg
        conn = psycopg.connect(self.database_url, connect_timeout=10,
                               prepare_threshold=None)
        try:
            with conn.transaction():
                yield conn
        finally:
            conn.close()

    def ensure_tables(self):
        return ensure_once(
            ("podcast_store-ensure_tables",
             getattr(self, "database_url", "")),
            self._ensure_tables_once)

    def _ensure_tables_once(self):
        with self._connection() as conn:
            conn.execute(advisory_lock_sql("podcast_store"))
            for ddl in (
                """CREATE TABLE IF NOT EXISTS
                   public.podcast_subscriptions (
                   id BIGSERIAL PRIMARY KEY,
                   feed_url TEXT NOT NULL UNIQUE,
                   title TEXT NOT NULL DEFAULT '',
                   author TEXT NOT NULL DEFAULT '',
                   artwork TEXT NOT NULL DEFAULT '',
                   folder TEXT NOT NULL DEFAULT '',
                   created_at TIMESTAMPTZ NOT NULL DEFAULT now())""",
                """CREATE TABLE IF NOT EXISTS
                   public.podcast_episode_state (
                   episode_key TEXT PRIMARY KEY,
                   payload JSONB NOT NULL DEFAULT '{}'::jsonb,
                   position_seconds DOUBLE PRECISION NOT NULL DEFAULT 0,
                   played BOOLEAN NOT NULL DEFAULT FALSE,
                   updated_at TIMESTAMPTZ NOT NULL DEFAULT now())""",
                """CREATE TABLE IF NOT EXISTS
                   public.podcast_queue (
                   id BIGSERIAL PRIMARY KEY,
                   episode_key TEXT NOT NULL UNIQUE,
                   payload JSONB NOT NULL DEFAULT '{}'::jsonb,
                   sort_order INT NOT NULL DEFAULT 0,
                   added_at TIMESTAMPTZ NOT NULL DEFAULT now())""",
                """CREATE TABLE IF NOT EXISTS
                   public.podcast_bookmarks (
                   id BIGSERIAL PRIMARY KEY,
                   episode_key TEXT NOT NULL,
                   payload JSONB NOT NULL DEFAULT '{}'::jsonb,
                   at_seconds DOUBLE PRECISION NOT NULL DEFAULT 0,
                   note TEXT NOT NULL DEFAULT '',
                   created_at TIMESTAMPTZ NOT NULL DEFAULT now())""",
                """CREATE TABLE IF NOT EXISTS
                   public.podcast_processing (
                   episode_key TEXT PRIMARY KEY,
                   payload JSONB NOT NULL DEFAULT '{}'::jsonb,
                   status TEXT NOT NULL DEFAULT 'queued',
                   source TEXT NOT NULL DEFAULT '',
                   transcript JSONB NOT NULL DEFAULT '[]'::jsonb,
                   spans JSONB NOT NULL DEFAULT '[]'::jsonb,
                   summary TEXT NOT NULL DEFAULT '',
                   error TEXT NOT NULL DEFAULT '',
                   updated_at TIMESTAMPTZ NOT NULL DEFAULT now())""",
                """CREATE TABLE IF NOT EXISTS
                   public.podcast_secrets (
                   id INT PRIMARY KEY,
                   gemini_free_key_enc TEXT NOT NULL DEFAULT '',
                   gemini_free_key_last4 TEXT NOT NULL DEFAULT '',
                   updated_at TIMESTAMPTZ NOT NULL DEFAULT now())""",
                """CREATE TABLE IF NOT EXISTS
                   public.podcast_settings (
                   id INT PRIMARY KEY,
                   payload JSONB NOT NULL DEFAULT '{}'::jsonb,
                   updated_at TIMESTAMPTZ NOT NULL DEFAULT now())""",
            ):
                conn.execute(ddl)
            # FP182e: per-show feed health + latest episode, so a
            # dead feed is an honest card state, not a toast, and
            # cards can show artwork/latest without a fetch.
            for col, ddl_type in (
                    ("latest_episode_at", "TEXT NOT NULL DEFAULT ''"),
                    ("latest_episode_title", "TEXT NOT NULL DEFAULT ''"),
                    ("feed_status", "TEXT NOT NULL DEFAULT ''"),
                    ("feed_checked_at", "TEXT NOT NULL DEFAULT ''"),
                    ("feed_error", "TEXT NOT NULL DEFAULT ''")):
                conn.execute(
                    "ALTER TABLE public.podcast_subscriptions "
                    f"ADD COLUMN IF NOT EXISTS {col} {ddl_type}")
            for table in ("podcast_subscriptions",
                          "podcast_episode_state", "podcast_queue",
                          "podcast_bookmarks", "podcast_processing",
                          "podcast_settings", "podcast_secrets"):
                conn.execute(
                    f"ALTER TABLE public.{table} "
                    "ENABLE ROW LEVEL SECURITY")

    # subscriptions -------------------------------------------------
    def list_subscriptions(self):
        self.ensure_tables()
        def read():
            with self._connection() as conn:
                rows = conn.execute(
                    "SELECT id,feed_url,title,author,artwork,folder,"
                    "latest_episode_at,latest_episode_title,"
                    "feed_status,feed_checked_at,feed_error "
                    "FROM public.podcast_subscriptions "
                    "ORDER BY lower(title)").fetchall()
            return [{"id": r[0], "feed_url": r[1], "title": r[2],
                     "author": r[3], "artwork": r[4], "folder": r[5],
                     "latest_episode_at": r[6],
                     "latest_episode_title": r[7],
                     "feed_status": r[8], "feed_checked_at": r[9],
                     "feed_error": r[10]} for r in rows]
        return with_deadlock_retry(read)

    def add_subscription(self, data):
        self.ensure_tables()
        feed = str((data or {}).get("feed_url") or "").strip()[:2000]
        if not feed:
            return None
        with self._connection() as conn:
            row = conn.execute(
                "INSERT INTO public.podcast_subscriptions "
                "(feed_url,title,author,artwork,folder) "
                "VALUES (%s,%s,%s,%s,%s) "
                "ON CONFLICT (feed_url) DO UPDATE SET "
                "title=EXCLUDED.title, author=EXCLUDED.author, "
                "artwork=EXCLUDED.artwork RETURNING id",
                (feed,
                 str(data.get("title") or "")[:300],
                 str(data.get("author") or "")[:300],
                 str(data.get("artwork") or "")[:2000],
                 str(data.get("folder") or "")[:80])).fetchone()
        return row[0] if row else None

    def update_feed_meta(self, feed_url, show=None, episodes=None,
                         error=""):
        """FP182e: record a feed check outcome on the subscription.

        Success backfills artwork/author/latest episode (only
        filling, never blanking what is stored); failure records
        the plain reason + when, for the honest card state.
        """
        self.ensure_tables()
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc).isoformat()
        show = show or {}
        latest = (episodes or [{}])[0] if episodes else {}
        with self._connection() as conn:
            if error:
                conn.execute(
                    "UPDATE public.podcast_subscriptions SET "
                    "feed_status='unreachable', feed_checked_at=%s, "
                    "feed_error=%s WHERE feed_url=%s",
                    (now, str(error)[:300], feed_url))
            else:
                conn.execute(
                    "UPDATE public.podcast_subscriptions SET "
                    "title=CASE WHEN %s<>'' THEN %s ELSE title END, "
                    "author=CASE WHEN %s<>'' THEN %s ELSE author END, "
                    "artwork=CASE WHEN %s<>'' THEN %s ELSE artwork END, "
                    "latest_episode_at=%s, latest_episode_title=%s, "
                    "feed_status='ok', feed_checked_at=%s, "
                    "feed_error='' WHERE feed_url=%s",
                    (str(show.get("title") or "")[:300],
                     str(show.get("title") or "")[:300],
                     str(show.get("author") or "")[:300],
                     str(show.get("author") or "")[:300],
                     str(show.get("artwork") or "")[:2000],
                     str(show.get("artwork") or "")[:2000],
                     str(latest.get("published") or "")[:64],
                     str(latest.get("title") or "")[:300],
                     now, feed_url))
        return True

    def remove_subscription(self, sub_id):
        self.ensure_tables()
        with self._connection() as conn:
            cur = conn.execute(
                "DELETE FROM public.podcast_subscriptions WHERE id=%s",
                (sub_id,))
            return cur.rowcount > 0

    def set_folder(self, sub_id, folder):
        self.ensure_tables()
        with self._connection() as conn:
            cur = conn.execute(
                "UPDATE public.podcast_subscriptions SET folder=%s "
                "WHERE id=%s", (str(folder or "")[:80], sub_id))
            return cur.rowcount > 0

    # episode state / queue / bookmarks ----------------------------
    def save_episode_state(self, episode, position, played=None):
        self.ensure_tables()
        key = str((episode or {}).get("key") or "")
        if not key:
            return False
        try:
            pos = max(0.0, float(position or 0))
        except (TypeError, ValueError):
            pos = 0.0
        with self._connection() as conn:
            if played is None:
                conn.execute(
                    "INSERT INTO public.podcast_episode_state "
                    "(episode_key,payload,position_seconds) "
                    "VALUES (%s,%s::jsonb,%s) "
                    "ON CONFLICT (episode_key) DO UPDATE SET "
                    "payload=EXCLUDED.payload, "
                    "position_seconds=EXCLUDED.position_seconds, "
                    "updated_at=now()",
                    (key, json.dumps(episode), pos))
            else:
                conn.execute(
                    "INSERT INTO public.podcast_episode_state "
                    "(episode_key,payload,position_seconds,played) "
                    "VALUES (%s,%s::jsonb,%s,%s) "
                    "ON CONFLICT (episode_key) DO UPDATE SET "
                    "payload=EXCLUDED.payload, "
                    "position_seconds=EXCLUDED.position_seconds, "
                    "played=EXCLUDED.played, updated_at=now()",
                    (key, json.dumps(episode), pos, bool(played)))
        return True

    def episode_states(self, keys=None):
        self.ensure_tables()
        def read():
            with self._connection() as conn:
                if keys:
                    rows = conn.execute(
                        "SELECT episode_key,position_seconds,played "
                        "FROM public.podcast_episode_state "
                        "WHERE episode_key = ANY(%s)",
                        (list(keys),)).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT episode_key,position_seconds,played,"
                        "payload FROM public.podcast_episode_state "
                        "ORDER BY updated_at DESC LIMIT 100").fetchall()
            return rows
        rows = with_deadlock_retry(read)
        if keys:
            return {r[0]: {"position": r[1], "played": r[2]}
                    for r in rows}
        return [{"key": r[0], "position": r[1], "played": r[2],
                 "episode": _json(r[3], {})} for r in rows]

    def queue_list(self):
        self.ensure_tables()
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT episode_key,payload FROM public.podcast_queue "
                "ORDER BY sort_order, added_at").fetchall()
        return [_json(r[1], {}) for r in rows]

    def queue_add(self, episode):
        self.ensure_tables()
        key = str((episode or {}).get("key") or "")
        if not key:
            return False
        with self._connection() as conn:
            conn.execute(
                "INSERT INTO public.podcast_queue "
                "(episode_key,payload,sort_order) VALUES (%s,%s::jsonb,"
                "(SELECT COALESCE(MAX(sort_order),0)+1 "
                "FROM public.podcast_queue)) "
                "ON CONFLICT (episode_key) DO NOTHING",
                (key, json.dumps(episode)))
        return True

    def queue_remove(self, key):
        self.ensure_tables()
        with self._connection() as conn:
            cur = conn.execute(
                "DELETE FROM public.podcast_queue WHERE episode_key=%s",
                (key,))
            return cur.rowcount > 0

    def queue_reorder(self, keys):
        self.ensure_tables()
        with self._connection() as conn:
            for i, key in enumerate(keys or []):
                conn.execute(
                    "UPDATE public.podcast_queue SET sort_order=%s "
                    "WHERE episode_key=%s", (i, str(key)))
        return True

    def bookmark_add(self, episode, at_seconds, note):
        self.ensure_tables()
        key = str((episode or {}).get("key") or "")
        if not key:
            return None
        with self._connection() as conn:
            row = conn.execute(
                "INSERT INTO public.podcast_bookmarks "
                "(episode_key,payload,at_seconds,note) "
                "VALUES (%s,%s::jsonb,%s,%s) RETURNING id",
                (key, json.dumps(episode),
                 max(0.0, float(at_seconds or 0)),
                 str(note or "")[:300])).fetchone()
        return row[0] if row else None

    def bookmark_list(self, key=None):
        self.ensure_tables()
        with self._connection() as conn:
            if key:
                rows = conn.execute(
                    "SELECT id,episode_key,payload,at_seconds,note "
                    "FROM public.podcast_bookmarks "
                    "WHERE episode_key=%s ORDER BY at_seconds",
                    (key,)).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id,episode_key,payload,at_seconds,note "
                    "FROM public.podcast_bookmarks "
                    "ORDER BY created_at DESC LIMIT 100").fetchall()
        return [{"id": r[0], "key": r[1], "episode": _json(r[2], {}),
                 "at_seconds": r[3], "note": r[4]} for r in rows]

    def bookmark_remove(self, bookmark_id):
        self.ensure_tables()
        with self._connection() as conn:
            cur = conn.execute(
                "DELETE FROM public.podcast_bookmarks WHERE id=%s",
                (bookmark_id,))
            return cur.rowcount > 0

    # ad processing --------------------------------------------------
    def processing_get(self, key):
        self.ensure_tables()
        def read():
            with self._connection() as conn:
                return conn.execute(
                    "SELECT status,source,transcript,spans,summary,"
                    "error,payload FROM public.podcast_processing "
                    "WHERE episode_key=%s", (key,)).fetchone()
        row = with_deadlock_retry(read)
        if not row:
            return None
        return {"status": row[0], "source": row[1],
                "transcript": _json(row[2], []),
                "spans": _json(row[3], []), "summary": row[4],
                "error": row[5], "episode": _json(row[6], {})}

    def processing_set(self, key, episode=None, status=None,
                       source=None, transcript=None, spans=None,
                       summary=None, error=None):
        self.ensure_tables()
        current = self.processing_get(key) or {}
        merged = {
            "status": status or current.get("status") or "queued",
            "source": source if source is not None
            else current.get("source", ""),
            "transcript": transcript if transcript is not None
            else current.get("transcript", []),
            "spans": spans if spans is not None
            else current.get("spans", []),
            "summary": summary if summary is not None
            else current.get("summary", ""),
            "error": error if error is not None
            else current.get("error", ""),
            "episode": episode or current.get("episode", {}),
        }
        if merged["status"] not in PROCESS_STATUSES:
            merged["status"] = "failed"
        with self._connection() as conn:
            conn.execute(
                "INSERT INTO public.podcast_processing "
                "(episode_key,payload,status,source,transcript,spans,"
                "summary,error) VALUES (%s,%s::jsonb,%s,%s,%s::jsonb,"
                "%s::jsonb,%s,%s) "
                "ON CONFLICT (episode_key) DO UPDATE SET "
                "payload=EXCLUDED.payload, status=EXCLUDED.status, "
                "source=EXCLUDED.source, "
                "transcript=EXCLUDED.transcript, "
                "spans=EXCLUDED.spans, summary=EXCLUDED.summary, "
                "error=EXCLUDED.error, updated_at=now()",
                (key, json.dumps(merged["episode"]), merged["status"],
                 merged["source"], json.dumps(merged["transcript"]),
                 json.dumps(merged["spans"]), merged["summary"],
                 merged["error"]))
        return merged

    def span_verdict(self, key, index, verdict):
        """Richie confirms/denies a detected span; denied never skips."""
        current = self.processing_get(key)
        if not current:
            return None
        spans = current["spans"]
        if not (0 <= int(index) < len(spans)):
            return None
        spans[int(index)]["status"] = (
            "confirmed" if verdict == "confirm" else "denied")
        return self.processing_set(key, spans=spans)

    def search_transcripts(self, query, limit=30):
        self.ensure_tables()
        q = str(query or "").strip().lower()
        if len(q) < 3:
            return []
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT episode_key,payload,transcript "
                "FROM public.podcast_processing "
                "WHERE status='ready' ORDER BY updated_at DESC "
                "LIMIT 200").fetchall()
        out = []
        for key, payload, transcript in rows:
            for seg in _json(transcript, []):
                if q in str(seg.get("text") or "").lower():
                    out.append({
                        "key": key, "episode": _json(payload, {}),
                        "start": seg.get("start"),
                        "text": seg.get("text")})
                    break
            if len(out) >= limit:
                break
        return out


    # free Gemini key secret (FP182c) ------------------------------
    def free_key_status(self):
        """Set/not-set + last 4 only; never the key itself."""
        self.ensure_tables()
        def read():
            with self._connection() as conn:
                return conn.execute(
                    "SELECT gemini_free_key_enc,gemini_free_key_last4 "
                    "FROM public.podcast_secrets WHERE id=1"
                ).fetchone()
        row = with_deadlock_retry(read)
        if not row or not row[0]:
            return {"set": False, "last4": "", "readable": False}
        return {"set": True, "last4": row[1] or "",
                "readable": bool(decrypt_secret(row[0]))}

    def free_key(self):
        """Decrypted key for server-side pipeline use only."""
        self.ensure_tables()
        def read():
            with self._connection() as conn:
                return conn.execute(
                    "SELECT gemini_free_key_enc "
                    "FROM public.podcast_secrets WHERE id=1"
                ).fetchone()
        row = with_deadlock_retry(read)
        return decrypt_secret(row[0]) if row else ""

    def save_free_key(self, key):
        self.ensure_tables()
        enc = encrypt_secret(key)
        with self._connection() as conn:
            conn.execute(
                "INSERT INTO public.podcast_secrets "
                "(id,gemini_free_key_enc,gemini_free_key_last4) "
                "VALUES (1,%s,%s) ON CONFLICT (id) DO UPDATE SET "
                "gemini_free_key_enc=EXCLUDED.gemini_free_key_enc, "
                "gemini_free_key_last4="
                "EXCLUDED.gemini_free_key_last4, updated_at=now()",
                (enc, key[-4:]))
        return {"set": True, "last4": key[-4:], "readable": True}

    def clear_free_key(self):
        self.ensure_tables()
        with self._connection() as conn:
            conn.execute(
                "DELETE FROM public.podcast_secrets WHERE id=1")
        return {"set": False, "last4": "", "readable": False}

    # settings --------------------------------------------------------
    def settings(self):
        self.ensure_tables()
        with self._connection() as conn:
            row = conn.execute(
                "SELECT payload FROM public.podcast_settings "
                "WHERE id=1").fetchone()
        return clean_settings(_json(row[0], {}) if row else {})

    def save_settings(self, data):
        self.ensure_tables()
        merged = clean_settings({**self.settings(), **(data or {})})
        with self._connection() as conn:
            conn.execute(
                "INSERT INTO public.podcast_settings (id,payload) "
                "VALUES (1,%s::jsonb) ON CONFLICT (id) DO UPDATE SET "
                "payload=EXCLUDED.payload, updated_at=now()",
                (json.dumps(merged),))
        return merged

    def state(self):
        return {
            "subscriptions": self.list_subscriptions(),
            "queue": self.queue_list(),
            "history": self.episode_states(),
            "bookmarks": self.bookmark_list(),
            "settings": self.settings(),
        }


def podcast_store_or_none():
    url = (os.environ.get("KAIVOR_READING_DATABASE_URL") or "").strip()
    if not url:
        return None
    try:
        return PodcastStore(url)
    except ValueError:
        return None
