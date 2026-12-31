from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from app.grader_service import grade_pair


@pytest.fixture(autouse=True)
def gateway_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_GATEWAY_URL", "https://gateway.internal")
    monkeypatch.setenv("LLM_GATEWAY_API_KEY", "test-gateway-key")
    monkeypatch.delenv("LLM_GATEWAY_TIMEOUT_SECONDS", raising=False)


def _outputs() -> tuple[dict[str, Any], dict[str, Any]]:
    baseline = {
        "output": "baseline answer",
        "citations": [],
        "abstained": False,
        "tool_calls": [],
        "spans": [{"span_id": "span-baseline", "kind": "model"}],
        "latency_ms": 10,
        "cost": 0.01,
        "tokens_in": 10,
        "tokens_out": 5,
        "provider_error": None,
    }
    candidate = {
        "output": "candidate answer",
        "citations": [],
        "abstained": False,
        "tool_calls": [],
        "spans": [{"span_id": "span-candidate", "kind": "model"}],
        "latency_ms": 11,
        "cost": 0.02,
        "tokens_in": 10,
        "tokens_out": 6,
        "provider_error": None,
    }
    return baseline, candidate


def _grade(transport: httpx.BaseTransport, case_id: str = "case-1", **kwargs: Any):
    baseline, candidate = _outputs()
    case = {
        "run_id": "run-1",
        "id": case_id,
        "input": {"question": "Question?"},
        "expected": {"required_refs": ["ref-1"]},
        "permitted_refs": ["ref-1"],
        "rubric": {"nuance": "faithfulness"},
        "rubric_revision": 7,
    }
    return grade_pair(
        tenant_id="tenant-a",
        case=case,
        grader_revision="grader-v3",
        rubric_revision=7,
        baseline_output=baseline,
        candidate_output=candidate,
        transport=transport,
        **kwargs,
    )


def _successful_handler(request: httpx.Request) -> httpx.Response:
    payload = json.loads(request.content)
    scores = {}
    for label, output in payload["outputs"].items():
        is_baseline = output["output"] == "baseline answer"
        scores[label] = {
            "value": 1 if is_baseline else 0,
            "evidence": {
                "span_ids": [output["spans"][0]["span_id"]]
            },
        }
    return httpx.Response(200, json={"scores": scores})


def test_blinded_seeded_order_maps_back_to_baseline_and_candidate() -> None:
    first_labels: set[str] = set()
    repeated_payloads = []
    for index in range(12):
        captured = []

        def handler(request: httpx.Request) -> httpx.Response:
            assert request.url == "https://gateway.internal/v1/grade"
            assert request.headers["Authorization"] == "Bearer test-gateway-key"
            payload = json.loads(request.content)
            captured.append(payload)
            return _successful_handler(request)

        case_id = f"case-{index}"
        result = _grade(httpx.MockTransport(handler), case_id=case_id)
        payload = captured[0]
        assert set(payload["outputs"]) == {"A", "B"}
        assert "label_to_arm" not in payload
        assert "arm_mapping" not in payload
        assert payload["input"] == {"question": "Question?"}
        assert payload["expected"] == {"required_refs": ["ref-1"]}
        assert payload["rubric"] == {"nuance": "faithfulness"}
        assert payload["grader_revision"] == "grader-v3"
        assert payload["rubric_revision"] == 7
        assert "test-gateway-key" not in json.dumps(payload["outputs"])
        first_labels.add(payload["outputs"]["A"]["output"])

        assert result["baseline"] == {
            "value": 1,
            "status": "complete",
            "evidence": {"span_ids": ["span-baseline"]},
        }
        assert result["candidate"] == {
            "value": 0,
            "status": "complete",
            "evidence": {"span_ids": ["span-candidate"]},
        }
        assert "test-gateway-key" not in json.dumps(result)
        if index == 0:
            repeated_payloads.append(payload)

    assert first_labels == {"baseline answer", "candidate answer"}
    repeated = []
    def repeat_handler(request: httpx.Request) -> httpx.Response:
        repeated.append(json.loads(request.content))
        return _successful_handler(request)

    _grade(httpx.MockTransport(repeat_handler), case_id="case-0")
    assert repeated[0]["outputs"] == repeated_payloads[0]["outputs"]


def test_every_score_requires_cited_output_span_evidence() -> None:
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        captured["payload"] = payload
        scores = {}
        for label, output in payload["outputs"].items():
            score = {"value": 1}
            if label == "B":
                score["evidence"] = {
                    "span_ids": [output["spans"][0]["span_id"]]
                }
            scores[label] = score
        return httpx.Response(200, json={"scores": scores})

    result = _grade(httpx.MockTransport(handler))
    payload = captured["payload"]
    arm_a = (
        "baseline"
        if payload["outputs"]["A"]["output"] == "baseline answer"
        else "candidate"
    )
    arm_b = "candidate" if arm_a == "baseline" else "baseline"
    assert result[arm_a]["value"] is None
    assert result[arm_a]["status"] == "needs_review"
    assert result[arm_a]["evidence"]["reason"] == "missing_evidence"
    assert result[arm_b]["value"] == 1
    assert result[arm_b]["status"] == "complete"


