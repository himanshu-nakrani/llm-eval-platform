"""Transactional, tenant-scoped diagnostic retention and content-free tombstones."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
import re
from typing import Any

from sqlalchemy import bindparam, cast, delete, func, null, or_, select, tuple_, update
from sqlalchemy.dialects.postgresql import JSONB, JSONPATH
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.errors import APIError
from app.privacy import contains_sensitive_text
from app.models import (
    CaseExecution,
    CaseVersion,
    Dataset,
    DatasetRevision,
    EvalRun,
    Fixture,
    RetentionTombstone,
    Span,
    Trace,
)

FIXTURE_RESOURCE = "fixture"
TRACE_RESOURCE = "trace"
DEFAULT_BATCH_SIZE = 100
REVIEWER_REQUEST = "reviewer_request"
PRIVACY_INCIDENT = "privacy_incident"
LEGAL_ERASURE = "legal_erasure"
EXPIRED = "expired"
RETENTION_REASON_CODES = frozenset(
    {REVIEWER_REQUEST, PRIVACY_INCIDENT, LEGAL_ERASURE, EXPIRED}
)
_FIXTURE_REF = re.compile(r"sha256:[0-9a-f]{64}")
_TRACE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
_RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,255}")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _iso_utc(value: datetime) -> str:
    return _as_utc(value).isoformat()


def _invalid_request() -> APIError:
    # Never echo a supplied ref, trace ID, or reason: any of them can carry data.
    return APIError(422, "invalid_retention_request", "Retention request validation failed")


def _not_found() -> APIError:
    return APIError(404, "not_found", "Resource not found")


def _normalized_reason(value: Any) -> str:
    # Reasons are fixed audit categories, never free text that could contain
    # customer data, credentials, or a private incident narrative.
    if not isinstance(value, str) or value not in RETENTION_REASON_CODES:
        raise _invalid_request()
    return value


def _normalized_ids(values: Any, pattern: re.Pattern[str]) -> set[str]:
    if isinstance(values, (str, bytes, bytearray)) or not isinstance(values, Sequence):
        raise _invalid_request()
    normalized: set[str] = set()
    for value in values:
        if not isinstance(value, str) or pattern.fullmatch(value) is None:
            raise _invalid_request()
        normalized.add(value)
    return normalized


def _pin_references_fixture(column: Any, ref: str) -> Any:
    """Match adapter and tool-map values without loading run payload pins."""

    variables = func.jsonb_build_object("ref", ref)
    return or_(
        func.jsonb_path_exists(
            column, cast("$.adapter.ref ? (@ == $ref)", JSONPATH), variables
        ),
        func.jsonb_path_exists(
            column, cast("$.tool_fixtures.* ? (@ == $ref)", JSONPATH), variables
        ),
    )


def _http_output_refs(
    run: EvalRun,
    executions: Sequence[CaseExecution],
) -> set[str]:
    """Return stored HTTP derivatives, excluding fixture-adapter input refs."""

    refs: set[str] = set()
    for execution in executions:
        ref = execution.output
        if not isinstance(ref, str) or _FIXTURE_REF.fullmatch(ref) is None:
            continue
        pin = run.baseline if execution.arm == "baseline" else run.candidate
        if not isinstance(pin, Mapping):
            continue
        adapter = pin.get("adapter")
        if isinstance(adapter, Mapping) and adapter.get("type") == "http":
            refs.add(ref)
    return refs


def purge_resources(
    session: Session,
    *,
    tenant_id: str,
    actor: str,
    reason: str,
    fixture_refs: Sequence[str] = (),
    trace_ids: Sequence[str] = (),
    now: datetime | None = None,
    missing_ok: bool = False,
    expired_only: bool = False,
) -> dict[str, Any]:
    """Purge resources and their diagnostic derivatives in the caller's transaction.

    Every requested missing resource is indistinguishable from a cross-tenant
    resource.  Unless ``missing_ok`` is set for the worker, any such ID aborts
    the whole transaction before a tombstone or dependency update is written.
    Existing tombstones make repeated requests no-ops.
    """

    normalized_reason = _normalized_reason(reason)
    requested_fixtures = _normalized_ids(fixture_refs, _FIXTURE_REF)
    requested_traces = _normalized_ids(trace_ids, _TRACE_ID)
    if not requested_fixtures and not requested_traces:
        raise _invalid_request()
    if not isinstance(actor, str) or not actor or len(actor) > 128:
        raise ValueError("actor must be a non-empty opaque identifier")
    current_time = _as_utc(now) if now is not None else _utc_now()

    # Purge is an exclusive per-tenant administrative operation.  Every writer
    # follows the same hierarchy: dataset -> revision -> run -> trace -> fixture.
    # Locking the existing sets before dependency discovery closes both row and
    # phantom creation races; normal executions remain concurrent outside purge.
    session.scalars(
        select(Dataset)
        .where(Dataset.tenant_id == tenant_id)
        .order_by(Dataset.id)
        .with_for_update()
    ).all()
    session.scalars(
        select(DatasetRevision)
        .where(DatasetRevision.tenant_id == tenant_id)
        .order_by(DatasetRevision.dataset_id, DatasetRevision.revision)
        .with_for_update()
    ).all()
    run_cache = {
        row.id: row
        for row in session.scalars(
            select(EvalRun)
            .where(EvalRun.tenant_id == tenant_id)
            .order_by(EvalRun.id)
            .with_for_update()
        ).all()
    }
    trace_rows = {}
    if requested_traces:
        trace_rows = {
            row.trace_id: row
            for row in session.scalars(
                select(Trace)
                .where(
                    Trace.tenant_id == tenant_id,
                    Trace.trace_id.in_(requested_traces),
                )
                .order_by(Trace.trace_id)
                .with_for_update()
            ).all()
        }
    fixture_rows = {
        row.ref: row
        for row in session.scalars(
            select(Fixture)
            .where(Fixture.tenant_id == tenant_id)
            .order_by(Fixture.ref)
            .with_for_update()
        ).all()
    }

    requested_keys = [
        *((FIXTURE_RESOURCE, ref) for ref in requested_fixtures),
        *((TRACE_RESOURCE, trace_id) for trace_id in requested_traces),
    ]
    existing_tombstones = {
        (row.resource_type, row.resource_id): row
        for row in session.scalars(
            select(RetentionTombstone).where(
                RetentionTombstone.tenant_id == tenant_id,
                or_(
                    *[
                        (RetentionTombstone.resource_type == resource_type)
                        & (RetentionTombstone.resource_id == resource_id)
                        for resource_type, resource_id in requested_keys
                    ]
                ),
            )
        ).all()
    }

    active_fixtures: set[str] = set()
    active_traces: set[str] = set()
    for ref in sorted(requested_fixtures):
        row = fixture_rows.get(ref)
        tombstone = existing_tombstones.get((FIXTURE_RESOURCE, ref))
        if row is None:
            if tombstone is None and not missing_ok:
                raise _not_found()
            continue
        if tombstone is not None:
            continue
        if expired_only and _as_utc(row.expires_at) > current_time:
            continue
        active_fixtures.add(ref)
    for trace_id in sorted(requested_traces):
        row = trace_rows.get(trace_id)
        tombstone = existing_tombstones.get((TRACE_RESOURCE, trace_id))
        if row is None:
            if tombstone is None and not missing_ok:
                raise _not_found()
            continue
        if tombstone is not None:
            continue
        if expired_only and _as_utc(row.expires_at) > current_time:
            continue
        active_traces.add(trace_id)

    empty = {"purged": [], "dependent_run_ids": []}
    if not active_fixtures and not active_traces:
        return empty

    # fixture_ids is the deletion closure.  impacted_traces also includes
    # traces sharing a purged payload; only explicitly requested traces are
    # themselves deleted.  HTTP outputs of every dependent run join the closure.
    fixture_ids = set(active_fixtures)
    delete_trace_ids = set(active_traces)
    impacted_traces = set(active_traces)
    dependent_run_ids: set[str] = set()
    dataset_pins: set[tuple[str, int]] = set()
    processed_dataset_pins: set[tuple[str, int]] = set()
    processed_pin_refs: set[str] = set()
    loaded_output_run_ids: set[str] = set()

    while True:
        changed = False

        span_conditions = []
        if delete_trace_ids:
            span_conditions.append(Span.trace_id.in_(delete_trace_ids))
        if fixture_ids:
            span_conditions.append(Span.payload_ref.in_(fixture_ids))
        if span_conditions:
            spans = session.execute(
                select(Span.trace_id, Span.payload_ref).where(
                    Span.tenant_id == tenant_id,
                    or_(*span_conditions),
                )
            ).all()
            for trace_id, payload_ref in spans:
                if (
                    trace_id in delete_trace_ids
                    and isinstance(payload_ref, str)
                    and payload_ref not in fixture_ids
                ):
                    fixture_ids.add(payload_ref)
                    changed = True
                if payload_ref in fixture_ids and trace_id not in impacted_traces:
                    impacted_traces.add(trace_id)
                    changed = True

        case_conditions = []
        if fixture_ids:
            case_conditions.append(CaseVersion.fixture_ref.in_(fixture_ids))
        if impacted_traces:
            case_conditions.append(CaseVersion.source_trace_id.in_(impacted_traces))
        if case_conditions:
            cases = session.execute(
                select(CaseVersion.dataset_id, CaseVersion.dataset_revision).where(
                    CaseVersion.tenant_id == tenant_id,
                    or_(*case_conditions),
                )
            ).all()
            for dataset_id, revision in cases:
                pin = (dataset_id, revision)
                if pin not in dataset_pins:
                    dataset_pins.add(pin)
                    changed = True

        new_dataset_pins = dataset_pins - processed_dataset_pins
        if new_dataset_pins:
            runs = session.scalars(
                select(EvalRun).where(
                    EvalRun.tenant_id == tenant_id,
                    tuple_(
                        EvalRun.dataset_id, EvalRun.dataset_revision
                    ).in_(new_dataset_pins),
                )
            ).all()
            for run in runs:
                run_cache[run.id] = run
                if run.id not in dependent_run_ids:
                    dependent_run_ids.add(run.id)
                    changed = True
            processed_dataset_pins.update(new_dataset_pins)

        new_pin_refs = fixture_ids - processed_pin_refs
        if new_pin_refs:
            pin_conditions = [
                condition
                for ref in new_pin_refs
                for condition in (
                    _pin_references_fixture(EvalRun.baseline, ref),
                    _pin_references_fixture(EvalRun.candidate, ref),
                )
            ]
            runs = session.scalars(
                select(EvalRun).where(
                    EvalRun.tenant_id == tenant_id,
                    or_(*pin_conditions),
                )
            ).all()
            for run in runs:
                run_cache[run.id] = run
                if run.id not in dependent_run_ids:
                    dependent_run_ids.add(run.id)
                    changed = True
            output_run_ids = session.scalars(
                select(CaseExecution.run_id).where(
                    CaseExecution.tenant_id == tenant_id,
                    CaseExecution.output.in_(
                        [
                            bindparam(
                                f"retention_output_{index}",
                                value=ref,
                                type_=JSONB,
                            )
                            for index, ref in enumerate(sorted(new_pin_refs))
                        ]
                    ),
                )
            ).all()
            missing_run_ids = set(output_run_ids) - set(run_cache)
            if missing_run_ids:
                for run in session.scalars(
                    select(EvalRun).where(
                        EvalRun.tenant_id == tenant_id,
                        EvalRun.id.in_(missing_run_ids),
                    )
                ).all():
                    run_cache[run.id] = run
            for run_id in output_run_ids:
                if run_id not in dependent_run_ids:
                    dependent_run_ids.add(run_id)
                    changed = True
            processed_pin_refs.update(new_pin_refs)

        new_run_ids = dependent_run_ids - loaded_output_run_ids
        if new_run_ids:
            missing_run_ids = new_run_ids - set(run_cache)
            if missing_run_ids:
                for run in session.scalars(
                    select(EvalRun).where(
                        EvalRun.tenant_id == tenant_id,
                        EvalRun.id.in_(missing_run_ids),
                    )
                ).all():
                    run_cache[run.id] = run
            executions = session.scalars(
                select(CaseExecution).where(
                    CaseExecution.tenant_id == tenant_id,
                    CaseExecution.run_id.in_(new_run_ids),
                )
            ).all()
            executions_by_run: dict[str, list[CaseExecution]] = {
                run_id: [] for run_id in new_run_ids
            }
            for execution in executions:
                executions_by_run[execution.run_id].append(execution)
            for run_id in new_run_ids:
                run = run_cache.get(run_id)
                if run is None:
                    continue
                new_refs = _http_output_refs(run, executions_by_run[run_id])
                if not new_refs.issubset(fixture_ids):
                    fixture_ids.update(new_refs)
                    changed = True
            loaded_output_run_ids.update(new_run_ids)
            changed = True

        if not changed:
            break

    # All candidate rows were locked before discovery.  Re-reading the closure
    # after lock waits ensures newly committed adapter outputs join the purge.
    fixture_delete_rows = {
        ref: fixture_rows[ref] for ref in sorted(fixture_ids) if ref in fixture_rows
    }
    dependent_runs = [run_cache[run_id] for run_id in sorted(dependent_run_ids)]
    for run in dependent_runs:
        run.non_replayable = True

    deleted_refs = sorted(fixture_delete_rows)
    if deleted_refs:
        # Non-deleted traces keep their timing/metadata but lose payload links.
        # Execution output links are diagnostic derivatives; frozen pins and
        # stored Decisions remain unchanged for audit.
        session.execute(
            update(Span)
            .where(
                Span.tenant_id == tenant_id,
                Span.payload_ref.in_(deleted_refs),
            )
            .values(payload_ref=None, payload_approved=False, redaction_state="redacted")
        )
        session.execute(
            update(CaseExecution)
            .where(
                CaseExecution.tenant_id == tenant_id,
                CaseExecution.output.in_(
                    [
                        bindparam(
                            f"retention_clear_output_{index}",
                            value=ref,
                            type_=JSONB,
                        )
                        for index, ref in enumerate(deleted_refs)
                    ]
                ),
            )
            .values(output=null())
        )

    # Span rows reference Trace rows, so their physical deletion must come first.
    if delete_trace_ids:
        session.execute(
            delete(Span).where(
                Span.tenant_id == tenant_id,
                Span.trace_id.in_(delete_trace_ids),
            )
        )
        session.execute(
            delete(Trace).where(
                Trace.tenant_id == tenant_id,
                Trace.trace_id.in_(delete_trace_ids),
            )
        )
    for ref in deleted_refs:
        session.delete(fixture_delete_rows[ref])
    session.flush()

    # Derived refs can already be absent.  Tombstones describe rows actually
    # deleted, never guessed or cross-tenant resources.
    final_keys = [
        *((FIXTURE_RESOURCE, ref) for ref in fixture_delete_rows),
        *((TRACE_RESOURCE, trace_id) for trace_id in delete_trace_ids),
    ]
    already_tombstoned = set()
    if final_keys:
        already_tombstoned = {
            (row.resource_type, row.resource_id)
            for row in session.scalars(
                select(RetentionTombstone).where(
                    RetentionTombstone.tenant_id == tenant_id,
                    or_(
                        *[
                            (RetentionTombstone.resource_type == resource_type)
                            & (RetentionTombstone.resource_id == resource_id)
                            for resource_type, resource_id in final_keys
                        ]
                    ),
                )
            ).all()
        }
    dependent_ids = sorted(dependent_run_ids)
    purged = []
    for resource_type, resource_id in sorted(final_keys):
        key = (resource_type, resource_id)
        if key in already_tombstoned:
            continue
        session.add(
            RetentionTombstone(
                tenant_id=tenant_id,
                resource_type=resource_type,
                resource_id=resource_id,
                reason=normalized_reason,
                actor=actor,
                created_at=current_time,
                dependent_run_ids=dependent_ids,
            )
        )
        purged.append({"resource_type": resource_type, "resource_id": resource_id})
    session.flush()

    # Finish dependent runs while their locks are held.  A process crash after
    # purge therefore cannot leave a queued run without a terminal decision;
    # restart recovery deliberately excludes these non-replayable rows.
    from app.evaluation_service import _refresh_run_and_finalize

    for run_id in dependent_ids:
        _refresh_run_and_finalize(session, tenant_id=tenant_id, run_id=run_id)
    return {"purged": purged, "dependent_run_ids": dependent_ids}


def list_tombstones(session: Session, *, tenant_id: str) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(RetentionTombstone)
        .where(RetentionTombstone.tenant_id == tenant_id)
        .order_by(
            RetentionTombstone.created_at,
            RetentionTombstone.resource_type,
            RetentionTombstone.resource_id,
        )
    ).all()
    projected = []
    for row in rows:
        id_pattern = _FIXTURE_REF if row.resource_type == FIXTURE_RESOURCE else _TRACE_ID
        resource_id = (
            row.resource_id
            if id_pattern.fullmatch(row.resource_id)
            and not contains_sensitive_text(row.resource_id)
            else "redacted"
        )
        actor = (
            row.actor
            if _RUN_ID.fullmatch(row.actor) and not contains_sensitive_text(row.actor)
            else "redacted"
        )
        dependent_run_ids = [
            run_id
            for run_id in (row.dependent_run_ids or [])
            if isinstance(run_id, str)
            and _RUN_ID.fullmatch(run_id)
            and not contains_sensitive_text(run_id)
        ]
        projected.append(
            {
                "resource_type": (
                    row.resource_type
                    if row.resource_type in {FIXTURE_RESOURCE, TRACE_RESOURCE}
                    else "redacted"
                ),
                "resource_id": resource_id,
                "reason": (
                    row.reason if row.reason in RETENTION_REASON_CODES else "redacted"
                ),
                "actor": actor,
                "created_at": _iso_utc(row.created_at),
                "dependent_run_ids": dependent_run_ids,
            }
        )
    return projected


def purge_expired(
    *,
    engine: Engine,
    now: datetime | None = None,
    batch_size: int = DEFAULT_BATCH_SIZE,
) -> dict[str, int]:
    """Purge expired rows in bounded selections and one transaction per resource."""

    if isinstance(batch_size, bool) or not isinstance(batch_size, int) or not 1 <= batch_size <= 500:
        raise ValueError("batch_size must be between 1 and 500")
    current_time = _as_utc(now) if now is not None else _utc_now()
    counts = {FIXTURE_RESOURCE: 0, TRACE_RESOURCE: 0}
    while True:
        with Session(engine, expire_on_commit=False) as session:
            with session.begin():
                # Tenant is part of every destructive statement.  Selection is
                # grouped below so identical refs in different tenants stay isolated.
                expired_fixture_keys = list(
                    session.execute(
                        select(Fixture.tenant_id, Fixture.ref)
                        .where(Fixture.expires_at <= current_time)
                        .order_by(Fixture.expires_at, Fixture.tenant_id, Fixture.ref)
                        .limit(batch_size)
                    ).all()
                )
                expired_trace_keys = list(
                    session.execute(
                        select(Trace.tenant_id, Trace.trace_id)
                        .where(Trace.expires_at <= current_time)
                        .order_by(Trace.expires_at, Trace.tenant_id, Trace.trace_id)
                        .limit(batch_size)
                    ).all()
                )
        if not expired_fixture_keys and not expired_trace_keys:
            break
        progress = 0
        for tenant_id, ref in expired_fixture_keys:
            with Session(engine, expire_on_commit=False) as session:
                with session.begin():
                    result = purge_resources(
                        session,
                        tenant_id=tenant_id,
                        actor="system:retention-worker",
                        reason="expired",
                        fixture_refs=[ref],
                        now=current_time,
                        missing_ok=True,
                        expired_only=True,
                    )
            for item in result["purged"]:
                counts[item["resource_type"]] += 1
                progress += 1
        for tenant_id, trace_id in expired_trace_keys:
            with Session(engine, expire_on_commit=False) as session:
                with session.begin():
                    result = purge_resources(
                        session,
                        tenant_id=tenant_id,
                        actor="system:retention-worker",
                        reason="expired",
                        trace_ids=[trace_id],
                        now=current_time,
                        missing_ok=True,
                        expired_only=True,
                    )
            for item in result["purged"]:
                counts[item["resource_type"]] += 1
                progress += 1
        if not progress:
            # A concurrent worker may have completed the selected batch.  The
            # next invocation can rescan; never spin inside a --once process.
            break
    return counts


__all__ = [
    "DEFAULT_BATCH_SIZE",
    "EXPIRED",
    "FIXTURE_RESOURCE",
    "LEGAL_ERASURE",
    "PRIVACY_INCIDENT",
    "RETENTION_REASON_CODES",
    "REVIEWER_REQUEST",
    "TRACE_RESOURCE",
    "list_tombstones",
    "purge_expired",
    "purge_resources",
]
