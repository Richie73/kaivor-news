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
import math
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
    # FP187 listening comfort (both default off, Richie's toggle)
    "silence_trim": False,
    "voice_boost": False,
    # FP187/FP243 per-show speed memory {feed_url or show_title:
    # speed}; "speed" above stays the global default for shows
    # with no entry of their own.
    "show_speeds": {},
    # FP190 smart queue: autoplay next queued episode on end
    "autoplay_next": True,
    # FP191 downloads
    "wifi_only_downloads": False,
    "auto_delete_played": False,
    "keep_latest_n": 0,
    # FP223 archive: auto-archive when an episode finishes
    "auto_archive_played": False,
}
PROCESS_STATUSES = (
    "queued", "transcribing", "detecting", "ready", "failed",
    "needs_free_key", "no_transcript",
)

# FP183: paid-Gemini fallback spending guard. Estimate only —
# Gemini Transcribe 1 paid tier is about $0.19/hour of audio;
# converted at a round $1 = £0.79. Hard stop at £5 estimated
# paid usage in a calendar month, whatever Google actually bills
# (Richie's AI Pro Developer Program credits cover it, and
# auto-reload is off, so this is a belt-and-braces guard).
PAID_USD_PER_HOUR = 0.19
USD_TO_GBP = 0.79
PAID_MONTHLY_CAP_GBP = 5.0


def estimate_paid_cost_gbp(seconds):
    try:
        secs = max(0.0, float(seconds or 0))
    except (TypeError, ValueError):
        secs = 0.0
    return secs / 3600.0 * PAID_USD_PER_HOUR * USD_TO_GBP


def clean_settings(data):
    data = data or {}
    out = dict(DEFAULT_SETTINGS)
    for key in ("skip_ads", "skip_self_promo", "skip_intro_outro",
                "auto_process", "silence_trim", "voice_boost",
                "autoplay_next", "wifi_only_downloads",
                "auto_delete_played", "auto_archive_played"):
        if key in data:
            out[key] = bool(data[key])
    def _rate(val, fallback):
        # bool is an int subclass (True -> 1.0) and NaN/inf would
        # clamp silently to an extreme; reject all three.
        if isinstance(val, bool):
            return fallback
        try:
            num = float(val)
        except (TypeError, ValueError):
            return fallback
        if not math.isfinite(num):
            return fallback
        return max(0.5, min(3.0, round(num, 2)))

    out["speed"] = _rate(data.get("speed", out["speed"]),
                         out["speed"])
    speeds = {}
    raw = data.get("show_speeds")
    if isinstance(raw, dict):
        # FP243: keys are feed URLs (rename-proof) or, for legacy
        # entries / episodes without a feed, show titles. Keep
        # the most recent 100 (the client moves a show to the
        # end when its speed changes), so a new show is never
        # the entry dropped. Keys are stripped, never truncated:
        # a truncated feed URL could never match on lookup.
        for name, val in list(raw.items())[-100:]:
            key = str(name).strip()
            if not key or len(key) > 500:
                continue
            rate = _rate(val, None)
            if rate is not None:
                speeds[key] = rate
    out["show_speeds"] = speeds
    try:
        keep = int(data.get("keep_latest_n", out["keep_latest_n"]))
    except (TypeError, ValueError):
        keep = out["keep_latest_n"]
    out["keep_latest_n"] = keep if keep in (0, 1, 3, 5, 10) else 0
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



# ---- FP244/FP246 pure aggregations (fixture-tested) ---------------
def clean_skip_feedback(episode, at_seconds):
    """Validate one 'advert slipped through' report.

    Returns (episode_key, show_title, episode_title, at_seconds)
    or None when there is no episode to attach it to. Position is
    clamped to a sane episode length; a missing position is 0,
    never invented.
    """
    ep = episode or {}
    key = str(ep.get("key") or "")[:200]
    if not key:
        return None
    try:
        at = float(at_seconds or 0)
    except (TypeError, ValueError):
        at = 0.0
    if not math.isfinite(at):
        at = 0.0
    at = max(0.0, min(6 * 3600.0, at))
    return (key, str(ep.get("show_title") or "")[:300],
            str(ep.get("title") or "")[:300], at)


def aggregate_skip_report(skip_rows, feedback_rows):
    """FP244 per-show ad report from raw rows.

    skip_rows: (show_title, kind, seconds) from
    podcast_skip_events — only kind='ad' counts as adverts cut
    (promos/intros stay separate, FP240 rule).
    feedback_rows: (show_title, count) slipped-through reports.
    Shows with only slipped-through reports still appear, so a
    show whose adverts are never mapped is visible, not hidden.
    Sorted by minutes saved, then slipped count.
    """
    shows = {}
    for row in skip_rows or []:
        # rows are (show, kind, seconds[, count]) — count lets
        # stats() pass SQL-grouped rows instead of every event.
        parts = list(row)
        show = parts[0] if len(parts) > 0 else ""
        kind = parts[1] if len(parts) > 1 else ""
        seconds = parts[2] if len(parts) > 2 else 0
        count = parts[3] if len(parts) > 3 else 1
        if kind != "ad":
            continue
        name = str(show or "").strip() or "Unknown show"
        entry = shows.setdefault(name, {
            "show_title": name, "ad_skips": 0,
            "ad_skipped_seconds": 0, "slipped": 0})
        try:
            entry["ad_skips"] += max(0, int(count or 0))
        except (TypeError, ValueError):
            entry["ad_skips"] += 1
        try:
            entry["ad_skipped_seconds"] += max(
                0.0, float(seconds or 0))
        except (TypeError, ValueError):
            pass
    slipped_total = 0
    for row in feedback_rows or []:
        show, count = (list(row) + ["", 0])[:2]
        try:
            n = max(0, int(count or 0))
        except (TypeError, ValueError):
            n = 0
        slipped_total += n
        if not n:
            continue
        name = str(show or "").strip() or "Unknown show"
        entry = shows.setdefault(name, {
            "show_title": name, "ad_skips": 0,
            "ad_skipped_seconds": 0, "slipped": 0})
        entry["slipped"] += n
    out = []
    for entry in shows.values():
        secs = round(entry["ad_skipped_seconds"])
        out.append({**entry, "ad_skipped_seconds": secs,
                    "minutes_saved": round(secs / 60.0, 1)})
    out.sort(key=lambda e: (-e["ad_skipped_seconds"],
                            -e["slipped"],
                            e["show_title"].lower()))
    return {"per_show": out, "slipped_total": slipped_total}


