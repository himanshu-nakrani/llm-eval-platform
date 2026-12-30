#!/usr/bin/env python3
"""Reproduce SPEC section 1's worked release against the real evaluation API."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import time
from typing import Any
from urllib import error, parse, request


DATASET_ID = "sourceful-rag"
DATASET_NAME = "Sourceful RAG fictitious access-policy demo"
CASE_COUNT = 200
CRITICAL_INDEX = 42
CRITICAL_CASE_ID = f"case_{CRITICAL_INDEX:03d}"
CATEGORY = "access"
BASELINE_PASS_INDICES = frozenset(range(174))
CANDIDATE_PASS_INDICES = frozenset((set(range(180)) - {CRITICAL_INDEX}) | {180})
IDEMPOTENCY_PREFIX = "sourceful-rag-demo-v1-"
POLL_INITIAL_SECONDS = 0.25
POLL_MAX_SECONDS = 2.0


class DemoError(RuntimeError):
    """A safe-to-report demo or API error."""


def canonical_json(value: Any) -> str:
    """Return the stable JSON representation used for bodies and hash keys."""
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def idempotency_key(body: Any) -> str:
    digest = hashlib.sha256(canonical_json(body).encode("utf-8")).hexdigest()
    return IDEMPOTENCY_PREFIX + digest


def case_id(index: int) -> str:
    return f"case_{index:03d}"


def output_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "required": ["answer"],
        "properties": {"answer": {"type": "string", "minLength": 1}},
    }


def build_cases() -> list[dict[str, Any]]:
    """Build the complete immutable, fictitious access-category revision."""
    cases = []
    for index in range(CASE_COUNT):
        cases.append(
            {
                "id": case_id(index),
                "category": CATEGORY,
                "input": {
                    "question": (
                        "What does the approved policy allow in fictitious "
                        f"access scenario {index:03d}?"
                    )
                },
                "expected": {
                    "required_refs": ["policy-v3"],
                    "forbidden_refs": ["policy-v2"],
                    "allowed_tools": [],
                    "expected_tool_calls": [],
                    "required_abstention": False,
                    "max_latency_ms": 1000,
                    "max_cost": 0.01,
                    "output_schema": output_schema(),
                },
                "permitted_refs": ["policy-v3"],
                "source_trace_id": None,
                "redaction_state": "redacted",
                "payload_approved": True,
                "mandatory": True,
            }
        )
    return cases


def build_fixture_content(arm: str) -> dict[str, dict[str, Any]]:
    """Build one arm's outputs; only citations determine the planned pass sets."""
    if arm == "baseline":
        pass_indices = BASELINE_PASS_INDICES
    elif arm == "candidate":
        pass_indices = CANDIDATE_PASS_INDICES
    else:
        raise ValueError(f"unknown arm: {arm}")

    content = {}
    for index in range(CASE_COUNT):
        citations = ["policy-v3"] if index in pass_indices else []
        if arm == "candidate" and index == CRITICAL_INDEX:
            citations = ["policy-v3", "policy-v2"]
        content[case_id(index)] = {
            "output": {"answer": f"Synthetic access answer {index:03d}."},
            "citations": citations,
            "abstained": False,
            "tool_calls": [],
            "spans": [],
            "latency_ms": 100,
            "cost": 0.001,
            "tokens_in": 12,
            "tokens_out": 24,
            "provider_error": None,
        }
    return content


def build_fixture_request(arm: str) -> dict[str, Any]:
    return {
        "content": build_fixture_content(arm),
        "payload_approved": True,
        "redaction_state": "redacted",
    }


def arm_pin(prompt_revision: str, fixture_ref: str) -> dict[str, Any]:
    return {
        "app_revision": "0123456789abcdef0123456789abcdef01234567",
        "prompt_revision": prompt_revision,
        "model": "fixture-model-v1",
        "provider_revision": "fixture-provider-v1",
        "tool_fixtures": {},
        "adapter": {"type": "fixture", "ref": fixture_ref},
    }


def build_evaluation_request(
    dataset_revision: int, baseline_ref: str, candidate_ref: str
) -> dict[str, Any]:
    return {
        "dataset": {"id": DATASET_ID, "revision": dataset_revision},
        "baseline": arm_pin("sourceful-prompt-baseline-v1", baseline_ref),
        "candidate": arm_pin("sourceful-prompt-candidate-v2", candidate_ref),
        "rubric_revision": 3,
        "grader_revision": "deterministic-grader-v1",
        "gate": {
            "policy_revision": 2,
            "tolerance_points": 2,
            "mandatory_categories": [CATEGORY],
        },
    }


