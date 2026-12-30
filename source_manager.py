"""FP162 source manager: safely checking user-supplied RSS/Atom feeds.

A user-supplied feed URL is a classic SSRF (server-side request forgery)
surface: without care, ``http://169.254.169.254/`` (cloud metadata),
``http://127.0.0.1:8080/admin`` or a public hostname whose DNS points at
a private address would make this server fetch internal services on the
user's behalf.  The defences here, in order:

1.  Only ``http``/``https``, only on the default port for the scheme, no
    embedded username/password, and no ``localhost`` / ``.local`` /
    ``.internal`` hostnames.
2.  The hostname is resolved once and *every* returned address must be a
    globally routable IP (``ipaddress`` ``is_global``).  A single private,
    loopback, link-local, reserved, multicast or CGNAT address in the
    answer rejects the whole URL, so a DNS answer cannot smuggle an
    internal address in alongside a public one.  IP-literal hosts are
    checked the same way, without touching DNS.
3.  The TCP connection is then made to one of those *already validated*
    IP addresses directly -- the hostname is never re-resolved at connect
    time, which closes the DNS-rebinding (TOCTOU) hole where a second
    lookup returns a private address.  The original hostname is still
    sent in the ``Host`` header and, for HTTPS, used as the TLS
    ``server_hostname`` with default certificate verification, so virtual
    hosting and certificates behave exactly as for a normal request.
4.  Redirects are followed manually (max 3 by default) and each
    ``Location`` target goes through the full validation above, including
    DNS, before any connection is made to it.
5.  The response body read is capped (``max_bytes + 1``) so a hostile or
    broken server cannot stream unbounded data into memory, and only an
    HTTP 200 is accepted as a feed.

All failures raise :class:`FeedCheckError` with a plain-English message
that is safe to show to the user.
"""

from __future__ import annotations

import base64
import gzip
import html
import http.client
import inspect
import ipaddress
import re
import socket
import ssl
import zlib
from dataclasses import dataclass
from urllib.parse import urljoin, urlparse, urlunparse

__all__ = [
    "CATEGORIES",
    "FeedCheckError",
    "check_feed",
    "fetch_feed_safely",
    "resolve_validated_ips",
    "validate_feed_url",
]

#: Categories a user-added source can be filed under.
CATEGORIES = (
    "World",
    "Technology",
    "Android",
    "Deals",
    "Culture",
    "Business",
    "Science",
    "UK",
    "Sport",
)

_DEFAULT_PORTS = {"http": 80, "https": 443}
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_USER_AGENT = "Kaivor-News/FP162"
_ACCEPT = (
    "application/rss+xml, application/atom+xml, application/xml, "
    "text/xml, */*;q=0.1"
)

# Hostname suffixes that only ever name local/internal machines.
_BLOCKED_SUFFIXES = (".localhost", ".local", ".internal")
# Labels of a hostname we are willing to resolve (after IDNA encoding).
_LABEL_RE = re.compile(r"^[a-z0-9_-]+$")
# Numeric-looking hosts that are not canonical IP literals, e.g.
# "2130706433", "0177.0.0.1" or "0x7f000001" -- all spellings of
# 127.0.0.1 that some resolvers happily accept.  Fail closed.
_NUMERIC_HOST_RE = re.compile(r"^(?:0[xX][0-9a-fA-F]+|[0-9]+)(?:\.(?:0[xX][0-9a-fA-F]+|[0-9]+))*$")
_TAG_RE = re.compile(r"<[^>]+>")


class FeedCheckError(Exception):
    """A feed URL was rejected, or fetching/parsing it failed.

    The message is plain English and safe to display to the user.
    """


@dataclass(frozen=True)
class _ValidatedURL:
    """A URL that passed validation, with its validated IP addresses."""

    normalized: str
    scheme: str
    hostname: str  # lowercased, IDNA-encoded, no brackets for IPv6
    port: int
    use_tls: bool
    path_and_query: str
    ips: tuple
    authorization: str = ""


