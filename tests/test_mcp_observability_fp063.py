from __future__ import annotations

import asyncio
import json
import logging

import pytest

from core.integrations.mcp_observability import MCPMetrics, MCPObservabilityMiddleware

TOKEN_A = "A" * 48
TOKEN_B = "B" * 48


def resolve_identity(scope):
    values = [value for key, value in scope.get("headers", []) if key.lower() == b"authorization"]
    if len(values) != 1:
        return None
    expected = {f"Bearer {TOKEN_A}".encode(): "connector_a", f"Bearer {TOKEN_B}".encode(): "connector_b"}
    supplied = values[0]
    for token, identity in expected.items():
        if __import__("hmac").compare_digest(supplied, token):
            return identity
    return None


async def invoke(app, *, path="/mcp", method="POST", token=TOKEN_A, duplicate_auth=False):
    headers = []
    if token is not None:
        headers.append((b"authorization", f"Bearer {token}".encode()))
    if duplicate_auth:
        headers.append((b"authorization", f"Bearer {token}".encode()))
    sent = []
    received = False

    async def receive():
        nonlocal received
        if not received:
            received = True
            return {"type": "http.request", "body": b"sensitive-task-objective", "more_body": False}
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "method": method, "path": path, "query_string": b"private=query", "headers": headers}
    await app(scope, receive, send)
    start = next((item for item in sent if item["type"] == "http.response.start"), None)
    body = b"".join(item.get("body", b"") for item in sent if item["type"] == "http.response.body")
    return start["status"], body, sent


@pytest.mark.parametrize("token,expected", [(TOKEN_A, "connector_a"), (TOKEN_B, "connector_b")])
def test_metrics_endpoint_requires_valid_connector_and_reports_metrics(token, expected):
    async def downstream(scope, receive, send):
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    metrics = MCPMetrics()
    app = MCPObservabilityMiddleware(downstream, identity_resolver=resolve_identity, metrics=metrics)

    async def workflow():
        status, _, _ = await invoke(app, token=token)
        assert status == 204
        status, body, sent = await invoke(app, path="/metrics", method="GET", token=token)
        assert status == 200
        text = body.decode()
        assert "kaivor_mcp_http_requests_total" in text
        assert f'connector="{expected}"' in text
        assert any(h[0] == b"content-type" and b"text/plain" in h[1] for h in sent[0]["headers"])

    asyncio.run(workflow())


def test_metrics_endpoint_denies_missing_invalid_and_duplicate_authorization():
    async def downstream(scope, receive, send):
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    app = MCPObservabilityMiddleware(downstream, identity_resolver=resolve_identity)

    async def workflow():
        assert (await invoke(app, path="/metrics", token=None))[0] == 401
        assert (await invoke(app, path="/metrics", token="invalid"))[0] == 401
        assert (await invoke(app, path="/metrics", duplicate_auth=True))[0] == 401

    asyncio.run(workflow())


def test_metrics_endpoint_rejects_non_get_methods():
    async def downstream(scope, receive, send):
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    app = MCPObservabilityMiddleware(downstream, identity_resolver=resolve_identity)
    assert asyncio.run(invoke(app, path="/metrics", method="POST"))[0] == 405


def test_audit_logs_are_structured_and_do_not_contain_secrets_or_payloads(caplog):
    token_secret = TOKEN_A
    objective_secret = "sensitive-task-objective"
    result_secret = "private-research-result"

    async def downstream(scope, receive, send):
        await receive()
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": result_secret.encode()})

    app = MCPObservabilityMiddleware(downstream, identity_resolver=resolve_identity)

    with caplog.at_level(logging.INFO, logger="kaivor.mcp.audit"):
        asyncio.run(invoke(app, token=token_secret))

    records = [record for record in caplog.records if record.name == "kaivor.mcp.audit"]
    assert len(records) == 1
    event = json.loads(records[0].getMessage())
    assert event["event"] == "mcp_http_request"
    assert event["connector"] == "connector_a"
    assert event["status"] == 200
    assert event["outcome"] == "success"
    rendered = records[0].getMessage()
    assert token_secret not in rendered
    assert objective_secret not in rendered
    assert result_secret not in rendered
    assert "private=query" not in rendered


def test_concurrent_requests_are_counted_without_cross_connector_mixing():
    async def downstream(scope, receive, send):
        await asyncio.sleep(0.005)
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    metrics = MCPMetrics()
    app = MCPObservabilityMiddleware(downstream, identity_resolver=resolve_identity, metrics=metrics)

    async def workflow():
        results = await asyncio.gather(
            *(invoke(app, token=TOKEN_A) for _ in range(5)),
            *(invoke(app, token=TOKEN_B) for _ in range(7)),
        )
        assert all(status == 200 for status, _, _ in results)
        status, body, _ = await invoke(app, path="/metrics", method="GET", token=TOKEN_A)
        assert status == 200
        rendered = body.decode()
        assert 'connector="connector_a"' in rendered
        assert 'connector="connector_b"' in rendered
        assert 'status="200",connector="connector_a"} 5' in rendered
        assert 'status="200",connector="connector_b"} 7' in rendered

    asyncio.run(workflow())


def test_metrics_endpoint_can_be_restricted_to_operator_connectors():
    async def downstream(scope, receive, send):
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    app = MCPObservabilityMiddleware(
        downstream,
        identity_resolver=resolve_identity,
        metrics_authorized_identities={"connector_a"},
    )

    async def workflow():
        assert (await invoke(app, path="/metrics", method="GET", token=TOKEN_A))[0] == 200
        assert (await invoke(app, path="/metrics", method="GET", token=TOKEN_B))[0] == 403

    asyncio.run(workflow())


def test_metrics_endpoint_has_its_own_per_connector_rate_limit():
    async def downstream(scope, receive, send):
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    app = MCPObservabilityMiddleware(downstream, identity_resolver=resolve_identity)

    async def workflow():
        statuses = []
        for _ in range(11):
            statuses.append((await invoke(app, path="/metrics", method="GET", token=TOKEN_A))[0])
        assert statuses[:10] == [200] * 10
        assert statuses[10] == 429

    asyncio.run(workflow())
