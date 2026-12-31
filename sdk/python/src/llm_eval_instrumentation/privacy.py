"""App-boundary attribute allowlisting for trace export."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from typing import Any

ALLOWED_ATTRIBUTES = frozenset(
    {
        "route",
        "step",
        "model",
        "provider_revision",
        "tokens_in",
        "tokens_out",
        "cost",
        "app_revision",
        "pseudonymous_actor_id",
    }
)

_SLUG_ATTRIBUTES = frozenset(
    {
        "step",
        "model",
        "provider_revision",
        "app_revision",
        "pseudonymous_actor_id",
    }
)
_NUMERIC_ATTRIBUTES = frozenset({"tokens_in", "tokens_out", "cost"})
_OPAQUE_SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]*")
_ROUTE_FORBIDDEN = re.compile(r"[\s?#\x00-\x1f\x7f-\x9f]")
_ATTRIBUTE_SLUG_MAX_LENGTH = 128

# Keep app-boundary value checks aligned with the collector's second pass.
_BEARER_OR_BASIC = re.compile(r"\b(?:bearer|basic)\s+[^\s,;]+", re.IGNORECASE)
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
    r"(?<![A-Za-z0-9])(?:sk|pk)(?:[_-](?:live|test))?[_-][A-Za-z0-9][A-Za-z0-9_-]{2,}(?![A-Za-z0-9])",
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


def _contains_sensitive_text(value: str) -> bool:
    return any(pattern.search(value) is not None for pattern in _SENSITIVE_PATTERNS)


def _valid_attribute_value(key: str, value: Any) -> bool:
    if key == "route":
        return (
            isinstance(value, str)
            and value.startswith("/")
            and not value.startswith("//")
            and _ROUTE_FORBIDDEN.search(value) is None
            and not _contains_sensitive_text(value)
        )
    if key in _SLUG_ATTRIBUTES:
        return (
            isinstance(value, str)
            and 0 < len(value) <= _ATTRIBUTE_SLUG_MAX_LENGTH
            and _OPAQUE_SLUG.fullmatch(value) is not None
            and not _contains_sensitive_text(value)
        )
    if key in _NUMERIC_ATTRIBUTES:
        if isinstance(value, bool):
            return False
        if isinstance(value, int):
            return value >= 0
        return isinstance(value, float) and math.isfinite(value) and value >= 0
    return False


def _allowlist_attributes(attributes: Mapping[str, Any] | None) -> tuple[dict[str, Any], int]:
    if attributes is None:
        return {}, 0
    if not isinstance(attributes, Mapping):
        raise TypeError("Span attributes must be a mapping")

    clean: dict[str, Any] = {}
    dropped = 0
    for key, value in attributes.items():
        # Do not recurse into rejected values: nested content is never copied.
        if not isinstance(key, str) or key not in ALLOWED_ATTRIBUTES:
            dropped += 1
            continue
        if not _valid_attribute_value(key, value):
            dropped += 1
            continue
        clean[key] = value
    return clean, dropped


def strip_private_attributes(attributes: Mapping[str, Any] | None) -> dict[str, Any]:
    """Return only finite, allowlisted operational metadata.

    Headers, cookies, prompts, outputs, payloads, credentials, free-text fields,
    nested objects, and invalid allowlisted values are omitted rather than
    redacted. The returned dictionary is new and safe to serialize.
    """

    return _allowlist_attributes(attributes)[0]


__all__ = ["ALLOWED_ATTRIBUTES", "strip_private_attributes"]