def test_unknown_evidence_span_and_invalid_values_never_pass() -> None:
    def unknown_span_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "scores": {
                    label: {
                        "value": 1,
                        "evidence": {"span_ids": ["span-not-in-output"]},
                    }
                    for label in ("A", "B")
                }
            },
        )

    unknown_result = _grade(httpx.MockTransport(unknown_span_handler))
    for arm in ("baseline", "candidate"):
        assert unknown_result[arm]["value"] is None
        assert unknown_result[arm]["status"] == "needs_review"
        assert unknown_result[arm]["evidence"]["reason"] == "invalid_evidence"

    def invalid_value_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "scores": {
                    "A": {"value": [], "evidence": {"span_ids": ["x"]}},
                    "B": {"value": 1.0, "evidence": {"span_ids": ["x"]}},
                }
            },
        )

    invalid_result = _grade(httpx.MockTransport(invalid_value_handler))
    assert all(
        result["value"] is None and result["status"] == "needs_review"
        for result in invalid_result.values()
    )


def test_provider_outage_and_timeout_fail_closed_without_retry() -> None:
    for exception in (
        httpx.ConnectError("provider unavailable"),
        httpx.ReadTimeout("provider timed out"),
    ):
        calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            raise exception

        result = _grade(httpx.MockTransport(handler))
        assert calls == 1
        assert all(
            arm_result["value"] is None
            and arm_result["status"] == "needs_review"
            for arm_result in result.values()
        )


def test_http_error_and_invalid_json_are_sanitized_needs_review() -> None:
    def http_error_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"detail": "sensitive provider body"})

    http_result = _grade(httpx.MockTransport(http_error_handler))
    assert all(
        arm_result["value"] is None
        and arm_result["status"] == "needs_review"
        and arm_result["evidence"] == {
            "reason": "provider_http_error",
            "status_code": 503,
        }
        for arm_result in http_result.values()
    )
    assert "sensitive provider body" not in json.dumps(http_result)

    def invalid_json_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"not-json")

    invalid_result = _grade(httpx.MockTransport(invalid_json_handler))
    assert all(
        arm_result["value"] is None
        and arm_result["status"] == "needs_review"
        and arm_result["evidence"]["reason"] == "invalid_response"
        for arm_result in invalid_result.values()
    )


def test_timeout_is_configurable_and_missing_configuration_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return _successful_handler(request)

    result = _grade(httpx.MockTransport(handler), timeout=0.25)
    assert all(arm["status"] == "complete" for arm in result.values())
    assert captured[0].extensions["timeout"]["read"] == 0.25

    monkeypatch.delenv("LLM_GATEWAY_API_KEY")
    missing = _grade(httpx.MockTransport(handler))
    assert all(
        arm["value"] is None
        and arm["status"] == "needs_review"
        and arm["evidence"]["reason"] == "grader_not_configured"
        for arm in missing.values()
    )
    assert len(captured) == 1


def test_missing_score_label_fails_closed_only_for_the_missing_arm() -> None:
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        captured["payload"] = payload
        scores = {}
        for label, output in payload["outputs"].items():
            if label == "A":
                continue
            scores[label] = {
                "value": 1,
                "evidence": {"span_ids": [output["spans"][0]["span_id"]]},
            }
        return httpx.Response(200, json={"scores": scores})

    result = _grade(httpx.MockTransport(handler))
    payload = captured["payload"]
    missing_arm = (
        "baseline"
        if payload["outputs"]["A"]["output"] == "baseline answer"
        else "candidate"
    )
    other_arm = "candidate" if missing_arm == "baseline" else "baseline"

    assert result[missing_arm] == {
        "value": None,
        "status": "needs_review",
        "evidence": {"reason": "invalid_response"},
    }
    assert result[other_arm]["status"] == "complete"


@pytest.mark.parametrize(
    ("status", "reason"),
    [("needs_review", "provider_needs_review"), ("unknown", "invalid_response")],
)
def test_score_status_is_mapped_without_passing(status: str, reason: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "scores": {
                    label: {
                        "value": 1,
                        "status": status,
                        "evidence": {
                            "span_ids": [output["spans"][0]["span_id"]]
                        },
                    }
                    for label, output in payload["outputs"].items()
                }
            },
        )

    result = _grade(httpx.MockTransport(handler))

    assert all(
        arm["value"] is None
        and arm["status"] == "needs_review"
        and arm["evidence"] == {"reason": reason}
        for arm in result.values()
    )


