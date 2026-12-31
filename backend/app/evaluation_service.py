"""Evaluation persistence, restart-safe execution, and release-gate reports."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import json
import math
import re
from typing import Annotated, Any, Literal, Mapping, Sequence
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, ValidationError, field_validator
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.checks import CRITICAL_RULES, run_deterministic_checks
from app.calibration_service import latest_calibration
from app.database import get_engine
from app.errors import APIError
from app.fixture_service import FIXTURE_TTL_DAYS, get_fixture, store_fixture
from app.idempotency import canonical_request_hash
from app.models import (
    CaseExecution,
    CaseVersion,
    Dataset,
    Decision,
    EvalRun,
    DatasetRevision,
    Fixture,
    RetentionTombstone,
    Review,
    Score,
    Trace,
)
from app.privacy import contains_sensitive_text
from app.statistics import (
    cost_per_success,
    paired_bootstrap,
    p95,
    tolerance_allows,
)


# ---------------------------------------------------------------------------
# Public request/output contracts


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class DatasetPin(ContractModel):
    id: str = Field(min_length=1)
    revision: int = Field(ge=0)


class FixtureAdapter(ContractModel):
    type: Literal["fixture"]
    ref: str = Field(min_length=1)


_FIXTURE_REF_PATTERN = re.compile(r"sha256:[0-9a-f]{64}")
_SAFE_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,255}$")


def _safe_arm_pin_text(value: Any) -> bool:
    return (
        isinstance(value, str)
        and bool(value.strip())
        and not contains_sensitive_text(value)
        and all(ord(character) >= 32 and ord(character) != 127 for character in value)
    )


def _public_arm_pin_text(value: Any) -> str:
    return value if _safe_arm_pin_text(value) else "[REDACTED]"


def _parse_http_adapter_url(value: str):
    try:
        parsed = urlsplit(value)
        # Accessing port also validates malformed numeric ports.
        _ = parsed.port
        hostname = parsed.hostname
    except (TypeError, ValueError, UnicodeError):
        raise ValueError("Invalid HTTP adapter URL") from None
    if (
        parsed.scheme.lower() not in {"http", "https"}
        or not hostname
        or parsed.username is not None
        or parsed.password is not None
        or contains_sensitive_text(value)
    ):
        raise ValueError("HTTP adapter URL must be http/https without credentials or sensitive text")
    return parsed


def _http_origin_and_path(parsed: Any) -> str:
    """Rebuild an origin and path without userinfo, query, or fragment."""

    hostname = parsed.hostname
    if ":" in hostname and not hostname.startswith("["):
        hostname = f"[{hostname}]"
    port = f":{parsed.port}" if parsed.port is not None else ""
    return f"{parsed.scheme.lower()}://{hostname}{port}{parsed.path}"


def validate_http_adapter_url(value: str) -> str:
    """Validate an HTTP(S) adapter URL without echoing rejected input."""

    parsed = _parse_http_adapter_url(value)
    if parsed.query or parsed.fragment or "?" in value or "#" in value:
        raise ValueError("HTTP adapter URL must not contain a query or fragment")
    return _http_origin_and_path(parsed)


class HTTPAdapter(ContractModel):
    type: Literal["http"]
    url: str = Field(min_length=1)

    @field_validator("url")
    @classmethod
    def validate_url(cls, value: str) -> str:
        return validate_http_adapter_url(value)


class PayloadApproval(ContractModel):
    """Reviewer/admin opt-in for persisting and grading an HTTP arm payload."""

    approved: bool = Field(strict=True)
    redaction_state: Literal["redacted"]

    @field_validator("approved")
    @classmethod
    def validate_approved(cls, value: bool) -> bool:
        if value is not True:
            raise ValueError("payload_approval.approved must be true")
        return value


class ArmPin(ContractModel):
    app_revision: str = Field(min_length=1)
    prompt_revision: str = Field(min_length=1)
    model: str = Field(min_length=1)
    provider_revision: str = Field(min_length=1)
    tool_fixtures: dict[str, str] | None = None
    adapter: Annotated[FixtureAdapter | HTTPAdapter, Field(discriminator="type")]
    payload_approval: PayloadApproval | None = None

    @field_validator(
        "app_revision", "prompt_revision", "model", "provider_revision", mode="before"
    )
    @classmethod
    def validate_metadata_text(cls, value: Any) -> Any:
        if not _safe_arm_pin_text(value):
            raise ValueError("Arm pin values must be nonblank and free of credentials or control characters")
        return value

    @field_validator("tool_fixtures")
    @classmethod
    def validate_tool_fixtures(cls, value: dict[str, str] | None) -> dict[str, str] | None:
        if value is None:
            return None
        for name, ref in value.items():
            if not name or not isinstance(ref, str) or not _FIXTURE_REF_PATTERN.fullmatch(ref):
                raise ValueError("tool_fixtures must map names to sha256 fixture refs")
        return value


class GatePin(ContractModel):
    policy_revision: int = Field(ge=0)
    tolerance_points: FiniteFloat = Field(ge=0)
    mandatory_categories: list[str] = Field(default_factory=list)


class EvaluationRequest(ContractModel):
    dataset: DatasetPin
    baseline: ArmPin
    candidate: ArmPin
    rubric_revision: int = Field(ge=0)
    grader_revision: str = Field(min_length=1)
    gate: GatePin

    def canonical_body(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude_none=True)


class ToolCall(ContractModel):
    span_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    arguments: dict[str, Any] = Field(default_factory=dict)


class ArmOutput(BaseModel):
    """The adapter boundary contract; unknown adapter metadata is not persisted."""

    model_config = ConfigDict(extra="allow", allow_inf_nan=False)

    output: Any = None
    citations: list[str] = Field(default_factory=list)
    abstained: bool | None = None
    tool_calls: list[ToolCall] = Field(default_factory=list)
    spans: list[dict[str, Any]] = Field(default_factory=list)
    latency_ms: FiniteFloat | None = Field(default=None, ge=0)
    cost: FiniteFloat | None = Field(default=None, ge=0)
    tokens_in: int | None = Field(default=None, ge=0)
    tokens_out: int | None = Field(default=None, ge=0)
    provider_error: str | None = None


# ---------------------------------------------------------------------------
# Small safe serialization helpers


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat()
    return str(value)


def _json_hash(*, method: str, path: str, body: Any) -> str:
    return canonical_request_hash(method=method, path=path, body=body)


def _pin_dict(pin: ArmPin | Mapping[str, Any]) -> dict[str, Any]:
    if isinstance(pin, ArmPin):
        return pin.model_dump(mode="json", exclude_none=True)
    return dict(pin)


def _safe_provider_category(value: Any) -> str | None:
    if value is None or value == "":
        return None
    # Provider messages can contain URLs, headers, or customer text.  Only a
    # fixed category crosses the persistence/API boundary.
    text = str(value).lower()
    if "http" in text or "timeout" in text or "connection" in text:
        return "http_error"
    if "invalid" in text or "validation" in text or "schema" in text:
        return "invalid_output"
    if "missing" in text:
        return "missing_output"
    if "hash" in text:
        return "request_hash_mismatch"
    return "provider_error"


def _hash_metadata(value: Any) -> str:
    """Hash a value for persistence without retaining the value itself."""

    try:
        encoded = json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
            default=lambda item: {"type": type(item).__name__},
        ).encode("utf-8")
    except (TypeError, ValueError, RecursionError):
        encoded = type(value).__name__.encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def _safe_identifier(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value)
    if _SAFE_IDENTIFIER.fullmatch(text) and not contains_sensitive_text(text):
        return text
    return None


def _metadata_citations(value: Any) -> list[str]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        return []
    return [
        identifier
        for item in value
        for identifier in [_safe_identifier(item)]
        if identifier is not None
    ]


def _metadata_tool_calls(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        return []
    metadata = []
    for call in value:
        if not isinstance(call, Mapping):
            continue
        item = {
            "span_id": _safe_identifier(call.get("span_id")),
            "name": _safe_identifier(call.get("name")),
            "arguments_sha256": _hash_metadata(call.get("arguments", {})),
        }
        metadata.append({key: item_value for key, item_value in item.items() if item_value is not None})
    return metadata


def _metadata_spans(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        return []
    metadata = []
    for span in value:
        if not isinstance(span, Mapping):
            continue
        status = str(span.get("status", "")).lower()
        safe_status = "error" if status in {"error", "failed", "failure"} else ("ok" if status in {"ok", "success", "complete"} else "unknown")
        item = {
            "span_id": _safe_identifier(span.get("span_id", span.get("id"))),
            "kind": _safe_identifier(span.get("kind")),
            "status": safe_status,
        }
        metadata.append({key: item_value for key, item_value in item.items() if item_value is not None})
    return metadata


_EVIDENCE_KEYS = frozenset(
    {
        "rule", "passed", "critical", "observed", "threshold", "evidence",
        "example_span_ids", "example_case_ids", "span_ids", "status", "reason",
        "category", "check_names", "checks", "complete", "output_present",
        "errors", "missing_ref_ids", "ref_ids", "offending_calls",
        "first_divergence", "index", "span_id", "trajectory_evaluation", "value",
        "provider_error",
        "check_kind", "grader_revision", "attempt", "case_id", "arm",
        "denominator", "slice", "held_out_agreement", "sample_size",
        "arguments_sha256", "fixture_ref", "grader_call_id", "attempted",
        "identifiers_withheld",
    }
)
_EVIDENCE_BOOL_KEYS = frozenset(
    {"passed", "critical", "complete", "output_present", "attempted", "identifiers_withheld"}
)
_EVIDENCE_NUMBER_KEYS = frozenset(
    {"observed", "threshold", "value", "offending_calls", "index", "attempt", "denominator", "held_out_agreement", "sample_size"}
)
_EVIDENCE_ID_KEYS = frozenset(
    {"rule", "check_kind", "grader_revision", "case_id", "arm", "slice", "span_id", "fixture_ref", "arguments_sha256", "grader_call_id"}
)
_EVIDENCE_ID_LIST_KEYS = frozenset(
    {"example_span_ids", "example_case_ids", "span_ids", "check_names", "missing_ref_ids", "ref_ids"}
)
_EVIDENCE_STATUS_VALUES = frozenset(
    {
        "matched", "mismatched", "incomplete", "incomplete_or_exceeded", "exceeded",
        "needs_review", "not_evaluated", "evaluated", "skipped", "complete",
        "pending", "pass", "fail", "ok", "error", "unknown", "none",
    }
)
_EVIDENCE_REASON_VALUES = frozenset(
    {
        "provider_error", "grader_integration_unavailable", "missing_arm_output",
        "invalid_arm_output", "tool_name", "tool_arguments", "missing_tool_call",
        "unexpected_tool_call", "missing_or_out_of_order_step", "out_of_order_step",
        "outside_allowed_tools", "explicitly_forbidden", "not_evaluated", "http_error",
        "request_hash_mismatch", "missing_output", "invalid_output", "unknown",
        "grader_not_configured", "provider_needs_review", "missing_evidence",
        "invalid_evidence", "invalid_response", "invalid_grader_request",
        "invalid_grader_configuration", "provider_timeout", "provider_http_error",
        "calibration_required", "calibration_degraded", "calibration_evidence_required",
        "governed_output_required", "grader_spend_cap", "model_pair_incomplete", "model_check_failed",
        "matched", "mismatched",
    }
)
_EVIDENCE_PROVIDER_VALUES = frozenset(
    {"none", "provider_error", "http_error", "invalid_output", "missing_output", "request_hash_mismatch"}
)
_EVIDENCE_PATH = re.compile(r"^[A-Za-z0-9_.\[\]:-]{1,512}$")
_EVIDENCE_SCALAR_KEYS = (
    _EVIDENCE_BOOL_KEYS
    | _EVIDENCE_NUMBER_KEYS
    | _EVIDENCE_ID_KEYS
    | {"status", "reason", "category", "trajectory_evaluation", "provider_error"}
)


def _safe_path(value: Any) -> str:
    text = str(value)
    if text.startswith(("output", "arguments", "tool", "case")) and _EVIDENCE_PATH.fullmatch(text):
        return text
    return "[REDACTED]"


def _safe_evidence_value(value: Any, key: str | None = None) -> Any:
    """Recursively allowlist evidence keys *and* their value shapes."""

    if key in _EVIDENCE_SCALAR_KEYS and isinstance(value, (Mapping, list, tuple)):
        return None
    if isinstance(value, Mapping):
        return {
            str(item_key): _safe_evidence_value(item, str(item_key))
            for item_key, item in value.items()
            if str(item_key) in _EVIDENCE_KEYS
        }
    if isinstance(value, (list, tuple)):
        if key is not None and key not in _EVIDENCE_ID_LIST_KEYS | {"checks", "errors"}:
            return None
        return [
            "[REDACTED]" if key == "checks" and not isinstance(item, Mapping) else _safe_evidence_value(item, key)
            for item in value
        ]
    if value is None:
        return None
    if key in _EVIDENCE_BOOL_KEYS:
        return value if isinstance(value, bool) else None
    if key in _EVIDENCE_NUMBER_KEYS:
        if isinstance(value, str):
            return value if value in {"pass", "fail", "needs_review", "available"} else "[REDACTED]"
        if isinstance(value, bool) and key in {"observed", "threshold"}:
            return value
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            return None
        return value
    if key in _EVIDENCE_ID_LIST_KEYS:
        return _safe_identifier(value) or "[REDACTED]"
    if key == "errors":
        return _safe_path(value)
    if key == "provider_error":
        text = str(value)
        return text if text in _EVIDENCE_PROVIDER_VALUES else (_safe_provider_category(text) or "provider_error")
    if key == "category":
        text = str(value)
        return text if text in _EVIDENCE_PROVIDER_VALUES else "unknown"
    if key == "status":
        text = str(value)
        return text if text in _EVIDENCE_STATUS_VALUES else "[REDACTED]"
    if key == "reason":
        text = str(value)
        return text if text in _EVIDENCE_REASON_VALUES else "[REDACTED]"
    if key == "trajectory_evaluation":
        text = str(value)
        return text if text in {"evaluated", "skipped", "not_evaluated"} else "[REDACTED]"
    if key in _EVIDENCE_ID_KEYS:
        return _safe_identifier(value) or "[REDACTED]"
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and math.isfinite(value):
        return value
    if isinstance(value, str):
        return _safe_identifier(value) or "[REDACTED]"
    return None


def _evidence_identifier_withheld(value: Any, key: str | None = None) -> bool:
    if isinstance(value, Mapping):
        return any(
            _evidence_identifier_withheld(item, str(item_key))
            for item_key, item in value.items()
        )
    if isinstance(value, (list, tuple)):
        if key in _EVIDENCE_ID_LIST_KEYS:
            return any(
                item is not None and _safe_identifier(item) is None
                for item in value
            )
        return any(_evidence_identifier_withheld(item, key) for item in value)
    if value is not None and key in _EVIDENCE_ID_KEYS | _EVIDENCE_ID_LIST_KEYS:
        return _safe_identifier(value) is None
    return False


def _safe_evidence(value: Any, key: str | None = None) -> Any:
    cleaned = _safe_evidence_value(value, key)
    if isinstance(cleaned, dict) and _evidence_identifier_withheld(value, key):
        cleaned["identifiers_withheld"] = True
    return cleaned


def _public_score(score: Score) -> dict[str, Any]:
    return {
        "case_id": score.case_id,
        "arm": score.arm,
        "attempt": score.attempt,
        "grader_revision": score.grader_revision,
        "check_kind": score.check_kind,
        "value": score.value,
        "evidence": _safe_evidence(score.evidence),
    }


def _public_pin(pin: Mapping[str, Any]) -> dict[str, Any]:
    """Serialize only the shared ArmPin fields and governed adapter refs."""

    result = {
        key: _public_arm_pin_text(pin.get(key))
        for key in ("app_revision", "prompt_revision", "model", "provider_revision")
        if key in pin
    }
    tool_fixtures = pin.get("tool_fixtures")
    if isinstance(tool_fixtures, Mapping):
        result["tool_fixtures"] = {
            str(name): ref
            for name, ref in tool_fixtures.items()
            if isinstance(ref, str) and _FIXTURE_REF_PATTERN.fullmatch(ref)
        }
    adapter = pin.get("adapter")
    if isinstance(adapter, Mapping):
        adapter_type = adapter.get("type")
        public_adapter: dict[str, Any] = {"type": adapter_type}
        if adapter_type == "fixture":
            public_adapter["ref"] = _safe_identifier(adapter.get("ref")) or "[REDACTED]"
        elif adapter_type == "http":
            url = adapter.get("url")
            try:
                # Legacy rows may contain a query or fragment.  Never replay
                # those components into a public response; emit origin+path only.
                public_adapter["url"] = (
                    _http_origin_and_path(_parse_http_adapter_url(url))
                    if isinstance(url, str)
                    else "[REDACTED]"
                )
            except ValueError:
                public_adapter["url"] = "[REDACTED]"
        result["adapter"] = public_adapter
    approval = pin.get("payload_approval")
    if (
        isinstance(approval, Mapping)
        and isinstance(approval.get("approved"), bool)
        and approval.get("redaction_state") == "redacted"
    ):
        result["payload_approval"] = {
            "approved": approval["approved"],
            "redaction_state": "redacted",
        }
    return result


def _public_gate(policy: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "policy_revision": policy.get("policy_revision"),
        "tolerance_points": policy.get("tolerance_points"),
        "mandatory_categories": [
            str(category) for category in (policy.get("mandatory_categories") or [])
            if isinstance(category, str)
        ],
    }


def _public_review(review: Review) -> dict[str, Any]:
    return {
        "id": review.id,
        "run_id": review.run_id,
        "case_id": review.case_id,
        "reviewer_id": review.reviewer_id,
        "reason": review.reason,
        "adjudicated_value": review.adjudicated_value,
        "created_at": _iso(review.created_at),
        "scope": "candidate",
    }


# ---------------------------------------------------------------------------
# Submission and frozen execution manifest


def _invalid_pin() -> APIError:
    return APIError(
        422,
        "invalid_evaluation_pin",
        "A pinned dataset revision or fixture does not exist in this tenant",
    )


def _tool_fixture_refs(value: Any) -> set[str]:
    refs: set[str] = set()
    if isinstance(value, Mapping):
        # The public contract is a name -> ref map.  Values, not the fixture
        # name keys, are the references that must be governed and validated.
        for item in value.values():
            if isinstance(item, str):
                refs.add(item)
            else:
                refs.update(_tool_fixture_refs(item))
    elif isinstance(value, list):
        for item in value:
            refs.update(_tool_fixture_refs(item))
    return refs


def create_evaluation_run(
    session: Session,
    *,
    tenant_id: str,
    request: EvaluationRequest | Mapping[str, Any],
    created_by: str = "system",
) -> EvalRun:
    """Validate pins and add a run plus its frozen case/arm attempt rows.

    The caller owns the transaction (the route wraps this in an idempotency
    transaction).  No mutable dataset pointer is consulted during execution.
    """

    try:
        payload = EvaluationRequest.model_validate(
            request.canonical_body() if isinstance(request, EvaluationRequest) else request
        )
    except ValidationError:
        raise APIError(422, "validation_error", "Request validation failed") from None
    dataset = session.scalar(
        select(Dataset)
        .where(Dataset.tenant_id == tenant_id, Dataset.id == payload.dataset.id)
        .with_for_update()
    )
    revision = session.scalar(
        select(DatasetRevision)
        .where(
            DatasetRevision.tenant_id == tenant_id,
            DatasetRevision.dataset_id == payload.dataset.id,
            DatasetRevision.revision == payload.dataset.revision,
        )
        .with_for_update()
    ) if dataset is not None else None
    if revision is None:
        raise _invalid_pin()

    cases = list(
        session.scalars(
            select(CaseVersion)
            .where(
                CaseVersion.tenant_id == tenant_id,
                CaseVersion.dataset_id == payload.dataset.id,
                CaseVersion.dataset_revision == payload.dataset.revision,
            )
            .order_by(CaseVersion.id, CaseVersion.revision)
        ).all()
    )
    fixture_refs = {
        case.fixture_ref for case in cases if case.fixture_ref is not None
    }
    source_trace_ids = {
        case.source_trace_id for case in cases if case.source_trace_id is not None
    }
    for arm in (payload.baseline, payload.candidate):
        if arm.adapter.type == "fixture":
            fixture_refs.add(arm.adapter.ref)
        fixture_refs.update(_tool_fixture_refs(arm.tool_fixtures))
    trace_rows = {}
    if source_trace_ids:
        if any(
            not isinstance(trace_id, str)
            or _SAFE_IDENTIFIER.fullmatch(trace_id) is None
            or len(trace_id) > 128
            for trace_id in source_trace_ids
        ):
            raise _invalid_pin()
        trace_rows = {
            row.trace_id: row
            for row in session.scalars(
                select(Trace)
                .where(
                    Trace.tenant_id == tenant_id,
                    Trace.trace_id.in_(source_trace_ids),
                )
                .order_by(Trace.trace_id)
                .with_for_update()
            ).all()
        }
        purged_trace = session.scalar(
            select(RetentionTombstone.resource_id).where(
                RetentionTombstone.tenant_id == tenant_id,
                RetentionTombstone.resource_type == "trace",
                RetentionTombstone.resource_id.in_(source_trace_ids),
            )
        )
        current_time = _now()
        if purged_trace is not None or any(
            trace_id not in trace_rows
            or (
                trace_rows[trace_id].expires_at.replace(tzinfo=timezone.utc)
                if trace_rows[trace_id].expires_at.tzinfo is None
                else trace_rows[trace_id].expires_at
            ) <= current_time
            for trace_id in source_trace_ids
        ):
            raise APIError(
                409,
                "retention_evidence_unavailable",
                "A frozen source trace is no longer replayable",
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
        purged_fixture = session.scalar(
            select(RetentionTombstone.resource_id).where(
                RetentionTombstone.tenant_id == tenant_id,
                RetentionTombstone.resource_type == "fixture",
                RetentionTombstone.resource_id.in_(fixture_refs),
            )
        )
        if purged_fixture is not None:
            raise APIError(
                409,
                "retention_evidence_unavailable",
                "A frozen fixture is no longer replayable",
            )
    for ref in sorted(fixture_refs):
        # This lookup enforces ownership, explicit approval/redaction, and
        # retention for adapter, case, and tool fixture pins alike.
        if get_fixture(session, tenant_id=tenant_id, ref=ref) is None:
            raise _invalid_pin()

    run_id = uuid4().hex
    # case_count is the manifest's submitted denominator.  Prefer the actual
    # frozen rows if an older manifest did not maintain that counter.
    expected_cases = max(int(revision.case_count or 0), len(cases))
    run = EvalRun(
        tenant_id=tenant_id,
        id=run_id,
        dataset_id=payload.dataset.id,
        dataset_revision=payload.dataset.revision,
        baseline=payload.baseline.model_dump(mode="json", exclude_none=True),
        candidate=payload.candidate.model_dump(mode="json", exclude_none=True),
        rubric_revision=payload.rubric_revision,
        grader_revision=payload.grader_revision,
        gate_policy_revision=payload.gate.policy_revision,
        gate_policy=payload.gate.model_dump(mode="json", exclude_none=True),
        app_revision=payload.candidate.app_revision,
        state="queued",
        expected_cases=expected_cases,
        completed_cases=0,
        created_by=created_by,
    )
    session.add(run)
    session.flush()

    for case in cases:
        for arm_name, arm in (("baseline", payload.baseline), ("candidate", payload.candidate)):
            request_hash = _execution_request_hash(run, case, arm_name, arm)
            session.add(
                CaseExecution(
                    tenant_id=tenant_id,
                    run_id=run_id,
                    case_id=case.id,
                    case_revision=case.revision,
                    arm=arm_name,
                    attempt=1,
                    state="queued",
                    request_hash=request_hash,
                    citations=[],
                    tool_calls=[],
                    spans=[],
                )
            )
    session.flush()
    return run


# A concise alias for service users.
create_run = create_evaluation_run


def _execution_request_hash(
    run: EvalRun,
    case: CaseVersion,
    arm_name: str,
    arm: ArmPin | Mapping[str, Any],
) -> str:
    return _json_hash(
        method="CASE_EXECUTION",
        path=f"/v1/evaluations/{run.id}/cases/{case.id}/{arm_name}/{case.revision}",
        body={
            "dataset": {"id": run.dataset_id, "revision": run.dataset_revision},
            "case": {
                "id": case.id,
                "revision": case.revision,
                "input": case.input,
                "expected": case.expected,
                "permitted_refs": case.permitted_refs,
                "fixture_ref": case.fixture_ref,
                "category": case.category,
                "mandatory": case.mandatory,
            },
            "arm": arm_name,
            "pin": _pin_dict(arm),
            "rubric_revision": run.rubric_revision,
            "grader_revision": run.grader_revision,
            "gate_policy": run.gate_policy,
        },
    )


def _arm_for_run(run: EvalRun, arm_name: str) -> Mapping[str, Any]:
    return run.baseline if arm_name == "baseline" else run.candidate


def _prompt_revisions(run: EvalRun) -> tuple[str | None, str | None]:
    """Return the frozen arm prompt pins, rejecting malformed legacy pins."""

    revisions: list[str | None] = []
    for arm_name in ("baseline", "candidate"):
        value = _arm_for_run(run, arm_name).get("prompt_revision")
        revisions.append(
            value if isinstance(value, str) and value.strip() else None
        )
    return revisions[0], revisions[1]


_MODEL_CHECK_RULES = frozenset({"nuance_checks", "model_checks"})


def _model_checks_required(case: CaseVersion) -> bool:
    expected = case.expected if isinstance(case.expected, Mapping) else {}
    for key in _MODEL_CHECK_RULES:
        value = expected.get(key)
        if value not in (None, [], {}, ""):
            return True
    return False


def _http_payload_approved(run: EvalRun, arm_name: str) -> bool:
    """Trust only the run pin's explicit reviewer/admin approval, never output metadata."""

    pin = _arm_for_run(run, arm_name)
    adapter = pin.get("adapter") or {}
    approval = pin.get("payload_approval")
    return (
        adapter.get("type") == "http"
        and isinstance(approval, Mapping)
        and approval.get("approved") is True
        and approval.get("redaction_state") == "redacted"
    )