def aggregate_diary(finished_rows, day_rows, today=None,
                    guest_extractor=None):
    """FP246 listening diary from raw rows.

    finished_rows: dicts {episode: payload, updated_at: iso} for
    played episodes, newest first (order preserved, capped 10).
    day_rows: (day 'YYYY-MM-DD', seconds) listening totals; the
    last 14 days ending today are returned oldest-first with
    zero days filled, so gaps are honest, not hidden.
    Top guests count this calendar month's finished episodes:
    payload 'guests'/'guest' first, else guest_extractor(title,
    description, show_title) (podcasts.extract_guests) — names
    are never invented when neither source names one.
    """
    from datetime import date, datetime, timedelta, timezone
    if today is None:
        today = datetime.now(timezone.utc).date()
    elif isinstance(today, str):
        today = date.fromisoformat(today)
    finished = []
    guests = {}
    month_prefix = today.strftime("%Y-%m")
    for row in finished_rows or []:
        ep = (row or {}).get("episode") or {}
        updated = str((row or {}).get("updated_at") or "")
        if len(finished) < 10:
            finished.append({
                "title": str(ep.get("title") or "")[:300],
                "show_title": str(ep.get("show_title") or "")[:300],
                "finished_at": updated,
            })
        if not updated.startswith(month_prefix):
            continue
        names = []
        raw = ep.get("guests")
        if isinstance(raw, list):
            for g in raw:
                if isinstance(g, dict) and g.get("name"):
                    names.append(str(g["name"]))
                elif isinstance(g, str) and g.strip():
                    names.append(g.strip())
        if not names and ep.get("guest"):
            names.append(str(ep["guest"]).strip())
        if not names and guest_extractor is not None:
            try:
                found = guest_extractor(
                    ep.get("title") or "",
                    ep.get("description") or "",
                    ep.get("show_title") or "")
            except Exception:
                found = []
            for g in found or []:
                if isinstance(g, dict) and g.get("name"):
                    names.append(str(g["name"]))
        for name in dict.fromkeys(n for n in names if n):
            guests[name] = guests.get(name, 0) + 1
    by_day = {}
    for row in day_rows or []:
        day, seconds = (list(row) + ["", 0])[:2]
        try:
            by_day[str(day)] = by_day.get(str(day), 0.0) + max(
                0.0, float(seconds or 0))
        except (TypeError, ValueError):
            continue
    days = []
    for offset in range(13, -1, -1):
        day = today - timedelta(days=offset)
        days.append({"day": day.isoformat(),
                     "seconds": round(by_day.get(
                         day.isoformat(), 0.0))})
    top_guests = [{"name": name, "episodes": n}
                  for name, n in sorted(
                      guests.items(),
                      key=lambda kv: (-kv[1], kv[0].lower()))[:5]]
    return {"finished_recent": finished,
            "listening_by_day": days,
            "top_guests_month": top_guests,
            "month": month_prefix}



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
                # FP192: skip events + listening, from 27 Dec 2026.
                """CREATE TABLE IF NOT EXISTS
                   public.podcast_skip_events (
                   id BIGSERIAL PRIMARY KEY,
                   episode_key TEXT NOT NULL DEFAULT '',
                   show_title TEXT NOT NULL DEFAULT '',
                   kind TEXT NOT NULL DEFAULT 'ad',
                   seconds DOUBLE PRECISION NOT NULL DEFAULT 0,
                   created_at TIMESTAMPTZ NOT NULL DEFAULT now())""",
                """CREATE TABLE IF NOT EXISTS
                   public.podcast_listening (
                   day TEXT NOT NULL,
                   show_title TEXT NOT NULL DEFAULT '',
                   seconds DOUBLE PRECISION NOT NULL DEFAULT 0,
                   PRIMARY KEY (day, show_title))""",
                # FP183: estimated paid-fallback usage per month.
                """CREATE TABLE IF NOT EXISTS
                   public.podcast_paid_usage (
                   month TEXT PRIMARY KEY,
                   minutes DOUBLE PRECISION NOT NULL DEFAULT 0,
                   est_gbp DOUBLE PRECISION NOT NULL DEFAULT 0,
                   updated_at TIMESTAMPTZ NOT NULL DEFAULT now())""",
                # FP244: 'advert slipped through' reports, so
                # the per-show report shows misses beside cuts.
                """CREATE TABLE IF NOT EXISTS
                   public.podcast_skip_feedback (
                   id BIGSERIAL PRIMARY KEY,
                   episode_key TEXT NOT NULL DEFAULT '',
                   show_title TEXT NOT NULL DEFAULT '',
                   episode_title TEXT NOT NULL DEFAULT '',
                   at_seconds DOUBLE PRECISION NOT NULL DEFAULT 0,
                   created_at TIMESTAMPTZ NOT NULL DEFAULT now())""",
                # FP239: overnight auto-prepare run log, so the
                # settings status line is real data, not a guess.
                # No feed URLs or episode audio URLs are stored.
                """CREATE TABLE IF NOT EXISTS
                   public.podcast_auto_prepare_runs (
                   id BIGSERIAL PRIMARY KEY,
                   ran_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                   started INT NOT NULL DEFAULT 0,
                   skipped INT NOT NULL DEFAULT 0,
                   opted_in INT NOT NULL DEFAULT 0,
                   note TEXT NOT NULL DEFAULT '')""",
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
            # FP186: per-show auto-prepare opt-in, default OFF.
            conn.execute(
                "ALTER TABLE public.podcast_subscriptions "
                "ADD COLUMN IF NOT EXISTS auto_prepare "
                "BOOLEAN NOT NULL DEFAULT FALSE")
            # FP245: per-show new-episode alerts, default OFF.
            conn.execute(
                "ALTER TABLE public.podcast_subscriptions "
                "ADD COLUMN IF NOT EXISTS notify_new "
                "BOOLEAN NOT NULL DEFAULT FALSE")
            # FP223: archived flag beside played (hide, never delete).
            conn.execute(
                "ALTER TABLE public.podcast_episode_state "
                "ADD COLUMN IF NOT EXISTS archived "
                "BOOLEAN NOT NULL DEFAULT FALSE")
            # FP193: AI chapters cached beside the transcript.
            conn.execute(
                "ALTER TABLE public.podcast_processing "
                "ADD COLUMN IF NOT EXISTS chapters "
                "JSONB NOT NULL DEFAULT '[]'::jsonb")
            # FP210: cached AI episode briefs (separate table so
            # a brief never creates a fake processing status).
            conn.execute(
                "CREATE TABLE IF NOT EXISTS "
                "public.podcast_episode_briefs ("
                "episode_key TEXT PRIMARY KEY, "
                "payload JSONB NOT NULL DEFAULT '{}'::jsonb, "
                "brief TEXT NOT NULL DEFAULT '', "
                "topics JSONB NOT NULL DEFAULT '[]'::jsonb, "
                "basis TEXT NOT NULL DEFAULT '', "
                "updated_at TIMESTAMPTZ NOT NULL DEFAULT now())")
            conn.execute(
                "ALTER TABLE public.podcast_episode_briefs "
                "ENABLE ROW LEVEL SECURITY")
            # FP183: paid fallback key columns beside the free key.
            for col in ("gemini_paid_key_enc", "gemini_paid_key_last4"):
                conn.execute(
                    "ALTER TABLE public.podcast_secrets "
                    f"ADD COLUMN IF NOT EXISTS {col} "
                    "TEXT NOT NULL DEFAULT ''")
            for table in ("podcast_subscriptions",
                          "podcast_episode_state", "podcast_queue",
                          "podcast_bookmarks", "podcast_processing",
                          "podcast_settings", "podcast_secrets",
                          "podcast_paid_usage",
                          "podcast_skip_events",
                          "podcast_skip_feedback",
                          "podcast_auto_prepare_runs",
                          "podcast_listening"):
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
                    "feed_status,feed_checked_at,feed_error,"
                    "auto_prepare,notify_new "
                    "FROM public.podcast_subscriptions "
                    "ORDER BY lower(title)").fetchall()
            return [{"id": r[0], "feed_url": r[1], "title": r[2],
                     "author": r[3], "artwork": r[4], "folder": r[5],
                     "latest_episode_at": r[6],
                     "latest_episode_title": r[7],
                     "feed_status": r[8], "feed_checked_at": r[9],
                     "feed_error": r[10],
                     "auto_prepare": bool(r[11]),
                     "notify_new": bool(r[12])} for r in rows]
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
        # FP230: never store a monogram placeholder or plain
        # http artwork (mixed-content blocked on the phone);
        # upgrade http, treat data: as no artwork so a real
        # stored tile is never overwritten by a placeholder.
        _art = str(show.get("artwork") or "")
        if _art.startswith("data:"):
            _art = ""
        elif _art.startswith("http://"):
            _art = "https://" + _art[len("http://"):]
        show = {**show, "artwork": _art}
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

    def set_auto_prepare(self, sub_id, enabled):
        """FP186: opt a show in/out of overnight auto-prepare."""
        self.ensure_tables()
        with self._connection() as conn:
            cur = conn.execute(
                "UPDATE public.podcast_subscriptions "
                "SET auto_prepare=%s WHERE id=%s",
                (bool(enabled), sub_id))
            return cur.rowcount > 0

    def set_notify_new(self, sub_id, enabled):
        """FP245: opt a show in/out of new-episode alerts."""
        self.ensure_tables()
        with self._connection() as conn:
            cur = conn.execute(
                "UPDATE public.podcast_subscriptions "
                "SET notify_new=%s WHERE id=%s",
                (bool(enabled), sub_id))
            return cur.rowcount > 0

    def auto_prepare_subscriptions(self):
        """FP239: opted-in shows, most-listened first.

        The overnight run prepares at most 3 episodes; ordering
        by title (list_subscriptions) starved favourites late in
        the alphabet, so the cron route should use this order.
        Listening seconds come from podcast_listening (FP192).
        """
        subs = [s for s in self.list_subscriptions()
                if s.get("auto_prepare")]
        if not subs:
            return subs
        def read():
            with self._connection() as conn:
                return conn.execute(
                    "SELECT show_title,SUM(seconds) "
                    "FROM public.podcast_listening "
                    "GROUP BY show_title").fetchall()
        try:
            listened = {r[0]: float(r[1] or 0)
                        for r in with_deadlock_retry(read)}
        except Exception:
            listened = {}
        return sorted(
            subs,
            key=lambda s: (-listened.get(s.get("title") or "", 0),
                           (s.get("title") or "").lower()))

    def record_auto_prepare_run(self, started=0, skipped=0,
                                opted_in=0, note=""):
        """FP239: log one overnight run for the status line."""
        self.ensure_tables()
        with self._connection() as conn:
            conn.execute(
                "INSERT INTO public.podcast_auto_prepare_runs "
                "(started,skipped,opted_in,note) VALUES (%s,%s,%s,%s)",
                (max(0, int(started or 0)),
                 max(0, int(skipped or 0)),
                 max(0, int(opted_in or 0)),
                 str(note or "")[:300]))
            # Keep the log small; only the latest run is shown.
            conn.execute(
                "DELETE FROM public.podcast_auto_prepare_runs "
                "WHERE id NOT IN (SELECT id FROM "
                "public.podcast_auto_prepare_runs "
                "ORDER BY ran_at DESC LIMIT 30)")
        return True

    def auto_prepare_status(self):
        """FP239: last recorded overnight run + shows opted in.

        next_run_at is deliberately absent: the schedule lives
        outside Kaivor (Cloud Scheduler), so Kaivor cannot state
        it honestly from its own data.
        """
        self.ensure_tables()
        def read():
            with self._connection() as conn:
                last = conn.execute(
                    "SELECT ran_at,started,skipped,opted_in,note "
                    "FROM public.podcast_auto_prepare_runs "
                    "ORDER BY ran_at DESC LIMIT 1").fetchone()
                shows_on = conn.execute(
                    "SELECT COUNT(*) FROM "
                    "public.podcast_subscriptions "
                    "WHERE auto_prepare").fetchone()
            return last, shows_on
        last, shows_on = with_deadlock_retry(read)
        return {
            "shows_on": int(shows_on[0] or 0) if shows_on else 0,
            "last_run_at": (last[0].isoformat()
                            if last and last[0] else ""),
            "last_started": int(last[1] or 0) if last else 0,
            "last_skipped": int(last[2] or 0) if last else 0,
            "last_opted_in": int(last[3] or 0) if last else 0,
            "last_note": last[4] if last else "",
        }

    # episode state / queue / bookmarks ----------------------------
    def save_episode_state(self, episode, position, played=None,
                           reset=False, bound=False):
        self.ensure_tables()
        key = str((episode or {}).get("key") or "")
        if not key:
            return False
        try:
            pos = max(0.0, float(position or 0))
        except (TypeError, ValueError):
            pos = 0.0
        # FP257: impossible / stale positions never land. A save
        # beyond the episode's own duration is wrong data, and a
        # non-seek save jumping >15 min past the saved place is
        # another episode's clock (switch race) — explicit seeks
        # arrive with reset=True via the seeked handler.
        # FP282: bound=True means the client already verified the
        # audio element holds this episode (FP257 client check),
        # so the jump guard only applies to unbound (stale-client)
        # saves; otherwise a genuine place after >15 min of missed
        # saves was rejected on every retry and never landed.
        try:
            dur = float((episode or {}).get("duration") or 0)
        except (TypeError, ValueError):
            dur = 0
        if dur and pos > dur + 60:
            return False
        existing = {}
        if played is None and not reset:
            existing = self.episode_states([key]).get(key) or {}
            existing_pos = existing.get("position") or 0
            if not bound and pos > 900 and pos > existing_pos + 900:
                return False
            # FP283: a stale tab/context paused near the start
            # must not overwrite a place >15 min ahead (Lex #506:
            # 16s restart vs the 90-min listen). Explicit seeks
            # arrive reset=True and still land; small rewinds and
            # replays within 15 min are unaffected.
            if existing_pos > pos + 900:
                return False
            # FP220: a ~0 save must not wipe a real saved place
            # unless the user explicitly seeked back (reset) or
            # finished it.
            if pos < 5 and existing_pos > 30:
                return False
        episode = dict(episode or {}, position=pos)
        # FP283: merge over the stored payload so a minimal
        # pending-queue flush (key/title/duration only, no feed
        # or audio URL in localStorage) cannot clobber the full
        # episode record history/playback rely on.
        try:
            with self._connection() as conn:
                row = conn.execute(
                    "SELECT payload FROM "
                    "public.podcast_episode_state "
                    "WHERE episode_key=%s", (key,)).fetchone()
            if row:
                stored = _json(row[0], {})
                if isinstance(stored, dict):
                    merged = dict(stored)
                    merged.update({k: v for k, v in episode.items()
                                   if v not in (None, "")})
                    episode = merged
        except Exception:
            pass
        # FP223: finishing archives too, only if Richie opted in.
        auto_archive = False
        if played:
            try:
                auto_archive = bool(
                    self.settings().get("auto_archive_played"))
            except Exception:
                auto_archive = False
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
                    "(episode_key,payload,position_seconds,played,"
                    "archived) VALUES (%s,%s::jsonb,%s,%s,%s) "
                    "ON CONFLICT (episode_key) DO UPDATE SET "
                    "payload=EXCLUDED.payload, "
                    "position_seconds=EXCLUDED.position_seconds, "
                    "played=EXCLUDED.played, "
                    "archived=CASE WHEN %s THEN TRUE ELSE "
                    "public.podcast_episode_state.archived END, "
                    "updated_at=now()",
                    (key, json.dumps(episode), pos, bool(played),
                     auto_archive, auto_archive))
        return True

    def episode_states(self, keys=None):
        self.ensure_tables()
        def read():
            with self._connection() as conn:
                if keys:
                    rows = conn.execute(
                        "SELECT episode_key,position_seconds,played,"
                        "archived FROM public.podcast_episode_state "
                        "WHERE episode_key = ANY(%s)",
                        (list(keys),)).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT episode_key,position_seconds,played,"
                        "payload,archived "
                        "FROM public.podcast_episode_state "
                        "ORDER BY updated_at DESC LIMIT 200").fetchall()
            return rows
        rows = with_deadlock_retry(read)
        if keys:
            return {r[0]: {"position": r[1], "played": r[2],
                           "archived": bool(r[3])}
                    for r in rows}
        return [{"key": r[0], "position": r[1], "played": r[2],
                 "archived": bool(r[4]),
                 "episode": _json(r[3], {})} for r in rows]

    def set_episode_flags(self, episodes, played=None,
                          archived=None):
        """FP222-224: mark played/unplayed and/or archive/restore
        one or many episodes. Position is preserved; archiving
        also drops the episode from the queue. Nothing is deleted.
        Returns how many episodes were updated."""
        self.ensure_tables()
        eps = []
        seen = set()
        for ep in (episodes or [])[:200]:
            if not isinstance(ep, dict):
                continue
            key = str(ep.get("key") or "")
            if not key or key in seen:
                continue
            seen.add(key)
            eps.append(ep)
        if not eps or (played is None and archived is None):
            return 0
        played_val = None if played is None else bool(played)
        archived_val = (None if archived is None
                        else bool(archived))
        with self._connection() as conn:
            for ep in eps:
                conn.execute(
                    "INSERT INTO public.podcast_episode_state "
                    "(episode_key,payload,position_seconds,played,"
                    "archived) VALUES (%s,%s::jsonb,0,"
                    "COALESCE(%s,FALSE),COALESCE(%s,FALSE)) "
                    "ON CONFLICT (episode_key) DO UPDATE SET "
                    "payload=CASE WHEN EXCLUDED.payload<>'{}'::jsonb "
                    "THEN EXCLUDED.payload ELSE "
                    "public.podcast_episode_state.payload END, "
                    "played=COALESCE(%s,"
                    "public.podcast_episode_state.played), "
                    "archived=COALESCE(%s,"
                    "public.podcast_episode_state.archived), "
                    "updated_at=now()",
                    (str(ep["key"]), json.dumps(ep),
                     played_val, archived_val,
                     played_val, archived_val))
            if archived_val:
                conn.execute(
                    "DELETE FROM public.podcast_queue "
                    "WHERE episode_key = ANY(%s)",
                    (list(seen),))
        return len(eps)

    def queue_list(self):
        self.ensure_tables()
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT episode_key,payload FROM public.podcast_queue "
                "ORDER BY sort_order, added_at").fetchall()
        return [_json(r[1], {}) for r in rows]

    def queue_add(self, episode, position="end"):
        """FP190: position='next' puts it at the front (play next)."""
        self.ensure_tables()
        key = str((episode or {}).get("key") or "")
        if not key:
            return False
        order_sql = (
            "(SELECT COALESCE(MIN(sort_order),0)-1 "
            "FROM public.podcast_queue)" if position == "next" else
            "(SELECT COALESCE(MAX(sort_order),0)+1 "
            "FROM public.podcast_queue)")
        with self._connection() as conn:
            conn.execute(
                "INSERT INTO public.podcast_queue "
                "(episode_key,payload,sort_order) VALUES (%s,%s::jsonb,"
                + order_sql + ") "
                "ON CONFLICT (episode_key) DO UPDATE SET "
                "payload=EXCLUDED.payload, "
                "sort_order=EXCLUDED.sort_order",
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
                    "error,payload,chapters "
                    "FROM public.podcast_processing "
                    "WHERE episode_key=%s", (key,)).fetchone()
        row = with_deadlock_retry(read)
        if not row:
            return None
        return {"status": row[0], "source": row[1],
                "transcript": _json(row[2], []),
                "spans": _json(row[3], []), "summary": row[4],
                "error": row[5], "episode": _json(row[6], {}),
                "chapters": _json(row[7], []) if len(row) > 7 else []}

    def processing_set(self, key, episode=None, status=None,
                       source=None, transcript=None, spans=None,
                       summary=None, error=None, chapters=None):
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
            "chapters": chapters if chapters is not None
            else current.get("chapters", []),
        }
        if merged["status"] not in PROCESS_STATUSES:
            merged["status"] = "failed"
        with self._connection() as conn:
            conn.execute(
                "INSERT INTO public.podcast_processing "
                "(episode_key,payload,status,source,transcript,spans,"
                "summary,error,chapters) VALUES (%s,%s::jsonb,%s,%s,"
                "%s::jsonb,%s::jsonb,%s,%s,%s::jsonb) "
                "ON CONFLICT (episode_key) DO UPDATE SET "
                "payload=EXCLUDED.payload, status=EXCLUDED.status, "
                "source=EXCLUDED.source, "
                "transcript=EXCLUDED.transcript, "
                "spans=EXCLUDED.spans, summary=EXCLUDED.summary, "
                "error=EXCLUDED.error, chapters=EXCLUDED.chapters, "
                "updated_at=now()",
                (key, json.dumps(merged["episode"]), merged["status"],
                 merged["source"], json.dumps(merged["transcript"]),
                 json.dumps(merged["spans"]), merged["summary"],
                 merged["error"], json.dumps(merged["chapters"])))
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

    def processing_ready_keys(self):
        """FP185: keys with adverts mapped, for library filters."""
        self.ensure_tables()
        def read():
            with self._connection() as conn:
                return conn.execute(
                    "SELECT episode_key FROM public.podcast_processing "
                    "WHERE status='ready'").fetchall()
        return [r[0] for r in with_deadlock_retry(read)]

    def processing_ready_recent(self, limit=12):
        """FP190: recently ad-mapped episodes (Ready for today)."""
        self.ensure_tables()
        def read():
            with self._connection() as conn:
                return conn.execute(
                    "SELECT payload,updated_at "
                    "FROM public.podcast_processing "
                    "WHERE status='ready' "
                    "ORDER BY updated_at DESC LIMIT %s",
                    (int(limit),)).fetchall()
        return [{"episode": _json(r[0], {}),
                 "ready_at": r[1].isoformat() if r[1] else ""}
                for r in with_deadlock_retry(read)
                if _json(r[0], {}).get("key")]

    def processing_map(self, keys):
        """FP238: compact per-episode ad state for pickers.

        Returns {key: {status, ad_spans, ad_seconds,
        pin_available, copy_bytes, error}} without transcripts
        and without the pinned playback URL itself (the existing
        processing route serves that to the PIN session when a
        download actually happens). Denied spans never count.
        """
        self.ensure_tables()
        wanted = [str(k) for k in (keys or []) if k][:60]
        if not wanted:
            return {}
        def read():
            with self._connection() as conn:
                return conn.execute(
                    "SELECT episode_key,status,spans,error,payload "
                    "FROM public.podcast_processing "
                    "WHERE episode_key = ANY(%s)",
                    (wanted,)).fetchall()
        out = {}
        for key, status, spans_raw, error, payload in \
                with_deadlock_retry(read):
            spans = _json(spans_raw, [])
            ad = [sp for sp in spans
                  if isinstance(sp, dict)
                  and sp.get("kind") == "ad"
                  and sp.get("status") != "denied"]
            episode = _json(payload, {})
            try:
                copy_bytes = int(episode.get("copy_bytes") or 0)
            except (TypeError, ValueError):
                copy_bytes = 0
            out[key] = {
                "status": status,
                "ad_spans": len(ad),
                "ad_seconds": round(sum(
                    max(0.0, float(sp.get("end") or 0)
                        - float(sp.get("start") or 0))
                    for sp in ad)),
                "pin_available": bool(
                    episode.get("playback_url")),
                "copy_bytes": copy_bytes,
                "error": str(error or "")[:300],
            }
        return out

    # FP210 episode briefs --------------------------------------
    def brief_get(self, key):
        self.ensure_tables()
        def read():
            with self._connection() as conn:
                return conn.execute(
                    "SELECT brief,topics,basis,payload "
                    "FROM public.podcast_episode_briefs "
                    "WHERE episode_key=%s", (key,)).fetchone()
        row = with_deadlock_retry(read)
        if not row or not row[0]:
            return None
        return {"brief": row[0], "topics": _json(row[1], []),
                "basis": row[2], "episode": _json(row[3], {})}

    def brief_set(self, key, episode, brief):
        self.ensure_tables()
        with self._connection() as conn:
            conn.execute(
                "INSERT INTO public.podcast_episode_briefs "
                "(episode_key,payload,brief,topics,basis) "
                "VALUES (%s,%s::jsonb,%s,%s::jsonb,%s) "
                "ON CONFLICT (episode_key) DO UPDATE SET "
                "payload=EXCLUDED.payload, brief=EXCLUDED.brief, "
                "topics=EXCLUDED.topics, basis=EXCLUDED.basis, "
                "updated_at=now()",
                (key, json.dumps(episode or {}),
                 brief.get("brief") or "",
                 json.dumps(brief.get("topics") or []),
                 brief.get("basis") or ""))
        return brief

    def record_skip_event(self, episode, kind, seconds,
                          listened_seconds=0):
        """FP192: one advert/promo/intro skip + listening delta."""
        self.ensure_tables()
        ep = episode or {}
        try:
            secs = max(0.0, min(3600.0, float(seconds or 0)))
        except (TypeError, ValueError):
            secs = 0.0
        try:
            listened = max(0.0, min(18000.0,  # FP283: a background listen can report hours at once
                                    float(listened_seconds or 0)))
        except (TypeError, ValueError):
            listened = 0.0
        show = str(ep.get("show_title") or "")[:300]
        with self._connection() as conn:
            if secs > 0:
                conn.execute(
                    "INSERT INTO public.podcast_skip_events "
                    "(episode_key,show_title,kind,seconds) "
                    "VALUES (%s,%s,%s,%s)",
                    (str(ep.get("key") or "")[:200], show,
                     str(kind or "ad")[:40], secs))
            if listened > 0:
                from datetime import datetime, timezone
                day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
                conn.execute(
                    "INSERT INTO public.podcast_listening "
                    "(day,show_title,seconds) VALUES (%s,%s,%s) "
                    "ON CONFLICT (day,show_title) DO UPDATE SET "
                    "seconds=public.podcast_listening.seconds"
                    "+EXCLUDED.seconds",
                    (day, show, listened))
        return True

    def retract_skip_event(self, episode, kind, seconds):
        """FP240: Undo-skip removes the matching recorded skip,
        so cumulative stats never count an advert Richie went
        back and heard. Deletes only the most recent match."""
        self.ensure_tables()
        ep = episode or {}
        try:
            secs = max(0.0, min(3600.0, float(seconds or 0)))
        except (TypeError, ValueError):
            secs = 0.0
        if secs <= 0:
            return False
        with self._connection() as conn:
            cur = conn.execute(
                "DELETE FROM public.podcast_skip_events "
                "WHERE id = (SELECT id FROM "
                "public.podcast_skip_events "
                "WHERE episode_key=%s AND kind=%s "
                "AND ABS(seconds-%s) < 1.5 "
                "ORDER BY created_at DESC LIMIT 1)",
                (str(ep.get("key") or "")[:200],
                 str(kind or "ad")[:40], secs))
            return cur.rowcount > 0

    def record_skip_feedback(self, episode, at_seconds):
        """FP244: Richie heard an advert that slipped through.

        Stores show/episode/position only — no audio or feed URL
        (the paid feed URL must never be logged or stored here).
        Returns False when no episode was given.
        """
        cleaned = clean_skip_feedback(episode, at_seconds)
        if cleaned is None:
            return False
        self.ensure_tables()
        with self._connection() as conn:
            conn.execute(
                "INSERT INTO public.podcast_skip_feedback "
                "(episode_key,show_title,episode_title,at_seconds) "
                "VALUES (%s,%s,%s,%s)", cleaned)
        return True

    def stats(self):
        """FP192: honest stats, counting from 27 Dec 2026 only."""
        self.ensure_tables()
        def read():
            with self._connection() as conn:
                skips = conn.execute(
                    "SELECT COUNT(*),COALESCE(SUM(seconds),0) "
                    "FROM public.podcast_skip_events").fetchone()
                listened = conn.execute(
                    "SELECT COALESCE(SUM(seconds),0),"
                    "COUNT(DISTINCT day) "
                    "FROM public.podcast_listening").fetchone()
                # FP239: top 10 feeds the favourites quick-toggle
                # list; the stats fold displays only the first 5.
                top = conn.execute(
                    "SELECT show_title,SUM(seconds) "
                    "FROM public.podcast_listening "
                    "WHERE show_title<>'' GROUP BY show_title "
                    "ORDER BY 2 DESC LIMIT 10").fetchall()
                days = conn.execute(
                    "SELECT day FROM public.podcast_listening "
                    "GROUP BY day ORDER BY day DESC LIMIT 60"
                ).fetchall()
                # FP240: adverts-only totals for the report card;
                # promos/intros are counted separately, never
                # folded into "adverts cut".
                by_kind = conn.execute(
                    "SELECT kind,COUNT(*),COALESCE(SUM(seconds),0) "
                    "FROM public.podcast_skip_events "
                    "GROUP BY kind").fetchall()
                # FP244: per-show ad cuts + slipped-through.
                skip_rows = conn.execute(
                    "SELECT show_title,kind,"
                    "COALESCE(SUM(seconds),0),COUNT(*) "
                    "FROM public.podcast_skip_events "
                    "WHERE kind='ad' GROUP BY show_title,kind"
                ).fetchall()
                feedback_rows = conn.execute(
                    "SELECT show_title,COUNT(*) "
                    "FROM public.podcast_skip_feedback "
                    "GROUP BY show_title").fetchall()
                # FP246 diary: finished episodes + last 14 days.
                finished_rows = conn.execute(
                    "SELECT payload,updated_at "
                    "FROM public.podcast_episode_state "
                    "WHERE played ORDER BY updated_at DESC "
                    "LIMIT 200").fetchall()
                from datetime import datetime, timedelta, timezone
                since = (datetime.now(timezone.utc).date()
                         - timedelta(days=13)).isoformat()
                day_rows = conn.execute(
                    "SELECT day,SUM(seconds) "
                    "FROM public.podcast_listening "
                    "WHERE day>=%s GROUP BY day", (since,)).fetchall()
            return (skips, listened, top, days, by_kind,
                    skip_rows, feedback_rows, finished_rows,
                    day_rows)
        (skips, listened, top, days, by_kind, skip_rows,
         feedback_rows, finished_rows, day_rows) = \
            with_deadlock_retry(read)
        kinds = {r[0]: {"count": int(r[1] or 0),
                        "seconds": round(float(r[2] or 0))}
                 for r in by_kind}
        ad_totals = kinds.get("ad", {"count": 0, "seconds": 0})
        # current streak of consecutive listening days (UTC)
        from datetime import datetime, timedelta, timezone
        dayset = {r[0] for r in days}
        streak, cursor = 0, datetime.now(timezone.utc).date()
        if cursor.isoformat() not in dayset:
            cursor -= timedelta(days=1)
        while cursor.isoformat() in dayset:
            streak += 1
            cursor -= timedelta(days=1)
        # FP244/FP246 aggregations (pure helpers, fixture-tested).
        report = aggregate_skip_report(skip_rows, feedback_rows)
        try:
            from podcasts import extract_guests as _extract
        except Exception:
            _extract = None
        diary = aggregate_diary(
            [{"episode": _json(r[0], {}),
              "updated_at": (r[1].isoformat()
                             if r[1] and hasattr(r[1], "isoformat")
                             else str(r[1] or ""))}
             for r in finished_rows],
            day_rows, guest_extractor=_extract)
        return {
            "per_show_skips": report["per_show"],
            "slipped_total": report["slipped_total"],
            "diary": diary,
            "since": "27 Dec 2026",
            "skips": int(skips[0] or 0),
            "skipped_seconds": round(float(skips[1] or 0)),
            "ad_skips": ad_totals["count"],
            "ad_skipped_seconds": ad_totals["seconds"],
            "skips_by_kind": kinds,
            "listened_seconds": round(float(listened[0] or 0)),
            "listening_days": int(listened[1] or 0),
            "streak_days": streak,
            "top_shows": [{"show_title": r[0],
                           "seconds": round(float(r[1] or 0))}
                          for r in top],
        }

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


    # Gemini key secrets (FP182c free, FP183 paid fallback) -------
    # Both keys: encrypted at rest, only set/not-set + last 4 ever
    # returned, never logged. Clearing one must never wipe the
    # other (they share the id=1 row).
    _KEY_COLUMNS = {
        "free": ("gemini_free_key_enc", "gemini_free_key_last4"),
        "paid": ("gemini_paid_key_enc", "gemini_paid_key_last4"),
    }

    def _key_status(self, which):
        enc_col, last4_col = self._KEY_COLUMNS[which]
        self.ensure_tables()
        def read():
            with self._connection() as conn:
                return conn.execute(
                    f"SELECT {enc_col},{last4_col} "
                    "FROM public.podcast_secrets WHERE id=1"
                ).fetchone()
        row = with_deadlock_retry(read)
        if not row or not row[0]:
            return {"set": False, "last4": "", "readable": False}
        return {"set": True, "last4": row[1] or "",
                "readable": bool(decrypt_secret(row[0]))}

    def _key_value(self, which):
        """Decrypted key for server-side pipeline use only."""
        enc_col, _last4 = self._KEY_COLUMNS[which]
        self.ensure_tables()
        def read():
            with self._connection() as conn:
                return conn.execute(
                    f"SELECT {enc_col} "
                    "FROM public.podcast_secrets WHERE id=1"
                ).fetchone()
        row = with_deadlock_retry(read)
        return decrypt_secret(row[0]) if row else ""

    def _save_key(self, which, key):
        enc_col, last4_col = self._KEY_COLUMNS[which]
        self.ensure_tables()
        enc = encrypt_secret(key)
        with self._connection() as conn:
            conn.execute(
                "INSERT INTO public.podcast_secrets "
                f"(id,{enc_col},{last4_col}) "
                "VALUES (1,%s,%s) ON CONFLICT (id) DO UPDATE SET "
                f"{enc_col}=EXCLUDED.{enc_col}, "
                f"{last4_col}=EXCLUDED.{last4_col}, "
                "updated_at=now()",
                (enc, key[-4:]))
        return {"set": True, "last4": key[-4:], "readable": True}

    def _clear_key(self, which):
        enc_col, last4_col = self._KEY_COLUMNS[which]
        self.ensure_tables()
        with self._connection() as conn:
            conn.execute(
                "UPDATE public.podcast_secrets SET "
                f"{enc_col}='', {last4_col}='', updated_at=now() "
                "WHERE id=1")
        return {"set": False, "last4": "", "readable": False}

    def free_key_status(self):
        return self._key_status("free")

    def free_key(self):
        return self._key_value("free")

    def save_free_key(self, key):
        return self._save_key("free", key)

    def clear_free_key(self):
        return self._clear_key("free")

    def paid_key_status(self):
        return self._key_status("paid")

    def paid_key(self):
        return self._key_value("paid")

    def save_paid_key(self, key):
        return self._save_key("paid", key)

    def clear_paid_key(self):
        return self._clear_key("paid")

    # paid fallback usage guard (FP183) ----------------------------
    @staticmethod
    def _usage_month():
        from datetime import datetime, timezone
        return datetime.now(timezone.utc).strftime("%Y-%m")

    def paid_usage(self, month=None):
        """Estimated paid usage this calendar month (UTC)."""
        self.ensure_tables()
        month = month or self._usage_month()
        def read():
            with self._connection() as conn:
                return conn.execute(
                    "SELECT minutes,est_gbp "
                    "FROM public.podcast_paid_usage WHERE month=%s",
                    (month,)).fetchone()
        row = with_deadlock_retry(read)
        return {"month": month,
                "minutes": round(row[0], 1) if row else 0.0,
                "est_gbp": round(row[1], 2) if row else 0.0,
                "cap_gbp": PAID_MONTHLY_CAP_GBP}

    def paid_fallback_allowed(self, est_seconds=0):
        """Hard stop: no paid run that would take the month's
        estimate to/past the £5 cap."""
        usage = self.paid_usage()
        projected = usage["est_gbp"] + estimate_paid_cost_gbp(
            est_seconds)
        return projected < PAID_MONTHLY_CAP_GBP or (
            usage["est_gbp"] < PAID_MONTHLY_CAP_GBP
            and not est_seconds)

    def record_paid_usage(self, seconds):
        self.ensure_tables()
        minutes = max(0.0, float(seconds or 0)) / 60.0
        est = estimate_paid_cost_gbp(seconds)
        with self._connection() as conn:
            conn.execute(
                "INSERT INTO public.podcast_paid_usage "
                "(month,minutes,est_gbp) VALUES (%s,%s,%s) "
                "ON CONFLICT (month) DO UPDATE SET "
                "minutes=public.podcast_paid_usage.minutes"
                "+EXCLUDED.minutes, "
                "est_gbp=public.podcast_paid_usage.est_gbp"
                "+EXCLUDED.est_gbp, updated_at=now()",
                (self._usage_month(), minutes, est))
        return self.paid_usage()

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
        history = self.episode_states()
        queue = self.queue_list()
        # FP185: honest unplayed counts from what Kaivor knows
        # (queued + started-but-unfinished), per show title.
        archived_keys = {h.get("key") for h in history
                         if h.get("archived")}
        queue = [ep for ep in queue
                 if (ep or {}).get("key") not in archived_keys]
        unplayed = {}
        seen = set()
        for ep in queue:
            show = (ep or {}).get("show_title") or ""
            key = (ep or {}).get("key") or ""
            if show and key not in seen:
                seen.add(key)
                unplayed[show] = unplayed.get(show, 0) + 1
        for h in history:
            ep = h.get("episode") or {}
            show = ep.get("show_title") or ""
            if show and not h.get("played") \
                    and not h.get("archived") \
                    and h.get("key") not in seen:
                seen.add(h.get("key"))
                unplayed[show] = unplayed.get(show, 0) + 1
        try:
            ready = self.processing_ready_keys()
        except Exception:
            ready = []
        try:
            stats = self.stats()
        except Exception:
            stats = {}
        try:
            ready_recent = self.processing_ready_recent()
        except Exception:
            ready_recent = []
        try:
            auto_prepare = self.auto_prepare_status()
        except Exception:
            auto_prepare = {}
        return {
            "stats": stats,
            "auto_prepare_status": auto_prepare,
            "ready_recent": ready_recent,
            "subscriptions": self.list_subscriptions(),
            "queue": queue,
            "history": history,
            "bookmarks": self.bookmark_list(),
            "settings": self.settings(),
            "ad_ready_keys": ready,
            "unplayed_by_show": unplayed,
        }


def podcast_store_or_none():
    url = (os.environ.get("KAIVOR_READING_DATABASE_URL") or "").strip()
    if not url:
        return None
    try:
        return PodcastStore(url)
    except ValueError:
        return None
