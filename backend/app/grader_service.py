from __future__ import annotations

import hashlib
import math
import os
import random
from collections.abc import Mapping
from typing import Any

import httpx

DEFAULT_GRADER_TIMEOUT_SECONDS = 10.0

ArmResult = dict[str, Any]
GradePairResult = dict[str, ArmResult]


def _review_result(reason: str) -> ArmResult:
    return {
        "value": None,
        "status": "needs_review",
        "evidence": {"reason": reason},
    }


def _pair_review_result(reason: str) -> GradePairResult:
    return {
        "baseline": _review_result(reason),
        "candidate": _review_result(reason),
    }


def _blinded_arm_order(tenant_id: str, run_id: str, case_id: str) -> dict[str, str]:
    seed_material = f"{tenant_id}\0{run_id}\0{case_id}".encode()
    seed = int.from_bytes(hashlib.sha256(seed_material).digest(), "big")
    arms = ["baseline", "candidate"]
    random.Random(seed).shuffle(arms)
    return {"A": arms[0], "B": arms[1]}


def _timeout_seconds(timeout: float | None) -> float:
    if timeout is not None:
        resolved = float(timeout)
    else:
        resolved = float(
            os.environ.get(
                "LLM_GATEWAY_TIMEOUT_SECONDS",
                DEFAULT_GRADER_TIMEOUT_SECONDS,
            )
        )
    if not math.isfinite(resolved) or resolved <= 0:
        raise ValueError("Grader timeout must be positive and finite")
    return resolved


def _score_container(payload: Any) -> Mapping[str, Any] | None:
    if not isinstance(payload, Mapping):
        return None
    scores = payload.get("scores", payload.get("results"))
    if scores is None and "A" in payload and "B" in payload:
        scores = payload
    if not isinstance(scores, Mapping):
        return None
    return scores


def _evidence_span_ids(score: Mapping[str, Any]) -> list[str] | None:
    evidence = score.get("evidence")
    raw_ids: Any = None
    if isinstance(evidence, Mapping):
        raw_ids = evidence.get(
            "span_ids", evidence.get("evidence_span_ids")
        )
    elif isinstance(evidence, list):
        raw_ids = []
        for item in evidence:
            if isinstance(item, str):
                raw_ids.append(item)
            elif isinstance(item, Mapping) and isinstance(
                item.get("span_id"), str
            ):
                raw_ids.append(item["span_id"])
            else:
                return None
    elif evidence is None:
        raw_ids = score.get(
            "evidence_span_ids", score.get("span_ids")
        )
    else:
        return None

    if not isinstance(raw_ids, list) or not raw_ids:
        return None
    if any(not isinstance(span_id, str) or not span_id for span_id in raw_ids):
        return None
    return raw_ids


def _output_mapping(output: Any) -> Mapping[str, Any]:
    """Accept the same ArmOutput-like objects as the deterministic checks."""

    if isinstance(output, Mapping):
        return output
    if hasattr(output, "model_dump"):
        dumped = output.model_dump(mode="json")
        if isinstance(dumped, Mapping):
            return dumped
    return {}


def _case_value(case: Any, key: str, default: Any = None) -> Any:
    if isinstance(case, Mapping):
        return case.get(key, default)
    return getattr(case, key, default)


def _output_span_ids(output: Mapping[str, Any]) -> set[str]:
    spans = output.get("spans", [])
    if not isinstance(spans, list):
        return set()
    return {
        span["span_id"]
        for span in spans
        if isinstance(span, Mapping)
        and isinstance(span.get("span_id"), str)
        and span["span_id"]
    }


def _grade_arm(
    score: Any,
    *,
    output: Mapping[str, Any],
) -> ArmResult:
    if not isinstance(score, Mapping):
        return _review_result("invalid_response")
    status = score.get("status", "complete")
    if status not in ("complete", "needs_review"):
        return _review_result("invalid_response")
    if status == "needs_review":
        return _review_result("provider_needs_review")

    value = score.get("value", score.get("score"))
    if type(value) is not int or value not in (0, 1):
        return _review_result("invalid_response")
    span_ids = _evidence_span_ids(score)
    if span_ids is None:
        return _review_result("missing_evidence")
    if not set(span_ids).issubset(_output_span_ids(output)):
        return _review_result("invalid_evidence")
    return {
        "value": value,
        "status": "complete",
        "evidence": {"span_ids": span_ids},
    }


