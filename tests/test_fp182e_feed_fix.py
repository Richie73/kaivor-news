"""FP182e: feed fetcher class fix + compact subscription cards."""
import gzip
import pathlib

import podcasts
from source_manager import FeedCheckError, fetch_feed_safely

ROOT = pathlib.Path(__file__).resolve().parent.parent
ENCORE = (ROOT / "templates/genretube.html").read_text()
MAIN = (ROOT / "main.py").read_text()
STORE = (ROOT / "podcast_store.py").read_text()

RSS = b"""<?xml version="1.0"?><rss xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"><channel>
<title>Show &amp; Tell</title><itunes:author>Host</itunes:author>
<itunes:image href="https://img.example/art.jpg"/>
<item><title>Ep 1</title><guid>g1</guid>
<pubDate>Wed, 24 Dec 2026 10:00:00 GMT</pubDate>
<enclosure url="https://cdn.example/ep1.mp3" type="audio/mpeg"/></item>
</channel></rss>"""


def test_tolerant_parse_bom_control_and_bare_ampersand():
    dirty = b"\xef\xbb\xbf" + RSS.replace(b"Show &amp; Tell",
                                         b"Show & Tell\x01")
    show, eps = podcasts.parse_feed(dirty, "https://x.example/feed")
    assert show["title"] == "Show & Tell"
    assert show["artwork"] == "https://img.example/art.jpg"
    assert eps[0]["published"].startswith("2026-12-24")


def test_atom_feed_parses():
    atom = b"""<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">
    <title>Atom Show</title><entry><title>E1</title><id>id1</id>
    <published>2026-12-20T10:00:00Z</published>
    <link rel="enclosure" href="https://cdn.example/a.mp3"/></entry></feed>"""
    show, eps = podcasts.parse_feed(atom, "https://x.example/atom")
    assert show["title"] == "Atom Show" and len(eps) == 1


class _Resp:
    status = 200
    reason = "OK"
    def __init__(self, body, headers):
        self._body, self._headers = body, headers
    def getheader(self, name):
        return self._headers.get(name)
    def read(self, n=-1):
        return self._body[:n] if n and n > 0 else self._body


def _fake_connector_factory(body, headers, seen):
    import http.client, socket
    def connector(ip, port, use_tls, hostname, timeout):
        # Capture request via a socketpair + patched getresponse is
        # overkill; instead monkeypatch HTTPConnection below.
        return socket.socket()
    return connector


def test_gzip_and_basic_auth(monkeypatch):
    import http.client
    seen = {}
    body = gzip.compress(RSS)
    class FakeConn:
        def __init__(self, host, port, timeout=None):
            self.sock = None
        def request(self, method, path, headers=None):
            seen.update(headers or {})
            seen["path"] = path
        def getresponse(self):
            return _Resp(body, {"Content-Encoding": "gzip",
                                "Content-Length": str(len(body))})
        def close(self):
            pass
    monkeypatch.setattr(http.client, "HTTPConnection", FakeConn)
    result = fetch_feed_safely(
        "https://user:pass@feeds.example.com/paid.xml",
        resolver=lambda h, p: ["93.184.216.34"],
        connector=lambda *a: object(),
        allow_userinfo=True)
    assert result["content"] == RSS
    assert seen["Authorization"].startswith("Basic ")
    assert "gzip" in seen["Accept-Encoding"]
    # Credentials never in the returned final_url.
    assert "pass" not in result["final_url"]


def test_userinfo_still_rejected_by_default():
    try:
        fetch_feed_safely(
            "https://user:pass@feeds.example.com/paid.xml",
            resolver=lambda h, p: ["93.184.216.34"],
            connector=lambda *a: object())
        raise AssertionError("should reject")
    except FeedCheckError as exc:
        assert "username or password" in str(exc)


def test_compact_cards_and_honest_dead_state():
    assert 'class="podsub"' in ENCORE
    assert "data-pod-sub-more" in ENCORE
    assert "Feed unreachable" in ENCORE
    assert "latest_episode_at" in ENCORE
    # Episodes stays the filled primary; Folder/Remove overflow only.
    assert ENCORE.count('data-pod-open-show') >= 1
    assert "bindPodSubActions" in ENCORE


def test_cron_refresh_and_meta_store():
    assert "/api/cron/podcasts-refresh" in MAIN
    assert "update_feed_meta" in MAIN and "update_feed_meta" in STORE
    assert "feed_status" in STORE and "latest_episode_title" in STORE
    # Generic toast gone from the feed route.
    assert "That feed could not be read. Check the address" not in MAIN


def test_cron_refresh_401_unauthenticated(monkeypatch):
    import main
    monkeypatch.setenv("KAIVOR_CRON_TOKEN", "cron-secret-test")
    client = main.app.test_client()
    assert client.post("/api/cron/podcasts-refresh",
                       json={}).status_code == 401
