"""Synchronous HTTP client with idempotent submission and bounded polling."""

from __future__ import annotations

import hashlib
import json
import math
import random
import time
from dataclasses import dataclass
from typing import Any, Callable, Mapping
from urllib.parse import quote, urlsplit, urlunsplit

import httpx
from pydantic import BaseModel, ValidationError

from .errors import (
    EXIT_ALLOWED,
    EXIT_BLOCKED,
    EXIT_INCOMPLETE,
    EXIT_REVIEW,
    APIError,
    EvaluationTimeout,
    IdempotencyConflict,
    UsageError,
)
from .models import DecisionResponse, EvaluationRequest, SubmitResponse
from .security import sanitize_http_url, validate_run_id

_TRANSIENT_STATUSES = {408, 425, 429, 500, 502, 503, 504}
_TERMINAL_RUN_STATES = {"complete", "failed"}


def _finite_positive(value: float, name: str) -> float:
    result = float(value)
    if not math.isfinite(result) or result <= 0:
        raise UsageError(f"{name} must be a finite number greater than zero")
    return result


def _validate_header_value(value: str, name: str, *, max_length: int | None = None) -> None:
    if (
        not value
        or value != value.strip()
        or not value.isascii()
        or any(ord(character) < 33 or ord(character) == 127 for character in value)
        or (max_length is not None and len(value) > max_length)
    ):
        suffix = f" and at most {max_length} characters" if max_length is not None else ""
        raise UsageError(f"{name} must be visible ASCII with no whitespace{suffix}")


def normalize_api_url(api_url: str) -> str:
    """Return a safe server root, accepting URLs with or without a trailing /v1."""

    try:
        normalized = sanitize_http_url(api_url.strip())
    except (AttributeError, TypeError, ValueError):
        raise UsageError(
            "API URL must be an HTTP(S) server URL with a hostname and no credentials, query, fragment, or sensitive text"
        ) from None
    parsed = urlsplit(normalized)
    path = parsed.path.rstrip("/")
    if path.endswith("/v1"):
        path = path[: -len("/v1")]
    return urlunsplit((parsed.scheme, parsed.netloc, path, "", "")).rstrip("/")


def _safe_run_id(run_id: str) -> str:
    try:
        return validate_run_id(run_id)
    except ValueError as error:
        raise UsageError(str(error)) from None


def stable_idempotency_key(evaluation: EvaluationRequest | Mapping[str, Any]) -> str:
    """Derive the same key from semantically identical JSON across processes/retries."""

    body = evaluation.canonical_body() if isinstance(evaluation, EvaluationRequest) else evaluation
    try:
        canonical = json.dumps(
            body,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError):
        raise UsageError("Evaluation body must contain finite JSON values") from None
    return "llm-eval-" + hashlib.sha256(canonical).hexdigest()


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 3
    initial_delay: float = 0.5
    max_delay: float = 8.0
    jitter: float = 0.2

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise UsageError("max_attempts must be at least one")
        if not math.isfinite(self.initial_delay) or self.initial_delay < 0:
            raise UsageError("initial_delay must be finite and non-negative")
        if not math.isfinite(self.max_delay) or self.max_delay < 0:
            raise UsageError("max_delay must be finite and non-negative")
        if not math.isfinite(self.jitter) or not 0 <= self.jitter <= 1:
            raise UsageError("jitter must be between zero and one")

    def delay(self, attempt: int, random_source: Callable[[], float], retry_after: str | None) -> float:
        exponential = min(self.max_delay, self.initial_delay * (2**attempt))
        random_value = min(1.0, max(0.0, float(random_source())))
        delay = exponential * (1.0 - self.jitter * random_value)
        if retry_after:
            try:
                server_delay = float(retry_after)
            except ValueError:
                pass
            else:
                if math.isfinite(server_delay) and server_delay >= 0:
                    delay = max(delay, server_delay)
        return delay


@dataclass(frozen=True)
class RunResult:
    run_id: str
    decision: DecisionResponse | None
    expected_cases: int
    exit_code: int
    timed_out: bool = False


def decision_exit_code(decision: DecisionResponse, review_exit_code: int = EXIT_REVIEW) -> int | None:
    """Return a terminal exit code, or None when a pending run should be polled again."""

    if review_exit_code not in {1, 2}:
        raise UsageError("review exit code must be 1 or 2")

    if decision.decision == "pending":
        if decision.completed > decision.expected or decision.state in _TERMINAL_RUN_STATES:
            return EXIT_INCOMPLETE
        return None

    # A terminal-looking answer with a denominator gap is incomplete, never a pass.
    if decision.expected == 0 or decision.completed != decision.expected:
        return EXIT_INCOMPLETE

    if decision.decision == "allowed":
        if decision.state is not None and decision.state != "complete":
            return EXIT_INCOMPLETE
        return EXIT_ALLOWED
    if decision.decision == "blocked":
        return EXIT_BLOCKED
    if decision.decision == "needs_review":
        return review_exit_code
    return EXIT_INCOMPLETE


