from __future__ import annotations

import pytest

from app.statistics import (
    cost_per_success,
    gate_decision,
    naive_average_difference,
    paired_bootstrap,
    paired_case_results,
    pass_rate,
    p95,
    tolerance_allows,
)


def test_p95_uses_ceiling_ordered_definition():
    assert p95(list(range(1, 21))) == 19
    assert p95([10, 1, 5]) == 10
    assert p95([]) is None


def test_pass_rate_denominator_and_cost_per_success_include_missing_cases():
    assert pass_rate({"a": True, "b": False}, expected=4) == 0.25
    assert cost_per_success(1.0, 4) == 0.25
    assert cost_per_success([0.1, 0.2], 1) == pytest.approx(0.3)
    assert cost_per_success(1.0, 0) is None


def test_paired_results_and_attempt_clusters_are_deterministic():
    baseline = {
        "a": [{"attempt": 1, "passed": True}, {"attempt": 2, "passed": False}],
        "b": True,
        "c": False,
    }
    candidate = {
        "a": [{"attempt": 1, "passed": False}, {"attempt": 2, "passed": True}],
        "b": False,
        "c": False,
    }
    results = paired_case_results(baseline, candidate)
    assert [result["outcome"] for result in results] == ["win", "loss", "tie"]
    first = paired_bootstrap(baseline, "run-1", candidate, resamples=2000)
    second = paired_bootstrap(baseline, "run-1", candidate, resamples=2000)
    assert first == second
    assert first.resamples == 2000
    assert first.mean == 0.0
    assert first.interval == second.interval


def test_positive_average_with_inconclusive_interval_does_not_pass_tolerance():
    # The naive +3pt difference looks favorable, but the required lower bound
    # is -2pt and the actual interval starts at -4pt.
    assert naive_average_difference([True] * 97 + [False] * 3, [True] * 100) == pytest.approx(0.03)
    interval = (-0.04, 0.09)
    assert not tolerance_allows(interval, 2)
    assert gate_decision(interval=interval, tolerance_points=2) == "needs_review"


def test_naive_average_never_overrides_a_critical_veto():
    assert naive_average_difference([False] * 100, [True] * 100) == 1.0
    assert gate_decision(
        critical_violations=1,
        interval=(0.5, 1.0),
        tolerance_points=2,
    ) == "blocked"
    assert gate_decision(interval=(0.0, 0.01), tolerance_points=2) == "allowed"
