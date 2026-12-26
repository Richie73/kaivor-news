"""FP182g: cron token may unsubscribe a podcast (Richie authorised
server-side removal of dead feeds, 26 Dec 2026); nothing else gains
a cron bypass and unauthenticated requests still get 401."""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import main  # noqa: E402

MAIN = (ROOT / "main.py").read_text()
SW = (ROOT / "static/service-worker.js").read_text()


class _FakeStore:
    def __init__(self):
        self.removed = []

    def remove_subscription(self, sub_id):
        self.removed.append(sub_id)
        return True


def _client(monkeypatch):
    monkeypatch.setenv("KAIVOR_READING_PIN", "test-pin-1234")
    monkeypatch.setenv("KAIVOR_SESSION_SECRET", "test-secret-" + "x" * 40)
    monkeypatch.setenv("KAIVOR_CRON_TOKEN", "test-cron-token")
    store = _FakeStore()
    monkeypatch.setattr(main, "podcast_store_or_none", lambda: store)
    return main.app.test_client(), store


def test_cron_token_can_unsubscribe(monkeypatch):
    client, store = _client(monkeypatch)
    resp = client.delete(
        "/api/podcasts/subscriptions/29",
        headers={"Authorization": "Bearer test-cron-token"})
    assert resp.status_code == 200
    assert store.removed == [29]


def test_unauthenticated_unsubscribe_is_401(monkeypatch):
    client, store = _client(monkeypatch)
    resp = client.delete("/api/podcasts/subscriptions/29")
    assert resp.status_code == 401
    assert store.removed == []


def test_wrong_cron_token_unsubscribe_is_401(monkeypatch):
    client, store = _client(monkeypatch)
    resp = client.delete(
        "/api/podcasts/subscriptions/29",
        headers={"Authorization": "Bearer wrong-token"})
    assert resp.status_code == 401
    assert store.removed == []


def test_cron_token_cannot_reach_other_podcast_mutations(monkeypatch):
    client, _store = _client(monkeypatch)
    headers = {"Authorization": "Bearer test-cron-token"}
    # free-key save/clear/test stay PIN-only
    assert client.put("/api/podcasts/free-key", json={},
                      headers=headers).status_code == 401
    assert client.delete("/api/podcasts/free-key",
                         headers=headers).status_code == 401
    assert client.post("/api/podcasts/free-key/test", json={},
                       headers=headers).status_code == 401
    # subscribe / settings / queue stay PIN-only too
    assert client.post("/api/podcasts/subscribe", json={},
                       headers=headers).status_code == 401
    assert client.put("/api/podcasts/settings", json={},
                      headers=headers).status_code == 401
    assert client.post("/api/podcasts/queue", json={},
                       headers=headers).status_code == 401


def test_source_and_sw_version():
    assert '"api_podcasts_unsubscribe",' in MAIN  # FP182h tuple
    assert "fp182i-v1" in SW
