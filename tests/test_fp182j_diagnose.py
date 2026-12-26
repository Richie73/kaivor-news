"""FP182j: temporary cron-only transcription diagnostic.

FP182i still failed at poll with no top-level error field.
Sanitiser keeps nested structure for logs; diagnostic route is
cron-token only and removed in the final fix deploy.
"""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import podcasts  # noqa: E402

SW = (ROOT / "static/service-worker.js").read_text()
MAIN = (ROOT / "main.py").read_text()


def test_sanitise_keeps_nested_error_redacts_uri():
    data = {"status": "failed",
            "steps": [{"type": "model_output",
                       "error": {"code": 400,
                                 "message": "bad mime"}}],
            "input": [{"uri": "https://files.example/secret",
                       "mime_type": "audio/mpeg"}],
            "output_text": "hello world"}
    out = podcasts.sanitise_interaction(data)
    assert out["status"] == "failed"
    assert out["steps"][0]["error"]["message"] == "bad mime"
    assert out["input"][0]["uri"] == "<redacted>"
    assert out["input"][0]["mime_type"] == "audio/mpeg"
    assert "hello" not in str(out)


def test_diagnose_route_cron_only():
    assert '"/api/cron/podcasts-diagnose"' in MAIN
    route = MAIN.split("api_cron_podcasts_diagnose")[1][:600]
    assert "_cron_authorized()" in route
    assert "401" in route


def test_sw_version():
    assert "fp182j-v1" in SW