def _ip_is_global(ip) -> bool:
    """True only for a globally routable address.

    ``is_global`` already excludes private, loopback, link-local,
    reserved, multicast and CGNAT (100.64.0.0/10) space.  For IPv6 forms
    that embed an IPv4 address (mapped, 6to4, Teredo) the embedded
    address must be global too, as a belt-and-braces check.
    """
    if not ip.is_global:
        return False
    for embedded in (
        getattr(ip, "ipv4_mapped", None),
        getattr(ip, "sixtofour", None),
    ):
        if embedded is not None and not embedded.is_global:
            return False
    teredo = getattr(ip, "teredo", None)
    if teredo is not None and not all(part.is_global for part in teredo):
        return False
    return True


def _check_ip_global(ip, hostname: str) -> str:
    """Return the canonical string for ``ip`` or raise FeedCheckError."""
    if not _ip_is_global(ip):
        raise FeedCheckError(
            "That address points to a private or internal network "
            "address (%s), so it cannot be used as a feed source." % ip
        )
    return str(ip)


def _normalise_hostname(hostname) -> str:
    """Lowercase/IDNA-encode a hostname, rejecting internal names.

    Returns the ASCII hostname (IPv6 literals without brackets, in
    canonical form).  Raises FeedCheckError for anything unusable.
    """
    if not hostname or not isinstance(hostname, str):
        raise FeedCheckError("That feed address is missing a host name.")
    host = hostname.strip().rstrip(".").lower()
    if not host:
        raise FeedCheckError("That feed address is missing a host name.")
    if "%" in host:
        # IPv6 zone ids ("fe80::1%eth0") and percent-encoded hosts have
        # no place in a public feed URL.
        raise FeedCheckError("That feed address has an invalid host name.")

    # IP literal?  Validate it directly; no DNS involved.
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        return _check_ip_global(ip, host)

    if _NUMERIC_HOST_RE.match(host):
        raise FeedCheckError(
            "That feed address has an invalid host name. "
            "Use the site's normal web address instead."
        )
    if host == "localhost" or host.endswith(_BLOCKED_SUFFIXES):
        raise FeedCheckError(
            "Local and internal addresses cannot be used as feed sources."
        )

    try:
        ascii_host = host.encode("idna").decode("ascii")
    except (UnicodeError, ValueError):
        raise FeedCheckError("That feed address has an invalid host name.")
    if len(ascii_host) > 253:
        raise FeedCheckError("That feed address has an invalid host name.")
    for label in ascii_host.split("."):
        if not label or len(label) > 63 or not _LABEL_RE.match(label):
            raise FeedCheckError(
                "That feed address has an invalid host name."
            )
    return ascii_host


def _call_resolver(resolver, hostname: str, port: int):
    """Call ``resolver`` honouring the ``socket.getaddrinfo`` contract.

    The documented contract is getaddrinfo's signature,
    ``resolver(host, port, family, type, proto, flags)``.  Simpler
    two-argument ``resolver(host, port)`` callables (handy in tests and
    for callers wrapping another DNS library) are also accepted; either
    may return getaddrinfo-style tuples or plain IP strings.
    """
    try:
        params = list(inspect.signature(resolver).parameters.values())
    except (TypeError, ValueError):
        params = []
    positional = [
        p
        for p in params
        if p.kind
        in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD, p.VAR_POSITIONAL)
    ]
    if any(p.kind is p.VAR_POSITIONAL for p in positional) or len(positional) >= 4:
        return resolver(hostname, port, 0, socket.SOCK_STREAM, 0, 0)
    if len(positional) == 3:
        return resolver(hostname, port, 0)
    if len(positional) == 1:
        return resolver(hostname)
    return resolver(hostname, port)