def _http_identifiers_withheld(run: EvalRun, arm_name: str) -> bool:
    adapter = (_arm_for_run(run, arm_name).get("adapter") or {})
    return adapter.get("type") == "http" and not _http_payload_approved(run, arm_name)


def _persisted_arm_output(output: ArmOutput) -> dict[str, Any]:
    """Drop unknown adapter metadata before an approved HTTP payload is stored."""

    dumped = output.model_dump(mode="json")
    return {key: dumped.get(key) for key in ArmOutput.model_fields}


# ---------------------------------------------------------------------------
# Adapter boundary


def _validate_output(value: Any) -> tuple[ArmOutput | None, str | None]:
    try:
        if isinstance(value, ArmOutput):
            return value, None
        if not isinstance(value, Mapping):
            return None, "invalid_output"
        return ArmOutput.model_validate(value), None
    except (ValidationError, ValueError, TypeError, json.JSONDecodeError):
        return None, "invalid_output"


def _fixture_output(content: Mapping[str, Any], case_id: str) -> Any:
    # Fixture content is normally a direct case-id map.  Accept an explicit
    # outputs/cases envelope as well, without ever treating arbitrary metadata
    # as an arm result.
    for key in ("outputs", "cases", "results"):
        nested = content.get(key)
        if isinstance(nested, Mapping):
            content = nested
            break
    return content.get(case_id)


