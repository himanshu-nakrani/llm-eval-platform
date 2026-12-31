"""Concise Markdown built exclusively from allowlisted decision metadata."""

from __future__ import annotations

import html
import math
from collections.abc import Callable, Iterable
from typing import Any
from urllib.parse import quote

from .errors import UsageError
from .models import ArmValues, DecisionResponse
from .security import (
    sanitize_http_url,
    validate_case_id,
    validate_category,
    validate_rule,
    validate_run_id,
)

_MAX_FAILED_RULES = 20
_MAX_EXAMPLES = 20
_REDACTION_SENTINEL = "\ue000"
_SAFE_SCALAR_STRINGS = {"pass", "fail", "needs_review", "available"}


def _replace_secrets(
    text: str, secrets: Iterable[str | None], replacement: str
) -> str:
    for secret in sorted((item for item in secrets if item), key=len, reverse=True):
        text = text.replace(secret, replacement)
    return text


def redact_secrets(text: str, secrets: Iterable[str | None]) -> str:
    return _replace_secrets(text, secrets, "***")


def _clean(value: Any, secrets: tuple[str, ...]) -> str:
    text = " ".join(str(value).split()).replace(_REDACTION_SENTINEL, "")
    text = _replace_secrets(text, secrets, _REDACTION_SENTINEL)
    text = html.escape(text, quote=True)
    replacements = {
        "\\": "\\\\",
        "`": "&#96;",
        "*": "&#42;",
        "[": "&#91;",
        "]": "&#93;",
        "|": "\\|",
    }
    for source, replacement in replacements.items():
        text = text.replace(source, replacement)
    return text.replace(_REDACTION_SENTINEL, "***")


def _code(value: Any, secrets: tuple[str, ...]) -> str:
    return f"`{_clean(value, secrets)}`"


def _metadata(
    value: Any,
    secrets: tuple[str, ...],
    validator: Callable[[Any], str],
    *,
    code: bool = False,
) -> str:
    try:
        safe_value = validator(value)
    except (TypeError, ValueError):
        rendered = "[redacted]"
    else:
        rendered = _clean(safe_value, secrets)
    return f"`{rendered}`" if code else rendered


