from __future__ import annotations

from datetime import datetime, timezone
from email.utils import format_datetime

import httpx
import pytest

from conftest import accepted, make_span
from llm_eval_instrumentation import MAX_BATCH_SPANS, TraceExporter


@pytest.mark.parametrize(
    "options",
    [
        {
            "queue_size": 1,
            "batch_size": 1,
            "max_retries": 0,
            "backoff_base": 0,
            "backoff_cap": 0,
            "timeout": 0.001,
        },
        {"batch_size": MAX_BATCH_SPANS},
    ],
    ids=["lower-bounds", "maximum-batch-size"],
)
def test_constructor_accepts_numeric_boundaries(options: dict[str, float | int]) -> None:
    # Arrange
    exporter = TraceExporter(
        "fictitious-test-key",
        "http://collector.test",
        transport=httpx.MockTransport(accepted),
        **options,
    )

    try:
        # Act
        closed = exporter.close(2)
    finally:
        # Assert
        exporter.close(0)

    # Assert
    assert closed is True


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ({"queue_size": 0}, "queue_size must be positive"),
        ({"queue_size": -1}, "queue_size must be positive"),
        ({"batch_size": 0}, "batch_size must be between 1 and 1000"),
        ({"batch_size": MAX_BATCH_SPANS + 1}, "batch_size must be between 1 and 1000"),
        ({"max_retries": -1}, "max_retries cannot be negative"),
        ({"backoff_base": -0.1}, "backoff_cap must be greater than or equal to backoff_base"),
        (
            {"backoff_base": 0.2, "backoff_cap": 0.1},
            "backoff_cap must be greater than or equal to backoff_base",
        ),
        ({"timeout": 0}, "timeout must be positive"),
        ({"timeout": -0.1}, "timeout must be positive"),
    ],
    ids=[
        "zero-queue",
        "negative-queue",
        "zero-batch",
        "over-max-batch",
        "negative-retries",
        "negative-backoff-base",
        "cap-below-base",
        "zero-timeout",
        "negative-timeout",
    ],
)
def test_constructor_rejects_out_of_range_numeric_bounds(
    options: dict[str, float | int], message: str
) -> None:
    # Arrange
    # Validation happens before the worker starts, so no cleanup is needed.

    # Act and assert
    with pytest.raises(ValueError, match=f"^{message}$"):
        TraceExporter(
            "fictitious-test-key",
            "http://collector.test",
            transport=httpx.MockTransport(accepted),
            **options,
        )


@pytest.mark.xfail(
    strict=True,
    reason=(
        "TESTGEN-SDK-002: boolean and non-finite numeric exporter options "
        "must be rejected synchronously"
    ),
)
@pytest.mark.parametrize(
    "options",
    [
        {"queue_size": True},
        {"queue_size": float("nan")},
        {"batch_size": True},
        {"max_retries": True},
        {"max_retries": float("nan")},
        {"backoff_base": float("nan")},
        {"backoff_base": float("inf"), "backoff_cap": float("inf")},
        {"backoff_cap": float("nan")},
        {"backoff_cap": float("inf")},
        {"timeout": float("nan")},
        {"timeout": float("inf")},
    ],
    ids=[
        "boolean-queue",
        "nan-queue",
        "boolean-batch",
        "boolean-retries",
        "nan-retries",
        "nan-backoff-base",
        "infinite-backoff-base-and-cap",
        "nan-backoff-cap",
        "infinite-backoff-cap",
        "nan-timeout",
        "infinite-timeout",
    ],
)
def test_constructor_rejects_boolean_and_nonfinite_options_synchronously(
    options: dict[str, float | int],
) -> None:
    # Arrange
    exporter: TraceExporter | None = None

    # Act and assert
    try:
        with pytest.raises(ValueError):
            exporter = TraceExporter(
                "fictitious-test-key",
                "http://collector.test",
                transport=httpx.MockTransport(accepted),
                **options,
            )
    finally:
        if exporter is not None:
            exporter.close(2)


@pytest.mark.parametrize("status", [400, 401, 404, 422])
def test_nonretryable_status_drops_batch_without_retry_or_sleep(status: int) -> None:
    # Arrange
    requests: list[httpx.Request] = []
    sleeps: list[float] = []

    def reject(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(status, request=request)

    exporter = TraceExporter(
        "fictitious-test-key",
        "http://collector.test",
        max_retries=3,
        sleeper=sleeps.append,
        transport=httpx.MockTransport(reject),
    )

    try:
        # Act
        emitted = exporter.emit(make_span())
        flushed = exporter.flush(2)
    finally:
        # Assert
        assert exporter.close(2)

    # Assert
    assert emitted is True
    assert flushed is True
    assert len(requests) == 1
    assert sleeps == []
    stats = exporter.stats
    assert stats.exported_spans == 0
    assert stats.dropped_spans == 1
    assert stats.failed_batches == 1
    assert stats.retries == 0
    assert stats.last_status == status
    assert stats.pending_spans == 0


@pytest.mark.parametrize(
    "retry_after",
    ["not-a-date", "12seconds", "Wed, 32 Foo 2026 99:99:99 GMT"],
    ids=["plain-text", "numeric-with-suffix", "invalid-http-date"],
)
def test_malformed_retry_after_uses_exponential_backoff(retry_after: str) -> None:
    # Arrange
    requests: list[httpx.Request] = []
    sleeps: list[float] = []

    def fail_then_accept(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if len(requests) == 1:
            return httpx.Response(
                503,
                headers={"Retry-After": retry_after},
                request=request,
            )
        return accepted(request)

    exporter = TraceExporter(
        "fictitious-test-key",
        "http://collector.test",
        max_retries=1,
        backoff_base=0.25,
        backoff_cap=5,
        clock=lambda: 1_767_225_600.0,
        sleeper=sleeps.append,
        transport=httpx.MockTransport(fail_then_accept),
    )

    try:
        # Act
        emitted = exporter.emit(make_span())
        flushed = exporter.flush(2)
    finally:
        # Assert
        assert exporter.close(2)

    # Assert
    assert emitted is True
    assert flushed is True
    assert len(requests) == 2
    assert sleeps == [0.25]
    assert exporter.stats.retries == 1
    assert exporter.stats.exported_spans == 1
    assert exporter.stats.dropped_spans == 0


def test_http_date_retry_after_uses_fake_clock_and_sleeper() -> None:
    # Arrange
    now = datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp()
    retry_at = datetime.fromtimestamp(now + 3, tz=timezone.utc)
    requests: list[httpx.Request] = []
    sleeps: list[float] = []

    def rate_limit_then_accept(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if len(requests) == 1:
            return httpx.Response(
                429,
                headers={"Retry-After": format_datetime(retry_at, usegmt=True)},
                request=request,
            )
        return accepted(request)

    exporter = TraceExporter(
        "fictitious-test-key",
        "http://collector.test",
        max_retries=1,
        backoff_base=0.25,
        backoff_cap=10,
        clock=lambda: now,
        sleeper=sleeps.append,
        transport=httpx.MockTransport(rate_limit_then_accept),
    )

    try:
        # Act
        emitted = exporter.emit(make_span())
        flushed = exporter.flush(2)
    finally:
        # Assert
        assert exporter.close(2)

    # Assert
    assert emitted is True
    assert flushed is True
    assert len(requests) == 2
    assert sleeps == [3.0]
    assert exporter.stats.retries == 1
    assert exporter.stats.exported_spans == 1
    assert exporter.stats.dropped_spans == 0