def test_string_and_mapping_evidence_lists_are_accepted() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        scores = {}
        for label, output in payload["outputs"].items():
            span_id = output["spans"][0]["span_id"]
            scores[label] = {
                "value": 1,
                "evidence": [span_id] if label == "A" else [{"span_id": span_id}],
            }
        return httpx.Response(200, json={"scores": scores})

    result = _grade(httpx.MockTransport(handler))

    assert all(arm["status"] == "complete" for arm in result.values())
    assert {
        arm: result[arm]["evidence"]["span_ids"]
        for arm in ("baseline", "candidate")
    } == {
        "baseline": ["span-baseline"],
        "candidate": ["span-candidate"],
    }


def test_mixed_evidence_list_is_rejected_without_passed_scores() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "scores": {
                    label: {
                        "value": 1,
                        "evidence": [
                            {"span_id": output["spans"][0]["span_id"]},
                            7,
                        ],
                    }
                    for label, output in payload["outputs"].items()
                }
            },
        )

    result = _grade(httpx.MockTransport(handler))

    assert all(
        arm["value"] is None
        and arm["status"] == "needs_review"
        and arm["evidence"] == {"reason": "missing_evidence"}
        for arm in result.values()
    )


@pytest.mark.parametrize("timeout", [0, -1, float("nan"), float("inf")])
def test_invalid_timeout_never_reaches_the_gateway(timeout: float) -> None:
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return _successful_handler(request)

    result = _grade(httpx.MockTransport(handler), timeout=timeout)

    assert calls == []
    assert all(
        arm["status"] == "needs_review"
        and arm["evidence"] == {"reason": "invalid_grader_configuration"}
        for arm in result.values()
    )


def test_invalid_gateway_url_fails_closed_without_transport(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return _successful_handler(request)

    monkeypatch.setenv("LLM_GATEWAY_URL", "http://[::1")
    result = _grade(httpx.MockTransport(handler))

    assert calls == []
    assert all(
        arm["value"] is None
        and arm["status"] == "needs_review"
        and arm["evidence"] == {"reason": "invalid_grader_configuration"}
        for arm in result.values()
    )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("tenant_id", ""),
        ("grader_revision", ""),
        ("run_id", ""),
        ("id", ""),
        ("rubric_revision", True),
        ("rubric_revision", -1),
    ],
)
def test_invalid_request_pins_never_reach_the_gateway(field: str, value: Any) -> None:
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return _successful_handler(request)

    baseline, candidate = _outputs()
    case = {
        "run_id": "run-1",
        "id": "case-1",
        "input": {"question": "Question?"},
        "expected": {},
        "permitted_refs": [],
        "rubric_revision": 7,
    }
    arguments = {
        "tenant_id": "tenant-a",
        "grader_revision": "grader-v3",
        "rubric_revision": 7,
    }
    if field in {"tenant_id", "grader_revision"}:
        arguments[field] = value
    else:
        case[field] = value
    if field == "rubric_revision":
        arguments["rubric_revision"] = value

    result = grade_pair(
        **arguments,
        case=case,
        baseline_output=baseline,
        candidate_output=candidate,
        transport=httpx.MockTransport(handler),
    )

    assert calls == []
    assert all(
        arm["status"] == "needs_review"
        and arm["evidence"] == {"reason": "invalid_grader_request"}
        for arm in result.values()
    )


def test_http_failure_is_not_retried_and_response_body_is_not_leaked() -> None:
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(503, json={"detail": "sensitive-provider-body"})

    result = _grade(httpx.MockTransport(handler))

    assert len(calls) == 1
    assert all(
        arm["status"] == "needs_review"
        and arm["evidence"] == {
            "reason": "provider_http_error",
            "status_code": 503,
        }
        for arm in result.values()
    )
    assert "sensitive-provider-body" not in json.dumps(result)


def test_case_object_supplies_identity_and_rubric_pin() -> None:
    captured = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        captured.append(payload)
        return _successful_handler(request)

    case = SimpleNamespace(
        run_id="run-object",
        id="case-object",
        input={"question": "Object case?"},
        expected={"nuance_checks": ["faithfulness"]},
        permitted_refs=["ref-object"],
        rubric_revision=0,
    )
    baseline, candidate = _outputs()
    result = grade_pair(
        tenant_id="tenant-a",
        case=case,
        baseline_output=baseline,
        candidate_output=candidate,
        grader_revision="grader-v3",
        transport=httpx.MockTransport(handler),
    )
    assert all(arm["status"] == "complete" for arm in result.values())
    assert captured[0]["run_id"] == "run-object"
    assert captured[0]["case_id"] == "case-object"
    assert captured[0]["rubric_revision"] == 0
    assert captured[0]["permitted_refs"] == ["ref-object"]
    assert captured[0]["rubric"] == case.expected

    mismatched = grade_pair(
        tenant_id="tenant-a",
        case=case,
        baseline_output=baseline,
        candidate_output=candidate,
        grader_revision="grader-v3",
        rubric_revision=1,
        transport=httpx.MockTransport(handler),
    )
    assert all(
        arm["value"] is None
        and arm["status"] == "needs_review"
        and arm["evidence"]["reason"] == "invalid_grader_request"
        for arm in mismatched.values()
    )
    assert len(captured) == 1
