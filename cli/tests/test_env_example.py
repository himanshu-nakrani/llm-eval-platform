from __future__ import annotations

from pathlib import Path

from llm_eval_ci import cli


ENV_PATH = Path(__file__).parents[2] / ".env.example"


def _environment_template() -> dict[str, str]:
    values: dict[str, str] = {}
    for raw_line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        name, separator, value = line.partition("=")
        if separator:
            values[name] = value
    return values


def test_env_example_feeds_the_cli_parser_and_retains_demo_variables(monkeypatch) -> None:
    values = _environment_template()
    for name in (
        "LLM_EVAL_API_URL",
        "LLM_EVAL_API_KEY",
        "LLM_EVAL_REPORT_URL",
        "EVAL_API_URL",
        "EVAL_API_KEY",
        "EVAL_REPORT_BASE_URL",
    ):
        monkeypatch.delenv(name, raising=False)
    for name, value in values.items():
        monkeypatch.setenv(name, value)

    args = cli.build_parser().parse_args(["decision", "run-1"])

    assert args.api_url == values["LLM_EVAL_API_URL"]
    assert args.api_key == values["LLM_EVAL_API_KEY"]
    assert args.report_url == values["LLM_EVAL_REPORT_URL"]
    assert values["EVAL_API_URL"] == "http://localhost:8000"
    assert values["EVAL_API_KEY"] == "local-demo-key"
    assert values["EVAL_REPORT_BASE_URL"] == "http://localhost:3000/evaluations"
