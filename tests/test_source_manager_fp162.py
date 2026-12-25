"""FP162: SSRF-safe source manager (source_manager.py).

Unit tests only -- no network.  DNS is replaced with fake resolvers
returning chosen addresses and connections with a fake connector that
hands http.client a socket-like object backed by a canned response, so
the real request/response/redirect handling is exercised without ever
opening a socket.
"""
import io
import os
import socket
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import source_manager
from source_manager import (
    CATEGORIES,
    FeedCheckError,
    check_feed,
    fetch_feed_safely,
    resolve_validated_ips,
    validate_feed_url,
)

GLOBAL_IP = "93.184.216.34"
GLOBAL_IP_2 = "93.184.216.35"

SAMPLE_RSS = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
<title>Example &amp; News</title>
<link>https://example.com/</link>
<description>Sample feed</description>
<item><title>First &lt;b&gt;headline&lt;/b&gt; here</title>
<link>https://example.com/1</link></item>
<item><title>Second headline</title>
<link>https://example.com/2</link></item>
</channel></rss>
"""


# ---------------------------------------------------------------- fakes

def resolver_returning(*ips):
    """getaddrinfo-shaped fake resolver returning exactly ``ips``."""
    def _resolver(host, port, family=0, socktype=0, proto=0, flags=0):
        return [
            (
                socket.AF_INET6 if ":" in ip else socket.AF_INET,
                socket.SOCK_STREAM,
                6,
                "",
                (ip, port),
            )
            for ip in ips
        ]
    return _resolver


def resolver_by_host(mapping):
    """Fake resolver keyed by hostname; unknown hosts fail lookup."""
    def _resolver(host, port, family=0, socktype=0, proto=0, flags=0):
        if host not in mapping:
            raise socket.gaierror("unknown host %s" % host)
        return resolver_returning(*mapping[host])(host, port)
    return _resolver


def exploding_resolver(host, port, family=0, socktype=0, proto=0, flags=0):
    raise AssertionError("DNS must not be consulted for this URL")


class FakeSocket:
    """Socket-like object serving one canned HTTP response."""

    def __init__(self, response_bytes):
        self._response = response_bytes
        self.sent = b""
        self.closed = False
        self.timeout = None

    def sendall(self, data):
        self.sent += data

    def makefile(self, mode, *args, **kwargs):
        return io.BytesIO(self._response)

    def settimeout(self, timeout):
        self.timeout = timeout

    def close(self):
        self.closed = True


def http_response(status=200, reason="OK", body=b"", headers=None):
    lines = ["HTTP/1.1 %d %s" % (status, reason)]
    hdrs = dict(headers or {})
    hdrs.setdefault("Content-Length", str(len(body)))
    hdrs.setdefault("Connection", "close")
    lines += ["%s: %s" % item for item in hdrs.items()]
    return ("\r\n".join(lines) + "\r\n\r\n").encode("ascii") + body


def connector_returning(*responses, calls=None, sockets=None):
    """Fake connector seam serving queued responses, recording calls."""
    queue = list(responses)

    def _connector(ip, port, use_tls, server_hostname, timeout):
        if calls is not None:
            calls.append((ip, port, use_tls, server_hostname, timeout))
        sock = FakeSocket(queue.pop(0))
        if sockets is not None:
            sockets.append(sock)
        return sock

    return _connector


# ------------------------------------------------------- validate: reject

@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/feed",
        "http://127.0.0.1:80/feed",
        "https://10.0.0.5/feed",
        "http://192.168.1.1/feed",
        "http://172.16.0.9/feed",
        "http://169.254.169.254/latest/meta-data/",
        "http://100.64.1.1/feed",          # CGNAT shared address space
        "http://0.0.0.0/feed",
        "http://[::1]/feed",
        "http://[fe80::1]/feed",
        "http://[fd00::1]/feed",
        "http://2130706433/feed",          # 127.0.0.1 as a bare integer
        "http://0x7f000001/feed",          # ... and in hex
    ],
)
def test_private_ip_literal_rejected_without_dns(url):
    with pytest.raises(FeedCheckError):
        validate_feed_url(url, resolver=exploding_resolver)


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost/feed",
        "https://localhost:443/feed",
        "http://sub.localhost/feed",
        "http://printer.local/feed",
        "https://wiki.internal/feed",
        "http://LOCALHOST./feed",
    ],
)
def test_localhost_and_internal_names_rejected(url):
    with pytest.raises(FeedCheckError):
        validate_feed_url(url, resolver=resolver_returning(GLOBAL_IP))


@pytest.mark.parametrize(
    "url",
    [
        "https://user:secret@example.com/feed",
        "https://user@example.com/feed",
        "http://@example.com/feed",
    ],
)
def test_credentials_rejected(url):
    with pytest.raises(FeedCheckError, match="username or password"):
        validate_feed_url(url, resolver=resolver_returning(GLOBAL_IP))


@pytest.mark.parametrize(
    "url",
    [
        "ftp://example.com/feed",
        "file:///etc/passwd",
        "gopher://example.com/feed",
        "example.com/feed",
        "//example.com/feed",
        "",
        "   ",
    ],
)
def test_non_http_rejected(url):
    with pytest.raises(FeedCheckError):
        validate_feed_url(url, resolver=resolver_returning(GLOBAL_IP))


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com:8443/feed",
        "http://example.com:8080/feed",
        "https://example.com:80/feed",    # http's port on an https URL
        "http://example.com:443/feed",
        "http://127.0.0.1:8080/admin",
    ],
)
def test_non_default_port_rejected(url):
    with pytest.raises(FeedCheckError):
        validate_feed_url(url, resolver=resolver_returning(GLOBAL_IP))


@pytest.mark.parametrize(
    "ips",
    [
        ("10.1.2.3",),
        ("127.0.0.1",),
        ("169.254.169.254",),
        ("100.64.0.1",),
        ("::1",),
    ],
)
def test_dns_resolving_to_private_rejected(ips):
    with pytest.raises(FeedCheckError):
        validate_feed_url(
            "https://sneaky.example.com/feed",
            resolver=resolver_returning(*ips),
        )


def test_dns_mixed_global_and_private_rejected():
    # One public address must not launder a private one in the answer.
    with pytest.raises(FeedCheckError):
        validate_feed_url(
            "https://mixed.example.com/feed",
            resolver=resolver_returning(GLOBAL_IP, "192.168.0.1"),
        )
    with pytest.raises(FeedCheckError):
        resolve_validated_ips(
            "mixed.example.com",
            443,
            resolver=resolver_returning("10.0.0.1", GLOBAL_IP),
        )


def test_dns_failure_is_plain_error():
    def failing(host, port, family=0, socktype=0, proto=0, flags=0):
        raise socket.gaierror("no such host")

    with pytest.raises(FeedCheckError, match="Could not look up"):
        validate_feed_url("https://nope.example.com/feed", resolver=failing)


def test_missing_hostname_rejected():
    with pytest.raises(FeedCheckError):
        validate_feed_url("https:///feed", resolver=exploding_resolver)


# -------------------------------------------------------- validate: accept

def test_valid_url_normalized():
    assert validate_feed_url(
        "HTTPS://EXAMPLE.COM.:443/feed.xml?x=1#section",
        resolver=resolver_returning(GLOBAL_IP),
    ) == "https://example.com/feed.xml?x=1"
    assert validate_feed_url(
        "http://Example.com:80/news",
        resolver=resolver_returning(GLOBAL_IP),
    ) == "http://example.com/news"
    assert validate_feed_url(
        "https://example.com",
        resolver=resolver_returning(GLOBAL_IP),
    ) == "https://example.com/"


def test_valid_global_ip_literal_accepted_without_dns():
    assert validate_feed_url(
        "https://%s:443/feed" % GLOBAL_IP, resolver=exploding_resolver
    ) == "https://%s/feed" % GLOBAL_IP
    assert validate_feed_url(
        "http://[2606:4700:4700::1111]/feed", resolver=exploding_resolver
    ) == "http://[2606:4700:4700::1111]/feed"


def test_resolve_validated_ips_dedupes_and_keeps_order():
    assert resolve_validated_ips(
        "example.com",
        443,
        resolver=resolver_returning(GLOBAL_IP, GLOBAL_IP_2, GLOBAL_IP),
    ) == [GLOBAL_IP, GLOBAL_IP_2]


def test_categories():
    assert CATEGORIES == (
        "World", "Technology", "Android", "Deals", "Culture",
        "Business", "Science", "UK", "Sport",
    )


# ------------------------------------------------------------------ fetch

def test_fetch_connects_to_validated_ip_with_host_header():
    calls, sockets = [], []
    result = fetch_feed_safely(
        "https://example.com/feed.xml",
        resolver=resolver_returning(GLOBAL_IP),
        connector=connector_returning(
            http_response(body=SAMPLE_RSS), calls=calls, sockets=sockets
        ),
    )
    assert result == {
        "final_url": "https://example.com/feed.xml",
        "status": 200,
        "content": SAMPLE_RSS,
    }
    # Connected to the validated IP (no re-resolution), TLS on, and the
    # original hostname kept for SNI / certificate verification.
    assert calls == [(GLOBAL_IP, 443, True, "example.com", 8)]
    sent = sockets[0].sent.decode("iso-8859-1")
    assert sent.startswith("GET /feed.xml HTTP/1.1")
    assert "Host: example.com" in sent
    assert "User-Agent: Kaivor-News/FP162" in sent
    assert "Accept-Encoding: gzip, deflate" in sent


def test_fetch_http_uses_plain_connection():
    calls = []
    fetch_feed_safely(
        "http://example.com/feed",
        resolver=resolver_returning(GLOBAL_IP),
        connector=connector_returning(
            http_response(body=b"ok"), calls=calls
        ),
    )
    assert calls == [(GLOBAL_IP, 80, False, "example.com", 8)]


def test_fetch_follows_redirect_and_revalidates():
    calls = []
    result = fetch_feed_safely(
        "https://example.com/old",
        resolver=resolver_by_host(
            {"example.com": (GLOBAL_IP,), "feeds.example.com": (GLOBAL_IP_2,)}
        ),
        connector=connector_returning(
            http_response(
                301, "Moved Permanently",
                headers={"Location": "https://feeds.example.com/new"},
            ),
            http_response(body=SAMPLE_RSS),
            calls=calls,
        ),
    )
    assert result["final_url"] == "https://feeds.example.com/new"
    assert result["content"] == SAMPLE_RSS
    assert [call[0] for call in calls] == [GLOBAL_IP, GLOBAL_IP_2]
    assert [call[3] for call in calls] == ["example.com", "feeds.example.com"]


def test_fetch_follows_relative_redirect():
    result = fetch_feed_safely(
        "https://example.com/old",
        resolver=resolver_returning(GLOBAL_IP),
        connector=connector_returning(
            http_response(302, "Found", headers={"Location": "/new?y=2"}),
            http_response(body=b"feed"),
        ),
    )
    assert result["final_url"] == "https://example.com/new?y=2"


def test_redirect_to_private_ip_literal_rejected():
    calls = []
    with pytest.raises(FeedCheckError):
        fetch_feed_safely(
            "https://example.com/feed",
            resolver=resolver_returning(GLOBAL_IP),
            connector=connector_returning(
                http_response(
                    302, "Found",
                    headers={"Location": "http://127.0.0.1/admin"},
                ),
                http_response(body=b"should never be fetched"),
                calls=calls,
            ),
        )
    # The redirect target was rejected before any second connection.
    assert len(calls) == 1


def test_redirect_to_hostname_resolving_private_rejected():
    calls = []
    with pytest.raises(FeedCheckError):
        fetch_feed_safely(
            "https://example.com/feed",
            resolver=resolver_by_host(
                {
                    "example.com": (GLOBAL_IP,),
                    "internal.example.com": ("10.0.0.5",),
                }
            ),
            connector=connector_returning(
                http_response(
                    307, "Temporary Redirect",
                    headers={"Location": "https://internal.example.com/x"},
                ),
                http_response(body=b"should never be fetched"),
                calls=calls,
            ),
        )
    assert len(calls) == 1


def test_redirect_loop_rejected():
    redirect = http_response(
        302, "Found", headers={"Location": "https://example.com/feed"}
    )
    with pytest.raises(FeedCheckError, match="redirected too many times"):
        fetch_feed_safely(
            "https://example.com/feed",
            max_redirects=3,
            resolver=resolver_returning(GLOBAL_IP),
            connector=connector_returning(*([redirect] * 6)),
        )


def test_non_200_mentions_http_status():
    with pytest.raises(FeedCheckError, match="HTTP 404"):
        fetch_feed_safely(
            "https://example.com/missing",
            resolver=resolver_returning(GLOBAL_IP),
            connector=connector_returning(
                http_response(404, "Not Found", body=b"nope")
            ),
        )


def test_oversize_body_rejected():
    with pytest.raises(FeedCheckError, match="too large"):
        fetch_feed_safely(
            "https://example.com/feed",
            max_bytes=10,
            resolver=resolver_returning(GLOBAL_IP),
            connector=connector_returning(http_response(body=b"x" * 11)),
        )


def test_oversize_declared_content_length_rejected():
    # Server declares more than the cap even though the body is short.
    response = http_response(
        body=b"short", headers={"Content-Length": "999999"}
    )
    with pytest.raises(FeedCheckError, match="too large"):
        fetch_feed_safely(
            "https://example.com/feed",
            max_bytes=100,
            resolver=resolver_returning(GLOBAL_IP),
            connector=connector_returning(response),
        )


def test_body_exactly_at_cap_accepted():
    result = fetch_feed_safely(
        "https://example.com/feed",
        max_bytes=5,
        resolver=resolver_returning(GLOBAL_IP),
        connector=connector_returning(http_response(body=b"12345")),
    )
    assert result["content"] == b"12345"


def test_connection_timeout_is_plain_error():
    def timing_out(ip, port, use_tls, server_hostname, timeout):
        raise socket.timeout("timed out")

    with pytest.raises(FeedCheckError, match="too long"):
        fetch_feed_safely(
            "https://example.com/feed",
            resolver=resolver_returning(GLOBAL_IP),
            connector=timing_out,
        )


def test_connection_refused_is_plain_error():
    def refusing(ip, port, use_tls, server_hostname, timeout):
        raise ConnectionRefusedError("refused")

    with pytest.raises(FeedCheckError, match="Could not connect"):
        fetch_feed_safely(
            "https://example.com/feed",
            resolver=resolver_returning(GLOBAL_IP),
            connector=refusing,
        )


# -------------------------------------------------------------- check_feed

def test_check_feed_parses_sample_rss(monkeypatch):
    seen = {}

    def fake_fetch(url, **kwargs):
        seen["url"] = url
        seen["kwargs"] = kwargs
        return {
            "final_url": "https://example.com/feed.xml",
            "status": 200,
            "content": SAMPLE_RSS,
        }

    monkeypatch.setattr(source_manager, "fetch_feed_safely", fake_fetch)
    result = check_feed("https://example.com/feed.xml", timeout=5)
    assert seen == {"url": "https://example.com/feed.xml",
                    "kwargs": {"timeout": 5}}
    assert result["ok"] is True
    assert result["final_url"] == "https://example.com/feed.xml"
    assert result["item_count"] == 2
    assert result["feed_title"] == "Example & News"
    # Markup in the headline is cleaned away.
    assert result["sample_headline"] == "First headline here"


def test_check_feed_end_to_end_with_fakes():
    result = check_feed(
        "https://example.com/feed.xml",
        resolver=resolver_returning(GLOBAL_IP),
        connector=connector_returning(http_response(body=SAMPLE_RSS)),
    )
    assert result["ok"] is True
    assert result["item_count"] == 2
    assert result["sample_headline"] == "First headline here"


@pytest.mark.parametrize(
    "content",
    [
        b"<html><body>Just a web page</body></html>",
        b"not a feed at all",
        b"",
        # Well-formed feed, but with no entries.
        b'<?xml version="1.0"?><rss version="2.0"><channel>'
        b"<title>Empty</title></channel></rss>",
    ],
)
def test_check_feed_invalid_feed_raises(monkeypatch, content):
    monkeypatch.setattr(
        source_manager,
        "fetch_feed_safely",
        lambda url, **kwargs: {
            "final_url": url, "status": 200, "content": content,
        },
    )
    with pytest.raises(
        FeedCheckError,
        match="did not return a readable RSS/Atom feed",
    ):
        check_feed("https://example.com/feed.xml")


def test_check_feed_headline_truncated_to_160(monkeypatch):
    long_title = "word " * 60  # 300 chars once cleaned
    rss = (
        '<?xml version="1.0"?><rss version="2.0"><channel>'
        "<title>T</title><item><title>%s</title></item>"
        "</channel></rss>" % long_title
    ).encode("utf-8")
    monkeypatch.setattr(
        source_manager,
        "fetch_feed_safely",
        lambda url, **kwargs: {
            "final_url": url, "status": 200, "content": rss,
        },
    )
    result = check_feed("https://example.com/feed.xml")
    assert len(result["sample_headline"]) <= 160
    assert result["sample_headline"].endswith("…")