def _extract_ip_strings(results) -> list:
    """Pull IP strings out of a resolver result, failing closed.

    Accepts getaddrinfo tuples ``(family, type, proto, canonname,
    sockaddr)``, bare sockaddr tuples ``(ip, port, ...)`` and plain IP
    strings.  Anything unrecognised raises FeedCheckError rather than
    being silently skipped.
    """
    if results is None:
        return []
    if isinstance(results, (str, bytes)):
        results = [results]
    ips = []
    for item in results:
        if isinstance(item, bytes):
            item = item.decode("ascii", "replace")
        if isinstance(item, str):
            ips.append(item)
            continue
        if isinstance(item, (tuple, list)):
            # getaddrinfo shape: sockaddr is the fifth element.
            if len(item) >= 5 and isinstance(item[4], (tuple, list)) and item[4]:
                ips.append(str(item[4][0]))
                continue
            # Bare sockaddr shape: (ip, port, ...).
            if item and isinstance(item[0], str):
                ips.append(item[0])
                continue
        raise FeedCheckError(
            "Could not look up that feed address. "
            "Check the address and try again."
        )
    return ips


def resolve_validated_ips(hostname, port, resolver=None) -> list:
    """Resolve ``hostname`` and return its IP addresses as strings.

    Every resolved address must be globally routable; if any address is
    private/loopback/link-local/reserved/multicast/CGNAT the whole
    lookup is rejected.  IP-literal hostnames are validated directly
    without DNS.  ``resolver`` defaults to :func:`socket.getaddrinfo`
    (see :func:`_call_resolver` for the accepted signatures).

    Raises FeedCheckError with a plain-English message on any problem.
    """
    if not isinstance(port, int) or not 1 <= port <= 65535:
        raise FeedCheckError("That feed address has an invalid port.")
    host = _normalise_hostname(hostname)

    # IP literal: already checked global by _normalise_hostname.
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        return [str(ip)]

    lookup = resolver if resolver is not None else socket.getaddrinfo
    try:
        results = _call_resolver(lookup, host, port)
    except FeedCheckError:
        raise
    except (socket.gaierror, UnicodeError, OSError, ValueError):
        raise FeedCheckError(
            "Could not look up that feed address. "
            "Check the address and try again."
        )

    ips = []
    for raw in _extract_ip_strings(results):
        try:
            parsed = ipaddress.ip_address(raw.strip())
        except ValueError:
            raise FeedCheckError(
                "Could not look up that feed address. "
                "Check the address and try again."
            )
        canonical = _check_ip_global(parsed, host)
        if canonical not in ips:
            ips.append(canonical)
    if not ips:
        raise FeedCheckError(
            "Could not look up that feed address. "
            "Check the address and try again."
        )
    return ips


def _validate_and_resolve(url, resolver=None,
                          allow_userinfo=False) -> _ValidatedURL:
    """Validate ``url`` fully and resolve its host to validated IPs."""
    if not url or not isinstance(url, str):
        raise FeedCheckError("Please enter a feed address.")
    candidate = url.strip()
    if not candidate:
        raise FeedCheckError("Please enter a feed address.")
    if any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in candidate):
        raise FeedCheckError(
            "That feed address contains spaces or invalid characters."
        )
    if "\\" in candidate:
        # Browsers treat backslashes as slashes; urlparse does not.
        # Reject rather than let the two parsers disagree about the host.
        raise FeedCheckError("That feed address is not a valid web address.")

    try:
        parsed = urlparse(candidate)
    except ValueError:
        raise FeedCheckError("That feed address is not a valid web address.")

    scheme = parsed.scheme.lower()
    if scheme not in _DEFAULT_PORTS:
        raise FeedCheckError(
            "Feed addresses must start with http:// or https://."
        )
    authorization = ""
    if parsed.username is not None or parsed.password is not None:
        # FP182e: paid podcast feeds (e.g. Higherside Chats Plus)
        # carry HTTP Basic credentials in the feed URL itself, as
        # Pocket Casts exports them. Only callers that opt in get
        # them converted to an Authorization header; the SSRF
        # validation of the host is unchanged and the credentials
        # are never logged or returned.
        if not allow_userinfo:
            raise FeedCheckError(
                "Feed addresses must not contain a username or password."
            )
        from urllib.parse import unquote
        raw = "%s:%s" % (unquote(parsed.username or ""),
                         unquote(parsed.password or ""))
        authorization = "Basic " + base64.b64encode(
            raw.encode()).decode()
    try:
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        raise FeedCheckError("That feed address has an invalid port.")
    if not hostname:
        raise FeedCheckError("That feed address is missing a host name.")

    default_port = _DEFAULT_PORTS[scheme]
    if port is not None and port != default_port:
        raise FeedCheckError(
            "Feed addresses can only use the standard %s port (%d)."
            % (scheme, default_port)
        )

    host = _normalise_hostname(hostname)
    ips = resolve_validated_ips(host, default_port, resolver=resolver)

    path = parsed.path or "/"
    path_and_query = path + ("?" + parsed.query if parsed.query else "")
    netloc = "[%s]" % host if ":" in host else host
    normalized = urlunparse((scheme, netloc, path, "", parsed.query, ""))
    return _ValidatedURL(
        normalized=normalized,
        scheme=scheme,
        hostname=host,
        port=default_port,
        use_tls=scheme == "https",
        path_and_query=path_and_query,
        ips=tuple(ips),
        authorization=authorization,
    )


