from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest


def _invoke(
    launcher: tuple[str, ...],
    arguments: list[str],
    *,
    cwd: Path,
    environment: dict[str, str],
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [*launcher, *arguments],
        cwd=cwd,
        env=environment,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )


def _reverse_object_keys(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _reverse_object_keys(value[key])
            for key in reversed(list(value))
        }
    if isinstance(value, list):
        return [_reverse_object_keys(item) for item in value]
    return value


_PROCESS_CASES = [("module", code) for code in range(7)] + [("console", 0)]


@pytest.mark.parametrize(("launcher_kind", "expected_exit"), _PROCESS_CASES)
def test_real_cli_process_exit_codes_without_retries(
    launcher_kind: str,
    expected_exit: int,
    tmp_path: Path,
    module_launcher: tuple[str, ...],
    console_launcher: tuple[str, ...] | None,
    cli_env: dict[str, str],
    scripted_server,
    evaluation_body: dict[str, Any],
    decision_factory,
    api_key: str,
    run_id: str,
) -> None:
    # Arrange: every run receives a terminal first decision; errors are non-transient.
    if launcher_kind == "console":
        if console_launcher is None:
            pytest.skip("llm-eval-gate console script is not installed")
        launcher = console_launcher
    else:
        launcher = module_launcher
    evaluation_path = tmp_path / f"evaluation exit {expected_exit}.json"
    if expected_exit == 6:
        evaluation_path.write_text('{"dataset":', encoding="utf-8")
    else:
        evaluation_path.write_text(json.dumps(evaluation_body), encoding="utf-8")
    raw_marker = "RAW CUSTOMER OUTPUT: do-not-print-123"

    def responder(request: dict[str, Any]):
        if expected_exit == 6:
            return 400, {"error": {"code": "unexpected_request"}}
        if request["method"] == "POST" and request["path"] == "/v1/evaluations":
            if expected_exit == 4:
                return 409, {
                    "error": {"code": "idempotency_conflict"},
                    "detail": raw_marker,
                }
            if expected_exit == 5:
                return 400, {
                    "error": {"code": "bad_request"},
                    "detail": raw_marker,
                }
            return 202, {
                "run_id": run_id,
                "state": "queued",
                "expected_cases": 1,
            }
        if request["method"] == "GET" and expected_exit in {0, 1, 2, 3}:
            decisions = {0: "allowed", 1: "blocked", 2: "needs_review", 3: "allowed"}
            return 200, decision_factory(
                decisions[expected_exit],
                completed=0 if expected_exit == 3 else 1,
                raw_output=raw_marker,
            )
        return 400, {"error": {"code": "unexpected_request"}}

    server = scripted_server(responder)
    environment = cli_env.copy()
    environment.update(
        LLM_EVAL_API_URL=server.url,
        GITHUB_API_URL=server.url,
    )
    arguments = [
        "--request-timeout",
        "1",
        "run",
        str(evaluation_path),
        "--timeout",
        "2",
        "--poll-interval",
        "0.001",
        "--max-poll-interval",
        "0.001",
        "--jitter",
        "0",
    ]

    # Act
    completed = _invoke(
        launcher,
        arguments,
        cwd=tmp_path,
        environment=environment,
    )

    # Assert: exact request counts also prove that no retry or polling sleep occurred.
    output = completed.stdout + completed.stderr
    assert completed.returncode == expected_exit, output
    assert not server.errors
    expected_methods = (
        []
        if expected_exit == 6
        else ["POST"]
        if expected_exit in {4, 5}
        else ["POST", "GET"]
    )
    assert [request["method"] for request in server.requests] == expected_methods
    assert api_key not in output
    assert raw_marker not in output


def test_submit_processes_share_content_key_and_one_logical_run(
    tmp_path: Path,
    module_launcher: tuple[str, ...],
    cli_env: dict[str, str],
    scripted_server,
    evaluation_body: dict[str, Any],
    api_key: str,
) -> None:
    # Arrange: recursively reverse every object's keys without changing JSON semantics.
    first_path = tmp_path / "first request.json"
    second_path = tmp_path / "second request.json"
    reordered_body = _reverse_object_keys(evaluation_body)
    first_path.write_text(json.dumps(evaluation_body, indent=2), encoding="utf-8")
    second_path.write_text(json.dumps(reordered_body, separators=(",", ":")), encoding="utf-8")
    assert json.loads(first_path.read_text(encoding="utf-8")) == json.loads(
        second_path.read_text(encoding="utf-8")
    )

    logical_runs: dict[str, tuple[str, str]] = {}
    created_run_ids: list[str] = []

    def responder(request: dict[str, Any]):
        if request["method"] != "POST" or request["path"] != "/v1/evaluations":
            return 400, {"error": {"code": "unexpected_request"}}
        body = json.loads(request["body"])
        canonical = json.dumps(
            body,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        key = request["headers"].get("idempotency-key", "")
        existing = logical_runs.get(key)
        if existing is not None and existing[0] != canonical:
            return 409, {"error": {"code": "idempotency_conflict"}}
        if existing is None:
            logical_run_id = f"run-logical-{len(logical_runs) + 1}"
            logical_runs[key] = (canonical, logical_run_id)
            created_run_ids.append(logical_run_id)
        else:
            logical_run_id = existing[1]
        return 202, {
            "run_id": logical_run_id,
            "state": "queued",
            "expected_cases": 1,
        }

    server = scripted_server(responder)
    environment = cli_env.copy()
    environment.update(
        LLM_EVAL_API_URL=server.url,
        GITHUB_API_URL=server.url,
    )

    # Act: independent operating-system processes submit the differently ordered files.
    first = _invoke(
        module_launcher,
        ["--request-timeout", "1", "submit", str(first_path)],
        cwd=tmp_path,
        environment=environment,
    )
    second = _invoke(
        module_launcher,
        ["--request-timeout", "1", "submit", str(second_path)],
        cwd=tmp_path,
        environment=environment,
    )

    # Assert
    assert first.returncode == 0, first.stdout + first.stderr
    assert second.returncode == 0, second.stdout + second.stderr
    expected_output = {
        "run_id": "run-logical-1",
        "state": "queued",
        "expected_cases": 1,
    }
    assert json.loads(first.stdout) == expected_output
    assert json.loads(second.stdout) == expected_output
    canonical = json.dumps(
        evaluation_body,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    expected_key = "llm-eval-" + hashlib.sha256(canonical).hexdigest()
    keys = [request["headers"].get("idempotency-key") for request in server.requests]
    assert keys == [expected_key, expected_key]
    assert created_run_ids == ["run-logical-1"]
    assert len(logical_runs) == 1
    assert [request["path"] for request in server.requests] == [
        "/v1/evaluations",
        "/v1/evaluations",
    ]
    assert not server.errors
    assert api_key not in first.stdout + first.stderr + second.stdout + second.stderr
