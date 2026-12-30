import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["KAIVOR_SESSION_SECRET"] = "test-session-secret"

import podcasts as pod  # noqa: E402
from podcast_store import decrypt_secret, encrypt_secret  # noqa: E402

MAIN = (ROOT / "main.py").read_text()
ENCORE = (ROOT / "templates/genretube.html").read_text()
STORE = (ROOT / "podcast_store.py").read_text()
SW = (ROOT / "static/service-worker.js").read_text()


def test_secret_encrypt_roundtrip_and_tamper():
    blob = encrypt_secret("AIza-example-free-key-value-1234")
    assert "AIza" not in blob
    assert decrypt_secret(blob) == "AIza-example-free-key-value-1234"
    assert decrypt_secret(blob[:-4] + "AAAA") == ""
    assert decrypt_secret("") == ""


def test_test_key_plain_messages_never_echo_key():
    class Resp:
        def __init__(self, code):
            self.status_code = code

    key = "AIza-secret-value-that-must-not-appear"
    for code, ok in ((200, True), (403, False), (429, False),
                     (500, False)):
        good, msg = pod.test_gemini_free_key(
            key, getter=lambda u, h, c=code: Resp(c))
        assert good is ok
        assert key not in msg
    good, msg = pod.test_gemini_free_key("")
    assert not good and "paste" in msg.lower()


def test_routes_guarded_and_key_never_returned():
    for name in ("api_podcasts_free_key_save",
                 "api_podcasts_free_key_clear",
                 "api_podcasts_free_key_test"):
        assert f'"{name}"' in MAIN  # guarded mutation set
    assert '"/api/podcasts/free-key"' in MAIN
    assert '"/api/podcasts/free-key/test"' in MAIN
    # State exposes only set/last4/source, never the value.
    assert 'state["free_key_last4"]' in MAIN
    assert '"key": _podcast_free_key' not in MAIN
    assert "print(" not in MAIN.split("api_podcasts_free_key_save")[1][:1200]


def test_pipeline_db_key_first_env_second_free_only():
    # FP183: free still first; paid is fallback only.
    assert "key = store.free_key()" in MAIN
    assert "attempts.append((free_key, False))" in MAIN
    assert "free first" in MAIN.lower()
    assert "public.podcast_secrets" in STORE
    assert '"podcast_secrets",' in STORE  # RLS enable list
    assert '"podcast_paid_usage",' in STORE
    assert '"podcast_skip_events",' in STORE  # FP192 RLS too
    assert '"podcast_listening")' in STORE  # FP183 usage table, RLS too


def test_ui_paste_field_masked_and_sw_bumped():
    assert 'id="podFreeKey"' in ENCORE
    assert 'type="password" id="podFreeKey"' in ENCORE
    assert 'autocapitalize="none"' in ENCORE
    assert "never in chat" in ENCORE
    assert "Test key" in ENCORE
    assert "fp229-v1" in SW
    assert "🌅" in (ROOT / "templates/index.html").read_text()