def _produce_output(
    session: Session,
    *,
    tenant_id: str,
    run: EvalRun,
    case: CaseVersion,
    arm_name: str,
) -> tuple[ArmOutput | None, str | None]:
    if run.non_replayable:
        return None, "missing_output"
    pin = _arm_for_run(run, arm_name)
    adapter = pin.get("adapter") or {}
    adapter_type = adapter.get("type")
    if adapter_type == "fixture":
        ref = adapter.get("ref")
        with session.begin_nested():
            fixture = get_fixture(session, tenant_id=tenant_id, ref=ref)
            content = fixture.content if fixture is not None else None
        if not isinstance(content, Mapping):
            return None, "missing_output"
        value = _fixture_output(content, case.id)
        if value is None:
            return None, "missing_output"
        return _validate_output(value)

    if adapter_type == "http":
        url = adapter.get("url")
        if not isinstance(url, str) or not url:
            return None, "invalid_output"
        try:
            validate_http_adapter_url(url)
        except ValueError:
            return None, "invalid_output"
        # Only the case input and public pins are sent.  Expected refs and
        # permitted document contents are not needlessly disclosed to an arm.
        body = {
            "case_id": case.id,
            "case_revision": case.revision,
            "input": case.input,
            "arm": arm_name,
            "pin": pin,
            "pins": {
                "dataset": {"id": run.dataset_id, "revision": run.dataset_revision},
                "rubric_revision": run.rubric_revision,
                "grader_revision": run.grader_revision,
                "gate_policy": run.gate_policy,
            },
        }
        try:
            response = httpx.post(url, json=body, timeout=30.0)
            if not 200 <= response.status_code < 300:
                return None, "http_error"
            value = response.json()
        except (httpx.HTTPError, ValueError, TypeError, json.JSONDecodeError):
            return None, "http_error"
        return _validate_output(value)
    return None, "invalid_output"


# ---------------------------------------------------------------------------
# Execution persistence and recovery


def _execution_statement(tenant_id: str, run_id: str, case_id: str, arm: str, attempt: int):
    return select(CaseExecution).where(
        CaseExecution.tenant_id == tenant_id,
        CaseExecution.run_id == run_id,
        CaseExecution.case_id == case_id,
        CaseExecution.arm == arm,
        CaseExecution.attempt == attempt,
    )


def _score_statement(tenant_id: str, run_id: str, case_id: str, arm: str, attempt: int, kind: str = "deterministic"):
    return select(Score).where(
        Score.tenant_id == tenant_id,
        Score.run_id == run_id,
        Score.case_id == case_id,
        Score.arm == arm,
        Score.attempt == attempt,
        Score.check_kind == kind,
    )


def _execution_output_mapping(execution: CaseExecution) -> dict[str, Any] | None:
    # A string in the output column is a governed fixture ref, never an inline
    # answer.  Raw output is available only transiently during adapter checks.
    if execution.state == "complete" and isinstance(execution.output, str):
        return None
    if execution.state == "failed" and execution.output is None:
        if execution.provider_error is None:
            return None
        # Keep provider/invalid-output evidence distinct from a planning
        # divergence; there is no fabricated answer in this mapping.
        return {
            "output": None,
            "citations": execution.citations or [],
            "abstained": execution.abstained,
            "tool_calls": execution.tool_calls or [],
            "spans": execution.spans or [],
            "latency_ms": execution.latency_ms,
            "cost": execution.cost,
            "tokens_in": execution.tokens_in,
            "tokens_out": execution.tokens_out,
            "provider_error": execution.provider_error,
        }
    return {
        "output": execution.output,
        "citations": execution.citations or [],
        "abstained": execution.abstained,
        "tool_calls": execution.tool_calls or [],
        "spans": execution.spans or [],
        "latency_ms": execution.latency_ms,
        "cost": execution.cost,
        "tokens_in": execution.tokens_in,
        "tokens_out": execution.tokens_out,
        "provider_error": execution.provider_error,
    }


def _checks_for(case: CaseVersion, execution: CaseExecution, score: Score | None = None) -> list[dict[str, Any]]:
    if score is not None:
        stored = score.evidence.get("checks") if isinstance(score.evidence, Mapping) else None
        if isinstance(stored, list) and stored:
            return [
                _safe_evidence(dict(item))
                for item in stored
                if isinstance(item, Mapping)
            ]
    return run_deterministic_checks(
        case,
        _execution_output_mapping(execution),
        identifiers_withheld=execution.identifiers_withheld,
    )


