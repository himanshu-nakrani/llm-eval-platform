from __future__ import annotations

import json

import httpx
import pytest

from llm_eval_ci import cli
from llm_eval_ci.client import EvaluationClient, decision_exit_code
from llm_eval_ci.errors import PublishError, UsageError
from llm_eval_ci.github import publish_pr_comment
from llm_eval_ci.models import DecisionResponse
from llm_eval_ci.report import render_markdown, render_timeout_markdown, resolve_report_url


RAW_PAYLOAD = "RAW CUSTOMER INPUT: policy secret and private output"
UNSAFE_VALUES = (
    "sk-live-rawSecret123",
    "case_sk-live-rawSecret123",
    "api_key=raw-string-key",
    "person@example.com",
)


def unsafe_decision() -> DecisionResponse:
    decision = DecisionResponse.model_validate(
        {
            "run_id": "run-1",
            "decision": "allowed",
            "state": "complete",
            "completed": 1,
            "expected": 1,
            "failed_rules": [
                {
                    "rule": "output_schema",
                    "slice": "access",
                    "example_case_ids": ["case_123"],
                }
            ],
            "example_case_ids": ["case_123"],
        }
    )
    rule = decision.failed_rules[0].model_copy(
        update={
            "rule": "sk-live-rawSecret123",
            "slice": "api_key=raw-string-key",
            "example_case_ids": ["case_sk-live-rawSecret123"],
        }
    )
    return decision.model_copy(
        update={
            "run_id": "sk-live-rawSecret123",
            "failed_rules": [rule],
            "example_case_ids": ["person@example.com"],
        }
    )


def test_markdown_contains_metrics_but_never_raw_payloads_or_credentials() -> None:
    decision = DecisionResponse.model_validate(
        {
            "run_id": "run_123",
            "decision": "blocked",
            "state": "complete",
            "completed": 2,
            "expected": 2,
            "failed_rules": [
                {
                    "rule": "forbidden_citation",
                    "threshold": 0,
                    "observed": 1,
                    "denominator": 2,
                    "slice": "access",
                    "example_case_ids": ["case_123"],
                    "evidence": {"output": RAW_PAYLOAD},
                },
                {
                    "rule": "output_schema",
                    "threshold": RAW_PAYLOAD,
                    "observed": {"output": RAW_PAYLOAD},
                    "denominator": 2,
                },
            ],
            "example_case_ids": ["case_123"],
            "delta_interval_95": [-0.02, 0.04],
            "cost_per_success": {"baseline": 0.25, "candidate": 0.5},
            "p95_latency_ms": {"baseline": 100, "candidate": 125},
            "input": RAW_PAYLOAD,
            "output": RAW_PAYLOAD,
            "payload": RAW_PAYLOAD,
            "pass_rate": {"baseline": 1, "candidate": 1},
        }
    )

    markdown = render_markdown(
        decision,
        "https://reports.test/evaluations/run_123",
        secrets=["super-secret"],
    )

    assert RAW_PAYLOAD not in markdown
    assert "super-secret" not in markdown
    assert "forbidden_citation" in markdown
    assert "case_123" in markdown
    assert "2 / 2" in markdown
    assert "[-0.02, 0.04]" in markdown
    assert "0.25" in markdown and "0.5" in markdown
    assert "100 ms" in markdown and "125 ms" in markdown
    assert "https://reports.test/evaluations/run_123" in markdown


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("pass", "pass"),
        ("fail", "fail"),
        ("needs_review", "needs_review"),
        ("available", "available"),
        (True, "true"),
        (False, "false"),
        (None, "—"),
        (2, "2"),
        (2.5, "2.5"),
    ],
)
def test_markdown_renders_only_explicit_safe_scalars(value, expected: str) -> None:
    decision = DecisionResponse.model_validate(
        {
            "run_id": "run-1",
            "decision": "blocked",
            "state": "complete",
            "completed": 1,
            "expected": 1,
            "failed_rules": [{"rule": "output_schema"}],
        }
    )
    rule = decision.failed_rules[0].model_copy(
        update={"threshold": value, "observed": value}
    )
    decision = decision.model_copy(update={"failed_rules": [rule]})

    markdown = render_markdown(decision, "https://reports.test/evaluations/run-1")

    assert f"| output_schema | {expected} | {expected} |" in markdown