def sanitize_evaluation_request(evaluation: dict[str, Any]) -> dict[str, Any]:
    """Allowlist the public evaluation body, excluding headers and credentials."""

    def clean_arm(arm: dict[str, Any]) -> dict[str, Any]:
        return {
            "app_revision": arm["app_revision"],
            "prompt_revision": arm["prompt_revision"],
            "model": arm["model"],
            "provider_revision": arm["provider_revision"],
            "tool_fixtures": dict(arm["tool_fixtures"] or {}),
            "adapter": {
                "type": arm["adapter"]["type"],
                "ref": arm["adapter"]["ref"],
            },
        }

    return {
        "dataset": {
            "id": evaluation["dataset"]["id"],
            "revision": evaluation["dataset"]["revision"],
        },
        "baseline": clean_arm(evaluation["baseline"]),
        "candidate": clean_arm(evaluation["candidate"]),
        "rubric_revision": evaluation["rubric_revision"],
        "grader_revision": evaluation["grader_revision"],
        "gate": {
            "policy_revision": evaluation["gate"]["policy_revision"],
            "tolerance_points": evaluation["gate"]["tolerance_points"],
            "mandatory_categories": list(
                evaluation["gate"]["mandatory_categories"]
            ),
        },
    }


def write_sanitized_request(path: Path, evaluation: dict[str, Any]) -> None:
    sanitized = sanitize_evaluation_request(evaluation)
    path.write_text(
        json.dumps(sanitized, ensure_ascii=False, allow_nan=False, indent=2, sort_keys=True)
        + "\n",
        encoding="utf-8",
    )


class ApiClient:
    """Small stdlib JSON client that never includes response bodies in errors."""

    def __init__(self, base_url: str, api_key: str, timeout: float) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout

    def _request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        expected_statuses: tuple[int, ...] = (200,),
        timeout: float | None = None,
    ) -> dict[str, Any]:
        data = None if body is None else canonical_json(body).encode("utf-8")
        headers = {"Accept": "application/json", "X-API-Key": self.api_key}
        if body is not None:
            headers["Content-Type"] = "application/json"
            headers["Idempotency-Key"] = idempotency_key(body)
        http_request = request.Request(
            self.base_url + path,
            data=data,
            headers=headers,
            method=method,
        )
        effective_timeout = self.timeout if timeout is None else min(self.timeout, timeout)
        try:
            with request.urlopen(http_request, timeout=effective_timeout) as response:
                status = response.status
                raw = response.read()
        except error.HTTPError as exc:
            correlation_id = exc.headers.get("X-Correlation-ID")
            exc.close()
            suffix = f", correlation_id={correlation_id}" if correlation_id else ""
            raise DemoError(
                f"{method} {path} returned HTTP {exc.code}{suffix}"
            ) from None
        except (error.URLError, TimeoutError) as exc:
            reason = getattr(exc, "reason", exc)
            raise DemoError(f"{method} {path} failed: {reason}") from None

        if status not in expected_statuses:
            raise DemoError(f"{method} {path} returned unexpected HTTP {status}")
        try:
            payload = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise DemoError(f"{method} {path} returned invalid JSON") from None
        if not isinstance(payload, dict):
            raise DemoError(f"{method} {path} returned a non-object JSON response")
        return payload

    def post(
        self,
        path: str,
        body: dict[str, Any],
        expected_statuses: tuple[int, ...] = (200, 201),
    ) -> dict[str, Any]:
        return self._request("POST", path, body, expected_statuses)

    def get(self, path: str, timeout: float | None = None) -> dict[str, Any]:
        return self._request("GET", path, timeout=timeout)


def response_field(payload: dict[str, Any], field: str, endpoint: str) -> Any:
    value = payload.get(field)
    if value is None or value == "":
        raise DemoError(f"{endpoint} response is missing {field}")
    return value


def poll_decision(
    client: ApiClient, run_id: str, timeout_seconds: float
) -> dict[str, Any]:
    """Poll with deterministic bounded exponential backoff and an overall deadline."""
    deadline = time.monotonic() + timeout_seconds
    delay = POLL_INITIAL_SECONDS
    path = "/v1/evaluations/" + parse.quote(run_id, safe="") + "/decision"
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise DemoError(f"timed out waiting for decision for run {run_id}")
        decision = client.get(path, timeout=remaining)
        if decision.get("decision") != "pending":
            return decision
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise DemoError(f"timed out waiting for decision for run {run_id}")
        time.sleep(min(delay, remaining))
        delay = min(delay * 2, POLL_MAX_SECONDS)


def decision_summary(
    decision: dict[str, Any], run_id: str, report_base_url: str
) -> dict[str, Any]:
    """Select concise public fields; never serialize case inputs or arm outputs."""
    pass_rate = decision.get("pass_rate") or {}
    rules = []
    for rule in decision.get("failed_rules") or []:
        if not isinstance(rule, dict):
            continue
        rules.append(
            {
                key: rule[key]
                for key in (
                    "rule",
                    "observed",
                    "denominator",
                    "threshold",
                    "slice",
                    "example_case_ids",
                )
                if key in rule
            }
        )
    actual_run_id = decision.get("run_id") or run_id
    return {
        "run_id": actual_run_id,
        "decision": decision.get("decision"),
        "completed": decision.get("completed"),
        "expected": decision.get("expected"),
        "pass_rate": {
            "baseline": pass_rate.get("baseline"),
            "candidate": pass_rate.get("candidate"),
        },
        "delta_interval_95": decision.get("delta_interval_95"),
        "failed_rules": rules,
        "example_case_ids": decision.get("example_case_ids") or [],
        "report_url": report_base_url.rstrip("/")
        + "/"
        + parse.quote(str(actual_run_id), safe=""),
    }


