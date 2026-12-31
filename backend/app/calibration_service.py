from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Calibration

CALIBRATION_SAMPLE_SIZE = 100
CALIBRATION_SPLIT_SIZE = 80
HELD_OUT_SAMPLE_SIZE = CALIBRATION_SAMPLE_SIZE - CALIBRATION_SPLIT_SIZE
AUTOMATED_QUALITY_THRESHOLD = 0.85

Example = Mapping[str, Any]


def _valid_prompt_revision(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _validate_examples(examples: Sequence[Example]) -> None:
    if len(examples) != CALIBRATION_SAMPLE_SIZE:
        raise ValueError("Exactly 100 calibration examples are required")

    seen_ids: set[str] = set()
    for example in examples:
        if not isinstance(example, Mapping):
            raise ValueError("Each calibration example must be an object")
        example_id = example.get("id")
        category = example.get("category")
        if not isinstance(example_id, str) or not example_id.strip():
            raise ValueError("Calibration example IDs must be non-empty strings")
        if example_id in seen_ids:
            raise ValueError("Calibration example IDs must be unique")
        seen_ids.add(example_id)
        if not isinstance(category, str) or not category.strip():
            raise ValueError("Calibration example categories must be non-empty strings")
        if example.get("expected") not in ("pass", "fail"):
            raise ValueError("Calibration expected values must be pass or fail")
        if example.get("predicted") not in ("pass", "fail"):
            raise ValueError("Calibration predicted values must be pass or fail")


def _split_rank(tenant_id: str, example_id: str) -> tuple[str, str]:
    digest = hashlib.sha256(f"{tenant_id}\0{example_id}".encode()).hexdigest()
    return digest, example_id


def split_examples(
    tenant_id: str, examples: Sequence[Example]
) -> tuple[list[Example], list[Example]]:
    """Return exactly 80 calibration and 20 held-out examples.

    The split boundary is the ascending SHA-256 hex digest of
    ``tenant_id + NUL + example_id`` (with example ID as a tie breaker): ranks
    0 through 79 are calibration and ranks 80 through 99 are held-out. Sorting
    by the complete digest, rather than applying a hash threshold, guarantees
    the required 80/20 sizes and makes the split independent of input order.
    """

    if not isinstance(tenant_id, str) or not tenant_id:
        raise ValueError("A server-resolved tenant ID is required")
    _validate_examples(examples)
    ranked = sorted(
        examples, key=lambda example: _split_rank(tenant_id, example["id"])
    )
    return ranked[:CALIBRATION_SPLIT_SIZE], ranked[CALIBRATION_SPLIT_SIZE:]


def _agreement(examples: Sequence[Example]) -> tuple[int, float]:
    agreements = sum(
        example["expected"] == example["predicted"] for example in examples
    )
    return agreements, agreements / len(examples)


def _confusion_matrix(examples: Sequence[Example]) -> dict[str, dict[str, int]]:
    """Index the 2x2 matrix by expected outcome, then predicted outcome."""

    matrix = {
        "expected_pass": {"predicted_pass": 0, "predicted_fail": 0},
        "expected_fail": {"predicted_pass": 0, "predicted_fail": 0},
    }
    for example in examples:
        expected = example["expected"]
        predicted = example["predicted"]
        matrix[f"expected_{expected}"][f"predicted_{predicted}"] += 1
    return matrix


def compute_calibration_metrics(
    tenant_id: str, examples: Sequence[Example]
) -> dict[str, Any]:
    """Compute auditable agreement metrics for one pinned calibration set."""

    calibration, held_out = split_examples(tenant_id, examples)
    _, overall_agreement = _agreement(examples)
    _, calibration_agreement = _agreement(calibration)
    _, held_out_agreement = _agreement(held_out)

    categories: dict[str, list[Example]] = {}
    for example in examples:
        categories.setdefault(example["category"], []).append(example)
    per_category: dict[str, dict[str, Any]] = {}
    for category in sorted(categories):
        category_examples = categories[category]
        agreements, agreement = _agreement(category_examples)
        per_category[category] = {
            "agreement": agreement,
            "agreements": agreements,
            "count": len(category_examples),
        }

    return {
        "overall_agreement": overall_agreement,
        "calibration_agreement": calibration_agreement,
        "held_out_agreement": held_out_agreement,
        "overall_count": len(examples),
        "calibration_count": len(calibration),
        "held_out_count": len(held_out),
        "confusion_matrix": _confusion_matrix(examples),
        "per_category": per_category,
        "split_ids": {
            "calibration": [example["id"] for example in calibration],
            "held_out": [example["id"] for example in held_out],
        },
        "automated_quality_approval": (
            held_out_agreement >= AUTOMATED_QUALITY_THRESHOLD
        ),
    }


def latest_calibration(
    session: Session,
    *,
    tenant_id: str,
    grader_revision: str,
    rubric_revision: int,
    baseline_prompt_revision: str | None,
    candidate_prompt_revision: str | None,
) -> Calibration | None:
    """Return the latest result for the exact grader/rubric/prompt pins."""

    if not _valid_prompt_revision(baseline_prompt_revision) or not _valid_prompt_revision(
        candidate_prompt_revision
    ):
        return None
    statement = (
        select(Calibration)
        .where(
            Calibration.tenant_id == tenant_id,
            Calibration.grader_revision == grader_revision,
            Calibration.rubric_revision == rubric_revision,
            Calibration.baseline_prompt_revision == baseline_prompt_revision,
            Calibration.candidate_prompt_revision == candidate_prompt_revision,
        )
        .order_by(Calibration.created_at.desc(), Calibration.id.desc())
        .limit(1)
    )
    calibration = session.scalar(statement)
    if (
        calibration is None
        or calibration.tenant_id != tenant_id
        or calibration.grader_revision != grader_revision
        or calibration.rubric_revision != rubric_revision
        or calibration.baseline_prompt_revision != baseline_prompt_revision
        or calibration.candidate_prompt_revision != candidate_prompt_revision
    ):
        return None
    return calibration


def calibration_to_dict(calibration: Calibration) -> dict[str, Any]:
    created_at = calibration.created_at
    if isinstance(created_at, datetime):
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=UTC)
        created_at_value: str | None = (
            created_at.astimezone(UTC).isoformat().replace("+00:00", "Z")
        )
    else:
        created_at_value = None
    return {
        "id": calibration.id,
        "grader_revision": calibration.grader_revision,
        "rubric_revision": calibration.rubric_revision,
        "baseline_prompt_revision": calibration.baseline_prompt_revision,
        "candidate_prompt_revision": calibration.candidate_prompt_revision,
        "sample_size": calibration.sample_size,
        "held_out_agreement": calibration.held_out_agreement,
        "metrics": calibration.metrics,
        "automated_quality_approval": False,
        "approval_reason": "calibration_evidence_required",
        "created_by": calibration.created_by,
        "created_at": created_at_value,
    }