@pytest.mark.parametrize(
    "value",
    [
        "raw customer output",
        "PASS",
        {"output": RAW_PAYLOAD},
        ["pass"],
        float("nan"),
        float("inf"),
    ],
)
def test_markdown_withholds_unsafe_threshold_and_observed_scalars(value) -> None:
    decision = DecisionResponse.model_validate(
        {
            "run_id": "run-1",
            "decision": "blocked",
            "state": "complete",
            "completed": 1,
            "expected": 1,
            "failed_rules": [{"rule": "output_schema"}],
        }
    )
    rule = decision.failed_rules[0].model_copy(
        update={"threshold": value, "observed": value}
    )
    decision = decision.model_copy(update={"failed_rules": [rule]})

    markdown = render_markdown(decision, "https://reports.test/evaluations/run-1")

    assert "| output_schema | — | — |" in markdown
    assert "raw customer output" not in markdown
    assert RAW_PAYLOAD not in markdown


def test_markdown_redacts_unsafe_constructed_metadata() -> None:
    decision = DecisionResponse.model_validate(
        {
            "run_id": "run-1",
            "decision": "allowed",
            "state": "complete",
            "completed": 1,
            "expected": 1,
        }
    ).model_copy(update={"run_id": "run_super-secret"})

    markdown = render_markdown(decision, "https://reports.test/run", secrets=["super-secret"])

    assert "super-secret" not in markdown
    assert "***" in markdown


@pytest.mark.parametrize(
    "url",
    [
        "https://reports.test/evaluations/run_123?api_key=raw-string-key",
        "https://reports.test/evaluations/run_123#access_token=raw-string-token",
        "https://user:pass@reports.test/evaluations/run_123",
        "https://reports.test/sk-live-rawSecret123",
    ],
)
def test_report_url_templates_fail_closed_without_echo(url: str) -> None:
    with pytest.raises(UsageError) as caught:
        resolve_report_url(
            "https://eval.test/v1/evaluations/run_123", "run_123", url, ()
        )

    assert url not in str(caught.value)
    assert "raw-string-key" not in str(caught.value)
    assert "raw-string-token" not in str(caught.value)


def test_report_url_is_withheld_without_an_explicit_web_template() -> None:
    assert (
        resolve_report_url(
            "https://eval.test/v1/evaluations/run_123", "run_123", None, ()
        )
        is None
    )


def test_report_url_templates_preserve_safe_paths_and_run_substitution() -> None:
    assert resolve_report_url(
        "https://eval.test/v1/evaluations/run_123",
        "run_123",
        "https://reports.test/evaluations/{run_id}/summary",
        (),
    ) == "https://reports.test/evaluations/run_123/summary"
    assert resolve_report_url(
        "https://eval.test/v1/evaluations/run_123",
        "run_123",
        "https://reports.test/evaluations/",
        (),
    ) == "https://reports.test/evaluations/run_123"


def test_markdown_never_renders_malicious_decision_metadata() -> None:
    markdown = render_markdown(
        unsafe_decision(), "https://reports.test/evaluations/run_123"
    )

    for value in UNSAFE_VALUES:
        assert value not in markdown
    assert "[redacted]" in markdown
    assert "https://reports.test/evaluations/run_123" in markdown


def test_markdown_preserves_ordinary_metadata_and_redacts_backend_placeholders() -> None:
    decision = DecisionResponse.model_validate(
        {
            "run_id": "run-1",
            "decision": "blocked",
            "state": "complete",
            "completed": 1,
            "expected": 1,
            "failed_rules": [
                {
                    "rule": "get_customer",
                    "slice": "pii_leakage",
                    "example_case_ids": ["case_042", "[REDACTED]"],
                }
            ],
            "example_case_ids": ["case_042", "[REDACTED]"],
        }
    )

    markdown = render_markdown(decision, "https://reports.test/evaluations/run-1")

    assert "get_customer" in markdown
    assert "pii_leakage" in markdown
    assert "case_042" in markdown
    assert "[REDACTED]" not in markdown
    assert "[redacted]" in markdown
    assert decision_exit_code(decision) == 1


def test_report_url_rejects_a_known_credential_without_returning_it() -> None:
    url = "https://reports.test/evaluations/abc123"
    with pytest.raises(UsageError) as caught:
        resolve_report_url(
            "https://eval.test/v1/evaluations/run_123",
            "run_123",
            url,
            ("abc123",),
        )
    assert url not in str(caught.value)
    assert "abc123" not in str(caught.value)


def test_timeout_markdown_withholds_a_browser_link_without_a_web_template() -> None:
    markdown = render_timeout_markdown("run-1", None, 2)

    assert "run-1" in markdown
    assert "Open evaluation report" not in markdown
    assert "https://eval.test/v1/evaluations/run-1" not in markdown
    assert "withheld" in markdown