def _append_deterministic_score(
    session: Session,
    *,
    tenant_id: str,
    run: EvalRun,
    case: CaseVersion,
    execution: CaseExecution,
    checks: Sequence[Mapping[str, Any]] | None = None,
    output_present: bool | None = None,
    identifiers_withheld: bool = False,
) -> Score:
    existing = session.scalar(
        _score_statement(
            tenant_id,
            run.id,
            case.id,
            execution.arm,
            execution.attempt,
        )
    )
    if existing is not None:
        return existing
    if checks is None:
        checks = run_deterministic_checks(
            case,
            _execution_output_mapping(execution),
            identifiers_withheld=identifiers_withheld,
        )
    checks = [_safe_evidence(dict(check)) for check in checks]
    passed = all(bool(check.get("passed")) for check in checks)
    complete = execution.state == "complete" and not any(
        check.get("rule") in {"incomplete_output", "provider_error", "nuance_checks", "model_checks"}
        and not check.get("passed")
        for check in checks
    )
    withheld = identifiers_withheld or any(
        bool(check.get("identifiers_withheld"))
        or bool(
            isinstance(check.get("evidence"), Mapping)
            and check["evidence"].get("identifiers_withheld") is True
        )
        for check in checks
    )
    evidence = {
        "checks": checks,
        "complete": complete,
        "output_present": (
            _execution_output_mapping(execution) is not None
            if output_present is None
            else output_present
        ),
    }
    if withheld:
        evidence["identifiers_withheld"] = True
    score = Score(
        tenant_id=tenant_id,
        run_id=run.id,
        case_id=case.id,
        case_revision=case.revision,
        arm=execution.arm,
        attempt=execution.attempt,
        check_kind="deterministic",
        grader_revision=run.grader_revision,
        value=1.0 if passed else 0.0,
        evidence=evidence,
    )
    session.add(score)
    session.flush()
    return score


def _save_produced_output(
    session: Session,
    *,
    tenant_id: str,
    run: EvalRun,
    case: CaseVersion,
    execution: CaseExecution,
    output: ArmOutput | None,
    error: str | None,
    payload_ttl_days: int = FIXTURE_TTL_DAYS,
) -> None:
    with session.begin_nested():
        current = session.scalar(
            _execution_statement(
                tenant_id, run.id, case.id, execution.arm, execution.attempt
            ).with_for_update()
        )
        if current is None or current.state in {"complete", "failed"}:
            return
        adapter = (_arm_for_run(run, current.arm) or {}).get("adapter") or {}
        withhold_identifiers = _http_identifiers_withheld(run, current.arm)
        current.identifiers_withheld = withhold_identifiers
        checks_for_score: Sequence[Mapping[str, Any]] | None = None
        output_present = False
        if output is None:
            current.state = "failed"
            current.output = None
            current.citations = []
            current.abstained = None
            current.tool_calls = []
            current.spans = []
            current.latency_ms = None
            current.cost = None
            current.tokens_in = None
            current.tokens_out = None
            current.provider_error = (
                None if error == "missing_output" else _safe_provider_category(error or "invalid_output")
            )
        else:
            # Validate and run checks while the adapter value is still only an
            # in-memory object.  Only the allowlisted metadata below is written.
            validated, validation_error = _validate_output(output)
            if validated is None:
                current.state = "failed"
                current.output = None
                current.citations = []
                current.abstained = None
                current.tool_calls = []
                current.spans = []
                current.latency_ms = None
                current.cost = None
                current.tokens_in = None
                current.tokens_out = None
                current.provider_error = _safe_provider_category(validation_error)
            else:
                dumped = validated.model_dump(mode="json")
                checks_for_score = run_deterministic_checks(
                    case, dumped, identifiers_withheld=withhold_identifiers
                )
                if any(check.get("identifiers_withheld") for check in checks_for_score):
                    current.identifiers_withheld = True
                output_present = True
                current.state = "complete"
                # Fixture content already has a governed content address.  HTTP
                # output is unapproved by default, so its inline value is None.
                fixture_ref = adapter.get("ref")
                if adapter.get("type") == "fixture":
                    current.output = (
                        fixture_ref
                        if isinstance(fixture_ref, str)
                        and _FIXTURE_REF_PATTERN.fullmatch(fixture_ref)
                        else None
                    )
                elif _http_payload_approved(run, current.arm):
                    # Approval comes only from the server-resolved run pin.  The
                    # fixture service applies the second privacy pass and its
                    # seven-day retention policy; only its content address is
                    # persisted on the execution row.
                    try:
                        stored = store_fixture(
                            session,
                            tenant_id=run.tenant_id,
                            reviewer_id=run.created_by,
                            content={
                                "case_id": case.id,
                                "arm": current.arm,
                                "output": _persisted_arm_output(validated),
                            },
                            payload_approved=True,
                            redaction_state="redacted",
                            payload_ttl_days=payload_ttl_days,
                        )
                    except APIError:
                        current.output = None
                    else:
                        stored_ref = stored.fixture.ref
                        current.output = (
                            stored_ref
                            if _FIXTURE_REF_PATTERN.fullmatch(stored_ref)
                            else None
                        )
                else:
                    current.output = None
                current.citations = (
                    []
                    if withhold_identifiers
                    else _metadata_citations(dumped.get("citations"))
                )
                current.abstained = dumped.get("abstained")
                current.tool_calls = (
                    []
                    if withhold_identifiers
                    else _metadata_tool_calls(dumped.get("tool_calls"))
                )
                current.spans = (
                    []
                    if withhold_identifiers
                    else _metadata_spans(dumped.get("spans"))
                )
                current.latency_ms = dumped.get("latency_ms")
                current.cost = dumped.get("cost")
                current.tokens_in = dumped.get("tokens_in")
                current.tokens_out = dumped.get("tokens_out")
                current.provider_error = _safe_provider_category(dumped.get("provider_error"))
        current.completed_at = _now()
        session.flush()
        _append_deterministic_score(
            session,
            tenant_id=tenant_id,
            run=run,
            case=case,
            execution=current,
            checks=checks_for_score,
            output_present=output_present,
            identifiers_withheld=current.identifiers_withheld,
        )


def _save_recovered_output(
    session: Session,
    *,
    tenant_id: str,
    run: EvalRun,
    case: CaseVersion,
    execution: CaseExecution,
) -> None:
    """Finish a stale running row without calling its adapter a second time."""

    with session.begin_nested():
        current = session.scalar(
            _execution_statement(
                tenant_id, run.id, case.id, execution.arm, execution.attempt
            ).with_for_update()
        )
        if current is None or current.state == "complete":
            return
        current.state = "complete" if current.provider_error is None else "failed"
        current.completed_at = current.completed_at or _now()
        session.flush()
        _append_deterministic_score(
            session,
            tenant_id=tenant_id,
            run=run,
            case=case,
            execution=current,
            identifiers_withheld=current.identifiers_withheld,
        )


def _governed_output(
    session: Session,
    *,
    run: EvalRun,
    case: CaseVersion,
    execution: CaseExecution,
) -> tuple[ArmOutput | None, str | None]:
    """Reload an approved output without invoking either adapter again."""

    if execution.state != "complete":
        return None, "missing_arm_output"
    ref = execution.output
    if not isinstance(ref, str) or not _FIXTURE_REF_PATTERN.fullmatch(ref):
        return None, "governed_output_required"
    adapter = (_arm_for_run(run, execution.arm) or {}).get("adapter") or {}
    adapter_type = adapter.get("type")
    if adapter_type == "http" and not _http_payload_approved(run, execution.arm):
        return None, "governed_output_required"
    if adapter_type not in {"fixture", "http"}:
        return None, "governed_output_required"
    fixture = get_fixture(session, tenant_id=run.tenant_id, ref=ref)
    content = fixture.content if fixture is not None else None
    if not isinstance(content, Mapping):
        return None, "governed_output_required"
    if adapter_type == "fixture":
        value = _fixture_output(content, case.id)
    else:
        if content.get("case_id") != case.id or content.get("arm") != execution.arm:
            return None, "governed_output_required"
        value = content.get("output")
    validated, _ = _validate_output(value)
    if validated is None:
        return None, "governed_output_required"
    return validated, None


def _model_review_result(reason: str) -> dict[str, Any]:
    return {"value": None, "status": "needs_review", "evidence": {"reason": reason}}


def _model_pair_review(reason: str) -> dict[str, dict[str, Any]]:
    return {arm: _model_review_result(reason) for arm in ("baseline", "candidate")}


def _model_evidence(
    result: Mapping[str, Any],
    *,
    call_id: str | None,
    attempted: bool,
) -> dict[str, Any]:
    raw = result.get("evidence")
    raw = raw if isinstance(raw, Mapping) else {}
    status = result.get("status")
    status = status if status in {"complete", "needs_review"} else "needs_review"
    reason = _safe_evidence({"reason": raw.get("reason")}).get("reason")
    if reason == "[REDACTED]":
        reason = "unknown"
    span_ids = raw.get("span_ids")
    evidence: dict[str, Any] = {
        "status": status,
        "attempted": attempted,
    }
    if reason is not None:
        evidence["reason"] = reason
    if call_id is not None:
        evidence["grader_call_id"] = call_id
    if status == "complete" and isinstance(span_ids, list):
        evidence["span_ids"] = [
            span_id for span_id in span_ids if isinstance(span_id, str) and span_id
        ]
    return _safe_evidence(evidence)


def _append_model_pair(
    session: Session,
    *,
    run: EvalRun,
    case: CaseVersion,
    executions: Mapping[str, CaseExecution],
    results: Mapping[str, Mapping[str, Any]],
    call_id: str | None = None,
    attempted: bool = False,
) -> None:
    """Append both arm outcomes atomically; needs_review is never a pass."""

    for arm in ("baseline", "candidate"):
        execution = executions[arm]
        existing = session.scalar(
            _score_statement(
                run.tenant_id,
                run.id,
                case.id,
                arm,
                execution.attempt,
                "model",
            )
        )
        if existing is not None:
            continue
        result = results.get(arm) or _model_review_result("invalid_response")
        status = result.get("status")
        value = result.get("value")
        passed = status == "complete" and type(value) is int and value == 1
        session.add(
            Score(
                tenant_id=run.tenant_id,
                run_id=run.id,
                case_id=case.id,
                case_revision=execution.case_revision,
                arm=arm,
                attempt=execution.attempt,
                check_kind="model",
                grader_revision=run.grader_revision,
                value=1.0 if passed else 0.0,
                evidence=_model_evidence(result, call_id=call_id, attempted=attempted),
            )
        )
    session.flush()


