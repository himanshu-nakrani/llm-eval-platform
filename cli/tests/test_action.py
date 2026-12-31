from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path


ACTION_PATH = Path(__file__).parents[2] / ".github/actions/eval-gate/action.yml"


def _action_run_step(step_name: str) -> tuple[dict[str, str], str]:
    lines = ACTION_PATH.read_text(encoding="utf-8").splitlines()
    start = lines.index(f"    - name: {step_name}")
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

    expressions = {
        "github.token": "fictitious-github-token",
        "github.repository": "owner/repo",
        "github.event.pull_request.number": "17",
        "inputs.api-key": "fictitious-eval-key",
        "inputs.api-url": "https://eval.test",
        "inputs.evaluation": "evaluation.json",
        "inputs.timeout": "900",
        "inputs.review-exit-code": "2",
        "inputs.poll-interval": "2",
        "inputs.max-poll-interval": "30",
        "inputs.request-timeout": "30",
        "inputs.report-url": "",
    }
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


def test_action_run_step_supplies_the_existing_publisher_environment(tmp_path) -> None:
    action_environment, script = _action_run_step("Run evaluation gate")
    capture_dir = tmp_path / "capture"
    capture_dir.mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    mock_python = bin_dir / "python3"
    mock_python.write_text(
        f"""#!{sys.executable}
import os
from pathlib import Path

import httpx

from llm_eval_ci.github import publish_pr_comment

capture = Path(os.environ["CAPTURE_DIR"])


def handler(request: httpx.Request) -> httpx.Response:
    (capture / "authorization").write_text(
        request.headers["Authorization"], encoding="utf-8"
    )
    (capture / "url").write_text(str(request.url), encoding="utf-8")
    return httpx.Response(201, json={{"id": 1}})


published = publish_pr_comment(
    "safe markdown", transport=httpx.MockTransport(handler)
)
(capture / "published").write_text(str(published), encoding="utf-8")
""",
        encoding="utf-8",
    )
    mock_python.chmod(0o755)

    environment = os.environ.copy()
    for name in (
        "GITHUB_TOKEN",
        "GH_TOKEN",
        "GITHUB_REPOSITORY",
        "LLM_EVAL_PR_NUMBER",
        "PR_NUMBER",
        "GITHUB_PR_NUMBER",
    ):
        environment.pop(name, None)
    environment.update(action_environment)
    environment["PATH"] = f"{bin_dir}:{environment['PATH']}"
    environment["CAPTURE_DIR"] = str(capture_dir)
    cli_src = Path(__file__).parents[1] / "src"
    environment["PYTHONPATH"] = os.pathsep.join(
        filter(None, (str(cli_src), environment.get("PYTHONPATH")))
    )

    completed = subprocess.run(
        ["bash", "-c", script],
        env=environment,
        capture_output=True,
        text=True,
        check=True,
    )

    assert (capture_dir / "published").read_text(encoding="utf-8") == "True"
    assert (capture_dir / "authorization").read_text(encoding="utf-8") == "Bearer fictitious-github-token"
    assert (capture_dir / "url").read_text(encoding="utf-8") == (
        "https://api.github.com/repos/owner/repo/issues/17/comments"
    )
    assert "fictitious-github-token" not in completed.stdout + completed.stderr
    assert "fictitious-eval-key" not in completed.stdout + completed.stderr