def validate_feed_url(url, resolver=None) -> str:
    """Validate a user-supplied feed URL and return it normalised.

    Normalisation lowercases the scheme and host, strips an explicit
    default port and drops any fragment.  The host is resolved (via
    ``resolver``, default :func:`socket.getaddrinfo`) and every resolved
    address must be globally routable; see the module docstring for the
    full SSRF rules.  Raises FeedCheckError on any problem.
    """
    return _validate_and_resolve(url, resolver=resolver).normalized


def _default_connector(ip, port, use_tls, server_hostname, timeout):
    """Connect to a validated ``ip`` directly, wrapping TLS if needed.

    ``ip`` is an address literal that has already been validated, so
    ``create_connection`` performs no DNS lookup here -- that is the DNS
    rebinding defence.  For HTTPS the certificate is verified against
    ``server_hostname`` (the original hostname) with the default trust
    store.
    """
    sock = socket.create_connection((ip, port), timeout=timeout)
    try:
        sock.settimeout(timeout)
        if use_tls:
            context = ssl.create_default_context()
            sock = context.wrap_socket(sock, server_hostname=server_hostname)
            sock.settimeout(timeout)
    except Exception:
        try:
            sock.close()
        except Exception:
            pass
        raise
    return sock


def _host_header(validated: _ValidatedURL) -> str:
    # Only default ports are allowed, so the port is never included.
    if ":" in validated.hostname:
        return "[%s]" % validated.hostname
    return validated.hostname


def _connection_error(exc: Exception) -> FeedCheckError:
    """Map a low-level connection failure to a plain-English error."""
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return FeedCheckError(
            "That feed took too long to respond. Try again in a moment."
        )
    if isinstance(exc, ssl.SSLError):
        return FeedCheckError(
            "Could not make a secure connection to that feed. "
            "Its security certificate may not be valid."
        )
    return FeedCheckError(
        "Could not connect to that feed. "
        "Check the address and try again."
    )


# FP221: robust content decoding. Real podcast CDNs mislabel
# encodings (deflate body labelled gzip, double gzip), truncate
# bodies mid-stream, or send brotli unasked. Try every codec the
# bytes could plausibly be, salvage a truncated stream's readable
# prefix (a partial RSS still parses its newest episodes), and
# cap decompressed size while decoding (zip-bomb guard).
def _try_decompress(data, wbits, max_bytes):
    obj = zlib.decompressobj(wbits)
    out = obj.decompress(data, max_bytes + 1)
    if len(out) > max_bytes:
        return out  # caller enforces the cap with a plain error
    out += obj.flush(max_bytes + 1 - len(out))
    return out