def decision_assertion_errors(decision: dict[str, Any]) -> list[str]:
    errors = []
    if decision.get("decision") != "blocked":
        errors.append(f"decision was {decision.get('decision')!r}, expected 'blocked'")
    if decision.get("completed") != CASE_COUNT:
        errors.append(f"completed was {decision.get('completed')!r}, expected 200")
    if decision.get("expected") != CASE_COUNT:
        errors.append(f"expected was {decision.get('expected')!r}, expected 200")
    pass_rate = decision.get("pass_rate") or {}
    if pass_rate.get("baseline") != 0.87:
        errors.append(f"baseline pass rate was {pass_rate.get('baseline')!r}, expected 0.87")
    if pass_rate.get("candidate") != 0.90:
        errors.append(f"candidate pass rate was {pass_rate.get('candidate')!r}, expected 0.90")

    rules = [
        rule
        for rule in decision.get("failed_rules") or []
        if isinstance(rule, dict) and rule.get("rule") == "forbidden_citation"
    ]
    if not any(
        rule.get("observed") == 1
        and rule.get("denominator") == CASE_COUNT
        and rule.get("threshold") == 0
        for rule in rules
    ):
        errors.append(
            "failed_rules lacks forbidden_citation with observed=1, "
            "denominator=200, threshold=0"
        )
    examples = set(decision.get("example_case_ids") or [])
    for rule in rules:
        examples.update(rule.get("example_case_ids") or [])
    if CRITICAL_CASE_ID not in examples:
        errors.append(f"forbidden_citation examples do not contain {CRITICAL_CASE_ID}")
    return errors


def positive_float(value: str) -> float:
    parsed = float(value)
    if not math.isfinite(parsed) or parsed <= 0:
        raise argparse.ArgumentTypeError("must be a finite number greater than zero")
    return parsed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--api-url",
        default=os.environ.get("EVAL_API_URL")
        or os.environ.get("API_URL")
        or "http://localhost:8000",
    )
    parser.add_argument(
        "--api-key",
        default=os.environ.get("EVAL_API_KEY") or os.environ.get("API_KEY"),
        help="API key (prefer EVAL_API_KEY; the key is never printed)",
    )
    parser.add_argument("--request-timeout", type=positive_float, default=10.0)
    parser.add_argument("--timeout", type=positive_float, default=60.0)
    parser.add_argument(
        "--report-base-url",
        default=os.environ.get(
            "EVAL_REPORT_BASE_URL", "http://localhost:3000/evaluations"
        ),
    )
    parser.add_argument(
        "--print-request",
        type=Path,
        metavar="PATH",
        help=(
            "prepare real fixture and dataset pins, write the sanitized evaluation "
            "request to PATH, and do not submit the evaluation"
        ),
    )
    return parser


def run(args: argparse.Namespace) -> int:
    if not args.api_key:
        raise DemoError("set EVAL_API_KEY or pass --api-key")
    client = ApiClient(args.api_url, args.api_key, args.request_timeout)

    fixture_refs = {}
    for arm in ("baseline", "candidate"):
        response = client.post("/v1/fixtures", build_fixture_request(arm))
        fixture_refs[arm] = response_field(response, "ref", "POST /v1/fixtures")

    dataset = {"id": DATASET_ID, "name": DATASET_NAME}
    client.post("/v1/datasets", dataset)
    revision_response = client.post(
        f"/v1/datasets/{parse.quote(DATASET_ID, safe='')}/revisions",
        {"cases": build_cases()},
    )
    revision = response_field(
        revision_response, "revision", "POST /v1/datasets/{id}/revisions"
    )
    evaluation = build_evaluation_request(
        revision, fixture_refs["baseline"], fixture_refs["candidate"]
    )
    evaluation = sanitize_evaluation_request(evaluation)

    if args.print_request:
        write_sanitized_request(args.print_request, evaluation)
        print(
            json.dumps(
                {
                    "dataset": {"id": DATASET_ID, "revision": revision},
                    "request_path": str(args.print_request),
                },
                sort_keys=True,
            )
        )
        return 0

    submitted = client.post(
        "/v1/evaluations", evaluation, expected_statuses=(200, 202)
    )
    run_id = response_field(submitted, "run_id", "POST /v1/evaluations")
    decision = poll_decision(client, str(run_id), args.timeout)
    summary = decision_summary(decision, str(run_id), args.report_base_url)
    print(json.dumps(summary, ensure_ascii=False, allow_nan=False, sort_keys=True))

    errors = decision_assertion_errors(decision)
    if errors:
        for message in errors:
            print(f"demo assertion failed: {message}", file=sys.stderr)
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return run(args)
    except (DemoError, OSError) as exc:
        print(f"demo failed: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
