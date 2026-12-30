"""CLI-local URL and opaque-metadata safety checks."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any
from urllib.parse import urlsplit, urlunsplit

_ACRONYM_BOUNDARY = re.compile(r"([A-Z]+)([A-Z][a-z])")
_CAMEL_CASE_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_NON_KEY_CHARACTER = re.compile(r"[^A-Za-z0-9]+")

_SENSITIVE_TEXT_PARTS = frozenset(
    {
        "api",
        "apikey",
        "auth",
        "authentication",
        "authorization",
        "bearer",
        "confidential",
        "cookie",
        "credential",
        "credentials",
        "customer",
        "header",
        "headers",
        "jwt",
        "key",
        "pii",
        "pk",
        "password",
        "passwords",
        "passwd",
        "private",
        "raw",
        "secret",
        "secrets",
        "session",
        "sk",
        "token",
        "tokens",
    }
)

_BEARER_OR_BASIC = re.compile(r"\b(?:bearer|basic)\s+[^\s,;]+", re.IGNORECASE)
_AUTH_OR_COOKIE_LINE = re.compile(
    r"\b(?:authorization|proxy[-_ ]authorization|cookie|set[-_ ]cookie|auth)\b\s*:\s*[^\r\n]*",
    re.IGNORECASE,
)
_SENSITIVE_ASSIGNMENT = re.compile(
    r"\b(?:api[_ -]?key|apikey|x[_ -]?api[_ -]?key|access[_ -]?key|"
    r"secret[_ -]?key|private[_ -]?key|client[_ -]?secret|password|passwd|"
    r"passphrase|pwd|secret|token|access[_ -]?token|refresh[_ -]?token|"
    r"auth[_ -]?token|api[_ -]?token|session[_ -]?token|key|credentials?)"
    r"\b\s*[:=]\s*(\"[^\"]*\"|'[^']*'|[^\s,;]+)",
    re.IGNORECASE,
)
_RAW_API_KEY = re.compile(
    r"\b(?:sk|pk)(?:[_-](?:live|test))?[_-][A-Za-z0-9][A-Za-z0-9_-]{2,}\b",
    re.IGNORECASE,
)
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b")
_EMAIL = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE)
_URL_CREDENTIALS = re.compile(r"\b(https?://)[^/\s:@]+:[^/\s@]+@", re.IGNORECASE)
_SENSITIVE_PATTERNS = (
    _BEARER_OR_BASIC,
    _AUTH_OR_COOKIE_LINE,
    _SENSITIVE_ASSIGNMENT,
    _RAW_API_KEY,
    _JWT,
    _EMAIL,
    _URL_CREDENTIALS,
)

_OPAQUE_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
_RULE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,255}$")
_CASE_ID = re.compile(r"^case[_-][A-Za-z0-9_-]{1,128}$")
_CATEGORY = re.compile(r"^[a-z][a-z0-9_.-]{0,127}$")


def _normalize(value: str) -> str:
    normalized = _ACRONYM_BOUNDARY.sub(r"\1_\2", value)
    normalized = _CAMEL_CASE_BOUNDARY.sub("_", normalized)
    return _NON_KEY_CHARACTER.sub("_", normalized).strip("_").lower()


def contains_sensitive_text(value: Any) -> bool:
    """Detect credential/email patterns and sensitive normalized tokens."""

    if not isinstance(value, str) or not value:
        return False
    if set(_normalize(value).split("_")) & _SENSITIVE_TEXT_PARTS:
        return True
    return any(pattern.search(value) for pattern in _SENSITIVE_PATTERNS)


def validate_run_id(value: str) -> str:
    if (
        not isinstance(value, str)
        or not _OPAQUE_IDENTIFIER.fullmatch(value)
        or contains_sensitive_text(value)
    ):
        raise ValueError("Run ID must be a safe opaque identifier")
    return value


def validate_rule(value: str) -> str:
    if (
        not isinstance(value, str)
        or not _RULE.fullmatch(value)
        or contains_sensitive_text(value)
    ):
        raise ValueError("Rule must be a safe opaque identifier")
    return value


def validate_case_id(value: str) -> str:
    if (
        not isinstance(value, str)
        or not _CASE_ID.fullmatch(value)
        or contains_sensitive_text(value)
    ):
        raise ValueError("Example case ID must be a safe opaque case identifier")
    return value


def validate_category(value: str) -> str:
    if (
        not isinstance(value, str)
        or not _CATEGORY.fullmatch(value)
        or contains_sensitive_text(value)
    ):
        raise ValueError("Metadata slug must be a safe lowercase opaque category")
    return value


def sanitize_http_url(
    value: str,
    *,
    secrets: Iterable[str | None] = (),
    check_sensitive_text: bool = True,
) -> str:
    """Validate an HTTP(S) URL and serialize only its origin and path."""

    if not isinstance(value, str) or any(
        ord(character) <= 32 or ord(character) == 127 for character in value
    ):
        raise ValueError("URL must be a valid HTTP(S) URL without whitespace or controls")
    try:
        parsed = urlsplit(value)
        _ = parsed.port
        hostname = parsed.hostname
    except (TypeError, ValueError, UnicodeError):
        raise ValueError("URL must be a valid HTTP(S) URL") from None
    if (
        parsed.scheme.lower() not in {"http", "https"}
        or not parsed.netloc
        or not hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or "?" in value
        or "#" in value
    ):
        raise ValueError(
            "URL must use HTTP(S) with a hostname and no userinfo, query, or fragment"
        )
    if (check_sensitive_text and contains_sensitive_text(value)) or any(
        secret and secret in value for secret in secrets
    ):
        raise ValueError("URL must not contain sensitive text")
    return urlunsplit((parsed.scheme.lower(), parsed.netloc, parsed.path, "", ""))


__all__ = [
    "contains_sensitive_text",
    "sanitize_http_url",
    "validate_case_id",
    "validate_category",
    "validate_rule",
    "validate_run_id",
]
