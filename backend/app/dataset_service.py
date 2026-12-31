"""Tenant-scoped datasets with immutable, fully pinned case manifests."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
import re
from typing import Any, NoReturn

from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.checks import output_schema_definition_errors
from app.errors import APIError
from app.fixture_service import fixture_ref, get_fixture
from app.models import (
    CaseVersion,
    Dataset,
    DatasetRevision,
    Fixture,
    RetentionTombstone,
    Trace,
)
from app.privacy import contains_sensitive_text, sanitize_sensitive_data


_CASE_ID_PATTERN = re.compile(r"^case[_-][A-Za-z0-9_-]{1,128}$")
_CATEGORY_PATTERN = re.compile(r"^[a-z][a-z0-9_.-]{0,127}$")
_OPAQUE_IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class DatasetCreateRequest(ContractModel):
    id: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=256)


class CaseInput(ContractModel):
    id: str = Field(min_length=1, max_length=133)
    category: str = Field(min_length=1, max_length=128)
    input: dict[str, Any]
    expected: dict[str, Any]
    permitted_refs: list[str]
    fixture_ref: str | None = Field(default=None, min_length=1, max_length=128)
    source_trace_id: str | None = Field(default=None, min_length=1, max_length=128)
    redaction_state: str = Field(min_length=1, max_length=32)
    payload_approved: StrictBool
    mandatory: StrictBool


class DatasetRevisionRequest(ContractModel):
    cases: list[CaseInput] = Field(min_length=1)


@dataclass(frozen=True, slots=True)
class DatasetRevisionResult:
    """The inserted revision and request-specific second-pass filter counts."""

    record: DatasetRevision
    dropped_fields: int
    redacted_fields: int


def _not_found() -> NoReturn:
    raise APIError(404, "not_found", "Resource not found")


def _invalid_case(message: str = "Case validation failed", code: str = "invalid_case") -> NoReturn:
    # Never include exception text or a supplied value: either may contain raw data.
    raise APIError(422, code, message)


def _normalized_string(
    value: Any,
    *,
    field: str,
    max_length: int | None,
    code: str,
    message: str,
) -> str:
    if not isinstance(value, str):
        raise APIError(422, code, message)
    normalized = value.strip()
    if not normalized or (max_length is not None and len(normalized) > max_length):
        raise APIError(422, code, f"{field} must be nonblank and within the allowed length")
    return normalized


def _validated_identifier(
    value: Any,
    *,
    pattern: re.Pattern[str],
    code: str,
    message: str,
) -> str:
    """Validate opaque metadata without ever including the supplied value in errors."""

    if (
        not isinstance(value, str)
        or pattern.fullmatch(value) is None
        or contains_sensitive_text(value)
    ):
        raise APIError(422, code, message)
    return value


def _validate_identifier_list(value: Any, *, code: str, message: str) -> None:
    if not isinstance(value, list):
        raise APIError(422, code, message)
    for item in value:
        _validated_identifier(
            item,
            pattern=_OPAQUE_IDENTIFIER_PATTERN,
            code=code,
            message=message,
        )


def _validate_expected_identifiers(expected: Mapping[str, Any]) -> None:
    """Validate identifier-like expectations, leaving approved payloads to the sanitizer."""

    for key in ("required_refs", "forbidden_refs"):
        if key in expected:
            _validate_identifier_list(
                expected[key],
                code="invalid_expected_refs",
                message="Expected refs must be an array of opaque identifiers",
            )
    for key in ("allowed_tools", "forbidden_tools"):
        if key in expected:
            _validate_identifier_list(
                expected[key],
                code="invalid_expected_tools",
                message="Expected tool names must be an array of opaque identifiers",
            )

    if "expected_tool_calls" not in expected:
        return
    calls = expected["expected_tool_calls"]
    message = "Expected tool calls must contain opaque names and span IDs"
    if not isinstance(calls, list):
        raise APIError(422, "invalid_expected_tool_calls", message)
    for call in calls:
        if isinstance(call, str):
            _validated_identifier(
                call,
                pattern=_OPAQUE_IDENTIFIER_PATTERN,
                code="invalid_expected_tool_calls",
                message=message,
            )
            continue
        if not isinstance(call, Mapping) or "name" not in call:
            raise APIError(422, "invalid_expected_tool_calls", message)
        _validated_identifier(
            call["name"],
            pattern=_OPAQUE_IDENTIFIER_PATTERN,
            code="invalid_expected_tool_calls",
            message=message,
        )
        if call.get("span_id") is not None:
            _validated_identifier(
                call["span_id"],
                pattern=_OPAQUE_IDENTIFIER_PATTERN,
                code="invalid_expected_tool_calls",
                message=message,
            )


def _iso_utc(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    else:
        value = value.astimezone(timezone.utc)
    return value.isoformat()


def serialize_dataset(dataset: Dataset) -> dict[str, Any]:
    return {
        "id": dataset.id,
        "name": dataset.name,
        "current_revision": dataset.current_revision,
        "created_by": dataset.created_by,
        "created_at": _iso_utc(dataset.created_at),
        "updated_at": _iso_utc(dataset.updated_at),
    }


def serialize_revision(
    revision: DatasetRevision,
    *,
    dropped_fields: int | None = None,
    redacted_fields: int | None = None,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "dataset_id": revision.dataset_id,
        "revision": revision.revision,
        "manifest_hash": revision.manifest_hash,
        "case_count": revision.case_count,
        "created_by": revision.created_by,
        "created_at": _iso_utc(revision.created_at),
    }
    if dropped_fields is not None:
        result["dropped_fields"] = dropped_fields
    if redacted_fields is not None:
        result["redacted_fields"] = redacted_fields
    return result


def serialize_case(case: CaseVersion) -> dict[str, Any]:
    """Serialize permanent case content, never the referenced fixture payload."""

    return {
        "id": case.id,
        "dataset_id": case.dataset_id,
        "revision": case.revision,
        "dataset_revision": case.dataset_revision,
        "category": case.category,
        "input": case.input,
        "expected": case.expected,
        "permitted_refs": case.permitted_refs,
        "fixture_ref": case.fixture_ref,
        "source_trace_id": case.source_trace_id,
        "redaction_state": case.redaction_state,
        "payload_approved": case.payload_approved,
        "mandatory": case.mandatory,
        "created_by": case.created_by,
        "created_at": _iso_utc(case.created_at),
    }


def _parse_case(value: CaseInput | Mapping[str, Any]) -> CaseInput:
    if isinstance(value, CaseInput):
        return value
    try:
        return CaseInput.model_validate(value)
    except (ValidationError, TypeError, ValueError, RecursionError):
        _invalid_case()


def _normalize_case(value: CaseInput | Mapping[str, Any]) -> dict[str, Any]:
    case = _parse_case(value)
    case_id = _validated_identifier(
        case.id,
        pattern=_CASE_ID_PATTERN,
        code="invalid_case_id",
        message="Case ID must match the required opaque format",
    )
    category = _validated_identifier(
        case.category,
        pattern=_CATEGORY_PATTERN,
        code="invalid_category",
        message="Category must match the required opaque format",
    )
    if not isinstance(case.input, dict) or not isinstance(case.expected, dict):
        _invalid_case("Case input and expected values must be JSON objects", "invalid_case_content")
    if not isinstance(case.permitted_refs, list):
        _invalid_case("Permitted refs must be an array of nonblank strings", "invalid_permitted_refs")
    if type(case.mandatory) is not bool:
        _invalid_case("Mandatory must be a boolean", "invalid_mandatory")
    if case.payload_approved is not True:
        raise APIError(
            422,
            "payload_approval_required",
            "Explicit payload approval is required",
        )
    if case.redaction_state != "redacted":
        raise APIError(
            422,
            "redaction_state_required",
            "Payload must be explicitly marked as redacted",
        )

    _validate_expected_identifiers(case.expected)
    output_schema = case.expected.get("output_schema")
    if output_schema is not None and output_schema_definition_errors(output_schema):
        raise APIError(
            422,
            "invalid_output_schema",
            "Expected output schema must be a valid local JSON Schema",
        )
    permitted_refs = [
        _validated_identifier(
            ref,
            pattern=_OPAQUE_IDENTIFIER_PATTERN,
            code="invalid_permitted_refs",
            message="Permitted refs must be opaque identifiers",
        )
        for ref in case.permitted_refs
    ]
    fixture_ref_value = None
    if case.fixture_ref is not None:
        fixture_ref_value = _normalized_string(
            case.fixture_ref,
            field="Fixture ref",
            max_length=128,
            code="invalid_fixture_ref",
            message="Fixture ref must be a nonblank string",
        )
    source_trace_id = None
    if case.source_trace_id is not None:
        source_trace_id = _normalized_string(
            case.source_trace_id,
            field="Source trace ID",
            max_length=128,
            code="invalid_source_trace",
            message="Source trace ID must be a nonblank string",
        )

    return {
        "id": case_id,
        "category": category,
        "input": case.input,
        "expected": case.expected,
        "permitted_refs": permitted_refs,
        "fixture_ref": fixture_ref_value,
        "source_trace_id": source_trace_id,
        "redaction_state": "redacted",
        "payload_approved": True,
        "mandatory": case.mandatory,
    }


def _sanitize_manifest(
    cases: Sequence[CaseInput | Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], str, int, int]:
    if isinstance(cases, (str, bytes)) or not isinstance(cases, Sequence) or not cases:
        _invalid_case("A revision must contain at least one case", "invalid_cases")

    normalized = [_normalize_case(case) for case in cases]
    seen_ids: set[str] = set()
    for case in normalized:
        case_id = case["id"]
        if case_id in seen_ids:
            _invalid_case("Case IDs must be unique", "duplicate_case_id")
        seen_ids.add(case_id)

    prepared: list[dict[str, Any]] = []
    dropped_fields = 0
    redacted_fields = 0
    for case in normalized:
        content = {
            "input": case["input"],
            "expected": case["expected"],
            "permitted_refs": case["permitted_refs"],
        }
        try:
            # The service is a persistence boundary, so it applies its own
            # second pass even when a caller already sanitized the content.
            first_pass = sanitize_sensitive_data(content)
            second_pass = sanitize_sensitive_data(first_pass.content)
        except (RecursionError, TypeError, ValueError):
            _invalid_case(
                "Case content must contain finite JSON values",
                "invalid_case_content",
            )
        sanitized = second_pass.content
        if (
            not isinstance(sanitized, dict)
            or not isinstance(sanitized.get("input"), dict)
            or not isinstance(sanitized.get("expected"), dict)
            or not isinstance(sanitized.get("permitted_refs"), list)
        ):
            _invalid_case(
                "Sanitized case content has an invalid shape",
                "invalid_case_content",
            )
        output_schema = sanitized["expected"].get("output_schema")
        if output_schema is not None and output_schema_definition_errors(output_schema):
            raise APIError(
                422,
                "invalid_output_schema",
                "Expected output schema must be a valid local JSON Schema",
            )
        dropped_fields += first_pass.dropped_fields + second_pass.dropped_fields
        redacted_fields += first_pass.redacted_fields + second_pass.redacted_fields
        prepared.append(
            {
                **case,
                "input": sanitized["input"],
                "expected": sanitized["expected"],
                "permitted_refs": sanitized["permitted_refs"],
            }
        )

    # Case array order is not semantic. Object keys are canonicalized by the
    # shared fixture convention, and optional null refs are omitted.
    prepared.sort(key=lambda case: case["id"])
    manifest_cases = [
        {key: value for key, value in case.items() if value is not None}
        for case in prepared
    ]
    try:
        manifest_hash = fixture_ref({"cases": manifest_cases})
    except (TypeError, ValueError, RecursionError):
        _invalid_case(
            "Case content must contain finite JSON values",
            "invalid_case_content",
        )
    return prepared, manifest_hash, dropped_fields, redacted_fields


def manifest_hash_for_cases(cases: Sequence[CaseInput | Mapping[str, Any]]) -> str:
    """Return the canonical sanitized manifest hash without persisting anything."""

    _, manifest_hash, _, _ = _sanitize_manifest(cases)
    return manifest_hash


def _validate_references(
    session: Session,
    tenant_id: str,
    cases: Sequence[Mapping[str, Any]],
) -> None:
    fixture_refs = sorted(
        {case["fixture_ref"] for case in cases if case["fixture_ref"] is not None}
    )
    trace_ids = sorted(
        {case["source_trace_id"] for case in cases if case["source_trace_id"] is not None}
    )
    trace_rows = {}
    if trace_ids:
        # The caller holds the dataset row lock.  Trace then fixture ordering
        # matches evaluation creation and purge, including after lock waits.
        trace_rows = {
            row.trace_id: row
            for row in session.scalars(
                select(Trace)
                .where(
                    Trace.tenant_id == tenant_id,
                    Trace.trace_id.in_(trace_ids),
                )
                .order_by(Trace.trace_id)
                .with_for_update()
            ).all()
        }
    purged_trace_ids = set()
    if trace_ids:
        purged_trace_ids = set(
            session.scalars(
                select(RetentionTombstone.resource_id).where(
                    RetentionTombstone.tenant_id == tenant_id,
                    RetentionTombstone.resource_type == "trace",
                    RetentionTombstone.resource_id.in_(trace_ids),
                )
            ).all()
        )
    if fixture_refs:
        session.scalars(
            select(Fixture)
            .where(
                Fixture.tenant_id == tenant_id,
                Fixture.ref.in_(fixture_refs),
            )
            .order_by(Fixture.ref)
            .with_for_update()
        ).all()
    purged_fixture_refs = set()
    if fixture_refs:
        purged_fixture_refs = set(
            session.scalars(
                select(RetentionTombstone.resource_id).where(
                    RetentionTombstone.tenant_id == tenant_id,
                    RetentionTombstone.resource_type == "fixture",
                    RetentionTombstone.resource_id.in_(fixture_refs),
                )
            ).all()
        )

    now = datetime.now(timezone.utc)
    for case in cases:
        ref = case["fixture_ref"]
        if ref is not None and (
            ref in purged_fixture_refs
            or get_fixture(session, tenant_id=tenant_id, ref=ref) is None
        ):
            if ref in purged_fixture_refs:
                raise APIError(
                    409,
                    "retention_evidence_unavailable",
                    "Fixture reference is no longer replayable",
                )
            other_tenant = session.scalar(
                select(Fixture.tenant_id)
                .where(Fixture.ref == ref, Fixture.tenant_id != tenant_id)
                .limit(1)
            )
            if other_tenant is not None:
                _not_found()
            raise APIError(
                422,
                "invalid_fixture_ref",
                "Fixture reference is missing, expired, or not approved",
            )

        trace_id = case["source_trace_id"]
        if trace_id is not None:
            trace = trace_rows.get(trace_id)
            if trace_id in purged_trace_ids:
                raise APIError(
                    409,
                    "retention_evidence_unavailable",
                    "Source trace is no longer replayable",
                )
            if trace is None:
                other_tenant = session.scalar(
                    select(Trace.tenant_id)
                    .where(
                        Trace.trace_id == trace_id,
                        Trace.tenant_id != tenant_id,
                    )
                    .limit(1)
                )
                if other_tenant is not None:
                    _not_found()
                raise APIError(
                    422,
                    "invalid_source_trace",
                    "Source trace reference does not exist",
                )
            expires_at = trace.expires_at
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)
            if expires_at <= now:
                raise APIError(
                    409,
                    "retention_evidence_unavailable",
                    "Source trace retention has elapsed",
                )


def create_dataset(
    session: Session,
    *,
    tenant_id: str,
    dataset_id: str,
    name: str,
    created_by: str,
) -> Dataset:
    """Create a tenant-owned pointer; the caller owns the transaction."""

    dataset_id = _normalized_string(
        dataset_id,
        field="Dataset ID",
        max_length=128,
        code="invalid_dataset_id",
        message="Dataset ID must be a nonblank string",
    )
    dataset_id = _validated_identifier(
        dataset_id,
        pattern=_OPAQUE_IDENTIFIER_PATTERN,
        code="invalid_dataset_id",
        message="Dataset ID must be a route-safe opaque identifier",
    )
    name = _normalized_string(
        name,
        field="Dataset name",
        max_length=256,
        code="invalid_dataset_name",
        message="Dataset name must be a nonblank string",
    )
    existing = session.scalar(
        select(Dataset).where(
            Dataset.tenant_id == tenant_id,
            Dataset.id == dataset_id,
        )
    )
    if existing is not None:
        raise APIError(409, "dataset_conflict", "Dataset ID already exists")

    dataset = Dataset(
        tenant_id=tenant_id,
        id=dataset_id,
        name=name,
        current_revision=0,
        created_by=created_by,
    )
    session.add(dataset)
    try:
        session.flush()
    except IntegrityError:
        raise APIError(409, "dataset_conflict", "Dataset ID already exists") from None
    return dataset


def create_dataset_revision(
    session: Session,
    *,
    tenant_id: str,
    dataset_id: str,
    cases: Sequence[CaseInput | Mapping[str, Any]],
    created_by: str,
) -> DatasetRevisionResult:
    """Validate and append a complete manifest while holding the dataset row lock."""

    dataset = session.scalar(
        select(Dataset)
        .where(Dataset.tenant_id == tenant_id, Dataset.id == dataset_id)
        .with_for_update()
    )
    if dataset is None:
        _not_found()

    # No ORM rows are added until every case, sanitization pass, and reference
    # has succeeded. Any error therefore leaves no rejected raw case behind.
    prepared, manifest_hash, dropped_fields, redacted_fields = _sanitize_manifest(cases)
    _validate_references(session, tenant_id, prepared)
    new_revision = dataset.current_revision + 1
    record = DatasetRevision(
        tenant_id=tenant_id,
        dataset_id=dataset.id,
        revision=new_revision,
        manifest_hash=manifest_hash,
        case_count=len(prepared),
        created_by=created_by,
    )
    session.add(record)
    try:
        session.flush()
        for case in prepared:
            session.add(
                CaseVersion(
                    tenant_id=tenant_id,
                    id=case["id"],
                    revision=new_revision,
                    dataset_id=dataset.id,
                    dataset_revision=new_revision,
                    category=case["category"],
                    input=case["input"],
                    expected=case["expected"],
                    permitted_refs=case["permitted_refs"],
                    fixture_ref=case["fixture_ref"],
                    source_trace_id=case["source_trace_id"],
                    redaction_state="redacted",
                    payload_approved=True,
                    mandatory=case["mandatory"],
                    created_by=created_by,
                )
            )
        dataset.current_revision = new_revision
        session.flush()
    except IntegrityError:
        raise APIError(
            409,
            "manifest_conflict",
            "Dataset manifest conflicts with an existing revision",
        ) from None
    return DatasetRevisionResult(
        record=record,
        dropped_fields=dropped_fields,
        redacted_fields=redacted_fields,
    )


def list_datasets(session: Session, tenant_id: str) -> dict[str, Any]:
    datasets = session.scalars(
        select(Dataset).where(Dataset.tenant_id == tenant_id).order_by(Dataset.id)
    ).all()
    return {"datasets": [serialize_dataset(dataset) for dataset in datasets]}


def get_dataset_detail(
    session: Session,
    tenant_id: str,
    dataset_id: str,
    revision: int | None = None,
) -> dict[str, Any]:
    dataset = session.scalar(
        select(Dataset).where(
            Dataset.tenant_id == tenant_id,
            Dataset.id == dataset_id,
        )
    )
    if dataset is None:
        _not_found()

    selected_revision = dataset.current_revision if revision is None else revision
    revisions = list(
        session.scalars(
            select(DatasetRevision)
            .where(
                DatasetRevision.tenant_id == tenant_id,
                DatasetRevision.dataset_id == dataset.id,
            )
            .order_by(DatasetRevision.revision)
        ).all()
    )
    selected = next(
        (item for item in revisions if item.revision == selected_revision),
        None,
    )
    if selected is None:
        if revision is None and selected_revision == 0:
            cases: list[CaseVersion] = []
        else:
            _not_found()
    else:
        cases = list(
            session.scalars(
                select(CaseVersion)
                .where(
                    CaseVersion.tenant_id == tenant_id,
                    CaseVersion.dataset_id == dataset.id,
                    CaseVersion.dataset_revision == selected_revision,
                )
                .order_by(CaseVersion.id)
            ).all()
        )

    return {
        **serialize_dataset(dataset),
        "selected_revision": selected_revision,
        "revisions": [serialize_revision(item) for item in revisions],
        "cases": [serialize_case(case) for case in cases],
    }


__all__ = [
    "CaseInput",
    "ContractModel",
    "DatasetCreateRequest",
    "DatasetRevisionRequest",
    "DatasetRevisionResult",
    "create_dataset",
    "create_dataset_revision",
    "get_dataset_detail",
    "list_datasets",
    "manifest_hash_for_cases",
    "serialize_case",
    "serialize_dataset",
    "serialize_revision",
]