class EvaluationClient:
    def __init__(
        self,
        api_url: str,
        api_key: str,
        *,
        request_timeout: float = 30.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.api_url = normalize_api_url(api_url)
        self.request_timeout = _finite_positive(request_timeout, "request timeout")
        _validate_header_value(api_key, "API key")
        self._client = httpx.Client(
            headers={"X-API-Key": api_key, "Accept": "application/json"},
            timeout=self.request_timeout,
            follow_redirects=False,
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> EvaluationClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _endpoint(self, path: str) -> str:
        return f"{self.api_url}/v1{path}"

    def report_url(self, run_id: str) -> str:
        safe_run_id = _safe_run_id(run_id)
        return self._endpoint(f"/evaluations/{quote(safe_run_id, safe='')}")

    @staticmethod
    def _correlation_id(response: httpx.Response) -> str | None:
        value = response.headers.get("X-Correlation-ID")
        return value if value else None

    def _error_from_response(self, response: httpx.Response, operation: str) -> APIError:
        code: str | None = None
        correlation_id = self._correlation_id(response)
        try:
            body = response.json()
        except (ValueError, json.JSONDecodeError):
            body = None
        if isinstance(body, dict):
            error = body.get("error")
            if isinstance(error, dict):
                raw_code = error.get("code")
                raw_correlation = error.get("correlation_id")
                if isinstance(raw_code, str):
                    code = raw_code
                if isinstance(raw_correlation, str):
                    correlation_id = raw_correlation
        return APIError(
            operation,
            status_code=response.status_code,
            code=code,
            correlation_id=correlation_id,
        )

    @staticmethod
    def _parse_model(response: httpx.Response, model: type[BaseModel], operation: str) -> Any:
        correlation_id = response.headers.get("X-Correlation-ID") or None
        try:
            return model.model_validate(response.json())
        except (ValidationError, ValueError, TypeError):
            raise APIError(
                operation,
                code="invalid_response",
                correlation_id=correlation_id,
            ) from None

    def _request_timeout(
        self,
        operation: str,
        deadline: float | None,
        clock: Callable[[], float],
        run_id: str | None = None,
    ) -> float:
        if deadline is None:
            return self.request_timeout
        remaining = deadline - clock()
        if remaining <= 0:
            raise EvaluationTimeout(operation, run_id)
        return min(self.request_timeout, remaining)

    @staticmethod
    def _sleep(
        delay: float,
        operation: str,
        deadline: float | None,
        clock: Callable[[], float],
        sleeper: Callable[[float], None],
        run_id: str | None = None,
    ) -> None:
        if deadline is not None:
            remaining = deadline - clock()
            if remaining <= 0:
                raise EvaluationTimeout(operation, run_id)
            if delay >= remaining:
                sleeper(max(0.0, remaining))
                raise EvaluationTimeout(operation, run_id)
        if delay > 0:
            sleeper(delay)

    def submit(
        self,
        evaluation: EvaluationRequest,
        *,
        idempotency_key: str | None = None,
        retry_policy: RetryPolicy | None = None,
        deadline: float | None = None,
        sleeper: Callable[[float], None] | None = None,
        clock: Callable[[], float] | None = None,
        random_source: Callable[[], float] | None = None,
    ) -> SubmitResponse:
        policy = retry_policy or RetryPolicy()
        sleep = sleeper or time.sleep
        now = clock or time.monotonic
        random_value = random_source or random.random
        body = evaluation.canonical_body()
        key = idempotency_key or stable_idempotency_key(evaluation)
        _validate_header_value(key, "Idempotency key", max_length=255)

        operation = "Evaluation submission"
        for attempt in range(policy.max_attempts):
            request_timeout = self._request_timeout(operation, deadline, now)
            retry_after: str | None = None
            try:
                response = self._client.post(
                    self._endpoint("/evaluations"),
                    json=body,
                    headers={"Idempotency-Key": key},
                    timeout=request_timeout,
                )
            except httpx.TimeoutException:
                if attempt + 1 == policy.max_attempts:
                    raise EvaluationTimeout(operation) from None
            except httpx.HTTPError:
                if attempt + 1 == policy.max_attempts:
                    raise APIError(operation, code="network_error") from None
            else:
                if response.status_code == 202:
                    return self._parse_model(response, SubmitResponse, operation)
                retry_after = response.headers.get("Retry-After")
                if response.status_code == 409:
                    error = self._error_from_response(response, operation)
                    raise IdempotencyConflict(
                        correlation_id=error.correlation_id,
                        code=error.code,
                    ) from None
                error = self._error_from_response(response, operation)
                if response.status_code not in _TRANSIENT_STATUSES or attempt + 1 == policy.max_attempts:
                    raise error from None

            if attempt + 1 < policy.max_attempts:
                delay = policy.delay(attempt, random_value, retry_after)
                self._sleep(delay, operation, deadline, now, sleep)

        raise APIError(operation, code="retry_exhausted")  # pragma: no cover - loop always exits

    def decision(self, run_id: str, *, timeout: float | None = None) -> DecisionResponse:
        if not run_id:
            raise UsageError("Run ID must be non-empty")
        run_id = _safe_run_id(run_id)
        operation = "Decision request"
        request_timeout = self.request_timeout if timeout is None else _finite_positive(timeout, "request timeout")
        try:
            response = self._client.get(
                self._endpoint(f"/evaluations/{quote(run_id, safe='')}/decision"),
                timeout=request_timeout,
            )
        except httpx.TimeoutException:
            raise EvaluationTimeout(operation, run_id) from None
        except httpx.HTTPError:
            raise APIError(operation, code="network_error") from None
        if response.status_code != 200:
            raise self._error_from_response(response, operation) from None
        current = self._parse_model(response, DecisionResponse, operation)
        if current.run_id != run_id:
            raise APIError(
                operation,
                code="run_id_mismatch",
                correlation_id=self._correlation_id(response),
            ) from None
        return current

    def run(
        self,
        evaluation: EvaluationRequest,
        *,
        idempotency_key: str | None = None,
        timeout: float = 900.0,
        poll_interval: float = 2.0,
        max_poll_interval: float = 30.0,
        jitter: float = 0.2,
        review_exit_code: int = EXIT_REVIEW,
        retry_policy: RetryPolicy | None = None,
        sleeper: Callable[[float], None] | None = None,
        clock: Callable[[], float] | None = None,
        random_source: Callable[[], float] | None = None,
    ) -> RunResult:
        overall_timeout = _finite_positive(timeout, "timeout")
        initial_delay = _finite_positive(poll_interval, "poll interval")
        maximum_delay = _finite_positive(max_poll_interval, "maximum poll interval")
        if not math.isfinite(jitter) or not 0 <= jitter <= 1:
            raise UsageError("jitter must be between zero and one")
        if review_exit_code not in {1, 2}:
            raise UsageError("review exit code must be 1 or 2")

        sleep = sleeper or time.sleep
        now = clock or time.monotonic
        random_value = random_source or random.random
        deadline = now() + overall_timeout
        submission = self.submit(
            evaluation,
            idempotency_key=idempotency_key,
            retry_policy=retry_policy,
            deadline=deadline,
            sleeper=sleep,
            clock=now,
            random_source=random_value,
        )
        run_id = submission.run_id
        last_decision: DecisionResponse | None = None
        attempt = 0

        while True:
            remaining = deadline - now()
            if remaining <= 0:
                return RunResult(run_id, last_decision, submission.expected_cases, EXIT_INCOMPLETE, True)
            try:
                current = self.decision(run_id, timeout=remaining)
            except EvaluationTimeout:
                return RunResult(run_id, last_decision, submission.expected_cases, EXIT_INCOMPLETE, True)
            if current.expected != submission.expected_cases:
                return RunResult(run_id, current, submission.expected_cases, EXIT_INCOMPLETE)
            last_decision = current
            if now() >= deadline:
                return RunResult(run_id, last_decision, submission.expected_cases, EXIT_INCOMPLETE, True)

            exit_code = decision_exit_code(current, review_exit_code)
            if exit_code is not None:
                return RunResult(run_id, current, submission.expected_cases, exit_code)

            exponential = min(maximum_delay, initial_delay * (2**attempt))
            random_value_clipped = min(1.0, max(0.0, float(random_value())))
            delay = max(
                min(0.001, exponential),
                exponential * (1.0 - jitter * random_value_clipped),
            )
            remaining = deadline - now()
            if remaining <= 0:
                return RunResult(run_id, last_decision, submission.expected_cases, EXIT_INCOMPLETE, True)
            sleep_for = min(delay, remaining)
            sleep(sleep_for)
            if sleep_for >= remaining:
                return RunResult(run_id, last_decision, submission.expected_cases, EXIT_INCOMPLETE, True)
            attempt += 1
