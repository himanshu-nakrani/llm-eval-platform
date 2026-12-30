from __future__ import annotations

import json

import httpx
import pytest

from llm_eval_ci import cli
from llm_eval_ci.errors import UsageError
from llm_eval_ci.github import publish_pr_comment
from llm_eval_ci.models import DecisionResponse
from llm_eval_ci.report import render_markdown


RAW_PAYLOAD = "RAW CUSTOMER INPUT: policy secret and private output"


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


def test_markdown_redacts_api_key_from_metadata() -> None:
    decision = DecisionResponse.model_validate(
        {
            "run_id": "run_super-secret",
            "decision": "allowed",
            "state": "complete",
            "completed": 1,
            "expected": 1,
        }
    )
    markdown = render_markdown(decision, "https://reports.test/run", secrets=["super-secret"])
    assert "super-secret" not in markdown
    assert "***" in markdown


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
