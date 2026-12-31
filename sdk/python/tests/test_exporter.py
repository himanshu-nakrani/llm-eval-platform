from __future__ import annotations

import hashlib
import json
import threading

import httpx

from conftest import accepted, make_span
from llm_eval_instrumentation import TraceExporter


def test_bounded_queue_drops_without_waiting_for_collector() -> None:
    entered = threading.Event()
    release = threading.Event()

    def blocked(request: httpx.Request) -> httpx.Response:
        entered.set()
        release.wait(2)
        return accepted(request)

    exporter = TraceExporter(
        "fictitious-test-key",
        "http://collector.test",
        queue_size=2,
        batch_size=1,
        transport=httpx.MockTransport(blocked),
    )
    try:
        assert exporter.emit(make_span("one"))
        assert entered.wait(1)
        assert exporter.emit(make_span("two"))
        assert exporter.flush(0) is False

        # The first request is still blocked; this must be an immediate local
        # rejection rather than a network wait.
        assert exporter.emit(make_span("three")) is False
        assert exporter.drop_count == 1
        release.set()
        assert exporter.flush(2)
    finally:
        release.set()
        assert exporter.close(2)

    stats = exporter.stats
    assert stats.exported_spans == 2
    assert stats.dropped_spans == 1
    assert stats.drop_count == 1
    assert stats.pending_spans == 0


def test_collector_outage_drains_and_counts_drops_without_raising() -> None:
    calls = 0

    def unavailable(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ConnectError("fictitious outage", request=request)

    exporter = TraceExporter(
        "fictitious-test-key",
        "http://collector.test",
        max_retries=2,
        backoff_base=0,
        backoff_cap=0,
        sleeper=lambda _: None,
        transport=httpx.MockTransport(unavailable),
    )
    try:
        assert all(exporter.emit(make_span(str(index))) for index in range(3))
        assert exporter.flush(2)
    finally:
        assert exporter.close(2)

    stats = exporter.stats
    assert calls >= 1
    assert stats.exported_spans == 0
    assert stats.dropped_spans == 3
    assert stats.failed_batches >= 1
    assert stats.retries >= 2
    assert stats.pending_spans == 0


def test_retry_key_and_body_are_stable_and_content_derived() -> None:
    requests: list[httpx.Request] = []

    def fail_then_accept(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if len(requests) == 1:
            return httpx.Response(503, request=request)
        return accepted(request)

    exporter = TraceExporter(
        "fictitious-test-key",
        "http://collector.test",
        backoff_base=0,
        backoff_cap=0,
        sleeper=lambda _: None,
        transport=httpx.MockTransport(fail_then_accept),
    )
    try:
        assert exporter.emit(make_span())
        assert exporter.flush(2)
    finally:
        assert exporter.close(2)

    assert len(requests) == 2
    first, second = requests
    assert first.content == second.content
    assert first.headers["Idempotency-Key"] == second.headers["Idempotency-Key"]
    assert first.headers["Idempotency-Key"] == hashlib.sha256(first.content).hexdigest()
    assert json.loads(first.content)["spans"][0]["span_id"] == "span"
    assert exporter.stats.retries == 1
    assert exporter.stats.exported_spans == 1


def test_retry_after_and_exponential_backoff_are_honored_and_bounded() -> None:
    requests: list[httpx.Request] = []
    sleeps: list[float] = []

    def rate_limited(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        count = len(requests)
        if count == 1:
            return httpx.Response(429, headers={"Retry-After": "2"}, request=request)
        if count == 2:
            return httpx.Response(503, request=request)
        if count == 3:
            return httpx.Response(429, headers={"Retry-After": "30"}, request=request)
        return accepted(request)

    exporter = TraceExporter(
        "fictitious-test-key",
        "http://collector.test",
        max_retries=3,
        backoff_base=0.25,
        backoff_cap=3,
        sleeper=sleeps.append,
        transport=httpx.MockTransport(rate_limited),
    )
    try:
        assert exporter.emit(make_span())
        assert exporter.flush(2)
    finally:
        assert exporter.close(2)

    assert sleeps == [2.0, 0.5, 3.0]
    assert len(requests) == 4
    assert exporter.stats.retries == 3
    assert exporter.stats.exported_spans == 1


def test_flush_and_close_are_idempotent_and_close_rejects_new_spans() -> None:
    exporter = TraceExporter(
        "fictitious-test-key",
        "http://collector.test",
        batch_size=10,
        transport=httpx.MockTransport(accepted),
    )
    try:
        assert all(exporter.emit(make_span(str(index))) for index in range(5))
        assert exporter.flush(2)
        assert exporter.stats.pending_spans == 0
        assert exporter.stats.exported_spans == 5
        assert exporter.close(2)
        assert exporter.close(2)
        assert exporter.emit(make_span("after-close")) is False
    finally:
        exporter.close(0)

    assert exporter.stats.exported_spans == 5
    assert exporter.stats.dropped_spans == 1
    assert exporter.stats.successful_batches >= 1


def test_base_url_with_or_without_v1_uses_the_exact_ingest_path() -> None:
    for base_url in ("http://collector.test", "http://collector.test/v1"):
        requests: list[httpx.Request] = []

        def capture(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            return accepted(request)

        exporter = TraceExporter(
            "fictitious-test-key",
            base_url,
            transport=httpx.MockTransport(capture),
        )
        try:
            assert exporter.emit(make_span())
            assert exporter.flush(2)
        finally:
            assert exporter.close(2)

        assert [str(request.url) for request in requests] == [
            "http://collector.test/v1/trace-batches"
        ]


def test_export_does_not_follow_a_redirect_with_the_api_key() -> None:
    requests: list[httpx.Request] = []

    def redirect(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            302,
            headers={"Location": "http://other-collector.test/v1/trace-batches"},
            request=request,
        )

    exporter = TraceExporter(
        "fictitious-test-key",
        "http://collector.test/v1",
        max_retries=0,
        transport=httpx.MockTransport(redirect),
    )
    try:
        assert exporter.emit(make_span())
        assert exporter.flush(2)
    finally:
        assert exporter.close(2)

    assert len(requests) == 1
    assert exporter.stats.exported_spans == 0
    assert exporter.stats.dropped_spans == 1
