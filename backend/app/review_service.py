from __future__ import annotations

import math
import re
from datetime import datetime, timezone
from typing import Any, NoReturn
from uuid import uuid4

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from app.errors import APIError
from app.models import CaseVersion, EvalRun, Review, Score

MAX_REASON_LENGTH = 2000
_REVIEW_RULE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_FAILED_STATUSES = frozenset({"fail", "failed", "blocked", "needs_review"})


def _not_found() -> NoReturn:
    raise APIError(404, "not_found", "Resource not found")


def normalize_reason(reason: str) -> str:
    """Return a bounded, nonblank reason without echoing sensitive input in errors."""

    if not isinstance(reason, str):
        raise APIError(422, "invalid_reason", "Review reason must be a string")
    normalized = reason.strip()
    if not normalized:
        raise APIError(422, "invalid_reason", "Review reason must not be blank")
    if len(normalized) > MAX_REASON_LENGTH:
        raise APIError(422, "invalid_reason", "Review reason is too long")
    return normalized


def _get_run(session: Session, tenant_id: str, run_id: str) -> EvalRun:
    run = session.scalar(
        select(EvalRun).where(EvalRun.tenant_id == tenant_id, EvalRun.id == run_id)
    )
    if run is None:
        _not_found()
    return run


def _get_case_version_for_run(
    session: Session, tenant_id: str, run: EvalRun, case_id: str
) -> CaseVersion:
    case_version = session.scalar(
        select(CaseVersion).where(
            CaseVersion.tenant_id == tenant_id,
            CaseVersion.id == case_id,
            CaseVersion.dataset_id == run.dataset_id,
            CaseVersion.dataset_revision == run.dataset_revision,
        )
    )
    if case_version is None:
        _not_found()
    return case_version


def get_run_case_version(
    session: Session, tenant_id: str, run_id: str, case_id: str
) -> CaseVersion:
    """Resolve only the case version pinned by the run's dataset revision."""

    run = _get_run(session, tenant_id, run_id)
    return _get_case_version_for_run(session, tenant_id, run, case_id)


def _require_case(session: Session, tenant_id: str, case_id: str) -> None:
    existing_id = session.scalar(
        select(CaseVersion.id)
        .where(CaseVersion.tenant_id == tenant_id, CaseVersion.id == case_id)
        .limit(1)
    )
    if existing_id is None:
        _not_found()


def append_review(
    session: Session,
    *,
    tenant_id: str,
    reviewer_id: str,
    run_id: str,
    case_id: str,
    adjudicated_value: str,
    reason: str,
) -> Review:
    """Append a candidate adjudication without mutating any automated record."""

    normalized_reason = normalize_reason(reason)
    run = _get_run(session, tenant_id, run_id)
    _get_case_version_for_run(session, tenant_id, run, case_id)

    review = Review(
        tenant_id=tenant_id,
        id=f"review_{uuid4().hex}",
        run_id=run_id,
        case_id=case_id,
        reviewer_id=reviewer_id,
        reason=normalized_reason,
        adjudicated_value=adjudicated_value,
        created_at=datetime.now(timezone.utc),
    )
    session.add(review)
    session.flush()
    return review


def _utc_isoformat(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def serialize_review(review: Review) -> dict[str, Any]:
    """Serialize only review metadata; case and score payloads are never included."""

    return {
        "id": review.id,
        "run_id": review.run_id,
        "case_id": review.case_id,
        "reviewer_id": review.reviewer_id,
        "reason": review.reason,
        "adjudicated_value": review.adjudicated_value,
        "created_at": _utc_isoformat(review.created_at),
        "scope": "candidate",
    }


def _rule_name(value: Any) -> str | None:
    if isinstance(value, dict):
        value = value.get("rule", value.get("name"))
    if isinstance(value, str) and _REVIEW_RULE_ID.fullmatch(value):
        return value
    return None


def _finite_number(value: Any) -> int | float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value):
        return None
    return value