def _grade_model_pairs(session: Session, *, tenant_id: str, run_id: str) -> None:
    # End the discovery read transaction before taking per-pair run locks.
    with session.begin():
        executions = _frozen_executions(session, tenant_id, run_id)
        run = session.scalar(
            select(EvalRun).where(EvalRun.tenant_id == tenant_id, EvalRun.id == run_id)
        )
        cases = _frozen_cases(session, run, executions) if run is not None else []
    if run is None or run.non_replayable:
        return
    if not any(_model_checks_required(case) for case in cases):
        return
    case_map = {case.id: case for case in cases}
    grouped: dict[tuple[str, int], dict[str, CaseExecution]] = defaultdict(dict)
    for execution in executions:
        grouped[(execution.case_id, execution.attempt)][execution.arm] = execution

    for (case_id, attempt), pair in sorted(grouped.items()):
        case = case_map.get(case_id)
        if case is None or not _model_checks_required(case):
            continue
        if set(pair) != {"baseline", "candidate"} or any(
            execution.state not in {"complete", "failed"} for execution in pair.values()
        ):
            continue
        with session.begin():
            locked_run = session.scalar(
                select(EvalRun)
                .where(EvalRun.tenant_id == tenant_id, EvalRun.id == run_id)
                .with_for_update()
            )
            if locked_run is None:
                return
            if locked_run.non_replayable:
                continue
            locked_pair = {
                arm: session.scalar(
                    _execution_statement(
                        tenant_id, run_id, case_id, arm, attempt
                    ).with_for_update()
                )
                for arm in ("baseline", "candidate")
            }
            if any(execution is None for execution in locked_pair.values()):
                continue
            executions_by_arm = {
                arm: execution for arm, execution in locked_pair.items() if execution is not None
            }
            existing = [
                session.scalar(
                    _score_statement(
                        tenant_id, run_id, case_id, arm, attempt, "model"
                    )
                )
                for arm in ("baseline", "candidate")
            ]
            # A pair call is never repeated merely because one row is absent.
            if all(score is not None for score in existing):
                continue
            if any(score is not None for score in existing):
                existing_score = next(score for score in existing if score is not None)
                evidence = existing_score.evidence
                call_id = (
                    evidence.get("grader_call_id")
                    if isinstance(evidence, Mapping)
                    else None
                )
                _append_model_pair(
                    session,
                    run=locked_run,
                    case=case,
                    executions=executions_by_arm,
                    results=_model_pair_review("model_pair_incomplete"),
                    call_id=call_id if isinstance(call_id, str) else None,
                )
                continue

            outputs: dict[str, ArmOutput] = {}
            missing_reason: str | None = None
            for arm in ("baseline", "candidate"):
                output, reason = _governed_output(
                    session,
                    run=locked_run,
                    case=case,
                    execution=executions_by_arm[arm],
                )
                if output is None:
                    if reason == "governed_output_required" or missing_reason is None:
                        missing_reason = reason
                else:
                    outputs[arm] = output
            if missing_reason is not None:
                _append_model_pair(
                    session,
                    run=locked_run,
                    case=case,
                    executions=executions_by_arm,
                    results=_model_pair_review(missing_reason),
                )
                continue

            _append_model_pair(
                session,
                run=locked_run,
                case=case,
                executions=executions_by_arm,
                results=_model_pair_review("calibration_evidence_required"),
            )


def _run_model_scores_pending(session: Session, run: EvalRun) -> bool:
    executions = _frozen_executions(session, run.tenant_id, run.id)
    cases = _frozen_cases(session, run, executions)
    if not any(_model_checks_required(case) for case in cases):
        return False
    scores = _load_scores(session, run.tenant_id, run.id)
    model_keys = {
        (score.case_id, score.arm, score.attempt)
        for score in scores
        if score.check_kind == "model"
    }
    grouped: dict[tuple[str, int], set[str]] = defaultdict(set)
    for execution in executions:
        grouped[(execution.case_id, execution.attempt)].add(execution.arm)
    case_map = {case.id: case for case in cases}
    for (case_id, attempt), arms in grouped.items():
        case = case_map.get(case_id)
        if (
            case is not None
            and _model_checks_required(case)
            and arms == {"baseline", "candidate"}
            and any((case_id, arm, attempt) not in model_keys for arm in arms)
        ):
            return True
    return False


def _frozen_executions(session: Session, tenant_id: str, run_id: str) -> list[CaseExecution]:
    return list(
        session.scalars(
            select(CaseExecution)
            .where(CaseExecution.tenant_id == tenant_id, CaseExecution.run_id == run_id)
            .order_by(CaseExecution.case_id, CaseExecution.arm, CaseExecution.attempt)
        ).all()
    )


def _frozen_cases(
    session: Session, run: EvalRun, executions: Sequence[CaseExecution]
) -> list[CaseVersion]:
    pins = sorted(
        {(execution.case_id, execution.case_revision) for execution in executions}
    )
    if not pins:
        return []
    ids = {case_id for case_id, _ in pins}
    rows = session.scalars(
        select(CaseVersion).where(
            CaseVersion.tenant_id == run.tenant_id,
            CaseVersion.dataset_id == run.dataset_id,
            CaseVersion.dataset_revision == run.dataset_revision,
            CaseVersion.id.in_(ids),
        )
    ).all()
    by_pin = {(case.id, case.revision): case for case in rows}
    # Resolve the exact immutable pair, not merely the mutable case ID.  A
    # later revision with the same ID therefore cannot alter a resumed run.
    return [by_pin[pin] for pin in pins if pin in by_pin]


def _case_for_execution(session: Session, execution: CaseExecution) -> CaseVersion | None:
    return session.scalar(
        select(CaseVersion).where(
            CaseVersion.tenant_id == execution.tenant_id,
            CaseVersion.id == execution.case_id,
            CaseVersion.revision == execution.case_revision,
        )
    )


def _refresh_run_and_finalize(session: Session, *, tenant_id: str, run_id: str) -> None:
    run = session.scalar(
        select(EvalRun).where(EvalRun.tenant_id == tenant_id, EvalRun.id == run_id).with_for_update()
    )
    if run is None:
        return
    executions = _frozen_executions(session, tenant_id, run_id)
    by_case: dict[str, list[CaseExecution]] = defaultdict(list)
    for execution in executions:
        by_case[execution.case_id].append(execution)
    completed = 0
    for case_id, rows in by_case.items():
        arms = {row.arm for row in rows}
        if {"baseline", "candidate"}.issubset(arms) and all(
            row.state in {"complete", "failed"} for row in rows
        ):
            completed += 1
    run.completed_cases = completed
    pending = any(row.state in {"queued", "running"} for row in executions)
    if run.non_replayable:
        # Retention is a hard execution barrier.  Terminal evidence and any
        # existing Decision remain untouched, but no pending arm can run later.
        for execution in executions:
            if execution.state in {"queued", "running"}:
                execution.state = "failed"
                execution.output = None
                execution.provider_error = "provider_error"
                execution.completed_at = execution.completed_at or _now()
        pending = False
    if run.non_replayable:
        run.state = "failed"
        run.completed_at = run.completed_at or _now()
    elif not pending:
        run.state = "complete"
        run.completed_at = run.completed_at or _now()
    else:
        run.state = "running"
    session.flush()
    if run.state == "complete" or run.non_replayable:
        # Building the report in this same transaction makes Decision creation
        # atomic with the final run state.  Existing decisions are never
        # updated, including when a worker is retried.
        _build_report(session, run, finalize=True)


