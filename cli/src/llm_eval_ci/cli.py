"""Command-line interface for the evaluation release gate."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Sequence

from pydantic import ValidationError

from . import __version__
from .client import EvaluationClient, decision_exit_code
from .errors import CIError, UsageError
from .github import publish_pr_comment
from .models import DecisionResponse, EvaluationRequest
from .report import redact_secrets, render_markdown, render_timeout_markdown, resolve_report_url


class _ArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        # argparse messages can echo supplied values; do not risk logging case content.
        raise UsageError("Invalid command-line arguments") from None


def _add_common_arguments(parser: argparse.ArgumentParser, *, suppress_defaults: bool = False) -> None:
    parser.add_argument(
        "--api-url",
        default=argparse.SUPPRESS if suppress_defaults else os.environ.get("LLM_EVAL_API_URL"),
        help="Eval server URL (or LLM_EVAL_API_URL); /v1 is optional",
    )
    parser.add_argument(
        "--api-key",
        default=argparse.SUPPRESS if suppress_defaults else os.environ.get("LLM_EVAL_API_KEY"),
        help="Eval API key (prefer LLM_EVAL_API_KEY so it is absent from process arguments)",
    )
    parser.add_argument(
        "--request-timeout",
        type=float,
        default=argparse.SUPPRESS if suppress_defaults else 30.0,
        help="Timeout for each HTTP request in seconds (default: 30)",
    )
    parser.add_argument(
        "--report-url",
        default=argparse.SUPPRESS if suppress_defaults else os.environ.get("LLM_EVAL_REPORT_URL") or None,
        help="Report URL template; {run_id} is replaced, otherwise the run ID is appended",
    )
    parser.add_argument(
        "--no-publish",
        action="store_true",
        default=argparse.SUPPRESS if suppress_defaults else False,
        help="Print Markdown even when GitHub publishing environment variables are present",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = _ArgumentParser(prog="llm-eval-gate", description="Submit and enforce an LLM evaluation gate")
    parser.add_argument("--version", action="version", version=__version__)
    _add_common_arguments(parser)
    subparsers = parser.add_subparsers(dest="command", required=True)

    submit = subparsers.add_parser("submit", help="Submit an evaluation JSON file")
    _add_common_arguments(submit, suppress_defaults=True)
    submit.add_argument("evaluation_json", type=Path, help="Path to the evaluation request JSON")
    submit.add_argument(
        "--idempotency-key",
        default=os.environ.get("LLM_EVAL_IDEMPOTENCY_KEY") or None,
        help="Override the deterministic content-derived idempotency key",
    )

    decision = subparsers.add_parser("decision", help="Fetch and enforce one decision response")
    _add_common_arguments(decision, suppress_defaults=True)
    decision.add_argument("run_id", help="Evaluation run ID")
    decision.add_argument("--review-exit-code", type=int, choices=(1, 2), default=2)

    run = subparsers.add_parser("run", help="Submit, poll, report, and enforce a gate")
    _add_common_arguments(run, suppress_defaults=True)
    run.add_argument("evaluation_json", type=Path, help="Path to the evaluation request JSON")
    run.add_argument(
        "--idempotency-key",
        default=os.environ.get("LLM_EVAL_IDEMPOTENCY_KEY") or None,
        help="Override the deterministic content-derived idempotency key",
    )
    run.add_argument(
        "--timeout",
        type=float,
        default=os.environ.get("LLM_EVAL_TIMEOUT", "900"),
        help="Overall submit-and-poll timeout in seconds (default: 900)",
    )
    run.add_argument(
        "--poll-interval",
        type=float,
        default=os.environ.get("LLM_EVAL_POLL_INTERVAL", "2"),
        help="Initial polling delay in seconds (default: 2)",
    )
    run.add_argument(
        "--max-poll-interval",
        type=float,
        default=os.environ.get("LLM_EVAL_MAX_POLL_INTERVAL", "30"),
        help="Maximum polling delay in seconds (default: 30)",
    )
    run.add_argument(
        "--jitter",
        type=float,
        default=os.environ.get("LLM_EVAL_JITTER", "0.2"),
        help="Backoff jitter fraction from 0 to 1 (default: 0.2)",
    )
    run.add_argument("--review-exit-code", type=int, choices=(1, 2), default=2)
    return parser


def _reject_json_constant(_: str) -> None:
    raise ValueError("non-finite JSON number")


def load_evaluation(path: Path) -> EvaluationRequest:
    try:
        with path.open("r", encoding="utf-8") as handle:
            body = json.load(handle, parse_constant=_reject_json_constant)
    except json.JSONDecodeError as error:
        raise UsageError(f"Evaluation JSON is invalid at line {error.lineno}, column {error.colno}") from None
    except (OSError, UnicodeError, ValueError):
        raise UsageError("Evaluation JSON could not be read as finite UTF-8 JSON") from None
    try:
        return EvaluationRequest.model_validate(body)
    except ValidationError as error:
        # Pydantic errors can contain input values. Report only the count, never locations/values.
        raise UsageError(
            f"Evaluation JSON does not match the contract ({len(error.errors())} validation errors)"
        ) from None


def _publish_or_print(markdown: str, *, no_publish: bool, request_timeout: float) -> None:
    if no_publish:
        print(markdown)
        return
    published = publish_pr_comment(markdown, timeout=request_timeout)
    if not published:
        print(markdown)


def _report(
    decision: DecisionResponse,
    client: EvaluationClient,
    args: argparse.Namespace,
    secrets: tuple[str, ...],
    exit_code: int,
) -> None:
    url = (
        resolve_report_url(
            client.report_url(decision.run_id), decision.run_id, args.report_url, secrets
        )
        if args.report_url
        else None
    )
    markdown = render_markdown(decision, url, secrets=secrets, exit_code=exit_code)
    _publish_or_print(markdown, no_publish=args.no_publish, request_timeout=args.request_timeout)


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    secrets: tuple[str, ...] = ()
    try:
        args = parser.parse_args(argv)
        if not args.api_url or not args.api_key:
            raise UsageError("API URL and API key are required via options or LLM_EVAL_API_URL/LLM_EVAL_API_KEY")
        secrets = tuple(
            value
            for value in (
                args.api_key,
                os.environ.get("GITHUB_TOKEN"),
                os.environ.get("GH_TOKEN"),
            )
            if value
        )
        with EvaluationClient(
            args.api_url,
            args.api_key,
            request_timeout=args.request_timeout,
        ) as client:
            if args.command == "submit":
                evaluation = load_evaluation(args.evaluation_json)
                submission = client.submit(evaluation, idempotency_key=args.idempotency_key)
                safe_output = {
                    "run_id": submission.run_id,
                    "state": submission.state,
                    "expected_cases": submission.expected_cases,
                }
                print(redact_secrets(json.dumps(safe_output, separators=(",", ":")), secrets))
                return 0

            if args.command == "decision":
                current = client.decision(args.run_id)
                exit_code = decision_exit_code(current, args.review_exit_code)
                if exit_code is None:
                    exit_code = 3
                _report(current, client, args, secrets, exit_code)
                if exit_code == 3:
                    print("llm-eval-gate: decision is pending or incomplete", file=sys.stderr)
                return exit_code

            evaluation = load_evaluation(args.evaluation_json)
            result = client.run(
                evaluation,
                idempotency_key=args.idempotency_key,
                timeout=args.timeout,
                poll_interval=args.poll_interval,
                max_poll_interval=args.max_poll_interval,
                jitter=args.jitter,
                review_exit_code=args.review_exit_code,
            )
            if result.decision is not None:
                _report(result.decision, client, args, secrets, result.exit_code)
            else:
                url = (
                    resolve_report_url(
                        client.report_url(result.run_id),
                        result.run_id,
                        args.report_url,
                        secrets,
                    )
                    if args.report_url
                    else None
                )
                markdown = render_timeout_markdown(
                    result.run_id,
                    url,
                    result.expected_cases,
                    secrets=secrets,
                )
                _publish_or_print(
                    markdown,
                    no_publish=args.no_publish,
                    request_timeout=args.request_timeout,
                )
            if result.exit_code == 3:
                reason = "timed out" if result.timed_out else "returned an incomplete decision"
                print(f"llm-eval-gate: evaluation {reason}", file=sys.stderr)
            return result.exit_code
    except CIError as error:
        print(f"llm-eval-gate: {redact_secrets(str(error), secrets)}", file=sys.stderr)
        return error.exit_code


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
