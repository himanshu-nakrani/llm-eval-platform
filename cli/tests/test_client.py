from __future__ import annotations

import json

import httpx
import pytest

from llm_eval_ci.client import (
    EvaluationClient,
    RetryPolicy,
    decision_exit_code,
    stable_idempotency_key,
)
from llm_eval_ci.errors import APIError, EvaluationTimeout, IdempotencyConflict
from llm_eval_ci.models import DecisionResponse, EvaluationRequest, SubmitResponse
from llm_eval_ci.report import render_markdown


def arm(revision: str) -> dict:
    return {
        "app_revision": revision,
        "prompt_revision": "prompt-v1",
        "model": "model-v1",
        "provider_revision": "provider-v1",
        "adapter": {"type": "fixture", "ref": "sha256:" + "a" * 64},
    }


def evaluation() -> EvaluationRequest:
    return EvaluationRequest.model_validate(
        {
            "dataset": {"id": "dataset-v1", "revision": 1},
            "baseline": arm("app-base"),
            "candidate": arm("app-candidate"),
            "rubric_revision": 1,
            "grader_revision": "grader-v1",
            "gate": {
                "policy_revision": 1,
                "tolerance_points": 2,
                "mandatory_categories": ["access"],
            },
        }
    )


def test_evaluation_pins_accept_only_governed_fixture_refs() -> None:
    body = evaluation().model_dump(mode="json")
    body["baseline"]["tool_fixtures"] = {"search": "sha256:" + "b" * 64}
    parsed = EvaluationRequest.model_validate(body)
    assert parsed.baseline.tool_fixtures == {"search": "sha256:" + "b" * 64}

    body["baseline"]["tool_fixtures"] = {"search": {"content": "raw customer text"}}
    with pytest.raises(ValueError):
        EvaluationRequest.model_validate(body)


def test_evaluation_pins_accept_explicit_redacted_payload_approval() -> None:
    body = evaluation().canonical_body()
    approval = {"approved": True, "redaction_state": "redacted"}
    body["baseline"]["payload_approval"] = approval

    parsed = EvaluationRequest.model_validate(body)

    assert parsed.baseline.payload_approval is not None
    assert parsed.baseline.payload_approval.model_dump(mode="json") == approval
    assert "payload_approval" not in parsed.canonical_body()["candidate"]


@pytest.mark.parametrize(
    "approval",
    [
        {"approved": False, "redaction_state": "redacted"},
        {"approved": True, "redaction_state": "unredacted"},
        {
            "approved": True,
            "redaction_state": "redacted",
            "output": "raw customer payload",
        },
    ],
)
def test_evaluation_pins_reject_invalid_payload_approval(approval: dict) -> None:
    body = evaluation().canonical_body()
    body["baseline"]["payload_approval"] = approval
    with pytest.raises(ValueError):
        EvaluationRequest.model_validate(body)


def test_payload_approval_is_omitted_by_default() -> None:
    body = evaluation().canonical_body()
    assert "payload_approval" not in body["baseline"]
    assert "payload_approval" not in body["candidate"]


@pytest.mark.parametrize(
    "field", ["app_revision", "prompt_revision", "model", "provider_revision"]
)
@pytest.mark.parametrize(
    "value", ["sk-live-rawSecret123", "api_key=raw-string-key", "Bearer raw-string-token"]
)
def test_arm_pins_reject_credential_shaped_values_without_echo(field: str, value: str) -> None:
    body = evaluation().canonical_body()
    body["candidate"][field] = value

    with pytest.raises(ValueError) as caught:
        EvaluationRequest.model_validate(body)

    assert value not in str(caught.value)


def test_arm_pin_allows_model_v1() -> None:
    parsed = evaluation()

    assert parsed.baseline.model == "model-v1"
    assert parsed.candidate.model == "model-v1"


@pytest.mark.parametrize(
    "url",
    [
        "https://user:pass@example.test/evaluate",
        "https://user@example.test/evaluate",
        "https://example.test/evaluate?api_key=raw-string-key",
        "https://example.test/evaluate#access_token=raw-string-token",
        "https://example.test/sk-live-rawSecret123",
        "https:///evaluate",
        "ftp://example.test/evaluate",
    ],
)
def test_evaluation_pins_reject_credential_bearing_or_non_http_adapters(url: str) -> None:
    body = evaluation().model_dump(mode="json")
    body["baseline"]["adapter"] = {"type": "http", "url": url}
    with pytest.raises(ValueError) as caught:
        EvaluationRequest.model_validate(body)
    assert url not in str(caught.value)