def grade_pair(
    *,
    tenant_id: str,
    case: Any,
    baseline_output: Any,
    candidate_output: Any,
    grader_revision: str,
    rubric_revision: int | None = None,
    timeout: float | None = None,
    transport: httpx.BaseTransport | None = None,
) -> GradePairResult:
    """Synchronously grade one blinded pair, failing closed on any bad evidence.

    ``case`` supplies run_id, id, input, expected, permitted_refs, and the
    rubric/revision pins as mapping keys or object attributes. An explicit
    rubric_revision must match the case pin. The gateway request contains only
    A/B outputs, never an A/B-to-arm mapping.
    Its canonical response is ``{"scores": {"A": {"value": 0|1,
    "evidence": {"span_ids": [...]}}, "B": ...}}``. Every cited span must be
    present in the corresponding arm output. One HTTP request is made; there
    are no automatic retries of this non-idempotent operation.
    """

    gateway_url = os.environ.get("LLM_GATEWAY_URL", "").strip()
    gateway_api_key = os.environ.get("LLM_GATEWAY_API_KEY", "")
    if not gateway_url or not gateway_api_key:
        return _pair_review_result("grader_not_configured")
    try:
        resolved_timeout = _timeout_seconds(timeout)
    except (TypeError, ValueError):
        return _pair_review_result("invalid_grader_configuration")

    run_id = _case_value(case, "run_id")
    case_id = _case_value(case, "id")
    case_rubric_revision = _case_value(case, "rubric_revision")
    resolved_rubric_revision = (
        case_rubric_revision if rubric_revision is None else rubric_revision
    )
    if (
        not isinstance(tenant_id, str)
        or not tenant_id
        or not isinstance(run_id, str)
        or not run_id
        or not isinstance(case_id, str)
        or not case_id
        or not isinstance(grader_revision, str)
        or not grader_revision.strip()
        or isinstance(resolved_rubric_revision, bool)
        or not isinstance(resolved_rubric_revision, int)
        or resolved_rubric_revision < 0
        or (
            rubric_revision is not None
            and case_rubric_revision is not None
            and rubric_revision != case_rubric_revision
        )
    ):
        return _pair_review_result("invalid_grader_request")

    expected = _case_value(case, "expected", {})
    rubric = _case_value(case, "rubric", expected)
    label_to_arm = _blinded_arm_order(tenant_id, run_id, case_id)
    outputs_by_arm = {
        "baseline": _output_mapping(baseline_output),
        "candidate": _output_mapping(candidate_output),
    }
    if not all(outputs_by_arm.values()):
        return _pair_review_result("invalid_grader_request")
    blinded_outputs = {
        label: outputs_by_arm[arm] for label, arm in label_to_arm.items()
    }
    request_payload = {
        "run_id": run_id,
        "case_id": case_id,
        "input": _case_value(case, "input"),
        "expected": expected,
        "permitted_refs": _case_value(case, "permitted_refs", []),
        "rubric": rubric,
        "grader_revision": grader_revision,
        "rubric_revision": resolved_rubric_revision,
        "outputs": blinded_outputs,
    }

    try:
        with httpx.Client(transport=transport) as client:
            response = client.post(
                f"{gateway_url.rstrip('/')}/v1/grade",
                json=request_payload,
                headers={
                    "Authorization": f"Bearer {gateway_api_key}",
                    "Accept": "application/json",
                },
                timeout=resolved_timeout,
            )
        response.raise_for_status()
    except httpx.TimeoutException:
        return _pair_review_result("provider_timeout")
    except httpx.HTTPStatusError as exc:
        return {
            arm: {
                "value": None,
                "status": "needs_review",
                "evidence": {
                    "reason": "provider_http_error",
                    "status_code": exc.response.status_code,
                },
            }
            for arm in ("baseline", "candidate")
        }
    except httpx.HTTPError:
        return _pair_review_result("provider_error")
    except httpx.InvalidURL:
        return _pair_review_result("invalid_grader_configuration")
    except (TypeError, ValueError):
        return _pair_review_result("invalid_grader_request")

    try:
        payload = response.json()
    except (TypeError, ValueError):
        return _pair_review_result("invalid_response")
    scores = _score_container(payload)
    if scores is None:
        return _pair_review_result("invalid_response")

    results: GradePairResult = {}
    for label, arm in label_to_arm.items():
        if label not in scores:
            results[arm] = _review_result("invalid_response")
            continue
        results[arm] = _grade_arm(
            scores[label], output=outputs_by_arm[arm]
        )
    return results