def summarize_deterministic_evidence(evidence: Any) -> dict[str, Any]:
    """Build an allowlisted summary, excluding outputs, inputs, and free text."""

    if not isinstance(evidence, dict):
        return {}

    summary: dict[str, Any] = {}
    for key in ("failed_rules", "passed_rules"):
        value = evidence.get(key)
        if isinstance(value, list):
            names = [_rule_name(item) for item in value]
            summary[key] = list(dict.fromkeys(name for name in names if name is not None))

    rule = _rule_name(evidence.get("rule"))
    if rule is not None:
        summary["rule"] = rule
    if isinstance(evidence.get("passed"), bool):
        summary["passed"] = evidence["passed"]
    for key in ("threshold", "observed", "denominator"):
        number = _finite_number(evidence.get(key))
        if number is not None:
            summary[key] = number

    checks = evidence.get("checks")
    if isinstance(checks, list):
        failed = sum(
            1
            for check in checks
            if isinstance(check, dict)
            and (
                check.get("passed") is False
                or check.get("status") in _FAILED_STATUSES
            )
        )
        summary["check_counts"] = {"total": len(checks), "failed": failed}

    return summary


def _add_queue_context(
    session: Session, tenant_id: str, reviews: list[Review]
) -> list[dict[str, Any]]:
    if not reviews:
        return []

    run_ids = {review.run_id for review in reviews}
    case_ids = {review.case_id for review in reviews}

    categories = session.execute(
        select(EvalRun.id, CaseVersion.id, CaseVersion.category)
        .join(
            CaseVersion,
            and_(
                CaseVersion.tenant_id == EvalRun.tenant_id,
                CaseVersion.dataset_id == EvalRun.dataset_id,
                CaseVersion.dataset_revision == EvalRun.dataset_revision,
            ),
        )
        .where(
            EvalRun.tenant_id == tenant_id,
            EvalRun.id.in_(run_ids),
            CaseVersion.tenant_id == tenant_id,
            CaseVersion.id.in_(case_ids),
        )
    ).all()
    category_by_case = {
        (run_id, case_id): category for run_id, case_id, category in categories
    }

    score_rows = session.execute(
        select(
            Score.run_id,
            Score.case_id,
            Score.case_revision,
            Score.attempt,
            Score.value,
            Score.evidence,
        )
        .where(
            Score.tenant_id == tenant_id,
            Score.run_id.in_(run_ids),
            Score.case_id.in_(case_ids),
            Score.arm == "candidate",
            Score.check_kind == "deterministic",
        )
        .order_by(
            Score.run_id,
            Score.case_id,
            Score.attempt.desc(),
            Score.created_at.desc(),
        )
    ).all()
    score_by_case: dict[tuple[str, str], Any] = {}
    for row in score_rows:
        score_by_case.setdefault((row.run_id, row.case_id), row)

    result: list[dict[str, Any]] = []
    for review in reviews:
        item = serialize_review(review)
        key = (review.run_id, review.case_id)
        item["case_category"] = category_by_case.get(key)
        score = score_by_case.get(key)
        item["automated_score"] = (
            None
            if score is None
            else {
                "value": score.value,
                "case_revision": score.case_revision,
                "attempt": score.attempt,
                "evidence_summary": summarize_deterministic_evidence(score.evidence),
            }
        )
        result.append(item)
    return result


def list_reviews(
    session: Session,
    *,
    tenant_id: str,
    run_id: str | None = None,
    case_id: str | None = None,
) -> list[dict[str, Any]]:
    """List newest reviews first, with safe queue context and tenant-scoped filters."""

    if run_id is not None and case_id is not None:
        get_run_case_version(session, tenant_id, run_id, case_id)
    elif run_id is not None:
        _get_run(session, tenant_id, run_id)
    elif case_id is not None:
        _require_case(session, tenant_id, case_id)

    statement = select(Review).where(Review.tenant_id == tenant_id)
    if run_id is not None:
        statement = statement.where(Review.run_id == run_id)
    if case_id is not None:
        statement = statement.where(Review.case_id == case_id)
    statement = statement.order_by(Review.created_at.desc(), Review.id.desc())
    reviews = list(session.scalars(statement).all())
    return _add_queue_context(session, tenant_id, reviews)


def latest_candidate_adjudications(
    session: Session, tenant_id: str, run_id: str
) -> dict[str, Review]:
    """Return the latest appended candidate review per case for derived reporting."""

    statement = (
        select(Review)
        .where(Review.tenant_id == tenant_id, Review.run_id == run_id)
        .order_by(Review.created_at.desc(), Review.id.desc())
    )
    latest: dict[str, Review] = {}
    for review in session.scalars(statement).all():
        latest.setdefault(review.case_id, review)
    return latest
