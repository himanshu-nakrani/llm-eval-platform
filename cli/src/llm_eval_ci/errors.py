"""Errors whose string representations never contain response bodies or secrets."""

from __future__ import annotations

EXIT_ALLOWED = 0
EXIT_BLOCKED = 1
EXIT_REVIEW = 2
EXIT_INCOMPLETE = 3
EXIT_IDEMPOTENCY_CONFLICT = 4
EXIT_API_ERROR = 5
EXIT_USAGE = 6


def _metadata(value: str | None, *, limit: int = 160) -> str | None:
    if (
        value is None
        or not value
        or len(value) > limit
        or not value.isascii()
        or any(ord(character) < 33 or ord(character) == 127 for character in value)
    ):
        return None
    return value


class CIError(Exception):
    """Base class for an expected, safely reportable CLI failure."""

    exit_code = EXIT_API_ERROR


class UsageError(CIError):
    exit_code = EXIT_USAGE


class EvaluationTimeout(CIError):
    exit_code = EXIT_INCOMPLETE

    def __init__(self, operation: str, run_id: str | None = None) -> None:
        self.operation = operation
        self.run_id = run_id
        subject = f" for run {_metadata(run_id)}" if run_id else ""
        super().__init__(f"Timed out during {operation}{subject}")


class APIError(CIError):
    """An API failure described only by status and correlation metadata."""

    exit_code = EXIT_API_ERROR

    def __init__(
        self,
        operation: str,
        *,
        status_code: int | None = None,
        code: str | None = None,
        correlation_id: str | None = None,
    ) -> None:
        self.operation = operation
        self.status_code = status_code
        self.code = _metadata(code)
        self.correlation_id = _metadata(correlation_id)
        parts = [f"{operation} failed"]
        if status_code is not None:
            parts.append(f"HTTP {status_code}")
        if self.code:
            parts.append(f"code={self.code}")
        if self.correlation_id:
            parts.append(f"correlation_id={self.correlation_id}")
        super().__init__(", ".join(parts))


class IdempotencyConflict(APIError):
    exit_code = EXIT_IDEMPOTENCY_CONFLICT

    def __init__(self, *, correlation_id: str | None = None, code: str | None = None) -> None:
        super().__init__(
            "Evaluation submission conflict: idempotency key was used with a different body",
            status_code=409,
            code=code,
            correlation_id=correlation_id,
        )


class PublishError(CIError):
    exit_code = EXIT_API_ERROR

    def __init__(self, status_code: int | None = None) -> None:
        suffix = f" (HTTP {status_code})" if status_code is not None else ""
        super().__init__(f"Could not publish the GitHub PR comment{suffix}")
