"""FP183: paid-Gemini fallback key, hybrid transcription."""
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["KAIVOR_SESSION_SECRET"] = "test-session-secret"

import podcasts as pod  # noqa: E402
from podcast_store import (  # noqa: E402
    PAID_MONTHLY_CAP_GBP, estimate_paid_cost_gbp)

MAIN = (ROOT / "main.py").read_text()
ENCORE = (ROOT / "templates/genretube.html").read_text()
STORE = (ROOT / "podcast_store.py").read_text()
SW = (ROOT / "static/service-worker.js").read_text()


def test_paid_cost_estimate():
    # $0.19/hour at $1 = £0.79 -> ~15p/hour, ~75p for 5 hours.
    assert abs(estimate_paid_cost_gbp(3600) - 0.1501) < 0.001
    assert abs(estimate_paid_cost_gbp(5 * 3600) - 0.7505) < 0.001
    assert estimate_paid_cost_gbp(0) == 0
    assert estimate_paid_cost_gbp("junk") == 0
    assert PAID_MONTHLY_CAP_GBP == 5.0


def test_paid_threshold_two_hours():
    assert pod.PAID_FALLBACK_MIN_SECONDS == 2 * 3600


def test_test_paid_key_plain_messages_never_echo_key():
    class Resp:
        def __init__(self, code):
            self.status_code = code

    key = "AIzaSyFAKEPAIDKEYFORTESTONLY123456"
    good, msg = pod.test_gemini_paid_key(
        key, getter=lambda u, h: Resp(200))
    assert good and "fallback" in msg and key not in msg
    good, msg = pod.test_gemini_paid_key(
        key, getter=lambda u, h: Resp(403))
    assert not good and "paid Gemini Project" in msg
    assert key not in msg
    good, msg = pod.test_gemini_paid_key("")
    assert not good and "paid key" in msg


def test_paid_routes_guarded_and_key_never_returned():
    for name in ("api_podcasts_paid_key_save",
                 "api_podcasts_paid_key_clear",
                 "api_podcasts_paid_key_test"):
        assert f'"{name}"' in MAIN  # guarded mutation set
    assert '"/api/podcasts/paid-key"' in MAIN
    assert '"/api/podcasts/paid-key/test"' in MAIN
    # State exposes only set/last4/usage, never the value.
    assert 'state["paid_key_last4"]' in MAIN
    assert 'state["paid_usage"]' in MAIN
    assert '"key": _podcast_paid_key' not in MAIN
    # No cron bypass for paid-key (only opml/unsubscribe/process).
    cron_block = MAIN.split("FP182g: unsubscribe")[1][:700]
    assert "paid_key" not in cron_block


def test_store_paid_columns_usage_and_clear_isolation():
    assert "gemini_paid_key_enc" in STORE
    assert "gemini_paid_key_last4" in STORE
    assert "public.podcast_paid_usage" in STORE
    assert '"podcast_paid_usage",' in STORE
    assert '"podcast_skip_events",' in STORE  # FP192 RLS too
    assert '"podcast_listening")' in STORE  # RLS enable list
    # Clearing one key updates its columns only — never DELETE
    # the shared row (that would wipe the other key).
    assert "DELETE FROM public.podcast_secrets" not in STORE
    assert "paid_fallback_allowed" in STORE
    assert "record_paid_usage" in STORE


def test_pipeline_free_first_paid_fallback_rules():
    # Free attempted first for normal episodes; paid appended.
    assert "attempts.append((free_key, False))" in MAIN
    assert "attempts.append((paid_key, True))" in MAIN
    assert "PAID_FALLBACK_MIN_SECONDS" in MAIN
    assert "paid_fallback_allowed" in MAIN
    assert "record_paid_usage" in MAIN
    assert '"gemini-paid"' in MAIN
    # Honest plain status when paid is used / cap blocks it.
    assert "paid fallback key" in MAIN
    assert "£5 safety cap" in MAIN
    # Detection stays free; paid may detect only after free fails.
    assert "key=_podcast_free_key(store)))" in MAIN
    assert "Adverts detected with the paid" in MAIN


def test_ui_paid_field_masked_copy_and_usage():
    assert 'id="podPaidKey"' in ENCORE
    assert 'type="password" id="podPaidKey"' in ENCORE
    assert "Paid Gemini key (fallback)" in ENCORE
    assert "free key is always used first" in ENCORE
    assert "over 2 hours" in ENCORE
    assert "AI Pro credits cover it" in ENCORE
    assert "auto-reload is off" in ENCORE
    assert "Estimated paid usage this month" in ENCORE
    assert "podPaidKeySave" in ENCORE
    assert "podPaidKeyTest" in ENCORE
    assert "podPaidKeyClear" in ENCORE
    assert "/api/podcasts/paid-key" in ENCORE
    assert "fp204-v1" in SW
    # Familiar anchors unchanged.
    index = (ROOT / "templates/index.html").read_text()
    for glyph in ("🌅", "📰", "🌤️", "💬", "★", "📚"):
        assert glyph in index
