from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

ACTION_PATH = Path(__file__).parents[2] / ".github/actions/eval-gate/action.yml"


def _action_run_step(expressions: dict[str, str]) -> tuple[dict[str, str], str]:
    lines = ACTION_PATH.read_text(encoding="utf-8").splitlines()
    start = lines.index("    - name: Run evaluation gate")
    end = next(
        (
            index
            for index in range(start + 1, len(lines))
            if lines[index].startswith("    - name:")
        ),
        len(lines),
    )
    block = lines[start:end]
    run_index = block.index("      run: |")

    environment: dict[str, str] = {}
    for line in block[:run_index]:
        match = re.fullmatch(
            r"        ([A-Z][A-Z0-9_]*): \$\{\{ ([^}]+) \}\}", line
        )
        if match:
            name, expression = match.groups()
            environment[name] = expressions[expression.strip()]

    script_lines: list[str] = []
    for line in block[run_index + 1 :]:
        if line and not line.startswith("        "):
            break
        script_lines.append(line[8:] if line else "")
    return environment, "\n".join(script_lines) + "\n"


def test_action_run_step_invokes_real_cli_with_space_paths_and_safe_output(
    tmp_path: Path,
    scripted_server,
    cli_env: dict[str, str],
    evaluation_body: dict[str, Any],
    decision_factory,
    api_key: str,
    run_id: str,
) -> None:
    # Arrange: execute the Action's actual bash with only loopback HTTP available.
    raw_marker = "RAW CUSTOMER OUTPUT: action-must-not-print-123"

    def responder(request: dict[str, Any]):
        if request["method"] == "POST" and request["path"] == "/v1/evaluations":
            return 202, {
                "run_id": run_id,
                "state": "queued",
                "expected_cases": 1,
            }
        if (
            request["method"] == "GET"
            and request["path"] == f"/v1/evaluations/{run_id}/decision"
        ):
            return 200, decision_factory(
                "allowed",
                raw_output=raw_marker,
                example_case_ids=[raw_marker, "case_safe"],
            )
        return 400, {"error": {"code": "unexpected_request"}}

    server = scripted_server(responder)
    evaluation_dir = tmp_path / "evaluation inputs with spaces"
    evaluation_dir.mkdir()
    evaluation_path = evaluation_dir / "request with spaces.json"
    evaluation_path.write_text(json.dumps(evaluation_body), encoding="utf-8")
    working_dir = tmp_path / "working directory with spaces"
    working_dir.mkdir()

    action_environment, script = _action_run_step(
        {
            "github.token": "",
            "github.repository": "",
            "github.event.pull_request.number": "",
            "inputs.api-key": api_key,
            "inputs.api-url": server.url,
            "inputs.evaluation": str(evaluation_path),
            "inputs.timeout": "2",
            "inputs.review-exit-code": "2",
            "inputs.poll-interval": "0.001",
            "inputs.max-poll-interval": "0.001",
            "inputs.request-timeout": "1",
            "inputs.report-url": "",
        }
    )
    environment = cli_env.copy()
    environment.update(action_environment)
    # Even an accidental publish attempt is confined to the scripted loopback server.
    environment["GITHUB_API_URL"] = server.url
    environment["PATH"] = os.pathsep.join(
        (str(Path(sys.executable).parent), environment.get("PATH", ""))
    )

    # Act
    completed = subprocess.run(
        ["bash", "-c", script],
        cwd=working_dir,
        env=environment,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )

    # Assert: the real run path forwarded the spaced path and emitted only safe metadata.
    output = completed.stdout + completed.stderr
    assert completed.returncode == 0, output
    assert not server.errors
    assert [request["method"] for request in server.requests] == ["POST", "GET"]
    assert json.loads(server.requests[0]["body"]) == evaluation_body
    assert server.requests[0]["headers"].get("idempotency-key", "").startswith(
        "llm-eval-"
    )
    assert "## LLM evaluation gate: **allowed**" in completed.stdout
    assert f"`{run_id}`" in completed.stdout
    assert "case_safe" in completed.stdout
    assert api_key not in output
    assert raw_marker not in output
    assert str(evaluation_path) not in output