def execute_run(
    tenant_id: str,
    run_id: str,
    *,
    engine: Engine | None = None,
    payload_ttl_days: int = FIXTURE_TTL_DAYS,
) -> dict[str, Any] | None:
    """Execute/resume one run using a new Session.

    The execution row lock is the database claim and remains held through the
    adapter call and atomic output/Score persistence.  A concurrent worker
    waits for that transaction and then observes the terminal row instead of
    calling the provider again.  A crash rolls back the uncommitted claim, so
    restart recovery can resume a nonterminal row without its Score.
    """

    resolved_engine = engine if engine is not None else get_engine()
    with Session(resolved_engine, expire_on_commit=False) as session:
        with session.begin():
            run = session.scalar(
                select(EvalRun)
                .where(EvalRun.tenant_id == tenant_id, EvalRun.id == run_id)
                .with_for_update()
            )
            if run is None:
                raise APIError(404, "not_found", "Resource not found")
            if run.non_replayable:
                stored = session.scalar(
                    select(Decision).where(
                        Decision.tenant_id == tenant_id, Decision.run_id == run_id
                    )
                )
                if stored is not None:
                    return get_evaluation_decision(session, tenant_id, run_id)
                _refresh_run_and_finalize(session, tenant_id=tenant_id, run_id=run_id)
                return get_evaluation_decision(session, tenant_id, run_id)
            if run.state == "complete" and not _run_model_scores_pending(session, run):
                # Execute/recover is the only path that may create a missing
                # terminal Decision.  Read-side report functions never do.
                _build_report(session, run, finalize=True)
                return get_evaluation_decision(session, tenant_id, run_id)
            run.state = "running"
            run.started_at = run.started_at or _now()
            executions = _frozen_executions(session, tenant_id, run_id)
            run.completed_cases = 0

        # Grouping by the persisted manifest, rather than re-reading the
        # mutable dataset pointer, is what freezes the run's case set.
        work = [
            (execution.case_id, execution.case_revision, execution.arm, execution.attempt)
            for execution in executions
        ]
        for case_id, case_revision, arm_name, attempt in work:
            with session.begin():
                # Run before execution matches purge's lock hierarchy.  The run
                # lock remains held through adapter and output persistence.
                current_run = session.scalar(
                    select(EvalRun)
                    .where(EvalRun.tenant_id == tenant_id, EvalRun.id == run_id)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
                if current_run is None:
                    continue
                execution = session.scalar(
                    _execution_statement(
                        tenant_id, run_id, case_id, arm_name, attempt
                    )
                    .with_for_update()
                    # Refresh after the lock wait so a stale queued/running
                    # state cannot trigger a second adapter call.
                    .execution_options(populate_existing=True)
                )
                if execution is None or execution.state in {"complete", "failed"}:
                    continue
                case = _case_for_execution(session, execution)
                if case is None:
                    execution.state = "failed"
                    execution.provider_error = None
                    execution.completed_at = _now()
                    session.flush()
                    continue
                if current_run.non_replayable:
                    execution.state = "failed"
                    execution.output = None
                    execution.provider_error = "provider_error"
                    execution.completed_at = execution.completed_at or _now()
                    session.flush()
                    continue
                expected_hash = _execution_request_hash(
                    current_run, case, arm_name, _arm_for_run(current_run, arm_name)
                )
                if execution.request_hash != expected_hash:
                    # Changed input is never executed under an old attempt.
                    execution.state = "failed"
                    execution.provider_error = "request_hash_mismatch"
                    execution.completed_at = _now()
                    session.flush()
                    _append_deterministic_score(
                        session,
                        tenant_id=tenant_id,
                        run=current_run,
                        case=case,
                        execution=execution,
                    )
                    continue
                existing_score = session.scalar(
                    _score_statement(
                        tenant_id, run_id, case_id, arm_name, attempt
                    )
                )
                if execution.state == "running" and existing_score is not None:
                    _save_recovered_output(
                        session,
                        tenant_id=tenant_id,
                        run=current_run,
                        case=case,
                        execution=execution,
                    )
                    continue

                # No raw output is retained for an unapproved HTTP arm, so a
                # row without its atomic Score must be resumed rather than
                # reconstructed from incomplete metadata.  The flush is not
                # visible to other workers until the row lock is released.
                execution.state = "running"
                execution.started_at = execution.started_at or _now()
                session.flush()
                try:
                    output, error = _produce_output(
                        session,
                        tenant_id=tenant_id,
                        run=current_run,
                        case=case,
                        arm_name=arm_name,
                    )
                except Exception:
                    # Adapter exceptions are deliberately converted to a fixed
                    # category; exception text may contain secrets or raw input.
                    output, error = None, "provider_error"
                _save_produced_output(
                    session,
                    tenant_id=tenant_id,
                    run=current_run,
                    case=case,
                    execution=execution,
                    output=output,
                    error=error,
                    payload_ttl_days=payload_ttl_days,
                )

        _grade_model_pairs(session, tenant_id=tenant_id, run_id=run_id)
        with session.begin():
            _refresh_run_and_finalize(session, tenant_id=tenant_id, run_id=run_id)
        return get_evaluation_decision(session, tenant_id, run_id)


def resume_incomplete_runs(
    *,
    engine: Engine | None = None,
    payload_ttl_days: int = FIXTURE_TTL_DAYS,
) -> list[str]:
    """Resume unfinished runs, including runs missing only model scores."""

    resolved_engine = engine if engine is not None else get_engine()
    with Session(resolved_engine, expire_on_commit=False) as session:
        with session.begin():
            runs = list(
                session.scalars(
                    select(EvalRun).where(
                        EvalRun.state.in_(["queued", "running", "complete"]),
                        EvalRun.non_replayable.is_(False),
                    )
                ).all()
            )
            targets = [
                (run.tenant_id, run.id)
                for run in runs
                if run.state in {"queued", "running"}
                or _run_model_scores_pending(session, run)
                or (
                    run.state == "complete"
                    and session.scalar(
                        select(Decision.run_id).where(
                            Decision.tenant_id == run.tenant_id,
                            Decision.run_id == run.id,
                        )
                    )
                    is None
                )
            ]
    for tenant_id, run_id in targets:
        execute_run(
            tenant_id,
            run_id,
            engine=resolved_engine,
            payload_ttl_days=payload_ttl_days,
        )
    return [run_id for _, run_id in targets]


# ---------------------------------------------------------------------------
# Reports and the final gate


def _load_scores(session: Session, tenant_id: str, run_id: str) -> list[Score]:
    return list(
        session.scalars(
            select(Score).where(Score.tenant_id == tenant_id, Score.run_id == run_id)
        ).all()
    )


def _load_reviews(session: Session, tenant_id: str, run_id: str) -> list[Review]:
    return list(
        session.scalars(
            select(Review)
            .where(Review.tenant_id == tenant_id, Review.run_id == run_id)
            .order_by(Review.created_at, Review.id)
        ).all()
    )


def _view_for_execution(
    case: CaseVersion,
    execution: CaseExecution,
    score: Score | None,
    model_score: Score | None = None,
) -> dict[str, Any]:
    stored_checks = _checks_for(case, execution, score)
    deterministic_checks = [
        check for check in stored_checks if check.get("rule") not in _MODEL_CHECK_RULES
    ]
    model_required = _model_checks_required(case)
    model_evidence = (
        _safe_evidence(model_score.evidence) if model_score is not None else {}
    )
    model_complete = bool(
        model_score is not None
        and model_evidence.get("status") == "complete"
        and model_score.value in (0.0, 1.0)
    )
    model_needs_review = bool(
        model_required
        and not model_complete
        and execution.state in {"complete", "failed"}
    )

    # The old deterministic nuance/model rows remain immutable.  Views replace
    # only their temporary fail-closed placeholders with the separate model
    # Score outcome; the stored deterministic Score itself is never rewritten.
    checks: list[dict[str, Any]] = []
    for check in stored_checks:
        if check.get("rule") not in _MODEL_CHECK_RULES or not model_required:
            checks.append(check)
            continue
        item = dict(check)
        if model_score is not None:
            item["passed"] = model_complete and bool(model_score.value)
            item["observed"] = 0 if item["passed"] else 1
            evidence = dict(model_evidence)
            if model_complete and not model_score.value:
                evidence["reason"] = "model_check_failed"
            item["evidence"] = evidence
        checks.append(item)

    failed_rules = {str(check.get("rule")) for check in checks if not check.get("passed")}
    provider_review = bool(
        execution.provider_error in {"provider_error", "http_error"}
        or (execution.state == "complete" and "provider_error" in failed_rules)
    )
    evidence_incomplete = bool(
        score is None
        or execution.state in {"queued", "running"}
        or (execution.state == "failed" and not provider_review)
        or "incomplete_output" in failed_rules
        or any(
            check.get("rule") in {"latency_cap", "cost_cap"}
            and not check.get("passed")
            and check.get("observed") is None
            for check in deterministic_checks
        )
    )
    deterministic_passed = (
        all(bool(check.get("passed")) for check in deterministic_checks)
        if score is not None
        else None
    )
    if score is None:
        passed = None
    elif not model_required:
        # Preserve the exact deterministic-only denominator and demo semantics.
        passed = bool(score.value)
    elif model_score is None:
        passed = False if execution.state in {"complete", "failed"} else None
    elif model_complete:
        passed = bool(deterministic_passed and model_score.value)
    else:
        passed = False
    model_passed = None
    if model_required:
        if model_complete:
            model_passed = bool(model_score.value)
        elif model_score is not None or execution.state in {"complete", "failed"}:
            model_passed = False
    if not model_required:
        model_status = "not_required"
    elif model_complete:
        model_status = "complete"
    elif model_score is not None or execution.state in {"complete", "failed"}:
        model_status = "needs_review"
    else:
        model_status = "pending"
    return {
        "case": case,
        "execution": execution,
        "score": score,
        "model_score": model_score,
        "checks": checks,
        "passed": passed,
        "deterministic_passed": deterministic_passed,
        "model_passed": model_passed,
        "model_status": model_status,
        "model_needs_review": model_needs_review,
        "complete": execution.state in {"complete", "failed"} and score is not None,
        "incomplete": evidence_incomplete or provider_review,
        "provider_review": provider_review,
        "provider_error": execution.provider_error,
        "latency_ms": execution.latency_ms,
        "cost": execution.cost,
    }


def _latest_views(
    cases: Sequence[CaseVersion],
    executions: Sequence[CaseExecution],
    scores: Sequence[Score],
) -> tuple[dict[tuple[str, str], dict[str, Any]], dict[tuple[str, str], list[dict[str, Any]]]]:
    deterministic_score_map = {
        (score.case_id, score.arm, score.attempt): score
        for score in scores
        if score.check_kind == "deterministic"
    }
    model_score_map = {
        (score.case_id, score.arm, score.attempt): score
        for score in scores
        if score.check_kind == "model"
    }
    case_map = {case.id: case for case in cases}
    grouped: dict[tuple[str, str], list[CaseExecution]] = defaultdict(list)
    for execution in executions:
        grouped[(execution.case_id, execution.arm)].append(execution)
    latest: dict[tuple[str, str], dict[str, Any]] = {}
    all_views: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for key, rows in grouped.items():
        case = case_map.get(key[0])
        if case is None:
            continue
        views = [
            _view_for_execution(
                case,
                row,
                deterministic_score_map.get((row.case_id, row.arm, row.attempt)),
                model_score_map.get((row.case_id, row.arm, row.attempt)),
            )
            for row in sorted(rows, key=lambda row: row.attempt)
        ]
        all_views[key] = views
        latest[key] = views[-1]
    return latest, all_views


def _is_mandatory(case: CaseVersion, run: EvalRun) -> bool:
    categories = set((run.gate_policy or {}).get("mandatory_categories", []) or [])
    return bool(case.mandatory or case.category in categories)


def _arm_public(view: dict[str, Any] | None, scores: Sequence[Score]) -> dict[str, Any] | None:
    if view is None:
        return None
    execution = view["execution"]
    identifiers_withheld = bool(
        execution.identifiers_withheld
        or (
            view["score"] is not None
            and view["score"].evidence.get("identifiers_withheld") is True
        )
        or any(
            check.get("identifiers_withheld") is True
            or (
                isinstance(check.get("evidence"), Mapping)
                and check["evidence"].get("identifiers_withheld") is True
            )
            for check in view["checks"]
        )
    )
    return {
        "passed": view["passed"],
        "pass": view["passed"],
        "value": (
            1.0 if view["passed"] is True
            else 0.0 if view["passed"] is False
            else None
        ),
        "deterministic_passed": view["deterministic_passed"],
        "deterministic_value": view["score"].value if view["score"] is not None else None,
        "model_passed": view["model_passed"],
        "model_status": view["model_status"],
        "model_needs_review": view["model_needs_review"],
        "latency_ms": view["latency_ms"],
        "cost": view["cost"],
        "provider_error": _safe_provider_category(view["provider_error"]),
        "complete": view["complete"],
        "incomplete": view["incomplete"],
        "identifiers_withheld": identifiers_withheld,
        "checks": _safe_evidence(view["checks"]),
        "scores": [_public_score(score) for score in scores],
        "attempt": execution.attempt,
    }


def _new_failed_rule(
    rule: str,
    *,
    threshold: Any,
    observed: Any,
    denominator: int,
    slice_name: str,
    arm: str,
    examples: Sequence[str],
    critical: bool = False,
    span_ids: Sequence[str] = (),
    identifiers_withheld: bool = False,
) -> dict[str, Any]:
    result = {
        "rule": rule,
        "threshold": threshold,
        "observed": observed,
        "denominator": int(denominator),
        "slice": slice_name,
        "arm": arm,
        "critical": bool(critical or rule in CRITICAL_RULES),
        "example_case_ids": list(dict.fromkeys(str(value) for value in examples)),
        "example_span_ids": list(dict.fromkeys(str(value) for value in span_ids if value)),
    }
    if identifiers_withheld:
        result["identifiers_withheld"] = True
    return result


def _aggregate_check_rules(
    run: EvalRun,
    cases: Sequence[CaseVersion],
    all_views: Mapping[tuple[str, str], Sequence[Mapping[str, Any]]],
) -> tuple[list[dict[str, Any]], bool, int, int]:
    """Aggregate safe check failures by rule/arm/category.

    Returns rules, grader-review flag, incomplete non-mandatory count, and
    incomplete mandatory count.  Critical scans include every attempt, not
    just the latest attempt used for pass-rate reporting.
    """

    case_map = {case.id: case for case in cases}
    expected = int(run.expected_cases)
    groups: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    grader_review = False
    incomplete_nonmandatory: set[str] = set()
    incomplete_mandatory: set[str] = set()

    for (case_id, arm), views in all_views.items():
        case = case_map.get(case_id)
        if case is None:
            continue
        mandatory = _is_mandatory(case, run)
        for view in views:
            if view.get("model_needs_review"):
                grader_review = True
            if view.get("provider_review"):
                # Provider/grader outages are review evidence, not a missing
                # mandatory case.  Missing output and hash mismatches remain
                # blocking incomplete mandatory evaluations below.
                grader_review = True
            elif view["incomplete"]:
                if mandatory:
                    incomplete_mandatory.add(case_id)
                else:
                    incomplete_nonmandatory.add(case_id)
            for check in view["checks"]:
                if check.get("passed"):
                    continue
                rule = str(check.get("rule", "deterministic_check"))
                evidence = check.get("evidence") if isinstance(check.get("evidence"), Mapping) else {}
                reason = str(evidence.get("reason", ""))
                if (
                    evidence.get("status") == "needs_review"
                    or "grader" in reason
                    or "calibration" in reason
                    or reason in {"governed_output_required", "provider_needs_review"}
                ):
                    grader_review = True
                category = str(case.category)
                key = (rule, arm, category, str(check.get("threshold")))
                group = groups.setdefault(
                    key,
                    {
                        "rule": rule,
                        "arm": arm,
                        "slice": category,
                        "threshold": check.get("threshold"),
                        "critical": bool(check.get("critical") or rule in CRITICAL_RULES),
                        "cases": set(),
                        "spans": set(),
                        "values": [],
                        "identifiers_withheld": False,
                    },
                )
                group["cases"].add(case_id)
                group["values"].append(check.get("observed"))
                group["spans"].update(check.get("example_span_ids") or [])
                group["identifiers_withheld"] = group["identifiers_withheld"] or bool(
                    check.get("identifiers_withheld")
                    or (
                        isinstance(evidence, Mapping)
                        and evidence.get("identifiers_withheld") is True
                    )
                )
                if group["critical"]:
                    group["critical"] = True

    rules = []
    for group in groups.values():
        rule = group["rule"]
        if rule in {"latency_cap", "cost_cap"}:
            numeric = [float(value) for value in group["values"] if isinstance(value, (int, float)) and not isinstance(value, bool)]
            observed: Any = max(numeric) if numeric else None
        else:
            # Case-level observed counts keep retry attempts from inflating the
            # submitted-case denominator (the worked release is 1/200).
            observed = len(group["cases"])
        rules.append(
            _new_failed_rule(
                rule,
                threshold=group["threshold"],
                observed=observed,
                denominator=expected,
                slice_name=group["slice"],
                arm=group["arm"],
                examples=sorted(group["cases"]),
                critical=group["critical"],
                span_ids=sorted(group["spans"]),
                identifiers_withheld=group["identifiers_withheld"],
            )
        )
    return rules, grader_review, len(incomplete_nonmandatory), len(incomplete_mandatory)


def _calibration_review(
    session: Session, run: EvalRun, *, required: bool
) -> tuple[bool, dict[str, Any] | None]:
    if not required:
        return False, None
    baseline_prompt_revision, candidate_prompt_revision = _prompt_revisions(run)
    calibration = latest_calibration(
        session,
        tenant_id=run.tenant_id,
        grader_revision=run.grader_revision,
        rubric_revision=run.rubric_revision,
        baseline_prompt_revision=baseline_prompt_revision,
        candidate_prompt_revision=candidate_prompt_revision,
    )
    observed = calibration.held_out_agreement if calibration is not None else None
    if isinstance(observed, bool) or not isinstance(observed, (int, float)):
        observed = None
    denominator = (
        int(calibration.sample_size)
        if calibration is not None and calibration.sample_size
        else int(run.expected_cases)
    )
    return True, _new_failed_rule(
        "grader_calibration",
        threshold=0.85,
        observed=observed,
        denominator=denominator,
        slice_name="calibration",
        arm="both",
        examples=[],
        critical=False,
    )


def _build_report(
    session: Session,
    run: EvalRun,
    *,
    finalize: bool = False,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    executions = _frozen_executions(session, run.tenant_id, run.id)
    cases = _frozen_cases(session, run, executions)
    scores = _load_scores(session, run.tenant_id, run.id)
    reviews = _load_reviews(session, run.tenant_id, run.id)
    latest, all_views = _latest_views(cases, executions, scores)
    case_map = {case.id: case for case in cases}
    expected = int(run.expected_cases)
    model_required = any(_model_checks_required(case) for case in cases)

    # Completed means both arms reached a terminal state for a frozen case;
    # failed adapter calls still count as processed, but remain incomplete
    # evidence for the gate.
    by_case: dict[str, list[CaseExecution]] = defaultdict(list)
    for execution in executions:
        by_case[execution.case_id].append(execution)
    completed = sum(
        1
        for rows in by_case.values()
        if {"baseline", "candidate"}.issubset({row.arm for row in rows})
        and all(row.state in {"complete", "failed"} for row in rows)
    )
    pending = run.state in {"queued", "running"} or any(
        row.state in {"queued", "running"} for row in executions
    )

    baseline_values: dict[str, bool | None] = {}
    candidate_values: dict[str, bool | None] = {}
    post_candidate_values: dict[str, bool | None] = {}
    deterministic_values: dict[str, dict[str, bool | None]] = {
        "baseline": {}, "candidate": {}
    }
    model_values: dict[str, dict[str, bool | None]] = {
        "baseline": {}, "candidate": {}
    }
    for case in cases:
        baseline = latest.get((case.id, "baseline"))
        candidate = latest.get((case.id, "candidate"))
        baseline_values[case.id] = baseline["passed"] if baseline else None
        candidate_values[case.id] = candidate["passed"] if candidate else None
        post_candidate_values[case.id] = candidate_values[case.id]
        for arm, view in (("baseline", baseline), ("candidate", candidate)):
            deterministic_values[arm][case.id] = (
                view["deterministic_passed"] if view else None
            )
            model_values[arm][case.id] = view["model_passed"] if view else None

    # Reviews have no arm field in the shared schema: adjudication therefore
    # applies only to the candidate outcome.  Baseline remains automated.
    latest_reviews: dict[str, Review] = {}
    for review in reviews:
        latest_reviews[review.case_id] = review
    for case_id, review in latest_reviews.items():
        view = latest.get((case_id, "candidate"))
        if view is None or view["score"] is None or view["incomplete"]:
            continue
        post_candidate_values[case_id] = review.adjudicated_value == "pass"

    def rate(values: Mapping[str, bool | None]) -> float:
        return sum(value is True for value in values.values()) / expected if expected else 0.0

    pre_baseline = rate(baseline_values)
    pre_candidate = rate(candidate_values)
    post_candidate = rate(post_candidate_values)
    model_needs_review = {
        arm: sum(
            bool(latest.get((case.id, arm), {}).get("model_needs_review"))
            for case in cases
        )
        for arm in ("baseline", "candidate")
    }

    # Add stable placeholders for manifest rows that are absent from the
    # frozen case table.  They cannot be won or passed and make the missing
    # denominator visible to both metrics and bootstrap.
    bootstrap_pairs: dict[str, tuple[bool | None, bool | None]] = {
        case_id: (baseline_values.get(case_id), candidate_values.get(case_id))
        for case_id in sorted(set(baseline_values) | set(candidate_values))
    }
    for index in range(max(0, expected - len(bootstrap_pairs))):
        bootstrap_pairs[f"__missing_case_{index}"] = (None, None)
    bootstrap = paired_bootstrap(bootstrap_pairs, run.id)
    interval = bootstrap.interval

    # Cost includes every persisted attempt (retry spend is real), while pass
    # rates and p95 use one latest value per case/arm.
    cost_totals = {"baseline": 0.0, "candidate": 0.0}
    for execution in executions:
        if isinstance(execution.cost, (int, float)) and not isinstance(execution.cost, bool):
            cost_totals[execution.arm] += float(execution.cost)
    baseline_successes = sum(value is True for value in baseline_values.values())
    candidate_successes = sum(value is True for value in candidate_values.values())
    costs = {
        "baseline": cost_per_success(cost_totals["baseline"], baseline_successes),
        "candidate": cost_per_success(cost_totals["candidate"], candidate_successes),
    }
    latencies = {"baseline": [], "candidate": []}
    for (case_id, arm), view in latest.items():
        if isinstance(view["latency_ms"], (int, float)) and not isinstance(view["latency_ms"], bool):
            latencies[arm].append(float(view["latency_ms"]))
    latency_values = {arm: p95(values) for arm, values in latencies.items()}

    case_results: list[dict[str, Any]] = []
    for case in cases:
        baseline = latest.get((case.id, "baseline"))
        candidate = latest.get((case.id, "candidate"))
        b_value = baseline["passed"] if baseline else None
        c_value = candidate["passed"] if candidate else None
        if baseline is None or candidate is None or baseline["score"] is None or candidate["score"] is None:
            outcome = "pending"
        elif b_value is None or c_value is None:
            outcome = "pending"
        elif baseline["model_needs_review"] or candidate["model_needs_review"]:
            outcome = "needs_review"
        elif c_value and not b_value:
            outcome = "win"
        elif b_value and not c_value:
            outcome = "loss"
        else:
            outcome = "tie"
        case_scores = [score for score in scores if score.case_id == case.id]
        case_reviews = [review for review in reviews if review.case_id == case.id]
        case_results.append(
            {
                "case_id": case.id,
                "category": case.category,
                "case_revision": case.revision,
                "revision": case.revision,
                "mandatory": _is_mandatory(case, run),
                "outcome": outcome,
                "baseline_pass": b_value,
                "candidate_pass": c_value,
                "post_adjudication_candidate_pass": post_candidate_values.get(case.id),
                "model_needs_review": {
                    "baseline": bool(baseline and baseline["model_needs_review"]),
                    "candidate": bool(candidate and candidate["model_needs_review"]),
                },
                "baseline": _arm_public(baseline, [score for score in case_scores if score.arm == "baseline"]),
                "candidate": _arm_public(candidate, [score for score in case_scores if score.arm == "candidate"]),
                "scores": [_public_score(score) for score in case_scores],
                "reviews": [_public_review(review) for review in case_reviews],
            }
        )

    public_reviews = [_public_review(review) for review in reviews]
    metrics = {
        "run_id": run.id,
        "state": run.state,
        "non_replayable": bool(run.non_replayable),
        "identifiers_withheld": any(
            execution.identifiers_withheld for execution in executions
        ) or any(
            isinstance(score.evidence, Mapping)
            and score.evidence.get("identifiers_withheld") is True
            for score in scores
        ),
        "completed": completed,
        "expected": expected,
        "pass_rate": {"baseline": pre_baseline, "candidate": pre_candidate},
        "pre_adjudication_pass_rate": {"baseline": pre_baseline, "candidate": pre_candidate},
        "post_adjudication_pass_rate": {"baseline": pre_baseline, "candidate": post_candidate},
        "deterministic_pass_rate": {
            arm: rate(deterministic_values[arm]) for arm in ("baseline", "candidate")
        },
        "model_pass_rate": (
            {arm: rate(model_values[arm]) for arm in ("baseline", "candidate")}
            if model_required
            else {"baseline": None, "candidate": None}
        ),
        "model_needs_review": model_needs_review,
        "model_needs_review_rate": {
            arm: model_needs_review[arm] / expected if expected else 0.0
            for arm in ("baseline", "candidate")
        },
        "adjudication_scope": "candidate_only_baseline_automated",
        "delta_interval_95": [interval[0], interval[1]],
        "bootstrap": {
            "resamples": bootstrap.resamples,
            "seed": str(bootstrap.seed),
            "mean_delta": bootstrap.mean,
        },
        "cost_per_success": costs,
        "p95_latency_ms": latency_values,
        "paired_outcomes": {
            outcome: sum(result["outcome"] == outcome for result in case_results)
            for outcome in ("win", "loss", "tie", "pending", "needs_review")
        },
    }

    if pending:
        public = {
            **metrics,
            "decision": "pending",
            "failed_rules": [],
            "example_case_ids": [],
        }
        return public, case_results, public_reviews

    rules, grader_review, incomplete_nonmandatory, incomplete_mandatory = _aggregate_check_rules(
        run, cases, all_views
    )
    # Detect an absent arm as well as an incomplete persisted attempt.  The
    # aggregate scan only sees rows that exist, so this explicit case/arm
    # check is necessary for partially-created or manually-recovered runs.
    mandatory_incomplete_ids = {
        case.id
        for case in cases
        if _is_mandatory(case, run)
        and (
            any(latest.get((case.id, arm)) is None for arm in ("baseline", "candidate"))
            or any(
                view["incomplete"] and not view.get("provider_review")
                for arm in ("baseline", "candidate")
                for view in all_views.get((case.id, arm), [])
            )
        )
    }
    nonmandatory_incomplete_ids = {
        case.id
        for case in cases
        if not _is_mandatory(case, run)
        and (
            any(latest.get((case.id, arm)) is None for arm in ("baseline", "candidate"))
            or any(
                view["incomplete"] and not view.get("provider_review")
                for arm in ("baseline", "candidate")
                for view in all_views.get((case.id, arm), [])
            )
        )
    }
    incomplete_mandatory = len(mandatory_incomplete_ids)
    incomplete_nonmandatory = len(nonmandatory_incomplete_ids)
    missing_cases = max(0, expected - len(cases))
    missing_mandatory_cases = 0
    mandatory_categories = set((run.gate_policy or {}).get("mandatory_categories", []) or [])
    if missing_cases and (
        not cases
        or any(_is_mandatory(case, run) for case in cases)
        or bool(mandatory_categories)
    ):
        # Without a manifest category for an absent row, a mandatory pin or
        # any mandatory frozen case makes the gap fail closed as mandatory.
        missing_mandatory_cases = missing_cases
    absent_mandatory_categories = sorted(
        mandatory_categories - {case.category for case in cases}
    )
    missing_mandatory_observed = missing_mandatory_cases + len(absent_mandatory_categories)
    missing_nonmandatory = missing_cases - missing_mandatory_cases
    incomplete_nonmandatory += missing_nonmandatory
    if missing_mandatory_observed:
        rules.append(
            _new_failed_rule(
                "missing_mandatory_case",
                threshold=0,
                observed=missing_mandatory_observed,
                denominator=expected,
                slice_name="mandatory",
                arm="both",
                examples=[],
                critical=True,
            )
        )
    if incomplete_mandatory:
        mandatory_examples = sorted(mandatory_incomplete_ids)
        rules.append(
            _new_failed_rule(
                "incomplete_mandatory_eval",
                threshold=0,
                observed=incomplete_mandatory,
                denominator=expected,
                slice_name="mandatory",
                arm="both",
                examples=mandatory_examples,
                critical=True,
            )
        )
    if incomplete_nonmandatory:
        incomplete_examples = sorted(nonmandatory_incomplete_ids)
        rules.append(
            _new_failed_rule(
                "incomplete_evidence",
                threshold=0,
                observed=incomplete_nonmandatory,
                denominator=expected,
                slice_name="all",
                arm="both",
                examples=incomplete_examples,
                critical=False,
            )
        )

    calibration_review, calibration_rule = _calibration_review(
        session, run, required=model_required
    )
    if calibration_rule is not None:
        rules.append(calibration_rule)
    grader_review = grader_review or calibration_review

    tolerance = float((run.gate_policy or {}).get("tolerance_points", 0) or 0)
    bootstrap_ok = tolerance_allows(interval, tolerance)
    if not bootstrap_ok:
        rules.append(
            _new_failed_rule(
                "bootstrap_tolerance",
                threshold=-tolerance / 100.0,
                observed=interval[0],
                denominator=expected,
                slice_name="paired",
                arm="candidate-baseline",
                examples=sorted(
                    result["case_id"]
                    for result in case_results
                    if result["outcome"] == "loss"
                ),
                critical=False,
            )
        )

    if run.non_replayable:
        rules.append(
            _new_failed_rule(
                "retention_evidence_purged",
                threshold=0,
                observed=1,
                denominator=expected,
                slice_name="retention",
                arm="both",
                examples=[],
                critical=True,
            )
        )

    critical_count = sum(1 for rule in rules if rule.get("critical"))
    # Missing/incomplete mandatory rules are critical by construction.  Any
    # critical rule vetoes every aggregate and interval consideration.
    if critical_count:
        decision = "blocked"
    elif grader_review or incomplete_nonmandatory or not bootstrap_ok:
        decision = "needs_review"
    else:
        decision = "allowed"

    rules = [_safe_evidence(rule) for rule in rules]
    examples = sorted(
        {
            case_id
            for rule in rules
            for case_id in rule.get("example_case_ids", [])
        }
    )
    public = {
        **metrics,
        "decision": decision,
        "failed_rules": rules,
        "example_case_ids": examples,
    }
    if finalize:
        existing = session.scalar(
            select(Decision).where(
                Decision.tenant_id == run.tenant_id, Decision.run_id == run.id
            )
        )
        if existing is None:
            session.add(
                Decision(
                    tenant_id=run.tenant_id,
                    run_id=run.id,
                    policy_revision=run.gate_policy_revision,
                    decision=decision,
                    failed_rules=rules,
                    example_case_ids=examples,
                    completed=completed,
                    expected=expected,
                    created_by="system:eval-runner",
                    initiated_by=run.created_by,
                    identifiers_withheld=bool(public.get("identifiers_withheld")),
                )
            )
            session.flush()
    return public, case_results, public_reviews


def _run_for_tenant(session: Session, tenant_id: str, run_id: str) -> EvalRun:
    run = session.scalar(
        select(EvalRun).where(EvalRun.tenant_id == tenant_id, EvalRun.id == run_id)
    )
    if run is None:
        raise APIError(404, "not_found", "Resource not found")
    return run


def get_evaluation_decision(session: Session, tenant_id: str, run_id: str) -> dict[str, Any]:
    run = _run_for_tenant(session, tenant_id, run_id)
    public, _, _ = _build_report(session, run, finalize=False)
    # A finalized Decision is immutable.  Reviews may change the reported
    # post-adjudication rate, but never rewrite the original gate record.
    stored = session.scalar(
        select(Decision).where(
            Decision.tenant_id == tenant_id, Decision.run_id == run_id
        )
    )
    if stored is not None:
        public.update(
            {
                "decision": stored.decision,
                "failed_rules": _safe_evidence(stored.failed_rules),
                "example_case_ids": list(stored.example_case_ids or []),
                "completed": stored.completed,
                "expected": stored.expected,
                "created_by": stored.created_by,
                "initiated_by": stored.initiated_by,
                "identifiers_withheld": bool(
                    stored.identifiers_withheld or public.get("identifiers_withheld")
                ),
            }
        )
    return public


def get_evaluation_detail(session: Session, tenant_id: str, run_id: str) -> dict[str, Any]:
    run = _run_for_tenant(session, tenant_id, run_id)
    public, cases, reviews = _build_report(session, run, finalize=False)
    stored = session.scalar(
        select(Decision).where(
            Decision.tenant_id == tenant_id, Decision.run_id == run_id
        )
    )
    if stored is not None:
        public.update(
            {
                "decision": stored.decision,
                "failed_rules": _safe_evidence(stored.failed_rules),
                "example_case_ids": list(stored.example_case_ids or []),
                "completed": stored.completed,
                "expected": stored.expected,
                "created_by": stored.created_by,
                "initiated_by": stored.initiated_by,
                "identifiers_withheld": bool(
                    stored.identifiers_withheld or public.get("identifiers_withheld")
                ),
            }
        )
    return {
        **public,
        "dataset": {"id": run.dataset_id, "revision": run.dataset_revision},
        "dataset_id": run.dataset_id,
        "dataset_revision": run.dataset_revision,
        "baseline": _public_pin(run.baseline),
        "candidate": _public_pin(run.candidate),
        "rubric_revision": run.rubric_revision,
        "grader_revision": run.grader_revision,
        "gate": _public_gate(run.gate_policy),
        "gate_policy": _public_gate(run.gate_policy),
        "gate_policy_revision": run.gate_policy_revision,
        "app_revision": run.app_revision,
        "created_at": _iso(run.created_at),
        "started_at": _iso(run.started_at),
        "completed_at": _iso(run.completed_at),
        "cases": cases,
        "results": cases,
        "reviews": reviews,
    }


def list_evaluations(session: Session, tenant_id: str) -> dict[str, Any]:
    runs = session.scalars(
        select(EvalRun)
        .where(EvalRun.tenant_id == tenant_id)
        .order_by(EvalRun.created_at.desc(), EvalRun.id)
    ).all()
    evaluations = []
    for run in runs:
        stored = session.scalar(
            select(Decision).where(
                Decision.tenant_id == tenant_id, Decision.run_id == run.id
            )
        )
        evaluations.append(
            {
                "run_id": run.id,
                "state": run.state,
                "non_replayable": bool(run.non_replayable),
                "dataset": {"id": run.dataset_id, "revision": run.dataset_revision},
                "dataset_id": run.dataset_id,
                "dataset_revision": run.dataset_revision,
                "created_at": _iso(run.created_at),
                "decision": stored.decision if stored else ("pending" if run.state in {"queued", "running"} else None),
                "expected_cases": run.expected_cases,
                "completed_cases": run.completed_cases,
            }
        )
    return {"evaluations": evaluations}


# Public functional aliases used by integrators and focused tests.
build_decision = get_evaluation_decision
build_evaluation_report = get_evaluation_detail
execute_evaluation = execute_run
