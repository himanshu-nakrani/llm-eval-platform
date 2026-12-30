"""Pure paired-evaluation statistics.

All case-level calculations use one value per case, while the bootstrap
resamples case IDs (clusters), never individual attempts.  The implementation
uses only the standard library so seeded results are reproducible across
workers and Python processes.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
import hashlib
import math
import random
from typing import Any


@dataclass(frozen=True, slots=True)
class BootstrapResult:
    """A percentile interval plus its reproducibility metadata.

    It supports both tuple unpacking (``low, high = result``) and string key
    access (``result["interval"]``), which keeps the small pure API convenient
    for routes and tests without serialising any raw case data.
    """

    low: float
    high: float
    mean: float
    resamples: int
    seed: int

    @property
    def interval(self) -> tuple[float, float]:
        return (self.low, self.high)

    def __iter__(self):
        yield self.low
        yield self.high

    def __getitem__(self, key: str | int) -> Any:
        values = {
            "low": self.low,
            "high": self.high,
            "interval": self.interval,
            "mean": self.mean,
            "resamples": self.resamples,
            "seed": self.seed,
        }
        if isinstance(key, int):
            return (self.low, self.high)[key]
        return values[key]

    def get(self, key: str, default: Any = None) -> Any:
        try:
            return self[key]
        except KeyError:
            return default

    def as_dict(self) -> dict[str, Any]:
        return {
            "low": self.low,
            "high": self.high,
            "interval": self.interval,
            "mean": self.mean,
            "resamples": self.resamples,
            "seed": self.seed,
        }


def _value(value: Any, key: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        return value.get(key, default)
    return getattr(value, key, default)


def _passed(value: Any) -> bool | None:
    """Extract a case/arm pass value, returning None for missing evidence."""

    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return bool(value)
    if isinstance(value, Mapping) or hasattr(value, "passed") or hasattr(value, "value"):
        if "attempts" in (value if isinstance(value, Mapping) else {}):
            return _coalesce_attempts(value["attempts"])
        for key in ("passed", "pass", "value"):
            candidate = _value(value, key, None)
            if candidate is not None:
                if isinstance(candidate, str):
                    if candidate.lower() in {"pass", "passed", "true", "win"}:
                        return True
                    if candidate.lower() in {"fail", "failed", "false", "loss"}:
                        return False
                    return None
                return bool(candidate)
        if _value(value, "state", None) in {"queued", "running"}:
            return None
        return None
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return _coalesce_attempts(value)
    return None


def _coalesce_attempts(attempts: Any) -> bool | None:
    """Coalesce attempts to one conservative case value.

    The highest attempt is the effective attempt for pass-rate reporting;
    every attempt remains available to critical-violation scans.  This avoids
    counting retries as extra denominator entries while ensuring a later
    failed attempt cannot be hidden by an earlier pass.
    """

    if isinstance(attempts, Mapping):
        ordered = [attempts[key] for key in sorted(attempts, key=lambda item: str(item))]
    elif isinstance(attempts, Sequence) and not isinstance(attempts, (str, bytes, bytearray)):
        ordered = list(attempts)
    else:
        return _passed(attempts)
    if not ordered:
        return None
    # If attempt numbers are present, use the greatest one; otherwise list
    # order is the submission order.
    numbered = [
        (int(_value(item, "attempt", index)), index, item)
        for index, item in enumerate(ordered)
        if _value(item, "attempt", None) is not None
    ]
    if numbered:
        selected = max(numbered, key=lambda item: (item[0], item[1]))[2]
    else:
        selected = ordered[-1]
    return _passed(selected)


def p95(values: Iterable[float]) -> float | None:
    """Return the ceil(.95*n)-th ordered value, or None for no values."""

    ordered = sorted(float(value) for value in values)
    if not ordered:
        return None
    index = max(0, math.ceil(0.95 * len(ordered)) - 1)
    return ordered[index]


def percentile_nearest_rank(values: Sequence[float], percentile: float) -> float:
    if not values:
        raise ValueError("percentile requires at least one value")
    if not 0 <= percentile <= 1:
        raise ValueError("percentile must be between zero and one")
    ordered = sorted(float(value) for value in values)
    index = max(0, math.ceil(percentile * len(ordered)) - 1)
    return ordered[index]


def pass_rate(values: Iterable[Any] | Mapping[Any, Any], expected: int | None = None) -> float:
    """Pass rate over all expected cases, with missing values counting false."""

    if isinstance(values, Mapping):
        materialized = list(values.values())
    else:
        materialized = list(values)
    denominator = len(materialized) if expected is None else int(expected)
    if denominator <= 0:
        return 0.0
    passes = sum(1 for value in materialized if _passed(value) is True)
    return passes / denominator


def cost_per_success(costs: Any, successes: Any = None) -> float | None:
    """Compute total cost divided by successful cases.

    Accepted forms are ``cost_per_success(total_cost, success_count)`` and
    ``cost_per_success(records)`` where each record has ``cost`` and a pass
    value.  None is returned for zero successes rather than emitting infinity.
    """

    if isinstance(costs, (int, float)) and not isinstance(costs, bool):
        total = float(costs)
        if successes is None:
            count = 0.0
        elif isinstance(successes, (int, float)) and not isinstance(successes, bool):
            count = float(successes)
        else:
            count = float(sum(1 for value in successes if _passed(value) is True))
    else:
        records = list(costs)
        total = 0.0
        count = 0.0
        for record in records:
            if isinstance(record, Mapping) or hasattr(record, "cost"):
                cost = _value(record, "cost", 0)
                if isinstance(cost, (int, float)) and not isinstance(cost, bool):
                    total += float(cost)
                if successes is None and _passed(record) is True:
                    count += 1
            else:
                if isinstance(record, (int, float)) and not isinstance(record, bool):
                    total += float(record)
        if successes is not None and not isinstance(costs, (int, float)):
            if isinstance(successes, (int, float)) and not isinstance(successes, bool):
                count = float(successes)
            else:
                count = float(sum(1 for value in successes if _passed(value) is True))
    return total / count if count > 0 else None


def _normalise_pairs(
    pairs: Mapping[Any, Any] | Iterable[Any],
    candidate: Any = None,
    case_ids: Iterable[Any] | None = None,
) -> list[tuple[str, bool | None, bool | None]]:
    """Normalise several convenient pure-API input shapes to case triples."""

    if candidate is not None:
        baseline_map = pairs if isinstance(pairs, Mapping) else {}
        candidate_map = candidate if isinstance(candidate, Mapping) else {}
        ids = list(case_ids) if case_ids is not None else sorted(
            set(baseline_map) | set(candidate_map), key=str
        )
        return [(str(case_id), _passed(baseline_map.get(case_id)), _passed(candidate_map.get(case_id))) for case_id in ids]

    if isinstance(pairs, Mapping):
        # Mapping case_id -> (baseline, candidate), or case_id -> record with
        # baseline/candidate fields.
        ids = list(case_ids) if case_ids is not None else list(pairs)
        result = []
        for case_id in ids:
            value = pairs.get(case_id)
            if isinstance(value, Mapping) and ("baseline" in value or "candidate" in value):
                baseline = value.get("baseline")
                candidate_value = value.get("candidate")
            elif isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)) and len(value) == 2:
                baseline, candidate_value = value
            else:
                baseline, candidate_value = None, None
            result.append((str(case_id), _passed(baseline), _passed(candidate_value)))
        return result

    result = []
    for index, value in enumerate(pairs):
        if isinstance(value, Mapping):
            case_id = str(value.get("case_id", value.get("id", index)))
            baseline = value.get("baseline", value.get("baseline_pass"))
            candidate_value = value.get("candidate", value.get("candidate_pass"))
        elif isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
            if len(value) == 3:
                case_id, baseline, candidate_value = value
                case_id = str(case_id)
            elif len(value) == 2:
                case_id = str(index)
                baseline, candidate_value = value
            else:
                continue
        else:
            continue
        result.append((case_id, _passed(baseline), _passed(candidate_value)))
    return result


def paired_case_results(
    pairs: Mapping[Any, Any] | Iterable[Any],
    candidate: Any = None,
    *,
    case_ids: Iterable[Any] | None = None,
) -> list[dict[str, Any]]:
    """Return one win/loss/tie/pending result per submitted case."""

    results = []
    for case_id, baseline, candidate_value in _normalise_pairs(pairs, candidate, case_ids):
        if baseline is None or candidate_value is None:
            outcome = "pending"
        elif candidate_value and not baseline:
            outcome = "win"
        elif baseline and not candidate_value:
            outcome = "loss"
        else:
            outcome = "tie"
        results.append(
            {
                "case_id": case_id,
                "outcome": outcome,
                "baseline_pass": baseline,
                "candidate_pass": candidate_value,
            }
        )
    return results


def paired_outcomes(
    pairs: Mapping[Any, Any] | Iterable[Any],
    candidate: Any = None,
    *,
    case_ids: Iterable[Any] | None = None,
) -> dict[str, str]:
    return {
        result["case_id"]: result["outcome"]
        for result in paired_case_results(pairs, candidate, case_ids=case_ids)
    }


def seed_for_run(run_id: str) -> int:
    """Derive a stable 64-bit seed from the run ID, not Python's hash()."""

    return int.from_bytes(hashlib.sha256(str(run_id).encode("utf-8")).digest()[:8], "big")


