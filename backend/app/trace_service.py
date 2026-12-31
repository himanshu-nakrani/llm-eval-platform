"""Tenant-scoped, privacy-preserving OpenTelemetry trace ingestion."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.orm import Session

from app.auth import Identity
from app.errors import APIError
from app.fixture_service import FIXTURE_TTL_DAYS, get_fixture, store_fixture
from app.models import RetentionTombstone, Span, Trace
from app.privacy import contains_sensitive_text, sanitize_sensitive_data

ALLOWED_ATTRIBUTES = frozenset(
    {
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
)
MAX_BATCH_SPANS = 1_000
DEFAULT_PARTIAL_AFTER_SECONDS = 120
DEFAULT_TRACE_TTL_DAYS = 30
_INSERT_CHUNK_SIZE = 500
_OPAQUE_SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]*")
_ROUTE_FORBIDDEN = re.compile(r"[\s?#\x00-\x1f\x7f-\x9f]")
_SLUG_ATTRIBUTES = frozenset(
    {
        "step",
        "model",
        "provider_revision",
        "app_revision",
        "pseudonymous_actor_id",
    }
)
_NUMERIC_ATTRIBUTES = frozenset({"tokens_in", "tokens_out", "cost"})
_ATTRIBUTE_SLUG_MAX_LENGTH = 128
_DROP_ATTRIBUTE = object()

Clock = Callable[[], datetime]


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _iso_utc(value: datetime | None) -> str | None:
    if value is None:
        return None
    return _as_utc(value).isoformat()


class SpanInput(BaseModel):
    """The OTel-shaped span envelope; kind is deliberately extensible."""

    model_config = ConfigDict(extra="forbid")

    trace_id: str = Field(min_length=1, max_length=128)
    span_id: str = Field(min_length=1, max_length=128)
    parent_id: str | None = Field(default=None, min_length=1, max_length=128)
    kind: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=256)
    started_at: datetime
    elapsed_ms: float = Field(ge=0, allow_inf_nan=False, strict=True)
    status: str = Field(default="ok", min_length=1, max_length=64)
    attributes: dict[str, Any] = Field(default_factory=dict)
    payload: Any = None
    payload_approved: StrictBool = False
    redaction_state: str = Field(default="redacted", min_length=1, max_length=32)


class TraceBatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    spans: list[SpanInput] = Field(min_length=1)


@dataclass(frozen=True, slots=True)
class IngestResult:
    accepted: int
    duplicates: int
    dropped_attributes: int
    discarded_payloads: int
    trace_ids: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "accepted": self.accepted,
            "duplicates": self.duplicates,
            "dropped_attributes": self.dropped_attributes,
            "discarded_payloads": self.discarded_payloads,
            "trace_ids": list(self.trace_ids),
        }


@dataclass(slots=True)
class _PreparedSpan:
    trace_id: str
    span_id: str
    parent_id: str | None
    kind: str
    name: str
    started_at: datetime
    elapsed_ms: float
    status: str
    attributes: dict[str, Any]
    redaction_state: str
    payload_content: Mapping[str, Any] | None
    dropped_attributes: int
    discarded_payload: bool

    @property
    def key(self) -> tuple[str, str]:
        return self.trace_id, self.span_id


def _chunks(values: list[Any], size: int = _INSERT_CHUNK_SIZE) -> Iterator[list[Any]]:
    for offset in range(0, len(values), size):
        yield values[offset : offset + size]


def _is_opaque_slug(value: Any, max_length: int) -> bool:
    return (
        isinstance(value, str)
        and 0 < len(value) <= max_length
        and _OPAQUE_SLUG.fullmatch(value) is not None
        and not contains_sensitive_text(value)
    )


def _trace_expired(trace: Trace, now: datetime) -> bool:
    return _as_utc(trace.expires_at) <= _as_utc(now)


def _is_route_path(value: Any) -> bool:
    return (
        isinstance(value, str)
        and value.startswith("/")
        and not value.startswith("//")
        and _ROUTE_FORBIDDEN.search(value) is None
        and not contains_sensitive_text(value)
    )


def _is_nonnegative_number(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return value >= 0
    return (
        isinstance(value, float)
        and math.isfinite(value)
        and value >= 0
    )


def _valid_attribute_value(key: str, value: Any) -> bool:
    if key == "route":
        return _is_route_path(value)
    if key in _SLUG_ATTRIBUTES:
        return _is_opaque_slug(value, _ATTRIBUTE_SLUG_MAX_LENGTH)
    if key in _NUMERIC_ATTRIBUTES:
        return _is_nonnegative_number(value) and not contains_sensitive_text(value)
    return False


def _validate_span_envelope(span: SpanInput) -> None:
    slug_fields = (
        (span.trace_id, 128),
        (span.span_id, 128),
        (span.kind, 64),
        (span.name, 256),
        (span.status, 64),
        (span.redaction_state, 32),
    )
    if any(not _is_opaque_slug(value, limit) for value, limit in slug_fields):
        raise APIError(422, "validation_error", "Request validation failed")
    if span.parent_id is not None and not _is_opaque_slug(span.parent_id, 128):
        raise APIError(422, "validation_error", "Request validation failed")
    if not _is_nonnegative_number(span.elapsed_ms):
        raise APIError(422, "validation_error", "Request validation failed")


def _allowlist_value(
    value: Any, attribute: str | None = None
) -> tuple[Any, int]:
    """Apply the attribute allowlist and value shapes without copying drops."""

    if attribute is not None:
        if _valid_attribute_value(attribute, value):
            return value, 0
        return _DROP_ATTRIBUTE, 1
    if not isinstance(value, Mapping):
        return _DROP_ATTRIBUTE, 1

    clean: dict[str, Any] = {}
    dropped = 0
    for key, item in value.items():
        if key not in ALLOWED_ATTRIBUTES:
            dropped += 1
            continue
        clean_item, nested_dropped = _allowlist_value(item, key)
        if clean_item is not _DROP_ATTRIBUTE:
            clean[key] = clean_item
        dropped += nested_dropped
    return clean, dropped


def _prepare_span(
    span: SpanInput,
    identity: Identity,
) -> _PreparedSpan:
    _validate_span_envelope(span)
    try:
        allowlisted, dropped = _allowlist_value(span.attributes)
        sanitization = sanitize_sensitive_data(allowlisted)
        attributes = sanitization.content
        if not isinstance(attributes, dict):
            raise TypeError
        # Validate finite JSON before any database parameter contains the data.
        json.dumps(attributes, allow_nan=False)
    except (TypeError, ValueError, OverflowError, RecursionError):
        raise APIError(
            422,
            "invalid_span_attributes",
            "Span attributes must contain finite JSON values",
        ) from None
    dropped += sanitization.dropped_fields

    # Client approval is not authority. Only the server-resolved reviewer role
    # can cross the fixture persistence boundary.
    may_store_payload = (
        identity.has_role("reviewer")
        and span.payload_approved is True
        and span.redaction_state == "redacted"
    )
    discarded = span.payload is not None and not may_store_payload
    payload_content: Mapping[str, Any] | None = None
    if span.payload is not None and may_store_payload:
        if isinstance(span.payload, Mapping):
            payload_content = dict(span.payload)
        else:
            payload_content = {"value": span.payload}

    return _PreparedSpan(
        trace_id=span.trace_id,
        span_id=span.span_id,
        parent_id=span.parent_id,
        kind=span.kind,
        name=span.name,
        started_at=_as_utc(span.started_at),
        elapsed_ms=span.elapsed_ms,
        status=span.status,
        attributes=attributes,
        redaction_state=span.redaction_state,
        payload_content=payload_content,
        dropped_attributes=dropped,
        discarded_payload=discarded,
    )


def _span_values(prepared: _PreparedSpan, tenant_id: str, now: datetime) -> dict[str, Any]:
    # Payload content is intentionally absent. Eligible payloads are stored and
    # linked only after this insert identifies newly accepted span keys.
    return {
        "tenant_id": tenant_id,
        "trace_id": prepared.trace_id,
        "span_id": prepared.span_id,
        "parent_id": prepared.parent_id,
        "kind": prepared.kind,
        "name": prepared.name,
        "started_at": prepared.started_at,
        "elapsed_ms": prepared.elapsed_ms,
        "status": prepared.status,
        "attributes": prepared.attributes,
        "payload_ref": None,
        "payload_approved": False,
        "redaction_state": prepared.redaction_state,
        "created_at": now,
    }


def _load_snapshot(
    session: Session,
    tenant_id: str,
    trace_ids: Sequence[str] | None,
    *,
    for_update: bool,
) -> tuple[list[Trace], dict[str, list[Span]]]:
    trace_statement = select(Trace).where(Trace.tenant_id == tenant_id)
    span_statement = select(Span).where(Span.tenant_id == tenant_id)
    if trace_ids is not None:
        if not trace_ids:
            return [], {}
        trace_statement = trace_statement.where(Trace.trace_id.in_(trace_ids))
        span_statement = span_statement.where(Span.trace_id.in_(trace_ids))
    trace_statement = trace_statement.order_by(Trace.first_seen_at, Trace.trace_id)
    if for_update:
        trace_statement = trace_statement.with_for_update()
    span_statement = span_statement.order_by(
        Span.trace_id, Span.started_at, Span.span_id
    )

    traces = list(session.scalars(trace_statement).all())
    spans = list(session.scalars(span_statement).all())
    grouped: dict[str, list[Span]] = {trace.trace_id: [] for trace in traces}
    for span in spans:
        grouped.setdefault(span.trace_id, []).append(span)
    return traces, grouped


def _metadata_value(spans: list[Span], key: str) -> str | None:
    for span in spans:
        value = span.attributes.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def _assign_if_changed(instance: Trace, field: str, value: Any) -> None:
    if getattr(instance, field) != value:
        setattr(instance, field, value)


def _recompute_trace(
    trace: Trace,
    spans: list[Span],
    now: datetime,
    partial_after_seconds: int,
) -> None:
    span_ids = {span.span_id for span in spans}
    root = next(
        (
            span
            for span in spans
            if span.parent_id is None and span.kind == "request"
        ),
        None,
    )
    missing_parent = any(
        span.parent_id is not None and span.parent_id not in span_ids
        for span in spans
    )
    complete = root is not None and not missing_parent
    first_seen = _as_utc(trace.first_seen_at)
    incomplete_long_enough = now - first_seen >= timedelta(
        seconds=partial_after_seconds
    )
    state = (
        "complete"
        if complete
        else "partial"
        if incomplete_long_enough
        else "open"
    )

    if complete:
        completed_at = (
            trace.completed_at
            if trace.state == "complete" and trace.completed_at is not None
            else now
        )
    else:
        completed_at = None

    metadata_spans = ([root] if root is not None else []) + [
        span for span in spans if span is not root
    ]
    redaction_state = (
        "redacted"
        if all(span.redaction_state == "redacted" for span in spans)
        else "unredacted"
    )
    # Approval on Trace describes content actually persisted through the
    # reviewer-gated fixture flow, never a client's unprivileged flag.
    payload_approved = any(
        span.payload_approved is True and span.payload_ref is not None
        for span in spans
    )

    _assign_if_changed(trace, "root_span_id", root.span_id if root else None)
    _assign_if_changed(trace, "state", state)
    _assign_if_changed(trace, "completed_at", completed_at)
    _assign_if_changed(
        trace, "app_revision", _metadata_value(metadata_spans, "app_revision")
    )
    _assign_if_changed(
        trace,
        "pseudonymous_actor_id",
        _metadata_value(metadata_spans, "pseudonymous_actor_id"),
    )
    _assign_if_changed(trace, "redaction_state", redaction_state)
    _assign_if_changed(trace, "payload_approved", payload_approved)


def _recompute_traces(
    session: Session,
    tenant_id: str,
    trace_ids: Sequence[str],
    now: datetime,
    partial_after_seconds: int,
) -> None:
    traces, grouped = _load_snapshot(
        session, tenant_id, trace_ids, for_update=True
    )
    for trace in traces:
        _recompute_trace(
            trace,
            grouped.get(trace.trace_id, []),
            now,
            partial_after_seconds,
        )
    session.flush()


def ingest_trace_batch(
    session: Session,
    identity: Identity,
    spans: Sequence[SpanInput | Mapping[str, Any]],
    *,
    clock: Clock = utc_now,
    partial_after_seconds: int = DEFAULT_PARTIAL_AFTER_SECONDS,
    payload_ttl_days: int = FIXTURE_TTL_DAYS,
    trace_ttl_days: int = DEFAULT_TRACE_TTL_DAYS,
) -> IngestResult:
    """Ingest one bounded batch using PostgreSQL inserts with conflict no-ops."""

    submitted = list(spans)
    if not submitted:
        raise APIError(422, "empty_trace_batch", "Trace batch must contain a span")
    if len(submitted) > MAX_BATCH_SPANS:
        raise APIError(
            422,
            "batch_too_large",
            f"Trace batches may contain at most {MAX_BATCH_SPANS} spans",
        )
    try:
        validated = [
            span
            if isinstance(span, SpanInput)
            else SpanInput.model_validate(span)
            for span in submitted
        ]
    except ValidationError:
        raise APIError(422, "validation_error", "Request validation failed") from None

    if (
        isinstance(payload_ttl_days, bool)
        or not isinstance(payload_ttl_days, int)
        or payload_ttl_days <= 0
        or isinstance(trace_ttl_days, bool)
        or not isinstance(trace_ttl_days, int)
        or trace_ttl_days <= 0
    ):
        raise ValueError("Retention TTL values must be positive integers")
    now = _as_utc(clock())
    prepared = [_prepare_span(span, identity) for span in validated]
    trace_ids = tuple(sorted({span.trace_id for span in prepared}))

    # The first delivery of a key within this batch is the candidate winner.
    # Sorting gives concurrent overlapping batches a consistent lock order.
    unique_by_key: dict[tuple[str, str], _PreparedSpan] = {}
    for span in prepared:
        unique_by_key.setdefault(span.key, span)
    unique = sorted(unique_by_key.values(), key=lambda span: span.key)

    trace_values = [
        {
            "tenant_id": identity.tenant_id,
            "trace_id": trace_id,
            "root_span_id": None,
            "state": "open",
            "first_seen_at": now,
            "last_seen_at": now,
            "expires_at": now + timedelta(days=trace_ttl_days),
            "completed_at": None,
            "app_revision": None,
            "pseudonymous_actor_id": None,
            "redaction_state": "redacted",
            "payload_approved": False,
        }
        for trace_id in trace_ids
    ]
    for chunk in _chunks(trace_values):
        session.execute(
            postgresql_insert(Trace)
            .values(chunk)
            .on_conflict_do_nothing(index_elements=["tenant_id", "trace_id"])
        )
    # Lock every touched trace before checking tombstones or writing spans and
    # payload fixtures.  A concurrent purge therefore either wins and causes a
    # safe 409 rollback, or waits and includes the committed spans in its closure.
    session.scalars(
        select(Trace)
        .where(
            Trace.tenant_id == identity.tenant_id,
            Trace.trace_id.in_(trace_ids),
        )
        .order_by(Trace.trace_id)
        .with_for_update()
    ).all()
    purged_trace = session.scalar(
        select(RetentionTombstone.resource_id)
        .where(
            RetentionTombstone.tenant_id == identity.tenant_id,
            RetentionTombstone.resource_type == "trace",
            RetentionTombstone.resource_id.in_(trace_ids),
        )
        .limit(1)
    )
    if purged_trace is not None:
        raise APIError(409, "trace_purged", "Trace has been purged")
    expired_trace = session.scalar(
        select(Trace.trace_id)
        .where(
            Trace.tenant_id == identity.tenant_id,
            Trace.trace_id.in_(trace_ids),
            Trace.expires_at <= now,
        )
        .limit(1)
    )
    if expired_trace is not None:
        raise APIError(409, "trace_expired", "Trace retention period has elapsed")

    inserted_keys: set[tuple[str, str]] = set()
    for chunk in _chunks(unique):
        statement = (
            postgresql_insert(Span)
            .values([_span_values(span, identity.tenant_id, now) for span in chunk])
            .on_conflict_do_nothing(constraint="pk_span")
            .returning(Span.trace_id, Span.span_id)
        )
        inserted_keys.update(
            (row.trace_id, row.span_id) for row in session.execute(statement).all()
        )

    inserted = [span for span in unique if span.key in inserted_keys]
    # Duplicate deliveries never create fixtures, including when their client
    # supplied a different payload for an existing span key.
    for span in prepared:
        if span.key not in inserted_keys:
            span.payload_content = None

    for span in inserted:
        if span.payload_content is None:
            continue
        stored = store_fixture(
            session,
            identity,
            span.payload_content,
            payload_approved=True,
            redaction_state="redacted",
            now=now,
            payload_ttl_days=payload_ttl_days,
        )
        session.execute(
            update(Span)
            .where(
                Span.tenant_id == identity.tenant_id,
                Span.trace_id == span.trace_id,
                Span.span_id == span.span_id,
            )
            .values(
                payload_ref=stored.ref,
                payload_approved=True,
                redaction_state="redacted",
            )
        )
        span.payload_content = None

    accepted_trace_ids = {span.trace_id for span in inserted}
    if accepted_trace_ids:
        session.execute(
            update(Trace)
            .where(
                Trace.tenant_id == identity.tenant_id,
                Trace.trace_id.in_(accepted_trace_ids),
            )
            .values(last_seen_at=now)
        )

    _recompute_traces(
        session,
        identity.tenant_id,
        trace_ids,
        now,
        partial_after_seconds,
    )
    accepted = len(inserted_keys)
    return IngestResult(
        accepted=accepted,
        duplicates=len(prepared) - accepted,
        dropped_attributes=sum(span.dropped_attributes for span in prepared),
        discarded_payloads=sum(span.discarded_payload for span in prepared),
        trace_ids=trace_ids,
    )


def _trace_dict(trace: Trace, span_count: int) -> dict[str, Any]:
    return {
        "trace_id": trace.trace_id,
        "root_span_id": trace.root_span_id,
        "state": trace.state,
        "first_seen_at": _iso_utc(trace.first_seen_at),
        "last_seen_at": _iso_utc(trace.last_seen_at),
        "expires_at": _iso_utc(trace.expires_at),
        "completed_at": _iso_utc(trace.completed_at),
        "app_revision": trace.app_revision,
        "pseudonymous_actor_id": trace.pseudonymous_actor_id,
        "redaction_state": trace.redaction_state,
        "payload_approved": trace.payload_approved,
        "span_count": span_count,
    }


def _span_dict(
    span: Span,
    session: Session,
    identity: Identity,
    now: datetime,
    fixture_cache: dict[str, Any],
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "trace_id": span.trace_id,
        "span_id": span.span_id,
        "parent_id": span.parent_id,
        "kind": span.kind,
        "name": span.name,
        "started_at": _iso_utc(span.started_at),
        "elapsed_ms": span.elapsed_ms,
        "status": span.status,
        "attributes": span.attributes,
        "payload_ref": span.payload_ref,
        "payload_approved": span.payload_approved,
        "redaction_state": span.redaction_state,
    }
    if span.payload_ref is not None and span.payload_approved is True:
        if span.payload_ref not in fixture_cache:
            fixture_cache[span.payload_ref] = get_fixture(
                session, identity, span.payload_ref, now=now
            )
        fixture = fixture_cache[span.payload_ref]
        if fixture is not None:
            result["payload"] = fixture.content
    return result


def list_traces(
    session: Session,
    identity: Identity,
    *,
    clock: Clock = utc_now,
    partial_after_seconds: int = DEFAULT_PARTIAL_AFTER_SECONDS,
) -> list[dict[str, Any]]:
    now = _as_utc(clock())
    traces, grouped = _load_snapshot(session, identity.tenant_id, None, for_update=True)
    result: list[dict[str, Any]] = []
    for trace in traces:
        if _trace_expired(trace, now):
            continue
        spans = grouped.get(trace.trace_id, [])
        _recompute_trace(trace, spans, now, partial_after_seconds)
        result.append(_trace_dict(trace, len(spans)))
    session.flush()
    return result


def get_trace_detail(
    session: Session,
    identity: Identity,
    trace_id: str,
    *,
    clock: Clock = utc_now,
    partial_after_seconds: int = DEFAULT_PARTIAL_AFTER_SECONDS,
) -> dict[str, Any]:
    now = _as_utc(clock())
    traces, grouped = _load_snapshot(
        session, identity.tenant_id, [trace_id], for_update=True
    )
    if not traces:
        raise APIError(404, "not_found", "Resource not found")
    trace = traces[0]
    if _trace_expired(trace, now):
        raise APIError(404, "not_found", "Resource not found")
    spans = grouped.get(trace_id, [])
    _recompute_trace(trace, spans, now, partial_after_seconds)
    session.flush()

    result = _trace_dict(trace, len(spans))
    fixture_cache: dict[str, Any] = {}
    result["spans"] = [
        _span_dict(span, session, identity, now, fixture_cache) for span in spans
    ]
    return result


__all__ = [
    "ALLOWED_ATTRIBUTES",
    "DEFAULT_PARTIAL_AFTER_SECONDS",
    "DEFAULT_TRACE_TTL_DAYS",
    "MAX_BATCH_SPANS",
    "IngestResult",
    "SpanInput",
    "TraceBatchRequest",
    "get_trace_detail",
    "ingest_trace_batch",
    "list_traces",
    "utc_now",
]
