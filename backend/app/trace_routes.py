"""HTTP routes for trace ingest, listing, and tenant-scoped detail."""

from __future__ import annotations

import math
import os
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.auth import Identity, require_roles
from app.config import Settings, get_settings
from app.database import get_db
from app.errors import APIError
from app.idempotency import (
    fingerprint_request,
    idempotency_transaction,
    require_idempotency_key,
)
from app.trace_service import (
    MAX_BATCH_SPANS,
    TraceBatchRequest,
    get_trace_detail,
    ingest_trace_batch,
    list_traces,
)

router = APIRouter(prefix="/v1", tags=["traces"])

DEFAULT_RATE_LIMIT = 120
DEFAULT_SPAN_LIMIT = 100_000
DEFAULT_RATE_WINDOW_SECONDS = 60
_LIMITER_INIT_LOCK = threading.Lock()


def _env_positive_int(name: str, default: int) -> int:
    try:
        value = int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def _configured_batch_cap() -> int:
    configured = _env_positive_int("LLM_EVAL_TRACE_MAX_BATCH_SPANS", MAX_BATCH_SPANS)
    return min(configured, MAX_BATCH_SPANS)


@dataclass(slots=True)
class _WindowCounter:
    start: float
    requests: int = 0
    spans: int = 0


class FixedWindowRateLimiter:
    """Process-local fixed-window request and span limits, keyed by tenant."""

    def __init__(
        self,
        limit: int | None = None,
        window_seconds: int | None = None,
        *,
        span_limit: int | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        if limit is None:
            limit = _env_positive_int(
                "LLM_EVAL_TRACE_RATE_LIMIT_PER_MINUTE",
                _env_positive_int("LLM_EVAL_TRACE_RATE_LIMIT", DEFAULT_RATE_LIMIT),
            )
        if window_seconds is None:
            window_seconds = _env_positive_int(
                "LLM_EVAL_TRACE_RATE_WINDOW_SECONDS", DEFAULT_RATE_WINDOW_SECONDS
            )
        if span_limit is None:
            span_limit = _env_positive_int(
                "LLM_EVAL_TRACE_SPAN_LIMIT_PER_MINUTE",
                _env_positive_int("LLM_EVAL_TRACE_SPAN_LIMIT", DEFAULT_SPAN_LIMIT),
            )
        if limit <= 0 or window_seconds <= 0 or span_limit <= 0:
            raise ValueError("Trace rate limits must be positive")
        self.limit = limit
        self.window_seconds = window_seconds
        self.span_limit = span_limit
        self.clock = clock or time.time
        self._windows: dict[str, _WindowCounter] = {}
        self._lock = threading.Lock()

    def consume(self, tenant_id: str, span_count: int) -> int | None:
        """Consume capacity or return the seconds until the next fixed window."""

        now = float(self.clock())
        window_start = math.floor(now / self.window_seconds) * self.window_seconds
        with self._lock:
            counter = self._windows.get(tenant_id)
            if counter is None or counter.start != window_start:
                counter = _WindowCounter(start=window_start)
                self._windows[tenant_id] = counter
            if (
                counter.requests >= self.limit
                or counter.spans + span_count > self.span_limit
            ):
                return max(
                    1, math.ceil(window_start + self.window_seconds - now)
                )
            counter.requests += 1
            counter.spans += span_count
            return None


def _rate_limiter(request: Request) -> FixedWindowRateLimiter:
    limiter = getattr(request.app.state, "trace_rate_limiter", None)
    if limiter is None:
        with _LIMITER_INIT_LOCK:
            limiter = getattr(request.app.state, "trace_rate_limiter", None)
            if limiter is None:
                limiter = FixedWindowRateLimiter()
                request.app.state.trace_rate_limiter = limiter
    return limiter


def _request_clock(request: Request) -> Callable[[], datetime]:
    return getattr(
        request.app.state,
        "trace_clock",
        lambda: datetime.now(timezone.utc),
    )


def _rate_limit_error(retry_after: int) -> APIError:
    return APIError(
        429,
        "rate_limited",
        "Trace ingest rate limit exceeded",
        headers={"Retry-After": str(retry_after)},
    )


@router.post("/trace-batches", status_code=202)
async def create_trace_batch(
    request: Request,
    payload: TraceBatchRequest,
    session: Session = Depends(get_db),
    identity: Identity = Depends(
        require_roles("ingest", "reader", "reviewer", "admin")
    ),
    settings: Settings = Depends(get_settings),
    idempotency_key: str = Depends(require_idempotency_key),
) -> JSONResponse:
    batch_cap = _configured_batch_cap()
    if len(payload.spans) > batch_cap:
        raise APIError(
            422,
            "batch_too_large",
            f"Trace batches may contain at most {batch_cap} spans",
        )
    try:
        submitted_body = await request.json()
        request_hash = fingerprint_request(request, submitted_body)
    except (TypeError, ValueError, RecursionError):
        raise APIError(422, "validation_error", "Request validation failed") from None

    with idempotency_transaction(
        session,
        tenant_id=identity.tenant_id,
        key=idempotency_key,
        request_hash=request_hash,
    ) as transaction:
        if transaction.replayed:
            return transaction.replay_response()
        retry_after = _rate_limiter(request).consume(
            identity.tenant_id, len(payload.spans)
        )
        if retry_after is not None:
            raise _rate_limit_error(retry_after)
        result = ingest_trace_batch(
            session,
            identity,
            payload.spans,
            clock=_request_clock(request),
            partial_after_seconds=settings.trace_partial_after_seconds,
            payload_ttl_days=settings.payload_ttl_days,
            trace_ttl_days=settings.trace_ttl_days,
        )
        response = result.as_dict()
        transaction.complete(response, status_code=202)
        return JSONResponse(content=response, status_code=202)


@router.get("/traces")
def read_traces(
    request: Request,
    session: Session = Depends(get_db),
    identity: Identity = Depends(require_roles("reader", "reviewer", "admin")),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    with session.begin():
        traces = list_traces(
            session,
            identity,
            clock=_request_clock(request),
            partial_after_seconds=settings.trace_partial_after_seconds,
        )
    return {"traces": traces}


@router.get("/traces/{trace_id}")
def read_trace(
    trace_id: str,
    request: Request,
    session: Session = Depends(get_db),
    identity: Identity = Depends(require_roles("reader", "reviewer", "admin")),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    with session.begin():
        trace = get_trace_detail(
            session,
            identity,
            trace_id,
            clock=_request_clock(request),
            partial_after_seconds=settings.trace_partial_after_seconds,
        )
    return {
        "trace": {key: value for key, value in trace.items() if key != "spans"},
        "spans": trace["spans"],
    }


__all__ = [
    "DEFAULT_RATE_LIMIT",
    "DEFAULT_RATE_WINDOW_SECONDS",
    "DEFAULT_SPAN_LIMIT",
    "FixedWindowRateLimiter",
    "create_trace_batch",
    "read_trace",
    "read_traces",
    "router",
]