def paired_bootstrap(
    pairs: Mapping[Any, Any] | Iterable[Any],
    run_id: str = "run",
    candidate: Any = None,
    *,
    case_ids: Iterable[Any] | None = None,
    resamples: int = 2000,
    seed: int | None = None,
) -> BootstrapResult:
    """Cluster-bootstrap the candidate-minus-baseline pass-rate difference.

    Each pair is one case.  If callers supply attempt lists as arm values,
    ``_passed`` coalesces them before resampling, so all attempts necessarily
    stay in the same cluster.  Missing pairs contribute zero difference; the
    caller separately marks incomplete evidence for gate purposes.
    """

    if resamples <= 0:
        raise ValueError("resamples must be positive")
    normalised = _normalise_pairs(pairs, candidate, case_ids)
    n = len(normalised)
    if n == 0:
        return BootstrapResult(
            0.0,
            0.0,
            0.0,
            resamples,
            seed_for_run(run_id) if seed is None else int(seed),
        )
    differences = [
        (1.0 if candidate_value is True else 0.0)
        - (1.0 if baseline is True else 0.0)
        for _, baseline, candidate_value in normalised
    ]
    mean = sum(differences) / n
    actual_seed = seed_for_run(run_id) if seed is None else int(seed)
    rng = random.Random(actual_seed)
    estimates = []
    for _ in range(resamples):
        # Indexes, rather than attempt rows, are sampled: this is the cluster
        # bootstrap required by the evaluation contract.
        sample = [differences[rng.randrange(n)] for _ in range(n)]
        estimates.append(sum(sample) / n)
    low = percentile_nearest_rank(estimates, 0.025)
    high = percentile_nearest_rank(estimates, 0.975)
    return BootstrapResult(low, high, mean, resamples, actual_seed)