@pytest.mark.parametrize(
    "url",
    [
        "https://example.test/evaluate/v2",
        "https://api.example.com/api/v1",
        "https://example.com/api",
    ],
)
def test_http_adapter_preserves_a_safe_path(url: str) -> None:
    body = evaluation().model_dump(mode="json")
    body["baseline"]["adapter"] = {"type": "http", "url": url}

    parsed = EvaluationRequest.model_validate(body)

    assert parsed.baseline.adapter.url == url


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://api.example.com", "https://api.example.com"),
        ("https://example.com/api", "https://example.com/api"),
        ("https://api.example.com/api/v1", "https://api.example.com/api"),
    ],
)
def test_evaluation_client_accepts_api_hostnames_and_paths(url: str, expected: str) -> None:
    with EvaluationClient(url, "secret") as client:
        assert client.api_url == expected


def decision_json(
    value: str = "allowed",
    *,
    state: str | None = "complete",
    completed: int = 2,
    expected: int = 2,
) -> dict:
    return {
        "run_id": "run-1",
        "decision": value,
        "state": state,
        "completed": completed,
        "expected": expected,
        "failed_rules": [],
        "example_case_ids": [],
    }


@pytest.mark.parametrize("value", ["sk-live-rawSecret123", "api_key=raw-string-key"])
@pytest.mark.parametrize("field", ["rule", "slice", "example_case_ids"])
def test_decision_metadata_is_redacted_without_changing_exit_code(field: str, value: str) -> None:
    body = decision_json("blocked")
    body["failed_rules"] = [
        {
            "rule": "output_schema",
            "slice": "access",
            "example_case_ids": ["case_123"],
        }
    ]
    if field in {"rule", "slice"}:
        body["failed_rules"][0][field] = value
    else:
        body["example_case_ids"] = [value]
        body["failed_rules"][0]["example_case_ids"] = [value]

    parsed = DecisionResponse.model_validate(body)
    markdown = render_markdown(parsed, "https://reports.test/evaluations/run-1")

    assert value not in markdown
    assert "[redacted]" in markdown
    assert decision_exit_code(parsed) == 1


def test_decision_response_rejects_sensitive_run_id_without_echo() -> None:
    value = "sk-live-rawSecret123"
    body = decision_json("blocked")
    body["run_id"] = value

    with pytest.raises(ValueError) as caught:
        DecisionResponse.model_validate(body)

    assert value not in str(caught.value)


def test_decision_response_allows_benign_extensible_metadata() -> None:
    body = decision_json("blocked")
    body["run_id"] = "0123456789abcdef"
    body["failed_rules"] = [
        {
            "rule": "newRule:v2",
            "slice": "holdout.set",
            "example_case_ids": ["case_042", "case-1"],
        }
    ]
    body["example_case_ids"] = ["case_042", "case-1"]

    parsed = DecisionResponse.model_validate(body)

    assert parsed.failed_rules[0].rule == "newRule:v2"
    assert parsed.failed_rules[0].slice == "holdout.set"
    assert parsed.example_case_ids == ["case_042", "case-1"]


@pytest.mark.parametrize("category", ["customer_support", "pii_leakage"])
def test_decision_response_allows_ordinary_tools_and_categories(category: str) -> None:
    body = decision_json("blocked")
    body["failed_rules"] = [
        {
            "rule": "get_customer",
            "slice": category,
            "example_case_ids": ["case_042"],
        }
    ]

    parsed = DecisionResponse.model_validate(body)
    markdown = render_markdown(parsed, "https://reports.test/evaluations/run-1")

    assert parsed.failed_rules[0].rule == "get_customer"
    assert parsed.failed_rules[0].slice == category
    assert "get_customer" in markdown
    assert category in markdown
    assert decision_exit_code(parsed) == 1


def test_submit_response_rejects_sensitive_run_id_without_echo() -> None:
    value = "sk-live-rawSecret123"
    with pytest.raises(ValueError) as caught:
        SubmitResponse.model_validate(
            {"run_id": value, "state": "queued", "expected_cases": 1}
        )
    assert value not in str(caught.value)


