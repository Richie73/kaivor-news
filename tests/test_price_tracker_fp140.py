"""FP140: price tracker — add by link, price history, charts, seed.

The watchlist gains a TrackUp-style tracker: paste a link and the
server reads the product's name and price (Amazon/AliExpress stay
manual — they block automated checks), every successful check
writes a history point, each item gets an inline SVG price chart,
and the S26 Ultra charging shortlist seeds once by URL. A failed
check never invents a price, and re-seeding never updates or
deletes a row.
"""
import re
import shutil
import subprocess
import sys
import tempfile
import types
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import pytest
import requests

import main
from price_check import extract_name_from_html, lookup_product
from price_history_store import (
    PostgresPriceHistoryStore,
    price_history_store_or_none,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = REPO_ROOT / "templates" / "index.html"

PIN = "test-pin-1234"
SECRET = "test-session-secret-32-chars-long!"
TOKEN = "test-cron-token-1234"
URL = "postgresql://user:pass@db.example.com:5432/postgres"


class _FakeResponse:
    def __init__(self, text, status_code=200):
        self.text = text
        self.status_code = status_code


def _product_page_html(name="UGREEN MagFlow 2-in-1", price="43.99",
                       currency="GBP"):
    return (
        '<html><head><script type="application/ld+json">'
        '{"@context": "https://schema.org", "@type": "Product", '
        f'"name": "{name}", "offers": {{"@type": "Offer", '
        f'"priceCurrency": "{currency}", "price": "{price}"}}}}'
        "</script></head><body>Buy it</body></html>"
    )


class _FakeHistoryStore:
    """In-memory stand-in for the Postgres price history store."""

    def __init__(self, fail_on_record=False):
        self.points = []
        self.fail_on_record = fail_on_record

    def record(self, item_id, price):
        if self.fail_on_record:
            raise RuntimeError("database down")
        self.points.append((item_id, price))
        return True

    def history(self, item_id, limit=90):
        return [
            {"price": price, "checked_at": f"2026-12-0{i + 1} 08:00:00"}
            for i, (stored_id, price) in enumerate(self.points)
            if stored_id == item_id
        ][:limit]


class _FakeStore:
    """In-memory stand-in for the Postgres shopping store."""

    def __init__(self, items=None):
        self.items = {item["id"]: dict(item) for item in (items or [])}
        self.next_id = (max(self.items) + 1) if self.items else 1

    def list_items(self):
        return sorted(self.items.values(), key=lambda i: (i["bought"], i["id"]))

    def get_item(self, item_id):
        return self.items.get(item_id)

    def repair_seed_urls(self):
        return 0

    def add_item(self, name, store="", url="", price=None,
                 target_price=None, price_note="", notes="",
                 checkable=True):
        item_id = self.next_id
        self.next_id += 1
        if not url:
            checkable = False
        self.items[item_id] = {
            "id": item_id, "name": name, "store": store, "url": url,
            "price": price, "target_price": target_price,
            "price_note": price_note, "notes": notes,
            "checkable": checkable, "bought": False,
            "last_checked": None,
            "created_at": "2026-12-07 07:00:00",
            "updated_at": "2026-12-07 07:00:00",
        }
        return item_id

    def update_item(self, item_id, **fields):
        item = self.items.get(item_id)
        if item is None:
            return None
        item.update(fields)
        return item

    def delete_item(self, item_id):
        return self.items.pop(item_id, None) is not None


def _item(item_id=1, price=46.99, target=99.99, bought=False,
          checkable=True, url="https://example.com/fire-stick"):
    return {
        "id": item_id, "name": "Fire TV Stick 4K Max (2025)",
        "store": "Currys", "url": url, "price": price,
        "target_price": target, "price_note": "", "notes": "",
        "checkable": checkable, "bought": bought,
        "last_checked": None,
        "created_at": "2026-12-07 07:00:00",
        "updated_at": "2026-12-07 07:00:00",
    }


def _authed_client(monkeypatch):
    monkeypatch.setenv("KAIVOR_READING_PIN", PIN)
    monkeypatch.setenv("KAIVOR_SESSION_SECRET", SECRET)
    client = main.app.test_client()
    with client.session_transaction() as sess:
        sess["reading_authenticated"] = True
    return client


def _locked_client(monkeypatch):
    monkeypatch.setenv("KAIVOR_READING_PIN", PIN)
    monkeypatch.setenv("KAIVOR_SESSION_SECRET", SECRET)
    return main.app.test_client()


@pytest.fixture
def fake_psycopg(monkeypatch):
    module = types.ModuleType("psycopg")
    connections = []

    class _FakeCursor:
        def __init__(self, conn):
            self._conn = conn

        def fetchone(self):
            return self._conn.fetchone_result

        def fetchall(self):
            return self._conn.fetchall_result

    class _FakeConnection:
        def __init__(self):
            self.executed = []
            self.closed = False
            self.fetchone_result = None
            self.fetchall_result = []

        def execute(self, sql, params=()):
            self.executed.append((sql, params))
            return _FakeCursor(self)

        @contextmanager
        def transaction(self):
            yield self

        def close(self):
            self.closed = True

    def connect(database_url, **kwargs):
        conn = _FakeConnection()
        connections.append(conn)
        return conn

    module.connect = connect
    module.connections = connections
    monkeypatch.setitem(sys.modules, "psycopg", module)
    return module


# --- lookup: manual domains ---


def test_lookup_manual_amazon_never_fetches(monkeypatch):
    def _no_fetch(*args, **kwargs):
        raise AssertionError("Amazon must never be fetched")

    monkeypatch.setattr(requests, "get", _no_fetch)
    for url in (
        "https://www.amazon.co.uk/dp/B0EXAMPLE",
        "https://amazon.com/dp/B0EXAMPLE",
        "https://www.aliexpress.com/item/100500.html",
    ):
        result = lookup_product(url)
        assert result["status"] == "manual"
        assert "by hand" in result["reason"]


def test_lookup_rejects_non_http_url():
    assert lookup_product("ftp://example.com/item")["status"] == "error"
    assert lookup_product("")["status"] == "error"


# --- lookup: name and price extraction ---


def test_lookup_ok_extracts_name_price_store(monkeypatch):
    html = _product_page_html()
    monkeypatch.setattr(
        requests, "get",
        lambda *a, **k: _FakeResponse(html),
    )
    result = lookup_product(
        "https://uk.ugreen.com/products/magflow-magnetic-wireless-charger-2-in-1-foldable-qi2-25w"
    )
    assert result["status"] == "ok"
    assert result["name"] == "UGREEN MagFlow 2-in-1"
    assert result["price"] == 43.99
    assert result["store"] == "UGREEN UK"
    assert result["checkable"] is True


def test_lookup_name_falls_back_to_og_title(monkeypatch):
    html = (
        '<html><head>'
        '<meta property="og:title" content="Belkin UltraCharge Qi2 25W">'
        '<meta property="og:price:amount" content="29.99">'
        "</head><body></body></html>"
    )
    monkeypatch.setattr(
        requests, "get",
        lambda *a, **k: _FakeResponse(html),
    )
    result = lookup_product("https://www.currys.co.uk/products/belkin-10300979.html")
    assert result["status"] == "ok"
    assert result["name"] == "Belkin UltraCharge Qi2 25W"
    assert result["price"] == 29.99
    assert result["store"] == "Currys"


def test_lookup_unavailable_without_details(monkeypatch):
    monkeypatch.setattr(
        requests, "get",
        lambda *a, **k: _FakeResponse("<html><body>Nothing here</body></html>"),
    )
    result = lookup_product("https://example.com/empty")
    assert result["status"] == "unavailable"


def test_lookup_price_without_name_is_still_ok(monkeypatch):
    html = (
        '<html><head>'
        '<meta property="og:price:amount" content="12.50">'
        "</head><body></body></html>"
    )
    monkeypatch.setattr(
        requests, "get",
        lambda *a, **k: _FakeResponse(html),
    )
    result = lookup_product("https://example.com/no-name")
    assert result["status"] == "ok"
    assert result["name"] is None
    assert result["price"] == 12.50
    assert result["checkable"] is True


def test_extract_name_ignores_website_name():
    html = (
        '<html><head><script type="application/ld+json">'
        '{"@graph": ['
        '{"@type": "WebSite", "name": "Currys"},'
        '{"@type": "Product", "name": "Belkin Charger", '
        '"offers": {"price": "29.99", "priceCurrency": "GBP"}}'
        "]}</script></head><body></body></html>"
    )
    assert extract_name_from_html(html) == "Belkin Charger"


def test_extract_name_cuts_title_suffix():
    html = "<html><head><title>Widget Pro | Currys</title></head><body></body></html>"
    assert extract_name_from_html(html) == "Widget Pro"


def test_extract_name_returns_none_without_name():
    assert extract_name_from_html("<html><body>No name</body></html>") is None


# --- history store ---


def test_history_store_rejects_bad_prices():
    store = PostgresPriceHistoryStore(URL)
    assert store.record(1, None) is False
    assert store.record(1, 0) is False
    assert store.record(1, -5) is False
    assert store.record(1, "not a price") is False


def test_history_store_or_none_without_url(monkeypatch):
    monkeypatch.delenv("KAIVOR_READING_DATABASE_URL", raising=False)
    assert price_history_store_or_none() is None


def test_history_store_sql(fake_psycopg):
    store = PostgresPriceHistoryStore(URL)
    assert store.record(3, 29.99) is True
    assert store.history(3) == []
    sql = " ".join(
        statement for conn in fake_psycopg.connections
        for statement, _ in conn.executed
    )
    assert "CREATE TABLE IF NOT EXISTS public.price_history" in sql
    assert "ON DELETE CASCADE" in sql
    assert "idx_price_history_item_checked" in sql
    assert "ENABLE ROW LEVEL SECURITY" in sql
    assert "INSERT INTO public.price_history (item_id, price, source, currency)" in sql  # FP169
    assert "ORDER BY checked_at ASC, id ASC" in sql


# --- check records history and reports rises ---


def test_check_records_history_and_reports_rises(monkeypatch):
    client = _authed_client(monkeypatch)
    fake = _FakeStore([
        _item(1, price=46.99, target=40.00, url="https://example.com/fire-stick"),
        _item(2, price=20.00, target=15.00, url="https://example.com/other"),
    ])
    history = _FakeHistoryStore()

    def _price(url):
        return {"status": "ok", "price": 39.99} if "fire-stick" in url else {"status": "ok", "price": 25.00}

    with (
        patch("main.shopping_store_or_none", return_value=fake),
        patch("main.price_history_store_or_none", return_value=history),
        patch("main.check_price", side_effect=_price),
    ):
        response = client.post("/api/shopping/check")
    assert response.status_code == 200
    data = response.get_json()
    assert data["checked"] == 2
    assert data["updated"] == 2
    assert data["hits"] == [
        {"id": 1, "name": "Fire TV Stick 4K Max (2025)",
         "price": 39.99, "target_price": 40.00}
    ]
    assert data["rises"] == [
        {"id": 2, "name": "Fire TV Stick 4K Max (2025)",
         "price": 25.00, "previous_price": 20.00}
    ]
    assert history.points == [(1, 39.99), (2, 25.00)]


def test_check_history_failure_never_fails_check(monkeypatch):
    client = _authed_client(monkeypatch)
    fake = _FakeStore([_item(1, price=46.99)])
    history = _FakeHistoryStore(fail_on_record=True)
    with (
        patch("main.shopping_store_or_none", return_value=fake),
        patch("main.price_history_store_or_none", return_value=history),
        patch("main.check_price", return_value={"status": "ok", "price": 39.99}),
    ):
        response = client.post("/api/shopping/check")
    assert response.status_code == 200
    assert response.get_json()["updated"] == 1


# --- lookup route ---


def test_lookup_route_manual(monkeypatch):
    client = _authed_client(monkeypatch)
    response = client.post(
        "/api/shopping/lookup",
        json={"url": "https://www.amazon.co.uk/dp/B0EXAMPLE"},
    )
    assert response.status_code == 200
    data = response.get_json()
    assert data["success"] is True
    assert data["status"] == "manual"


def test_lookup_route_rejects_bad_url(monkeypatch):
    client = _authed_client(monkeypatch)
    response = client.post(
        "/api/shopping/lookup", json={"url": "example.com/no-scheme"},
    )
    assert response.status_code == 400


def test_lookup_route_locked_without_pin(monkeypatch):
    client = _locked_client(monkeypatch)
    response = client.post(
        "/api/shopping/lookup",
        json={"url": "https://example.com/item"},
    )
    assert response.status_code == 401


# --- history route ---


def test_history_route_ok(monkeypatch):
    client = _authed_client(monkeypatch)
    fake = _FakeStore([_item(1)])
    history = _FakeHistoryStore()
    history.points = [(1, 46.99), (1, 39.99)]
    with (
        patch("main.shopping_store_or_none", return_value=fake),
        patch("main.price_history_store_or_none", return_value=history),
    ):
        response = client.get("/api/shopping/1/history")
    assert response.status_code == 200
    data = response.get_json()
    assert data["success"] is True
    assert data["item_id"] == 1
    assert [point["price"] for point in data["history"]] == [46.99, 39.99]


def test_history_route_404(monkeypatch):
    client = _authed_client(monkeypatch)
    with (
        patch("main.shopping_store_or_none", return_value=_FakeStore()),
        patch("main.price_history_store_or_none",
              return_value=_FakeHistoryStore()),
    ):
        response = client.get("/api/shopping/99/history")
    assert response.status_code == 404


def test_history_route_not_configured(monkeypatch):
    client = _authed_client(monkeypatch)
    with patch("main.shopping_store_or_none", return_value=None):
        response = client.get("/api/shopping/1/history")
    assert response.status_code == 503


# --- seed ---


def test_seed_items_shape():
    items = main._FP140_SEED_ITEMS
    assert len(items) == 8
    urls = [item["url"] for item in items]
    assert len(set(urls)) == 8
    for item in items:
        assert item["name"] and item["store"] and item["url"]
        assert item["price"] > 0
        # Every target sits below its price, so the first daily
        # check after seeding expects hits: [].
        assert item["target_price"] < item["price"]
        assert item["url"].startswith("https://")
        assert "amazon" not in item["url"] and "aliexpress" not in item["url"]


def test_seed_endpoint_requires_cron_token(monkeypatch):
    monkeypatch.setenv("KAIVOR_CRON_TOKEN", TOKEN)
    client = main.app.test_client()
    response = client.post("/api/cron/shopping-seed", json={})
    assert response.status_code == 401


def test_seed_endpoint_inserts_once_then_skips(monkeypatch):
    monkeypatch.setenv("KAIVOR_CRON_TOKEN", TOKEN)
    client = main.app.test_client()
    fake = _FakeStore()
    history = _FakeHistoryStore()
    headers = {"Authorization": f"Bearer {TOKEN}"}
    with (
        patch("main.shopping_store_or_none", return_value=fake),
        patch("main.price_history_store_or_none", return_value=history),
    ):
        first = client.post("/api/cron/shopping-seed", json={}, headers=headers)
        second = client.post("/api/cron/shopping-seed", json={}, headers=headers)
    assert first.status_code == 200
    assert first.get_json() == {"success": True, "inserted": 8, "skipped": 0}
    assert second.get_json() == {"success": True, "inserted": 0, "skipped": 8}
    assert len(fake.items) == 8
    assert len(history.points) == 8
    names = [item["name"] for item in fake.items.values()]
    assert "UGREEN MagFlow 2-in-1 Foldable Qi2 25W" in names
    assert "Samsung Qi2 25W Magnet Wireless Charger" in names


def test_seed_never_updates_an_existing_row(monkeypatch):
    monkeypatch.setenv("KAIVOR_CRON_TOKEN", TOKEN)
    client = main.app.test_client()
    seed_url = main._FP140_SEED_ITEMS[0]["url"]
    fake = _FakeStore([_item(1, price=99.99, url=seed_url)])
    headers = {"Authorization": f"Bearer {TOKEN}"}
    with (
        patch("main.shopping_store_or_none", return_value=fake),
        patch("main.price_history_store_or_none",
              return_value=_FakeHistoryStore()),
    ):
        response = client.post("/api/cron/shopping-seed", json={}, headers=headers)
    assert response.status_code == 200
    assert response.get_json() == {"success": True, "inserted": 7, "skipped": 1}
    # The existing row keeps its own price — seeding never overwrites.
    assert fake.items[1]["price"] == 99.99


# --- chart SVG (node) ---


def test_chart_svg_node():
    if shutil.which("node") is None:
        pytest.skip("node is not available")
    html = TEMPLATE.read_text(encoding="utf-8")
    match = re.search(r"function shoppingChartSvg\(points\) \{(.*?)\n\}", html, re.S)
    assert match is not None
    script = (
        "import assert from 'node:assert/strict';\n"
        + match.group(0)
        + "\nassert.ok(shoppingChartSvg([]).includes('No price history yet.'));\n"
        + "const one = shoppingChartSvg([{price: 29.99, checked_at: '2026-12-06 08:00:00'}]);\n"
        + "assert.ok(one.includes('<svg'));\n"
        + "assert.ok(one.includes('cx=\"100.0\"'));\n"
        + "const two = shoppingChartSvg([\n"
        + "  {price: 43.99, checked_at: '2026-12-06 08:00:00'},\n"
        + "  {price: 27.99, checked_at: '2026-12-07 08:00:00'},\n"
        + "]);\n"
        + "assert.ok(two.includes('Low £27.99'));\n"
        + "assert.ok(two.includes('High £43.99'));\n"
        + "for (const m of two.matchAll(/c[xy]=\"([0-9.]+)\"/g)) {\n"
        + "  const v = Number(m[1]);\n"
        + "  assert.ok(v >= 0 && v <= 200, 'coordinate out of bounds: ' + v);\n"
        + "}\n"
        + "for (const m of two.matchAll(/ ([ML])([0-9.]+) ([0-9.]+)/g)) {\n"
        + "  assert.ok(Number(m[2]) >= 0 && Number(m[2]) <= 200);\n"
        + "  assert.ok(Number(m[3]) >= 0 && Number(m[3]) <= 48);\n"
        + "}\n"
    )
    with tempfile.NamedTemporaryFile("w", suffix=".mjs", delete=False) as handle:
        handle.write(script)
        path = handle.name
    try:
        result = subprocess.run(["node", path], capture_output=True, text=True, timeout=30)
    finally:
        Path(path).unlink(missing_ok=True)
    assert result.returncode == 0, result.stderr