def test_invalid_evaluation_error_does_not_echo_raw_content(tmp_path) -> None:
    body = {
        "dataset": {"id": "dataset", "revision": 1},
        "payload": RAW_PAYLOAD,
    }
    path = tmp_path / "evaluation.json"
    path.write_text(json.dumps(body), encoding="utf-8")

    with pytest.raises(UsageError) as caught:
        cli.load_evaluation(path)

    assert RAW_PAYLOAD not in str(caught.value)
    assert caught.value.exit_code == 6


class FakeClient:
    response: DecisionResponse

    def __init__(self, *args, **kwargs) -> None:
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args) -> None:
        pass

    def decision(self, run_id: str) -> DecisionResponse:
        return self.response

    def report_url(self, run_id: str) -> str:
        return f"https://eval.test/v1/evaluations/{run_id}"


@pytest.mark.parametrize(
    ("value", "review_args", "expected_exit"),
    [
        ("allowed", [], 0),
        ("blocked", [], 1),
        ("needs_review", [], 2),
        ("needs_review", ["--review-exit-code", "1"], 1),
        ("pending", [], 3),
    ],
)
def test_cli_decision_exit_codes(monkeypatch, capsys, value: str, review_args: list[str], expected_exit: int) -> None:
    FakeClient.response = DecisionResponse.model_validate(
        {
            "run_id": "run-1",
            "decision": value,
            "state": "running" if value == "pending" else "complete",
            "completed": 1 if value == "pending" else 2,
            "expected": 2,
            "input": RAW_PAYLOAD,
        }
    )
    monkeypatch.setattr(cli, "EvaluationClient", FakeClient)
    monkeypatch.setenv("LLM_EVAL_API_URL", "https://eval.test")
    monkeypatch.setenv("LLM_EVAL_API_KEY", "super-secret")
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    monkeypatch.delenv("PR_NUMBER", raising=False)

    exit_code = cli.main(["decision", "run-1", "--no-publish", *review_args])
    captured = capsys.readouterr()

    assert exit_code == expected_exit
    assert RAW_PAYLOAD not in captured.out + captured.err
    assert "super-secret" not in captured.out + captured.err


def test_cli_without_report_url_withholds_the_authenticated_api_detail_link(
    monkeypatch, capsys
) -> None:
    FakeClient.response = DecisionResponse.model_validate(
        {
            "run_id": "run-1",
            "decision": "allowed",
            "state": "complete",
            "completed": 1,
            "expected": 1,
        }
    )
    monkeypatch.setattr(cli, "EvaluationClient", FakeClient)
    monkeypatch.setenv("LLM_EVAL_API_URL", "https://eval.test")
    monkeypatch.setenv("LLM_EVAL_API_KEY", "super-secret")
    monkeypatch.delenv("LLM_EVAL_REPORT_URL", raising=False)

    exit_code = cli.main(["decision", "run-1", "--no-publish"])
    captured = capsys.readouterr()

    assert exit_code == 0
    assert "run-1" in captured.out
    assert "Open evaluation report" not in captured.out
    assert "https://eval.test/v1/evaluations/run-1" not in captured.out
    assert "withheld" in captured.out


def test_cli_decision_rejects_mismatched_run_id_without_report(monkeypatch, capsys) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/evaluations/run-1/decision"
        return httpx.Response(
            200,
            headers={"X-Correlation-ID": "corr-mismatch"},
            json={
                "run_id": "run-2",
                "decision": "allowed",
                "state": "complete",
                "completed": 1,
                "expected": 1,
            },
        )

    def client(*args, **kwargs) -> EvaluationClient:
        return EvaluationClient(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(cli, "EvaluationClient", client)
    monkeypatch.setenv("LLM_EVAL_API_URL", "https://eval.test")
    monkeypatch.setenv("LLM_EVAL_API_KEY", "super-secret")
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)

    exit_code = cli.main(["decision", "run-1", "--no-publish"])
    captured = capsys.readouterr()

    assert exit_code != 0
    assert captured.out == ""
    assert "run_id_mismatch" in captured.err
    assert "corr-mismatch" in captured.err
    assert "run-2" not in captured.err
    assert "super-secret" not in captured.err


def test_cli_usage_error_has_distinct_exit_code(monkeypatch, capsys) -> None:
    monkeypatch.delenv("LLM_EVAL_API_URL", raising=False)
    monkeypatch.delenv("LLM_EVAL_API_KEY", raising=False)
    assert cli.main(["decision", "run-1"]) == 6
    assert "super-secret" not in capsys.readouterr().err


