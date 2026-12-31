from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from conftest import accepted, make_span
from llm_eval_instrumentation import Instrumentation, Span, TraceExporter


_SLUG_FIELDS = (
    ("trace_id", 128),
    ("span_id", 128),
    ("parent_id", 128),
    ("kind", 64),
    ("name", 256),
    ("status", 64),
)


@pytest.mark.parametrize(("field", "maximum"), _SLUG_FIELDS)
@pytest.mark.parametrize("at_maximum", [False, True], ids=["minimum", "maximum"])
def test_slug_length_boundaries_accept_contract_values(
    field: str, maximum: int, at_maximum: bool
) -> None:
    # Arrange
    value = "a" * (maximum if at_maximum else 1)
    span = make_span(**{field: value})

    # Act
    exported = span.to_dict()

    # Assert
    assert exported[field] == value


@pytest.mark.parametrize(("field", "maximum"), _SLUG_FIELDS)
@pytest.mark.parametrize("case", ["empty", "too_long", "unicode"])
def test_slug_boundaries_reject_empty_overlong_and_unicode_values(
    field: str, maximum: int, case: str
) -> None:
    # Arrange
    values = {
        "empty": "",
        "too_long": "a" * (maximum + 1),
        "unicode": "é" * min(maximum, 8),
    }
    span = make_span(**{field: values[case]})

    # Act and assert
    with pytest.raises(ValueError, match=f"^Invalid {field}$"):
        span.to_dict()


@pytest.mark.parametrize(
    ("started_at", "expected"),
    [
        (
            datetime(2026, 1, 2, 3, 4, 5),
            "2026-01-02T03:04:05+00:00",
        ),
        (
            datetime(
                2026,
                1,
                2,
                3,
                4,
                5,
                tzinfo=timezone(timedelta(hours=5, minutes=30)),
            ),
            "2026-01-01T21:34:05+00:00",
        ),
        ("2026-01-02T03:04:05Z", "2026-01-02T03:04:05+00:00"),
    ],
    ids=["naive-is-utc", "aware-converts-to-utc", "z-suffix"],
)
def test_started_at_normalizes_naive_aware_and_z_values(
    started_at: datetime | str, expected: str
) -> None:
    # Arrange
    if isinstance(started_at, str):
        value = make_span().to_dict()
        value["started_at"] = started_at
        span = Span.from_dict(value)
    else:
        span = make_span(started_at=started_at)

    # Act
    exported = span.to_dict()

    # Assert
    assert exported["started_at"] == expected


@pytest.mark.parametrize(
    "elapsed_ms",
    [-0.001, True, False, float("nan"), float("inf"), float("-inf")],
    ids=["negative", "true", "false", "nan", "positive-infinity", "negative-infinity"],
)
def test_elapsed_ms_rejects_negative_boolean_and_nonfinite_values(
    elapsed_ms: float,
) -> None:
    # Arrange
    span = make_span(elapsed_ms=elapsed_ms)

    # Act and assert
    with pytest.raises(ValueError, match="^Invalid elapsed_ms$"):
        span.to_dict()


def test_payload_and_private_attributes_are_stripped_without_mutating_input() -> None:
    # Arrange
    marker = "fictitious raw payload"
    attributes = {
        "step": "retrieve",
        "tokens_in": 4,
        "prompt": marker,
        "nested": {"output": marker},
    }
    span = make_span(
        attributes=attributes,
        payload={"text": marker},
        payload_approved=True,
        redaction_state="unredacted",
    )

    # Act
    exported = span.to_dict()

    # Assert
    assert exported["attributes"] == {"step": "retrieve", "tokens_in": 4}
    assert exported["payload"] is None
    assert exported["payload_approved"] is False
    assert exported["redaction_state"] == "redacted"
    assert marker not in json.dumps(exported)
    assert attributes["prompt"] == marker


def test_unicode_route_is_accepted_and_exported_as_utf8() -> None:
    # Arrange
    requests: list[httpx.Request] = []

    def capture(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return accepted(request)

    exporter = TraceExporter(
        "fictitious-test-key",
        "http://collector.test",
        transport=httpx.MockTransport(capture),
    )
    route = "/café/東京"

    try:
        # Act
        emitted = exporter.emit(make_span(attributes={"route": route}))
        flushed = exporter.flush(2)
    finally:
        # Assert
        assert exporter.close(2)

    # Assert
    assert emitted is True
    assert flushed is True
    assert len(requests) == 1
    assert json.loads(requests[0].content)["spans"][0]["attributes"]["route"] == route
    assert route.encode("utf-8") in requests[0].content


def test_explicit_root_detaches_parent_but_preserves_trace_and_context() -> None:
    # Arrange
    requests: list[httpx.Request] = []

    def capture(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return accepted(request)

    exporter = TraceExporter(
        "fictitious-test-key",
        "http://collector.test",
        transport=httpx.MockTransport(capture),
    )
    instrumentation = Instrumentation(exporter=exporter)

    try:
        # Act
        with instrumentation.request_span(
            trace_id="trace-context", span_id="outer"
        ):
            with instrumentation.tool_span(span_id="child"):
                pass
            with instrumentation.tool_span(span_id="explicit-root", parent_id=None):
                pass
            with instrumentation.tool_span(span_id="after-root"):
                pass
        with instrumentation.tool_span(
            trace_id="trace-outside", span_id="outside"
        ):
            pass
        flushed = instrumentation.flush(2)
    finally:
        # Assert
        assert exporter.close(2)

    # Assert
    assert flushed is True
    spans = {
        span["span_id"]: span
        for request in requests
        for span in json.loads(request.content)["spans"]
    }
    assert set(spans) == {"outer", "child", "explicit-root", "after-root", "outside"}
    assert spans["outer"]["parent_id"] is None
    assert spans["child"]["parent_id"] == "outer"
    assert spans["explicit-root"]["parent_id"] is None
    assert spans["explicit-root"]["trace_id"] == "trace-context"
    assert spans["after-root"]["parent_id"] == "outer"
    assert spans["outside"]["parent_id"] is None
    assert spans["outside"]["trace_id"] == "trace-outside"


@pytest.mark.xfail(
    strict=True,
    reason=(
        "TESTGEN-SDK-001: credential-shaped envelope slugs must be rejected "
        "locally before any HTTP request and counted as dropped"
    ),
)
@pytest.mark.parametrize("field", ["trace_id", "span_id", "parent_id", "kind", "name", "status"])
def test_credential_shaped_envelope_fields_are_locally_rejected(field: str) -> None:
    # Arrange
    marker = "sk-live-rawSecret123"
    requests: list[httpx.Request] = []

    def capture(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return accepted(request)

    exporter = TraceExporter(
        "fictitious-test-key",
        "http://collector.test",
        transport=httpx.MockTransport(capture),
    )

    try:
        # Act
        emitted = exporter.emit(make_span(**{field: marker}))
        flushed = exporter.flush(2)
    finally:
        # Assert
        assert exporter.close(2)

    # Assert
    assert emitted is False
    assert flushed is True
    assert requests == []
    assert marker.encode() not in b"".join(request.content for request in requests)
    stats = exporter.stats
    assert stats.exported_spans == 0
    assert stats.dropped_spans == 1
    assert stats.drop_count == 1
    assert stats.failed_batches == 0
    assert stats.pending_spans == 0
