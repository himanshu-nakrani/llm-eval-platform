"""Bounded, non-blocking trace export with idempotent retries."""

from __future__ import annotations

import hashlib
import json
import threading
import time
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Callable

import httpx

from .spans import Span

MAX_BATCH_SPANS = 1_000
_RETRYABLE_STATUSES = frozenset({408, 425, 429})


@dataclass(frozen=True, slots=True)
class ExporterStats:
    """A point-in-time snapshot; counts are spans unless explicitly batched."""

    pending_spans: int
    queued_spans: int
    exported_spans: int
    dropped_spans: int
    dropped_attributes: int
    successful_batches: int
    failed_batches: int
    retries: int
    last_status: int | None

    @property
    def drop_count(self) -> int:
        return self.dropped_spans


class TraceExporter:
    """Export spans on a daemon worker without network I/O in ``emit``.

    The bound includes queued and in-flight spans. Once full, new spans are
    dropped and ``emit`` returns ``False`` immediately. After retry exhaustion,
    the affected batch is counted as dropped. No response bodies or credentials
    are logged or retained.
    """

    def __init__(
        self,
        api_key: str,
        base_url: str,
        *,
        queue_size: int = 1_024,
        batch_size: int = 100,
        max_retries: int = 3,
        backoff_base: float = 0.1,
        backoff_cap: float = 5.0,
        timeout: float = 2.0,
        transport: httpx.BaseTransport | None = None,
        sleeper: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if not isinstance(api_key, str) or not api_key:
            raise ValueError("api_key must be a non-empty string")
        if not isinstance(base_url, str) or not base_url.strip():
            raise ValueError("base_url must be a non-empty string")
        if queue_size <= 0:
            raise ValueError("queue_size must be positive")
        if not 1 <= batch_size <= MAX_BATCH_SPANS:
            raise ValueError(f"batch_size must be between 1 and {MAX_BATCH_SPANS}")
        if max_retries < 0:
            raise ValueError("max_retries cannot be negative")
        if backoff_base < 0 or backoff_cap < backoff_base:
            raise ValueError("backoff_cap must be greater than or equal to backoff_base")
        if timeout <= 0:
            raise ValueError("timeout must be positive")

        self._api_key = api_key
        base = base_url.rstrip("/")
        root = base if base.endswith("/v1") else f"{base}/v1"
        self._endpoint = f"{root}/trace-batches"
        self._queue_size = queue_size
        self._batch_size = batch_size
        self._max_retries = max_retries
        self._backoff_base = float(backoff_base)
        self._backoff_cap = float(backoff_cap)
        self._timeout = float(timeout)
        self._transport = transport
        self._sleeper = sleeper
        self._clock = clock

        self._condition = threading.Condition()
        self._queue: deque[dict[str, Any]] = deque()
        self._pending = 0
        self._accepting = True
        self._stopped = False
        self._exported = 0
        self._dropped = 0
        self._dropped_attributes = 0
        self._successful_batches = 0
        self._failed_batches = 0
        self._retries = 0
        self._last_status: int | None = None

        self._worker = threading.Thread(
            target=self._run,
            name="llm-eval-trace-exporter",
            daemon=True,
        )
        self._worker.start()

    @property
    def drop_count(self) -> int:
        """Total spans rejected locally or dropped after export failure."""

        with self._condition:
            return self._dropped

    @property
    def stats(self) -> ExporterStats:
        with self._condition:
            return ExporterStats(
                pending_spans=self._pending,
                queued_spans=len(self._queue),
                exported_spans=self._exported,
                dropped_spans=self._dropped,
                dropped_attributes=self._dropped_attributes,
                successful_batches=self._successful_batches,
                failed_batches=self._failed_batches,
                retries=self._retries,
                last_status=self._last_status,
            )

    def emit(self, span: Span | Mapping[str, Any]) -> bool:
        """Privacy-strip and enqueue a span, returning false when not accepted.

        This method performs no network calls and never waits for collector
        capacity. Invalid spans and calls after close are also rejected without
        raising into the application.
        """

        try:
            value = span if isinstance(span, Span) else Span.from_dict(span)
            item, dropped_attributes = value._to_dict()
        except Exception:
            with self._condition:
                self._dropped += 1
            return False

        with self._condition:
            self._dropped_attributes += dropped_attributes
            if not self._accepting or self._pending >= self._queue_size:
                self._dropped += 1
                return False
            self._queue.append(item)
            self._pending += 1
            self._condition.notify()
            return True

    def flush(self, timeout: float | None = 5.0) -> bool:
        """Wait until all currently pending work reaches a terminal outcome.

        ``True`` means the queue drained, including batches counted as dropped;
        inspect :attr:`stats` for export success. ``False`` means the timeout
        elapsed. Collection failures themselves are never raised.
        """

        with self._condition:
            return self._condition.wait_for(
                lambda: self._pending == 0,
                timeout=self._remaining(timeout),
            )

    def close(self, timeout: float | None = 5.0) -> bool:
        """Stop accepting spans, drain pending work, and stop the worker."""

        with self._condition:
            self._accepting = False
            self._condition.notify_all()
            return self._condition.wait_for(
                lambda: self._stopped,
                timeout=self._remaining(timeout),
            )

    @staticmethod
    def _remaining(timeout: float | None) -> float | None:
        return None if timeout is None else max(0.0, timeout)

    def _run(self) -> None:
        client: httpx.Client | None = None
        try:
            client = httpx.Client(
                headers={"X-API-Key": self._api_key},
                timeout=httpx.Timeout(self._timeout),
                transport=self._transport,
                follow_redirects=False,
            )
            while True:
                with self._condition:
                    while not self._queue and self._accepting:
                        self._condition.wait()
                    if not self._queue and not self._accepting:
                        break
                    batch = [
                        self._queue.popleft()
                        for _ in range(min(self._batch_size, len(self._queue)))
                    ]

                try:
                    body = json.dumps(
                        {"spans": batch},
                        sort_keys=True,
                        separators=(",", ":"),
                        ensure_ascii=False,
                        allow_nan=False,
                    ).encode("utf-8")
                    key = hashlib.sha256(body).hexdigest()
                    success, status, retries = self._deliver(client, body, key)
                except Exception:
                    success, status, retries = False, None, 0

                with self._condition:
                    self._pending -= len(batch)
                    self._retries += retries
                    self._last_status = status
                    if success:
                        self._exported += len(batch)
                        self._successful_batches += 1
                    else:
                        self._dropped += len(batch)
                        self._failed_batches += 1
                    self._condition.notify_all()
        except Exception:
            # A custom transport or client failure must not strand flush waiters.
            with self._condition:
                failed = self._pending
                self._dropped += failed
                self._pending = 0
                self._queue.clear()
                if failed:
                    self._failed_batches += 1
                self._condition.notify_all()
        finally:
            if client is not None:
                try:
                    client.close()
                except Exception:
                    pass
            with self._condition:
                self._stopped = True
                self._condition.notify_all()

    def _deliver(
        self,
        client: httpx.Client,
        body: bytes,
        key: str,
    ) -> tuple[bool, int | None, int]:
        retries = 0
        for attempt in range(self._max_retries + 1):
            status: int | None = None
            retry_after = 0.0
            try:
                # Use the absolute normalized endpoint so /v1 is not duplicated
                # and no trailing-slash redirect can leak the API key.
                response = client.post(
                    self._endpoint,
                    content=body,
                    headers={
                        "Content-Type": "application/json",
                        "Idempotency-Key": key,
                    },
                )
                status = response.status_code
                if 200 <= status < 300:
                    return True, status, retries
                retry_after = self._parse_retry_after(
                    response.headers.get("Retry-After")
                )
            except Exception:
                # Network and custom-transport failures are retryable and are
                # deliberately not propagated or logged with request content.
                pass

            if attempt >= self._max_retries:
                return False, status, retries
            if status is not None and not self._is_retryable(status):
                return False, status, retries

            exponential = min(
                self._backoff_cap,
                self._backoff_base * (2**attempt),
            )
            # Retry-After increases the delay, while backoff_cap keeps every
            # sleep bounded even if a collector requests an excessive delay.
            delay = min(
                self._backoff_cap,
                max(exponential, retry_after),
            )
            retries += 1
            try:
                self._sleeper(delay)
            except Exception:
                return False, status, retries

        return False, None, retries

    def _parse_retry_after(self, value: str | None) -> float:
        if not value:
            return 0.0
        try:
            return max(0.0, float(value))
        except ValueError:
            try:
                parsed = parsedate_to_datetime(value)
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                return max(0.0, parsed.timestamp() - self._clock())
            except (TypeError, ValueError, OverflowError):
                return 0.0

    @staticmethod
    def _is_retryable(status: int) -> bool:
        return status in _RETRYABLE_STATUSES or 500 <= status < 600


__all__ = ["ExporterStats", "MAX_BATCH_SPANS", "TraceExporter"]