def test_github_publish_is_opt_in() -> None:
    assert publish_pr_comment("safe markdown", env={}) is False
    assert publish_pr_comment(
        "safe markdown",
        env={"GITHUB_TOKEN": "token", "GITHUB_REPOSITORY": "owner/repo"},
    ) is False


def test_github_publish_uses_only_github_credentials() -> None:
    authorization: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        authorization.append(request.headers["Authorization"])
        return httpx.Response(201, json={"id": 1})

    published = publish_pr_comment(
        "safe markdown",
        env={
            "GITHUB_TOKEN": "github-token",
            "GITHUB_REPOSITORY": "owner/repo",
            "PR_NUMBER": "7",
        },
        transport=httpx.MockTransport(handler),
    )

    assert published is True
    assert authorization == ["Bearer github-token"]


def test_cli_publish_failure_does_not_print_a_stdout_fallback(monkeypatch, capsys) -> None:
    FakeClient.response = DecisionResponse.model_validate(
        {
            "run_id": "run-1",
            "decision": "allowed",
            "state": "complete",
            "completed": 1,
            "expected": 1,
        }
    )

    def fail_publish(markdown: str, *, timeout: float) -> bool:
        raise PublishError(500)

    monkeypatch.setattr(cli, "EvaluationClient", FakeClient)
    monkeypatch.setattr(cli, "publish_pr_comment", fail_publish)
    monkeypatch.setenv("LLM_EVAL_API_URL", "https://eval.test")
    monkeypatch.setenv("LLM_EVAL_API_KEY", "super-secret")

    exit_code = cli.main(["decision", "run-1"])
    captured = capsys.readouterr()

    assert exit_code == 5
    assert captured.out == ""
    assert "Could not publish the GitHub PR comment" in captured.err
    assert "super-secret" not in captured.err


def test_cli_stdout_never_contains_malicious_decision_metadata(monkeypatch, capsys) -> None:
    FakeClient.response = unsafe_decision().model_copy(update={"run_id": "run-1"})
    monkeypatch.setattr(cli, "EvaluationClient", FakeClient)
    monkeypatch.setenv("LLM_EVAL_API_URL", "https://eval.test")
    monkeypatch.setenv("LLM_EVAL_API_KEY", "super-secret")
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)

    exit_code = cli.main(["decision", "run-1", "--no-publish"])
    captured = capsys.readouterr()

    assert exit_code == 0
    for value in UNSAFE_VALUES:
        assert value not in captured.out + captured.err
    assert "[redacted]" in captured.out


def test_cli_github_request_body_never_contains_malicious_metadata(monkeypatch, capsys) -> None:
    FakeClient.response = unsafe_decision().model_copy(update={"run_id": "run-1"})
    bodies: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content)["body"])
        return httpx.Response(201, json={"id": 1})

    def publish(markdown: str, *, timeout: float) -> bool:
        return publish_pr_comment(
            markdown,
            env={
                "GITHUB_TOKEN": "github-token",
                "GITHUB_REPOSITORY": "owner/repo",
                "PR_NUMBER": "7",
            },
            transport=httpx.MockTransport(handler),
            timeout=timeout,
        )

    monkeypatch.setattr(cli, "EvaluationClient", FakeClient)
    monkeypatch.setattr(cli, "publish_pr_comment", publish)
    monkeypatch.setenv("LLM_EVAL_API_URL", "https://eval.test")
    monkeypatch.setenv("LLM_EVAL_API_KEY", "super-secret")
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)

    exit_code = cli.main(["decision", "run-1"])
    captured = capsys.readouterr()

    assert exit_code == 0, captured.err
    assert len(bodies) == 1
    for value in UNSAFE_VALUES:
        assert value not in bodies[0]
    assert "[redacted]" in bodies[0]
    assert "Open evaluation report" not in bodies[0]
    assert "https://eval.test/v1/evaluations/run-1" not in bodies[0]
    assert captured.out == ""


def test_github_publish_rejects_sensitive_markdown_without_a_request() -> None:
    requested = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal requested
        requested = True
        return httpx.Response(201, json={"id": 1})

    with pytest.raises(PublishError):
        publish_pr_comment(
            "api_key=raw-string-key",
            env={
                "GITHUB_TOKEN": "github-token",
                "GITHUB_REPOSITORY": "owner/repo",
                "PR_NUMBER": "7",
            },
            transport=httpx.MockTransport(handler),
        )

    assert requested is False