def bootstrap_interval(
    pairs: Mapping[Any, Any] | Iterable[Any],
    run_id: str = "run",
    candidate: Any = None,
    **kwargs: Any,
) -> tuple[float, float]:
    return paired_bootstrap(pairs, run_id, candidate, **kwargs).interval


def cluster_bootstrap(
    case_ids: Iterable[Any],
    baseline: Mapping[Any, Any],
    candidate: Mapping[Any, Any],
    run_id: str,
    **kwargs: Any,
) -> BootstrapResult:
    """Explicit case-ID/arm-mapping form of :func:`paired_bootstrap`."""

    ids = list(case_ids)
    return paired_bootstrap(baseline, run_id, candidate, case_ids=ids, **kwargs)


def naive_average_difference(baseline: Iterable[Any], candidate: Iterable[Any]) -> float:
    """The unreadable-but-useful comparison baseline; never a gate by itself."""

    baseline_values = list(baseline)
    candidate_values = list(candidate)
    denominator = max(len(baseline_values), len(candidate_values))
    if denominator == 0:
        return 0.0
    baseline_rate = sum(_passed(value) is True for value in baseline_values) / denominator
    candidate_rate = sum(_passed(value) is True for value in candidate_values) / denominator
    return candidate_rate - baseline_rate


def tolerance_allows(interval: Sequence[float] | BootstrapResult | None, tolerance_points: float) -> bool:
    """Whether a 95% interval meets the non-inferiority tolerance."""

    if interval is None:
        return False
    low = interval.low if isinstance(interval, BootstrapResult) else interval[0]
    return float(low) >= -float(tolerance_points) / 100.0


def gate_decision(
    *,
    critical_violations: int = 0,
    missing_mandatory: int = 0,
    incomplete_mandatory: int = 0,
    incomplete_evidence: int = 0,
    grader_needs_review: bool = False,
    interval: Sequence[float] | BootstrapResult | None = None,
    tolerance_points: float = 0,
) -> str:
    """Apply veto/review precedence; aggregate gain is intentionally absent."""

    if critical_violations or missing_mandatory or incomplete_mandatory:
        return "blocked"
    if incomplete_evidence or grader_needs_review or not tolerance_allows(interval, tolerance_points):
        return "needs_review"
    return "allowed"


# Readable aliases for external callers.
paired_results = paired_case_results
bootstrap = paired_bootstrap
latency_p95 = p95
