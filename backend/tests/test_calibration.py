from __future__ import annotations

import hashlib
from unittest.mock import Mock

import pytest
from sqlalchemy.orm import Session

from app.calibration_service import (
    calibration_to_dict,
    compute_calibration_metrics,
    latest_calibration,
    split_examples,
)
from app.models import Calibration


def _examples() -> list[dict[str, str]]:
    examples = []
    for index in range(100):
        expected = "fail" if index % 3 == 0 else "pass"
        predicted = expected
        if index % 10 == 0:
            predicted = "fail" if expected == "pass" else "pass"
        examples.append(
            {
                "id": f"example-{index:03d}",
                "category": "even" if index % 2 == 0 else "odd",
                "expected": expected,
                "predicted": predicted,
            }
        )
    return examples


def _flip(example: dict[str, str]) -> dict[str, str]:
    changed = dict(example)
    changed["predicted"] = (
        "fail" if example["expected"] == "pass" else "pass"
    )
    return changed


def _historical_calibration() -> Calibration:
    return Calibration(
        tenant_id="tenant-a",
        id="calibration-historical",
        grader_revision="grader-v3",
        rubric_revision=7,
        baseline_prompt_revision="prompt-baseline-1",
        candidate_prompt_revision="prompt-candidate-1",
        sample_size=100,
        held_out_agreement=0.95,
        metrics={"automated_quality_approval": True, "held_out_agreement": 0.95},
        created_by="historical-reviewer",
    )


def _pins() -> dict[str, object]:
    return {
        "tenant_id": "tenant-a",
        "grader_revision": "grader-v3",
        "rubric_revision": 7,
        "baseline_prompt_revision": "prompt-baseline-1",
        "candidate_prompt_revision": "prompt-candidate-1",
    }


def test_split_is_exact_order_independent_and_disjoint_at_hash_boundary() -> None:
    examples = _examples()
    calibration, held_out = split_examples("tenant-a", examples)
    repeated_calibration, repeated_held_out = split_examples(
        "tenant-a", list(reversed(examples))
    )

    assert len(calibration) == 80
    assert len(held_out) == 20
    calibration_ids = {example["id"] for example in calibration}
    held_out_ids = {example["id"] for example in held_out}
    assert calibration_ids.isdisjoint(held_out_ids)
    assert calibration_ids | held_out_ids == {
        example["id"] for example in examples
    }
    assert [example["id"] for example in calibration] == [
        example["id"] for example in repeated_calibration
    ]
    assert [example["id"] for example in held_out] == [
        example["id"] for example in repeated_held_out
    ]

    ranked_ids = [
        example["id"]
        for example in sorted(
            examples,
            key=lambda example: (
                hashlib.sha256(
                    f"tenant-a\0{example['id']}".encode()
                ).hexdigest(),
                example["id"],
            ),
        )
    ]
    assert [example["id"] for example in calibration] == ranked_ids[:80]
    assert [example["id"] for example in held_out] == ranked_ids[80:]


@pytest.mark.parametrize("size", [0, 99, 101])
def test_exactly_100_examples_are_required(size: int) -> None:
    examples = (_examples() * 2)[:size]
    with pytest.raises(ValueError, match="Exactly 100"):
        compute_calibration_metrics("tenant-a", examples)


def test_duplicate_example_ids_are_rejected() -> None:
    examples = _examples()
    examples[-1]["id"] = examples[0]["id"]
    with pytest.raises(ValueError, match="unique"):
        compute_calibration_metrics("tenant-a", examples)


