"""FP196 free live prices (Finnhub free tier)."""
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import investing_store as inv  # noqa: E402

HTML = (ROOT / "templates" / "investing.html").read_text()
MAIN = (ROOT / "main.py").read_text()
SW = (ROOT / "static" / "service-worker.js").read_text()

# Wed 2026-12-30 15:00 UTC = 10:00 New York, market open.
OPEN_TS = 1798642800
# Sat 2026-12-26 15:00 UTC, market closed.
CLOSED_TS = 1798297200


def quote(ts):
    return {"c": 190.5, "d": 2.5, "dp": 1.33, "h": 192.0,
            "l": 188.0, "o": 189.0, "pc": 188.0, "t": ts}


def test_quote_live_when_open_and_fresh():
    facts = inv.parse_finnhub_quote(quote(OPEN_TS - 60), OPEN_TS)
    assert facts["kind"] == "live"
    assert facts["label"] == "Live"
    assert facts["price"] == 190.5
    assert facts["day_change_pct"] == 1.33
    assert "Finnhub" in facts["source"]


def test_quote_market_closed_labelled():
    facts = inv.parse_finnhub_quote(quote(CLOSED_TS - 3600), CLOSED_TS)
    assert facts["kind"] == "last"
    assert facts["label"].startswith("Market closed · last price")


def test_quote_stale_during_hours_is_not_live():
    facts = inv.parse_finnhub_quote(quote(OPEN_TS - 7200), OPEN_TS)
    assert facts["kind"] == "last"


def test_quote_empty_is_none():
    assert inv.parse_finnhub_quote({"c": 0, "t": OPEN_TS}, OPEN_TS) is None
    assert inv.parse_finnhub_quote({}, OPEN_TS) is None


def test_fetch_live_cached_and_rate_safe():
    inv._live_cache.update(at=0.0, data=None, key_last4="")
    calls = []

    def fetch(symbol):
        calls.append(symbol)
        return quote(OPEN_TS - 30)

    out = inv.fetch_live_prices("testkey1234", fetcher=fetch, now=OPEN_TS)
    assert set(out) == set(inv.LIVE_SYMBOLS)
    assert len(calls) == len(inv.LIVE_SYMBOLS)  # under 60/min free limit
    again = inv.fetch_live_prices("testkey1234", fetcher=fetch,
                                  now=OPEN_TS + 30)
    assert again == out and len(calls) == len(inv.LIVE_SYMBOLS)


def test_fetch_live_no_key_and_rejected_key():
    assert inv.fetch_live_prices("") == {}
    inv._live_cache.update(at=0.0, data=None, key_last4="")

    def fetch(symbol):
        raise inv.FinnhubError(401)

    assert inv.fetch_live_prices("badkey9999", fetcher=fetch,
                                 now=OPEN_TS) == {}


def test_merge_live_wins_delayed_labelled():
    delayed = {"NVDA": {"price": 180.0, "date": "24 Dec 2026",
                        "month_change_pct": 4.0},
               "MU": {"price": 90.0, "date": "24 Dec 2026",
                      "month_change_pct": -2.0}}
    live = {"NVDA": inv.parse_finnhub_quote(quote(OPEN_TS - 60), OPEN_TS)}
    merged = inv.merge_prices(live, delayed)
    assert merged["NVDA"]["kind"] == "live"
    assert merged["NVDA"]["month_change_pct"] == 4.0  # carried across
    assert merged["MU"]["kind"] == "delayed"
    assert merged["MU"]["label"] == "Delayed · 24 Dec 2026"


def test_key_test_plain_errors():
    ok, msg = inv.test_finnhub_key(
        "k", fetcher=lambda s: quote(OPEN_TS - 30), now=OPEN_TS)
    assert ok and "Live prices work" in msg

    def rejected(symbol):
        raise inv.FinnhubError(401)

    ok, msg = inv.test_finnhub_key("k", fetcher=rejected, now=OPEN_TS)
    assert not ok and "rejected that key" in msg

    def limited(symbol):
        raise inv.FinnhubError(429)

    ok, msg = inv.test_finnhub_key("k", fetcher=limited, now=OPEN_TS)
    assert not ok and "rate limit" in msg
    ok, msg = inv.test_finnhub_key("")
    assert not ok and "No live-prices key saved" in msg


def test_secret_roundtrip_and_tamper(monkeypatch):
    monkeypatch.setenv("KAIVOR_SESSION_SECRET", "test-seed")
    blob = inv.encrypt_investing_secret("finnhub-key-abcd")
    assert "finnhub-key-abcd" not in blob
    assert inv.decrypt_investing_secret(blob) == "finnhub-key-abcd"
    assert inv.decrypt_investing_secret(blob[:-4] + "AAAA") == ""


def test_endpoints_pin_guarded_no_cron():
    for name in ("api_investing_live_key_save",
                 "api_investing_live_key_clear",
                 "api_investing_live_key_test"):
        assert f'"{name}"' in MAIN  # guarded mutations set
    assert '"/api/investing/live-key"' in MAIN
    assert '"/api/investing/live-key/test"' in MAIN
    assert '"/api/investing/prices"' in MAIN
    # No cron bypass on the key endpoints.
    seg = MAIN.split("FP196 free live prices")[1].split("FP182")[0]
    assert "KAIVOR_CRON_TOKEN" not in seg
    assert "check_mutation_access" in seg  # prices GET


def test_panel_and_refresh_in_template():
    for text in ("Live prices", "finnhub.io", "Save key",
                 "stored encrypted", "Market closed",
                 "document.hidden", "60000", "FP196"):
        assert text in HTML, text
    assert "there are no live prices here" not in HTML
    assert "fp221-v1" in SW


def test_store_table_rls():
    src = (ROOT / "investing_store.py").read_text()
    assert "public.investing_secrets" in src
    assert "ENABLE ROW LEVEL SECURITY" in src
    # Key value never in state: only status dict.
    assert '"live_prices": self.finnhub_status()' in src