def _decode_once(data, hint, max_bytes):
    """One decoding layer; returns bytes or raises ValueError."""
    attempts = []
    if hint == "gzip" or data[:2] == b"\x1f\x8b":
        attempts.append(31)          # gzip wrapper
    if hint in ("deflate", "gzip", ""):
        attempts += [15, -15]        # zlib wrapper, raw deflate
    if hint == "gzip":
        attempts.append(-15)
    seen = set()
    last = None
    for wbits in attempts:
        if wbits in seen:
            continue
        seen.add(wbits)
        try:
            out = _try_decompress(data, wbits, max_bytes)
        except zlib.error as exc:
            last = exc
            continue
        if out:
            return out
        last = ValueError("empty after decompression")
    if hint == "br":
        try:
            import brotli
            return brotli.decompress(data)[:max_bytes + 1]
        except Exception as exc:
            last = exc
    if hint in ("zstd", "zstandard") or data[:4] == b"\x28\xb5\x2f\xfd":
        try:
            import zstandard
            return zstandard.ZstdDecompressor().decompress(
                data, max_output_size=max_bytes + 1)
        except Exception as exc:
            last = exc
    raise ValueError(str(last or "unknown encoding"))


def decode_content(content, encoding, max_bytes):
    """Decode a response body per Content-Encoding, tolerantly.

    Handles stacked encodings ("gzip, gzip"), mislabelled ones
    (magic-byte sniffing), and truncated streams (salvaged prefix
    from decompressobj, which yields everything up to the cut).
    Raises FeedCheckError only when nothing readable comes out.
    """
    data = bytes(content or b"")
    hints = [h.strip() for h in str(encoding or "").lower().split(",")
             if h.strip() and h.strip() != "identity"]
    # Encodings are listed in the order applied; undo in reverse.
    layers = list(reversed(hints))
    if not layers and data[:2] == b"\x1f\x8b":
        layers = ["gzip"]
    for _ in range(3):  # double encoding happens; triple is a loop
        if not layers:
            break
        hint = layers.pop(0)
        try:
            data = _decode_once(data, hint, max_bytes)
        except ValueError:
            raise FeedCheckError(
                "That feed arrived compressed but could not "
                "be unpacked. Try again in a moment.")
        # Still compressed underneath? Sniff and keep going.
        if not layers and data[:2] == b"\x1f\x8b":
            layers = ["gzip"]
    return data


