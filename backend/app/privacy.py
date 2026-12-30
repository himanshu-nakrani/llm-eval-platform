"""Second-pass privacy filters for data crossing the persistence boundary.

The filter is deliberately applied again by the fixture service, rather than
relied upon only at the API boundary.  It never logs the value being filtered.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

REDACTED_VALUE = "[REDACTED]"
REDACTED_EMAIL = "[REDACTED_EMAIL]"


@dataclass(frozen=True, slots=True)
class SanitizationResult:
    """Sanitized JSON-like content and the number of fields changed."""

    content: Any
    dropped_fields: int = 0
    redacted_fields: int = 0

    @property
    def sanitized_content(self) -> Any:
        """Make the returned content explicit at call sites."""

        return self.content


# Camel-case keys are normalized before matching so apiKey and api_key have
# the same behaviour.  Usage counters are allowlisted before token matching.
_ACRONYM_BOUNDARY = re.compile(r"([A-Z]+)([A-Z][a-z])")
_CAMEL_CASE_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_NON_KEY_CHARACTER = re.compile(r"[^A-Za-z0-9]+")

_BENIGN_TOKEN_USAGE_KEYS = frozenset(
    {
        "tokens_in",
        "tokens_out",
        "token_usage",
        "tokens_used",
        "token_count",
        "tokens_count",
        "total_tokens",
        "prompt_tokens",
        "completion_tokens",
        "input_tokens",
        "output_tokens",
        "cached_tokens",
        "reasoning_tokens",
        "tokens_total",
        "usage_tokens",
        "max_tokens",
        "min_tokens",
        "max_output_tokens",
        "max_prompt_tokens",
        "token_limit",
        "tokens_limit",
        "token_budget",
    }
)

_SENSITIVE_KEY_PARTS = frozenset(
    {
        "auth",
        "authentication",
        "authorization",
        "credential",
        "credentials",
        "cookie",
        "cookies",
        "header",
        "headers",
        "password",
        "passwords",
        "passwd",
        "passphrase",
        "pwd",
        "secret",
        "secrets",
        "token",
        "tokens",
    }
)

_SENSITIVE_EXACT_KEYS = frozenset(
    {
        "api_key",
        "apikey",
        "api_keys",
        "apikeys",
        "x_api_key",
        "xapikey",
        "access_key",
        "private_key",
        "secret_key",
        "client_secret",
        "jwt",
        "jwt_token",
        "key",
    }
)


def _normalize_key(key: Any) -> str:
    normalized = _ACRONYM_BOUNDARY.sub(r"\1_\2", str(key))
    normalized = _CAMEL_CASE_BOUNDARY.sub("_", normalized)
    normalized = _NON_KEY_CHARACTER.sub("_", normalized)
    return normalized.strip("_").lower()


def _is_benign_usage_key(normalized: str) -> bool:
    if normalized in _BENIGN_TOKEN_USAGE_KEYS:
        return True
    # Also retain explicitly grouped usage counters, without allowlisting
    # similarly named authentication fields such as auth_tokens_in.
    return normalized.startswith("usage_") and normalized[6:] in _BENIGN_TOKEN_USAGE_KEYS


def _is_sensitive_key(key: Any) -> bool:
    normalized = _normalize_key(key)
    if not normalized or _is_benign_usage_key(normalized):
        return False
    if normalized in _SENSITIVE_EXACT_KEYS:
        return True

    parts = set(normalized.split("_"))
    if parts & _SENSITIVE_KEY_PARTS:
        return True
    if "api" in parts and "key" in parts:
        return True
    if "key" in parts and parts & {
        "access",
        "client",
        "encryption",
        "private",
        "secret",
        "signing",
    }:
        return True
    return False


# These expressions operate on strings only after mapping keys have been
# classified.  Assignment values may be quoted, and auth/cookie lines are
# redacted as a whole so a bearer value cannot survive a second expression.
_BEARER_OR_BASIC = re.compile(
    r"\b(?:bearer|basic)\s+[^\s,;]+", re.IGNORECASE
)
_AUTH_OR_COOKIE_LINE = re.compile(
    r"(\b(?:authorization|proxy[-_ ]authorization|cookie|set[-_ ]cookie|auth)\b\s*:\s*)[^\r\n]*",
    re.IGNORECASE,
)
_SENSITIVE_ASSIGNMENT = re.compile(
    r"(\b(?:api[_ -]?key|apikey|x[_ -]?api[_ -]?key|access[_ -]?key|"
    r"secret[_ -]?key|private[_ -]?key|client[_ -]?secret|password|passwd|"
    r"passphrase|pwd|secret|token|access[_ -]?token|refresh[_ -]?token|"
    r"auth[_ -]?token|api[_ -]?token|session[_ -]?token|key|credentials?)\b\s*[:=]\s*)"
    r"(\"[^\"]*\"|'[^']*'|[^\s,;]+)",
    re.IGNORECASE,
)
_RAW_API_KEY = re.compile(
    r"\b(?:sk|pk)(?:[_-](?:live|test))?[_-][A-Za-z0-9][A-Za-z0-9_-]{2,}\b",
    re.IGNORECASE,
)
_JWT = re.compile(
    r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b"
)
_EMAIL = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE)
_URL_CREDENTIALS = re.compile(r"\b(https?://)[^/\s:@]+:[^/\s@]+@", re.IGNORECASE)


def _redact_string(value: str) -> tuple[str, bool]:
    redacted = _AUTH_OR_COOKIE_LINE.sub(
        lambda match: match.group(1) + REDACTED_VALUE, value
    )
    redacted = _BEARER_OR_BASIC.sub(
        lambda match: match.group(0).split()[0] + " " + REDACTED_VALUE,
        redacted,
    )
    redacted = _SENSITIVE_ASSIGNMENT.sub(
        lambda match: match.group(1) + REDACTED_VALUE, redacted
    )
    redacted = _RAW_API_KEY.sub(REDACTED_VALUE, redacted)
    redacted = _JWT.sub(REDACTED_VALUE, redacted)
    redacted = _URL_CREDENTIALS.sub(
        lambda match: match.group(1) + REDACTED_VALUE + "@", redacted
    )
    redacted = _EMAIL.sub(REDACTED_EMAIL, redacted)
    return redacted, redacted != value


class _Sanitizer:
    def __init__(self) -> None:
        self.dropped_fields = 0
        self.redacted_fields = 0

    def sanitize(self, value: Any) -> Any:
        if isinstance(value, Mapping):
            sanitized: dict[Any, Any] = {}
            for key, item in value.items():
                if _is_sensitive_key(key):
                    # Do not recurse into a dropped value: besides avoiding
                    # unnecessary work, this ensures nested secrets are not
                    # copied into a temporary sanitized mapping.
                    self.dropped_fields += 1
                    continue
                sanitized[key] = self.sanitize(item)
            return sanitized
        if isinstance(value, list):
            return [self.sanitize(item) for item in value]
        if isinstance(value, tuple):
            return [self.sanitize(item) for item in value]
        if isinstance(value, str):
            sanitized, changed = _redact_string(value)
            if changed:
                self.redacted_fields += 1
            return sanitized
        return value


def sanitize_sensitive_data(content: Any) -> SanitizationResult:
    """Recursively drop sensitive fields and redact sensitive string patterns.

    Mapping entries with sensitive names are dropped.  Strings in all other
    fields are scanned for authorization, API-key, JWT, URL-credential, and
    email patterns.  Each changed string counts as one redacted field; each
    dropped mapping entry counts as one dropped field.
    """

    sanitizer = _Sanitizer()
    sanitized = sanitizer.sanitize(content)
    return SanitizationResult(
        content=sanitized,
        dropped_fields=sanitizer.dropped_fields,
        redacted_fields=sanitizer.redacted_fields,
    )


_SENSITIVE_TEXT_PARTS = frozenset(
    {
        "api",
        "apikey",
        "auth",
        "authentication",
        "authorization",
        "bearer",
        "cookie",
        "credential",
        "credentials",
        "customer",
        "header",
        "headers",
        "jwt",
        "key",
        "pk",
        "password",
        "passwd",
        "private",
        "raw",
        "secret",
        "session",
        "sk",
        "token",
    }
)


def contains_sensitive_text(value: Any) -> bool:
    """Return whether an identifier/metadata value needs governance review.

    Character-shape checks alone cannot establish that an adapter-supplied
    value is opaque. Combine normalized sensitive-token detection with the
    same credential/email patterns used by the recursive sanitizer.
    """

    if not isinstance(value, str) or not value:
        return False
    parts = set(_normalize_key(value).split("_"))
    if parts & _SENSITIVE_TEXT_PARTS:
        return True
    _, changed = _redact_string(value)
    return changed


def sanitize_content(content: Any) -> SanitizationResult:
    """Alias with a content-oriented name for trace and dataset callers."""

    return sanitize_sensitive_data(content)


__all__ = [
    "REDACTED_EMAIL",
    "REDACTED_VALUE",
    "SanitizationResult",
    "contains_sensitive_text",
    "sanitize_content",
    "sanitize_sensitive_data",
]
