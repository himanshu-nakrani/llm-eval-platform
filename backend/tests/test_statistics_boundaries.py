from __future__ import annotations

import pytest

from app.statistics import (
    cost_per_success,
    p95,
    pass_rate,
    percentile_nearest_rank,
)


def test_percentile_boundaries_use_nearest_rank() -> None:
    # Arrange valid empty, singleton, and exact-rank inputs.
    values = [3.0, 1.0, 2.0]

    # Act / assert: empty has no p95; rank zero and one select the endpoints.
    assert p95([]) is None
    assert p95([4.0]) == 4.0
    assert p95(range(1, 22)) == 20.0
    assert percentile_nearest_rank(values, 0.0) == 1.0
    assert percentile_nearest_rank(values, 1.0) == 3.0


def test_pass_rate_counts_missing_expected_cases_as_failures() -> None:
    # Arrange two submitted outcomes against four expected cases.
    values = {"a": True, "b": None}

    # Act / assert: the two unsubmitted cases remain in the denominator.
    assert pass_rate(values, expected=4) == 0.25
    assert pass_rate([], expected=2) == 0.0
    assert pass_rate([False, None]) == 0.0


def test_cost_per_success_handles_zero_cost_and_zero_successes() -> None:
    # Act / assert: zero cost is valid, while no successes has no quotient.
    assert cost_per_success(0.0, 2) == 0.0
    assert cost_per_success(1.0, 0) is None
    assert cost_per_success([]) is None


@pytest.mark.xfail(
    strict=True,
    reason="TESTGEN-STAT-001: expected must not undercount submitted cases or allow a rate above one",
)
def test_pass_rate_never_undercounts_submitted_cases() -> None:
    # Arrange one pass and one failure against an inconsistent expected counter.
    values = [True, False]

    # Act / assert: both submitted cases contribute to the denominator.
    assert pass_rate(values, expected=1) == 0.5


@pytest.mark.xfail(
    strict=True,
    reason="TESTGEN-STAT-002: NaN is invalid/missing evidence and must never count as a pass",
)
def test_pass_rate_does_not_count_nan_as_success() -> None:
    # Arrange one nonfinite outcome with one expected case.
    values = [float("nan")]

    # Act / assert: invalid evidence contributes no pass.
    assert pass_rate(values, expected=1) == 0.0


@pytest.mark.xfail(
    strict=True,
    reason="TESTGEN-STAT-003: nonfinite latency must be rejected rather than silently ordered",
)
def test_p95_rejects_nonfinite_latency() -> None:
    # Arrange a nonfinite measurement among finite measurements.
    values = [1.0, float("nan"), 3.0]

    # Act / assert: the pure scalar API has no metadata channel, so reject it.
    with pytest.raises(ValueError):
        p95(values)


@pytest.mark.xfail(
    strict=True,
    reason="TESTGEN-STAT-004: nonfinite cost must not propagate into a success metric",
)
def test_cost_per_success_rejects_nonfinite_cost() -> None:
    # Arrange an invalid total cost with one successful case.
    cost = float("nan")

    # Act / assert: invalid cost has no valid-looking success quotient.
    assert cost_per_success(cost, 1) is None
