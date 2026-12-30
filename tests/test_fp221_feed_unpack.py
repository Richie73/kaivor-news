"""FP221: compressed-feed unpack fix (Rogan/Megaphone, 30 Dec 2026).

Audit found 36/37 readable; The Joe Rogan Experience failed with
"arrived compressed but could not be unpacked" from Cloud Run while
the same feed decoded fine elsewhere. Decoder now tolerates
mislabelled/stacked/truncated bodies, fetch_feed falls back to
identity encoding, and the error toast names the show.
"""
import gzip
import pathlib
import zlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
XML = b'<?xml version="1.0"?><rss><channel><title>Show</title>' + b"<item>episode title here</item>" * 2000 + b"</channel></rss>"


def _decode(data, enc):
    import sys
    sys.path.insert(0, str(ROOT))
    from source_manager import decode_content
    return decode_content(data, enc, 48_000_000)


def test_gzip_roundtrip():
    assert _decode(gzip.compress(XML), "gzip") == XML


def test_double_gzip():
    assert _decode(gzip.compress(gzip.compress(XML)), "gzip, gzip") == XML
    assert _decode(gzip.compress(gzip.compress(XML)), "gzip") == XML


def test_mislabelled_deflate_as_gzip():
    assert _decode(zlib.compress(XML), "gzip") == XML
    raw = zlib.compressobj(9, zlib.DEFLATED, -15)
    assert _decode(raw.compress(XML) + raw.flush(), "gzip") == XML


def test_truncated_gzip_salvages_prefix():
    body = gzip.compress(XML)
    out = _decode(body[: len(body) // 2], "gzip")
    assert out.startswith(b'<?xml') and len(out) > 100


def test_identity_and_plain():
    assert _decode(XML, "") == XML
    assert _decode(XML, "identity") == XML


def test_garbage_still_plain_error():
    import sys
    sys.path.insert(0, str(ROOT))
    from source_manager import FeedCheckError
    try:
        _decode(b"\x1f\x8bnotgzipatall", "gzip")
        raise AssertionError("should have raised")
    except FeedCheckError as exc:
        assert "could not be unpacked" in str(exc)


def test_identity_fallback_and_named_toast_wiring():
    pod = (ROOT / "podcasts.py").read_text()
    assert 'accept_encoding=encoding' in pod and '"identity"' in pod
    tpl = (ROOT / "templates/genretube.html").read_text()
    assert tpl.count("data-pod-show-title") >= 3  # FP229 removed a shelf
    assert "b.dataset.podShowTitle" in tpl
    assert "{#" not in tpl
    sw = (ROOT / "static/service-worker.js").read_text()
    assert "fp229-v1" in sw
