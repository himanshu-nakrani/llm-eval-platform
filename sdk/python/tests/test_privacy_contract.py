from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx
import pytest

from conftest import accepted, make_span
from llm_eval_instrumentation import TraceExporter, strip_private_attributes


def test_app_boundary_strips_content_and_enforces_value_shapes() -> None:
    attributes = {
        "route": "/ask",
        "step": "retrieve",
        "model": "model-v1",
        "provider_revision": "rev-2",
        "tokens_in": 12,
        "tokens_out": 3.5,
        "cost": 0.01,
        "app_revision": "app-1",
        "pseudonymous_actor_id": "actor-1",
        "prompt": "fictitious customer prompt",
        "output": "fictitious customer output",
        "headers": {"authorization": "Bearer fictitious"},
        "cookies": "session=fictitious",
        "api_key": "fictitious-key",
        "nested": {"route": "/not-copied"},
    }
    span = make_span(
        attributes=attributes,
        payload={"customer": "fictitious raw payload"},
        payload_approved=True,
        redaction_state="unredacted",
    )

    exported = span.to_dict()

    assert exported["attributes"] == {
        key: value
        for key, value in attributes.items()
        if key in {
            "route",
            "step",
            "model",
            "provider_revision",
            "tokens_in",
            "tokens_out",
            "cost",
            "app_revision",
            "pseudonymous_actor_id",
        }
    }
    assert exported["payload"] is None
    assert exported["payload_approved"] is False
    assert exported["redaction_state"] == "redacted"
    serialized = json.dumps(exported)
    assert "fictitious customer" not in serialized
    assert "fictitious raw payload" not in serialized
    assert "fictitious-key" not in serialized

    assert strip_private_attributes(
        {
            "route": "/ask?customer=fictitious",
            "model": "not a slug",
            "tokens_in": -1,
            "tokens_out": True,
            "cost": float("nan"),
            "step": "valid",
        }
    ) == {"step": "valid"}
    assert strip_private_attributes({"route": "/users/user@example.com"}) == {}


def test_emitted_batch_validates_against_backend_trace_batch_request() -> None:
    pytest.importorskip("pydantic")
    pytest.importorskip("sqlalchemy")
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return accepted(request)

    exporter = TraceExporter(
        "fictitious-test-key",
        "http://collector.test",
        transport=httpx.MockTransport(handler),
    )
    try:
        assert exporter.emit(
            make_span(
                attributes={
                    "route": "/ask",
                    "model": "model-v1",
                    "tokens_in": 8,
                    "prompt": "fictitious private prompt",
                },
                payload="fictitious private payload",
                payload_approved=True,
            )
        )
        assert exporter.flush(2)
    finally:
        assert exporter.close(2)

    assert len(requests) == 1
    raw_body = requests[0].content
    body = json.loads(raw_body)
    assert set(body) == {"spans"}
    assert len(body["spans"]) == 1
    assert body["spans"][0]["payload"] is None
    assert body["spans"][0]["payload_approved"] is False
    assert b"fictitious private" not in raw_body

    # Import the real contract, not a copied test model. This does not open a
    # database connection or require database environment variables.
    backend = Path(__file__).resolve().parents[3] / "backend"
    sys.path.insert(0, str(backend))
    try:
        from app.trace_service import TraceBatchRequest

        parsed = TraceBatchRequest.model_validate(body)
    finally:
        sys.path.remove(str(backend))
    assert len(parsed.spans) == 1
    assert parsed.spans[0].attributes == {
        "route": "/ask",
        "model": "model-v1",
        "tokens_in": 8,
    }
    assert parsed.spans[0].elapsed_ms == 1.25
