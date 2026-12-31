from __future__ import annotations

import json

import httpx
import pytest

from conftest import accepted
from llm_eval_instrumentation import Instrumentation, TraceExporter, instrument_fastapi


def test_fastapi_integration_uses_route_templates_and_preserves_response() -> None:
    fastapi = pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return accepted(request)

    exporter = TraceExporter(
        "fictitious-test-key",
        "http://collector.test",
        transport=httpx.MockTransport(handler),
    )
    instrumentation = Instrumentation(exporter=exporter)
    app = fastapi.FastAPI()

    @app.get("/items/{item_id}")
    def read_item(item_id: str) -> dict[str, str]:
        return {"item": item_id}

    instrument_fastapi(app, instrumentation)
    with TestClient(app) as client:
        response = client.get(
            "/items/fictitious-customer-path",
            headers={"Authorization": "Bearer fictitious-header"},
        )
        assert response.status_code == 200
        assert response.json() == {"item": "fictitious-customer-path"}
        assert instrumentation.flush(2)

    assert exporter.stats.exported_spans == 1
    spans = [
        span
        for request in requests
        for span in json.loads(request.content)["spans"]
    ]
    assert len(spans) == 1
    assert spans[0]["kind"] == "request"
    assert spans[0]["attributes"] == {
        "route": "/items/{item_id}",
        "step": "GET",
    }
    raw_export = b"".join(request.content for request in requests)
    assert b"fictitious-customer-path" not in raw_export
    assert b"fictitious-header" not in raw_export