def test_invalid_decision_metadata_is_redacted_without_changing_exit_code() -> None:
    value = "sk-live-rawSecret123"
    body = decision_json("blocked")
    body["failed_rules"] = [{"rule": value}]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=body)

    with EvaluationClient("https://eval.test", "secret", transport=httpx.MockTransport(handler)) as client:
        parsed = client.decision("run-1")

    markdown = render_markdown(parsed, "https://reports.test/evaluations/run-1")
    assert value not in markdown
    assert "[redacted]" in markdown
    assert decision_exit_code(parsed) == 1


def submitted() -> httpx.Response:
    return httpx.Response(202, json={"run_id": "run-1", "state": "queued", "expected_cases": 2})


class FakeClock:
    def __init__(self) -> None:
        self.value = 0.0
        self.sleeps: list[float] = []

    def time(self) -> float:
        return self.value

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.value += seconds


@pytest.mark.parametrize(
    ("value", "state", "completed", "expected", "review_code", "expected_exit"),
    [
        ("allowed", "complete", 2, 2, 2, 0),
        ("blocked", "complete", 2, 2, 2, 1),
        ("needs_review", "complete", 2, 2, 2, 2),
        ("needs_review", "complete", 2, 2, 1, 1),
        ("allowed", "complete", 1, 2, 2, 3),
        ("blocked", "complete", 3, 2, 2, 3),
        ("allowed", "running", 2, 2, 2, 3),
        ("allowed", "complete", 0, 0, 2, 3),
        ("pending", "complete", 2, 2, 2, 3),
        ("pending", "failed", 1, 2, 2, 3),
        ("pending", "running", 3, 2, 2, 3),
    ],
)
def test_decision_exit_codes(
    value: str,
    state: str,
    completed: int,
    expected: int,
    review_code: int,
    expected_exit: int,
) -> None:
    decision = DecisionResponse.model_validate(
        decision_json(value, state=state, completed=completed, expected=expected)
    )
    assert decision_exit_code(decision, review_code) == expected_exit


def test_pending_running_decision_is_pollable() -> None:
    decision = DecisionResponse.model_validate(decision_json("pending", state="running", completed=1))
    assert decision_exit_code(decision) is None


def test_aggregate_pass_rate_never_overrides_critical_block() -> None:
    body = decision_json("blocked")
    body["pass_rate"] = {"baseline": 0.5, "candidate": 1.0}
    decision = DecisionResponse.model_validate(body)
    assert decision_exit_code(decision) == 1