def fetch_feed_safely(
    url,
    timeout=8,
    max_bytes=2_000_000,
    max_redirects=3,
    resolver=None,
    connector=None,
    user_agent=None,
    accept=None,
    truncate_ok=False,
    allow_userinfo=False,
    byte_range=None,
    accept_encoding=None,
) -> dict:
    """Fetch ``url`` with the SSRF defences in the module docstring.

    Connects to a validated IP address directly (never re-resolving the
    hostname), sending the original ``Host`` header and, for HTTPS,
    verifying the certificate against the original hostname.  Redirects
    (301/302/303/307/308) are followed manually, re-validating each
    target in full before connecting.  The body is capped at
    ``max_bytes``; anything larger, any non-200 final status, and any
    timeout/connection failure raises FeedCheckError.

    ``connector`` is a test seam: ``connector(ip, port, use_tls,
    server_hostname, timeout)`` must return a connected socket-like
    object.  It defaults to a real socket (+ TLS) connection.

    Returns ``{"final_url": str, "status": 200, "content": bytes}``.

    FP165: ``user_agent``/``accept`` override the feed defaults
    (article-page fetching for og:image), and ``truncate_ok``
    returns the first ``max_bytes`` of an oversized body instead
    of failing — og tags live in <head>, so a huge article body
    must not sink the lookup. Feed checking keeps the strict
    default behaviour.
    """
    if not timeout or timeout <= 0:
        raise FeedCheckError("That feed check was not set up correctly.")
    if max_bytes is None or max_bytes < 0:
        raise FeedCheckError("That feed check was not set up correctly.")
    if max_redirects is None or max_redirects < 0:
        raise FeedCheckError("That feed check was not set up correctly.")
    if byte_range is not None:
        try:
            range_start, range_end = int(byte_range[0]), int(byte_range[1])
        except (TypeError, ValueError, IndexError):
            raise FeedCheckError(
                "That feed check was not set up correctly.")
        if range_start < 0 or range_end < range_start:
            raise FeedCheckError(
                "That feed check was not set up correctly.")
        byte_range = (range_start, range_end)
    connect = connector if connector is not None else _default_connector

    current_url = url
    redirects = 0
    while True:
        # Full validation + DNS for this hop, before any connection.
        validated = _validate_and_resolve(
            current_url, resolver=resolver,
            allow_userinfo=allow_userinfo)
        headers = {
            "Host": _host_header(validated),
            "User-Agent": user_agent or _USER_AGENT,
            "Accept": accept or _ACCEPT,
            # FP182e: many podcast hosts only serve (or only serve
            # quickly) compressed feeds; identity made big feeds
            # blow the byte cap. Decompressed below with the same cap.
            # FP182h: a byte range must address the raw file, so no
            # content-encoding negotiation on ranged requests.
            "Accept-Encoding": (accept_encoding or
                                ("identity" if byte_range
                                 else "gzip, deflate")),
            "Connection": "close",
        }
        if byte_range:
            # Sent on every hop: redirectors (podtrac/megaphone)
            # pass it through or ignore it; the final host honours
            # it with 206, or ignores it with a plain 200 which the
            # caller detects via range_honored=False.
            headers["Range"] = "bytes=%d-%d" % byte_range
        if validated.authorization and redirects == 0:
            # Basic credentials only to the host they were written
            # for; never forwarded across a redirect.
            headers["Authorization"] = validated.authorization

        conn = None
        response = None
        last_error = None
        # Try each validated IP in turn; all of them are global, so
        # falling through to the next is safe.  Once a response arrives
        # it is handled definitively below (no retry on HTTP errors).
        for ip in validated.ips:
            try:
                sock = connect(
                    ip,
                    validated.port,
                    validated.use_tls,
                    validated.hostname,
                    timeout,
                )
                if sock is None:
                    raise OSError("connector returned no socket")
                conn = http.client.HTTPConnection(
                    validated.hostname, validated.port, timeout=timeout
                )
                # Pre-connected socket: http.client will not connect (or
                # resolve anything) itself.
                conn.sock = sock
                conn.request("GET", validated.path_and_query, headers=headers)
                response = conn.getresponse()
                break
            except FeedCheckError:
                if conn is not None:
                    conn.close()
                raise
            except (OSError, http.client.HTTPException) as exc:
                last_error = _connection_error(exc)
                if conn is not None:
                    try:
                        conn.close()
                    except Exception:
                        pass
                    conn = None
                continue
        if response is None:
            raise last_error or FeedCheckError(
                "Could not connect to that feed. "
                "Check the address and try again."
            )

        try:
            status = response.status
            if status in _REDIRECT_STATUSES:
                location = response.getheader("Location")
                if not location:
                    raise FeedCheckError(
                        "The feed server returned HTTP %d without saying "
                        "where to go next." % status
                    )
                if redirects >= max_redirects:
                    raise FeedCheckError(
                        "That feed redirected too many times. "
                        "Check the address and try again."
                    )
                redirects += 1
                current_url = urljoin(validated.normalized, location.strip())
                continue
            if status != 200 and not (byte_range and status == 206):
                if status == 416:
                    raise FeedCheckError(
                        "The feed server returned HTTP 416 "
                        "(range not satisfiable).")
                reason = (response.reason or "").strip()
                raise FeedCheckError(
                    "The feed server returned HTTP %d%s. "
                    "Check the address and try again."
                    % (status, (" " + reason) if reason else "")
                )
            content_length = response.getheader("Content-Length")
            if content_length is not None:
                try:
                    declared = int(content_length)
                except (TypeError, ValueError):
                    declared = None
                if (declared is not None and declared > max_bytes
                        and not truncate_ok):
                    raise FeedCheckError(
                        "That feed is too large to check "
                        "(over %d bytes)." % max_bytes
                    )
            # FP221: read to EOF in chunks. A single read(amt) can
            # return a short body on some chunked responses, and a
            # truncated gzip then fails to unpack (Rogan/Megaphone,
            # 30 Dec). IncompleteRead keeps its partial bytes: a
            # salvaged prefix still decodes/parses usefully.
            chunks = []
            total = 0
            try:
                while total <= max_bytes:
                    chunk = response.read(min(262144,
                                              max_bytes + 1 - total))
                    if not chunk:
                        break
                    chunks.append(chunk)
                    total += len(chunk)
            except http.client.IncompleteRead as exc:
                if exc.partial:
                    chunks.append(exc.partial)
                if not chunks:
                    raise _connection_error(exc)
            except (OSError, http.client.HTTPException) as exc:
                raise _connection_error(exc)
            content = b"".join(chunks)
            encoding = (response.getheader("Content-Encoding")
                        or "").lower()
            content = decode_content(content, encoding, max_bytes)
            if len(content) > max_bytes and not truncate_ok:
                raise FeedCheckError(
                    "That feed is too large to check "
                    "(over %d bytes)." % max_bytes
                )
            content_range = response.getheader("Content-Range") or ""
            total_bytes = None
            range_match = re.search(r"/(\d+)\s*$", content_range)
            if range_match:
                total_bytes = int(range_match.group(1))
            return {
                "final_url": validated.normalized,
                "status": status,
                "content": content[:max_bytes],
                # FP182h: ranged-download bookkeeping for chunked
                # podcast transcription. range_honored False means
                # the server ignored Range and sent the whole file
                # (still capped by max_bytes above).
                "range_honored": bool(byte_range and status == 206),
                "content_range": content_range,
                "total_bytes": total_bytes,
            }
        finally:
            try:
                conn.close()
            except Exception:
                pass


