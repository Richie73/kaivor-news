"""FP173 GenreTube store. Create-on-first-use Supabase tables, RLS on, no policies (cis/selling pattern)."""
from __future__ import annotations
import json, os
from contextlib import contextmanager
from typing import Iterator
from genretube_seed import SEED, DEFAULT_SUGGESTIONS

class GenreTubeStore:
    def __init__(self, database_url: str):
        if not database_url: raise ValueError("KAIVOR_READING_DATABASE_URL is required.")
        if not database_url.startswith(("postgresql://","postgres://")): raise ValueError("Database URL must use postgresql://.")
        if "sslmode=" not in database_url.lower():
            database_url += ("&" if "?" in database_url else "?") + "sslmode=require"
        self.database_url = database_url
    @contextmanager
    def _connection(self) -> Iterator[object]:
        import psycopg
        conn = psycopg.connect(self.database_url, connect_timeout=10, prepare_threshold=None)
        try:
            with conn.transaction(): yield conn
        finally: conn.close()
    def ensure_tables(self):
        with self._connection() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS public.genretube_items (
                id BIGSERIAL PRIMARY KEY, video_id TEXT NOT NULL UNIQUE,
                title TEXT NOT NULL DEFAULT '', channel TEXT NOT NULL DEFAULT '',
                genre TEXT NOT NULL DEFAULT '', type TEXT NOT NULL DEFAULT 'music',
                favourite BOOLEAN NOT NULL DEFAULT FALSE,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now())""")
            conn.execute("ALTER TABLE public.genretube_items ENABLE ROW LEVEL SECURITY")
            conn.execute("""CREATE TABLE IF NOT EXISTS public.genretube_suggestions (
                id INT PRIMARY KEY, payload JSONB NOT NULL DEFAULT '[]'::jsonb,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now())""")
            conn.execute("ALTER TABLE public.genretube_suggestions ENABLE ROW LEVEL SECURITY")
            for s in SEED:
                conn.execute("INSERT INTO public.genretube_items (video_id,title,channel,genre,type) VALUES (%s,%s,%s,%s,%s) ON CONFLICT (video_id) DO NOTHING",
                             (s["id"],s["title"],s["channel"],s["genre"],s["type"]))
    @staticmethod
    def _row(r):
        # FP174: added_at (created_at) drives the Recently added shelf.
        added = r[7].isoformat() if hasattr(r[7], "isoformat") else (str(r[7]) if r[7] else None)
        return {"db_id":r[0],"id":r[1],"title":r[2],"channel":r[3],"genre":r[4],"type":r[5],"favourite":bool(r[6]),"added_at":added}
    _COLS="id,video_id,title,channel,genre,type,favourite,created_at"
    def list_items(self):
        self.ensure_tables()
        with self._connection() as conn:
            rows=conn.execute(f"SELECT {self._COLS} FROM public.genretube_items ORDER BY favourite DESC, created_at DESC, id DESC").fetchall()
            return [self._row(r) for r in rows]
    def add_item(self, video_id, title, channel, genre, type_):
        self.ensure_tables()
        with self._connection() as conn:
            row=conn.execute(f"INSERT INTO public.genretube_items (video_id,title,channel,genre,type) VALUES (%s,%s,%s,%s,%s) ON CONFLICT (video_id) DO UPDATE SET genre=EXCLUDED.genre, updated_at=now() RETURNING {self._COLS}",
                             (video_id,title,channel,genre,type_)).fetchone()
            return self._row(row)
    def set_favourite(self, video_id, favourite):
        self.ensure_tables()
        with self._connection() as conn:
            row=conn.execute(f"UPDATE public.genretube_items SET favourite=%s, updated_at=now() WHERE video_id=%s RETURNING {self._COLS}",
                             (bool(favourite),video_id)).fetchone()
            return self._row(row) if row else None
    def suggestions(self):
        self.ensure_tables()
        with self._connection() as conn:
            row=conn.execute("SELECT payload FROM public.genretube_suggestions WHERE id=1").fetchone()
            if row and row[0]: return row[0] if isinstance(row[0],list) else json.loads(row[0])
            return DEFAULT_SUGGESTIONS
    def set_suggestions(self, payload):
        self.ensure_tables()
        with self._connection() as conn:
            conn.execute("INSERT INTO public.genretube_suggestions (id,payload,updated_at) VALUES (1,%s::jsonb,now()) ON CONFLICT (id) DO UPDATE SET payload=EXCLUDED.payload, updated_at=now()",
                         (json.dumps(payload),))
        return payload

def genretube_store_or_none():
    url=(os.environ.get("KAIVOR_READING_DATABASE_URL") or "").strip()
    if not url: return None
    try: return GenreTubeStore(url)
    except ValueError: return None