def _scalar(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return format(value, ".15g") if math.isfinite(value) else "—"
    if isinstance(value, str) and value in _SAFE_SCALAR_STRINGS:
        return value
    # Arbitrary strings, objects, and arrays may contain raw evidence.
    return "—"


def _examples(values: list[str], secrets: tuple[str, ...]) -> str:
    if not values:
        return "—"
    shown = ", ".join(
        _metadata(value, secrets, validate_case_id, code=True)
        for value in values[:_MAX_EXAMPLES]
    )
    omitted = len(values) - _MAX_EXAMPLES
    if omitted > 0:
        shown += f", … (+{omitted} more)"
    return shown


def _validate_report_url(url: str, secrets: tuple[str, ...]) -> str:
    try:
        return sanitize_http_url(url, secrets=secrets)
    except ValueError:
        raise UsageError(
            "Report URL must be an absolute HTTP(S) URL with a hostname and no userinfo, query, fragment, or sensitive text"
        ) from None


def resolve_report_url(
    api_report_url: str,
    run_id: str,
    template: str | None,
    secrets: tuple[str, ...],
) -> str | None:
    """Resolve an explicit web template, never an authenticated API detail URL."""

    try:
        safe_run_id = validate_run_id(run_id)
    except ValueError as error:
        raise UsageError(str(error)) from None
    if not template:
        return None
    encoded_id = quote(safe_run_id, safe="")
    if "{run_id}" in template:
        url = template.replace("{run_id}", encoded_id)
    else:
        url = f"{template.rstrip('/')}/{encoded_id}"
    return _validate_report_url(url, secrets)


def _report_link(url: str, secrets: tuple[str, ...]) -> str:
    safe_url = html.escape(redact_secrets(url, secrets), quote=True).replace(" ", "%20")
    return f"[Open evaluation report](<{safe_url}>)"


def _report_line(report_url: str | None, secrets: tuple[str, ...]) -> str:
    if report_url is None:
        return "- **Report:** withheld; no explicit web report URL template was configured"
    safe_url = _validate_report_url(report_url, secrets)
    return f"- **Report:** {_report_link(safe_url, secrets)}"


def _arm_summary(values: ArmValues | None, *, unit: str = "") -> str:
    if values is None:
        return "—"
    baseline = _scalar(values.baseline)
    candidate = _scalar(values.candidate)
    suffix = f" {unit}" if unit else ""
    return f"baseline {baseline}{suffix}; candidate {candidate}{suffix}"


def render_markdown(
    decision: DecisionResponse,
    report_url: str | None,
    *,
    secrets: Iterable[str | None] = (),
    exit_code: int | None = None,
) -> str:
    """Render a report without pass-rate inference or raw case/payload fields."""

    secret_tuple = tuple(item for item in secrets if item)
    heading = _clean(decision.decision, secret_tuple)
    if exit_code == 3:
        heading = f"incomplete (API decision: {heading})"
    lines = [
        f"## LLM evaluation gate: **{heading}**",
        "",
        f"- **Run:** {_metadata(decision.run_id, secret_tuple, validate_run_id, code=True)}",
        f"- **Completed / expected:** {_clean(decision.completed, secret_tuple)} / {_clean(decision.expected, secret_tuple)}",
        _report_line(report_url, secret_tuple),
        "",
        "### Failed rules",
        "",
    ]

    if decision.failed_rules:
        lines.extend(
            [
                "| Rule | Threshold | Observed | Denominator | Slice | Example case IDs |",
                "| --- | ---: | ---: | ---: | --- | --- |",
            ]
        )
        for rule in decision.failed_rules[:_MAX_FAILED_RULES]:
            lines.append(
                "| "
                + " | ".join(
                    [
                        _metadata(rule.rule, secret_tuple, validate_rule),
                        _scalar(rule.threshold),
                        _scalar(rule.observed),
                        _scalar(rule.denominator),
                        _metadata(rule.slice, secret_tuple, validate_category)
                        if rule.slice is not None
                        else "—",
                        _examples(rule.example_case_ids, secret_tuple),
                    ]
                )
                + " |"
            )
        omitted_rules = len(decision.failed_rules) - _MAX_FAILED_RULES
        if omitted_rules > 0:
            lines.extend(["", f"_{omitted_rules} additional failed rules omitted from this concise comment._"])
    else:
        lines.append("_No failed rules reported._")

    lines.extend(["", "### Example case IDs", "", _examples(decision.example_case_ids, secret_tuple)])
    if decision.delta_interval_95 is not None:
        lower, upper = decision.delta_interval_95
        interval = f"[{_scalar(lower)}, {_scalar(upper)}]"
    else:
        interval = "—"
    lines.extend(
        [
            "",
            "### Comparison",
            "",
            f"- **95% delta interval:** {interval}",
            f"- **Cost per success:** {_arm_summary(decision.cost_per_success)}",
            f"- **p95 latency:** {_arm_summary(decision.p95_latency_ms, unit='ms')}",
            "",
        ]
    )
    return redact_secrets("\n".join(lines), secret_tuple)


def render_timeout_markdown(
    run_id: str,
    report_url: str | None,
    expected_cases: int,
    *,
    secrets: Iterable[str | None] = (),
) -> str:
    """Describe a timeout truthfully when no decision response was received."""

    secret_tuple = tuple(item for item in secrets if item)
    return "\n".join(
        [
            "## LLM evaluation gate: **timeout**",
            "",
            f"- **Run:** {_metadata(run_id, secret_tuple, validate_run_id, code=True)}",
            "- **Decision:** unavailable; polling timed out before a decision response",
            f"- **Completed / expected:** no decision response / {_clean(expected_cases, secret_tuple)}",
            _report_line(report_url, secret_tuple),
            "",
        ]
    )