def test_agreement_confusion_matrix_and_per_category_math() -> None:
    examples = _examples()
    metrics = compute_calibration_metrics("tenant-a", examples)

    assert metrics["overall_agreement"] == 0.90
    assert metrics["overall_count"] == 100
    assert metrics["calibration_count"] == 80
    assert metrics["held_out_count"] == 20
    assert metrics["confusion_matrix"] == {
        "expected_pass": {"predicted_pass": 60, "predicted_fail": 6},
        "expected_fail": {"predicted_pass": 4, "predicted_fail": 30},
    }
    assert metrics["per_category"] == {
        "even": {"agreement": 0.80, "agreements": 40, "count": 50},
        "odd": {"agreement": 1.0, "agreements": 50, "count": 50},
    }

    by_id = {example["id"]: example for example in examples}
    for split_name, expected_count in (("calibration", 80), ("held_out", 20)):
        ids = metrics["split_ids"][split_name]
        assert len(ids) == expected_count
        expected_agreement = sum(
            by_id[example_id]["expected"]
            == by_id[example_id]["predicted"]
            for example_id in ids
        ) / expected_count
        assert metrics[f"{split_name}_agreement"] == expected_agreement


def test_held_out_agreement_math_and_inclusive_threshold() -> None:
    original = _examples()
    for example in original:
        example["predicted"] = example["expected"]
    _, held_out = split_examples("tenant-a", original)
    held_out_ids = [example["id"] for example in held_out]

    degraded = [
        _flip(example) if example["id"] in held_out_ids[:4] else dict(example)
        for example in original
    ]
    degraded_metrics = compute_calibration_metrics("tenant-a", degraded)
    assert degraded_metrics["held_out_agreement"] == 0.80
    assert degraded_metrics["automated_quality_approval"] is False

    at_threshold = [
        _flip(example) if example["id"] in held_out_ids[:3] else dict(example)
        for example in original
    ]
    threshold_metrics = compute_calibration_metrics("tenant-a", at_threshold)
    assert threshold_metrics["held_out_agreement"] == 0.85
    assert threshold_metrics["automated_quality_approval"] is True


def test_missing_latest_calibration_returns_none() -> None:
    session = Mock(spec=Session)
    session.scalar.return_value = None

    assert latest_calibration(session, **_pins()) is None


def test_historical_high_agreement_report_is_disabled_without_rewriting_metrics() -> None:
    raw_metrics = {
        "automated_quality_approval": True,
        "held_out_agreement": 1.0,
        "split_ids": {"calibration": ["old-1"], "held_out": ["old-2"]},
    }
    calibration = Calibration(
        tenant_id="tenant-a",
        id="calibration-historical-high",
        grader_revision="grader-v3",
        rubric_revision=7,
        baseline_prompt_revision="prompt-baseline-1",
        candidate_prompt_revision="prompt-candidate-1",
        sample_size=100,
        held_out_agreement=1.0,
        metrics=raw_metrics,
        created_by="historical-reviewer",
    )

    body = calibration_to_dict(calibration)

    assert body["automated_quality_approval"] is False
    assert body["approval_reason"] == "calibration_evidence_required"
    assert body["metrics"] is raw_metrics
    assert body["metrics"]["automated_quality_approval"] is True

    calibration.metrics = {}
    calibration.held_out_agreement = 0.2
    assert calibration_to_dict(calibration)["automated_quality_approval"] is False
    assert calibration_to_dict(calibration)["approval_reason"] == (
        "calibration_evidence_required"
    )


def test_prompt_pair_and_all_other_pins_are_exactly_matched() -> None:
    session = Mock(spec=Session)
    calibration = _historical_calibration()
    session.scalar.return_value = calibration
    pins = _pins()

    assert latest_calibration(session, **pins) is calibration
    body = calibration_to_dict(calibration)
    assert body["baseline_prompt_revision"] == "prompt-baseline-1"
    assert body["candidate_prompt_revision"] == "prompt-candidate-1"

    for override in (
        {"grader_revision": "grader-v4"},
        {"rubric_revision": 8},
        {"baseline_prompt_revision": "prompt-baseline-2"},
        {"candidate_prompt_revision": "prompt-candidate-2"},
    ):
        assert latest_calibration(session, **{**pins, **override}) is None


def test_latest_calibration_rejects_a_cross_tenant_row() -> None:
    session = Mock(spec=Session)
    calibration = _historical_calibration()
    calibration.tenant_id = "tenant-b"
    session.scalar.return_value = calibration

    assert latest_calibration(session, **_pins()) is None