def test_idempotency_key_is_stable_across_submit_retries() -> None:
    keys: list[str] = []
    bodies: list[dict] = []
    responses = iter(
        [
            httpx.Response(503, json={"error": {"code": "unavailable"}}),
            submitted(),
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        keys.append(request.headers["Idempotency-Key"])
        bodies.append(json.loads(request.content))
        return next(responses)

    policy = RetryPolicy(max_attempts=2, initial_delay=0, max_delay=0, jitter=0)
    with EvaluationClient("https://eval.test", "secret", transport=httpx.MockTransport(handler)) as client:
        result = client.submit(
            evaluation(),
            retry_policy=policy,
            sleeper=lambda _: None,
            random_source=lambda: 0,
        )

    assert result.run_id == "run-1"
    assert len(keys) == 2
    assert keys[0] == keys[1] == stable_idempotency_key(evaluation())
    assert bodies[0] == bodies[1]


def test_submit_honors_retry_after_beyond_the_local_backoff_cap() -> None:
    clock = FakeClock()
    responses = iter(
        [httpx.Response(429, headers={"Retry-After": "30"}), submitted()]
    )
    request_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal request_count
        request_count += 1
        return next(responses)

    policy = RetryPolicy(max_attempts=2, initial_delay=1, max_delay=2, jitter=0)
    with EvaluationClient(
        "https://eval.test", "secret", transport=httpx.MockTransport(handler)
    ) as client:
        result = client.submit(
            evaluation(),
            retry_policy=policy,
            deadline=clock.time() + 60,
            sleeper=clock.sleep,
            clock=clock.time,
            random_source=lambda: 0,
        )

    assert result.run_id == "run-1"
    assert request_count == 2
    assert clock.sleeps == [30]
    assert clock.value == 30


def test_submit_retry_after_never_sleeps_past_the_overall_deadline() -> None:
    clock = FakeClock()
    responses = iter(
        [httpx.Response(429, headers={"Retry-After": "30"}), submitted()]
    )
    request_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal request_count
        request_count += 1
        return next(responses)

    policy = RetryPolicy(max_attempts=2, initial_delay=1, max_delay=2, jitter=0)
    with EvaluationClient(
        "https://eval.test", "secret", transport=httpx.MockTransport(handler)
    ) as client:
        with pytest.raises(EvaluationTimeout):
            client.submit(
                evaluation(),
                retry_policy=policy,
                deadline=clock.time() + 10,
                sleeper=clock.sleep,
                clock=clock.time,
                random_source=lambda: 0,
            )

    assert request_count == 1
    assert clock.sleeps == [10]
    assert clock.value == 10


def test_idempotency_conflict_is_distinct_and_correlation_aware() -> None:
    raw = "raw customer payload must not be logged"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            409,
            headers={"X-Correlation-ID": "corr-409"},
            json={"error": {"code": "idempotency_mismatch", "message": raw}},
        )

    with EvaluationClient("https://eval.test/v1", "secret", transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(IdempotencyConflict) as caught:
            client.submit(evaluation())

    assert caught.value.exit_code == 4
    assert "corr-409" in str(caught.value)
    assert raw not in str(caught.value)
    assert "secret" not in str(caught.value)


def test_api_error_is_distinct_and_does_not_echo_response_message() -> None:
    raw = "sensitive response detail"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            503,
            json={"error": {"code": "grader_unavailable", "message": raw, "correlation_id": "corr-503"}},
        )

    with EvaluationClient("https://eval.test", "secret", transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(APIError) as caught:
            client.decision("run-1")

    assert caught.value.exit_code == 5
    assert "corr-503" in str(caught.value)
    assert raw not in str(caught.value)


def test_run_polls_pending_then_enforces_allowed() -> None:
    clock = FakeClock()
    decisions = iter(
        [
            decision_json("pending", state="running", completed=1),
            decision_json("allowed", state="complete", completed=2),
        ]
    )
    get_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal get_count
        if request.method == "POST":
            return submitted()
        get_count += 1
        return httpx.Response(200, json=next(decisions))

    with EvaluationClient("https://eval.test", "secret", transport=httpx.MockTransport(handler)) as client:
        result = client.run(
            evaluation(),
            timeout=10,
            poll_interval=1,
            max_poll_interval=2,
            jitter=0,
            clock=clock.time,
            sleeper=clock.sleep,
            random_source=lambda: 0,
        )

    assert result.exit_code == 0
    assert result.decision is not None and result.decision.decision == "allowed"
    assert get_count == 2


def test_run_rejects_incomplete_terminal_denominator() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return submitted()
        return httpx.Response(200, json=decision_json("allowed", completed=1, expected=2))

    with EvaluationClient("https://eval.test", "secret", transport=httpx.MockTransport(handler)) as client:
        result = client.run(evaluation(), timeout=10, jitter=0)

    assert result.exit_code == 3
    assert not result.timed_out


def test_run_rejects_changed_expected_denominator() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return submitted()
        return httpx.Response(200, json=decision_json("allowed", completed=3, expected=3))

    with EvaluationClient("https://eval.test", "secret", transport=httpx.MockTransport(handler)) as client:
        result = client.run(evaluation(), timeout=10, jitter=0)

    assert result.exit_code == 3


def test_run_times_out_while_decision_is_pending() -> None:
    clock = FakeClock()
    get_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal get_count
        if request.method == "POST":
            return submitted()
        get_count += 1
        return httpx.Response(200, json=decision_json("pending", state="running", completed=1))

    with EvaluationClient("https://eval.test", "secret", transport=httpx.MockTransport(handler)) as client:
        result = client.run(
            evaluation(),
            timeout=3,
            poll_interval=1,
            max_poll_interval=1,
            jitter=0,
            clock=clock.time,
            sleeper=clock.sleep,
            random_source=lambda: 0,
        )

    assert result.exit_code == 3
    assert result.timed_out
    assert result.decision is not None and result.decision.decision == "pending"
    assert get_count == 3