def _clean_text(value, limit=None) -> str:
    """Strip markup/entities and collapse whitespace in feed text."""
    if not value:
        return ""
    text = html.unescape(str(value))
    text = _TAG_RE.sub(" ", text)
    text = " ".join(text.split())
    if limit is not None and len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text


def check_feed(url, **fetch_kwargs) -> dict:
    """Fetch ``url`` safely and confirm it is a readable RSS/Atom feed.

    Extra keyword arguments are passed to :func:`fetch_feed_safely`
    (``timeout``, ``max_bytes``, ``max_redirects``, ``resolver``,
    ``connector``).  Returns ``{"ok": True, "final_url", "item_count",
    "sample_headline", "feed_title"}`` where the sample headline is the
    first entry's title, cleaned and truncated to 160 characters.
    Raises FeedCheckError if the address does not return a readable feed
    with at least one entry.
    """
    result = fetch_feed_safely(url, **fetch_kwargs)

    try:
        import feedparser
    except ImportError:
        raise FeedCheckError(
            "Feed checking is unavailable right now. Try again later."
        )

    parsed = feedparser.parse(result["content"])
    entries = getattr(parsed, "entries", None) or []
    if not entries:
        # Covers both a clean parse with zero entries and a bozo
        # (malformed) document with nothing usable in it.
        raise FeedCheckError(
            "That address did not return a readable RSS/Atom feed. "
            "Check the address points directly at a feed and try again."
        )

    feed = getattr(parsed, "feed", None) or {}
    first = entries[0]
    first_title = first.get("title", "") if hasattr(first, "get") else ""
    feed_title = feed.get("title", "") if hasattr(feed, "get") else ""
    return {
        "ok": True,
        "final_url": result["final_url"],
        "item_count": len(entries),
        "sample_headline": _clean_text(first_title, limit=160),
        "feed_title": _clean_text(feed_title),
    }
