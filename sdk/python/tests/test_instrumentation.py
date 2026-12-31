from __future__ import annotations

import json

import httpx
import pytest

from conftest import accepted
from llm_eval_instrumentation import (
    Instrumentation,
    TraceExporter,
    model_span,
    request_span,
    retrieval_span,
    tool_span,
)


def test_span_helpers_cover_kinds_and_nested_context() -> None:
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
    try:
        with request_span(instrumentation, attributes={"route": "/ask"}) as root:
            with retrieval_span(instrumentation):
                pass
            with tool_span(instrumentation):
                pass
            with model_span(instrumentation):
                pass
        assert instrumentation.flush(2)
    finally:
        assert exporter.close(2)

    spans = [
        span
        for request in requests
        for span in json.loads(request.content)["spans"]
    ]
    assert {span["kind"] for span in spans} == {
        "request",
        "retrieval",
        "tool",
        "model",
    }
    root_export = next(span for span in spans if span["kind"] == "request")
    assert root_export["span_id"] == root.span_id
    assert root_export["parent_id"] is None
    for span in spans:
        assert span["trace_id"] == root.trace_id
        if span["kind"] != "request":
            assert span["parent_id"] == root.span_id


def test_application_exception_and_outage_do_not_change_application_outcome() -> None:
    def unavailable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("fictitious outage", request=request)

    exporter = TraceExporter(
        "fictitious-test-key",
        "http://collector.test",
        max_retries=0,
        transport=httpx.MockTransport(unavailable),
    )
    instrumentation = Instrumentation(exporter=exporter)
    try:
        with instrumentation.request_span():
            outcome = "application-result"
        assert outcome == "application-result"

        with pytest.raises(RuntimeError, match="fictitious application error"):
            with instrumentation.tool_span():
                raise RuntimeError("fictitious application error")
        assert instrumentation.flush(2)
    finally:
        assert exporter.close(2)

    assert exporter.stats.exported_spans == 0
    assert exporter.stats.dropped_spans == 2
