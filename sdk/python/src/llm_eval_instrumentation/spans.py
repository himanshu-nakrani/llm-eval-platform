"""OpenTelemetry-shaped span envelopes and mutable recording handles."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from .privacy import _allowlist_attributes

_OPAQUE_SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]*")


def _valid_slug(value: Any, maximum: int) -> bool:
    return (
        isinstance(value, str)
        and 0 < len(value) <= maximum
        and _OPAQUE_SLUG.fullmatch(value) is not None
    )


def _as_utc(value: datetime) -> datetime:
    if not isinstance(value, datetime):
        raise TypeError("started_at must be a datetime")
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


@dataclass(frozen=True, slots=True)
class Span:
    """A backend-compatible span; private payload fields are never exported."""

    trace_id: str
    span_id: str
    kind: str
    name: str
    started_at: datetime
    elapsed_ms: float
    parent_id: str | None = None
    status: str = "ok"
    attributes: Mapping[str, Any] = field(default_factory=dict)
    payload: Any = field(default=None, repr=False, compare=False)
    payload_approved: bool = field(default=False, repr=False, compare=False)
    redaction_state: str = field(default="redacted", repr=False, compare=False)

    def _to_dict(self) -> tuple[dict[str, Any], int]:
        if not _valid_slug(self.trace_id, 128):
            raise ValueError("Invalid trace_id")
        if not _valid_slug(self.span_id, 128):
            raise ValueError("Invalid span_id")
        if self.parent_id is not None and not _valid_slug(self.parent_id, 128):
            raise ValueError("Invalid parent_id")
        if not _valid_slug(self.kind, 64):
            raise ValueError("Invalid kind")
        if not _valid_slug(self.name, 256):
            raise ValueError("Invalid name")
        if not _valid_slug(self.status, 64):
            raise ValueError("Invalid status")
        if (
            isinstance(self.elapsed_ms, bool)
            or not isinstance(self.elapsed_ms, (int, float))
            or not math.isfinite(self.elapsed_ms)
            or self.elapsed_ms < 0
        ):
            raise ValueError("Invalid elapsed_ms")

        attributes, dropped = _allowlist_attributes(self.attributes)
        return {
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "parent_id": self.parent_id,
            "kind": self.kind,
            "name": self.name,
            "started_at": _as_utc(self.started_at).isoformat(),
            "elapsed_ms": float(self.elapsed_ms),
            "status": self.status,
            "attributes": attributes,
            # Payload approval is deliberately not client-controlled.
            "payload": None,
            "payload_approved": False,
            "redaction_state": "redacted",
        }, dropped

    def to_dict(self) -> dict[str, Any]:
        """Return the privacy-stripped JSON envelope accepted by the backend."""

        return self._to_dict()[0]

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> Span:
        """Build a span from an OTel-shaped mapping without retaining payloads."""

        if not isinstance(value, Mapping):
            raise TypeError("Span must be a mapping")
        started_at = value["started_at"]
        if isinstance(started_at, str):
            started_at = datetime.fromisoformat(started_at.replace("Z", "+00:00"))
        return cls(
            trace_id=value["trace_id"],
            span_id=value["span_id"],
            parent_id=value.get("parent_id"),
            kind=value["kind"],
            name=value["name"],
            started_at=started_at,
            elapsed_ms=value["elapsed_ms"],
            status=value.get("status", "ok"),
            attributes=value.get("attributes", {}),
        )


@dataclass(slots=True)
class SpanHandle:
    """The mutable, context-local handle yielded by instrumentation helpers."""

    trace_id: str
    span_id: str
    parent_id: str | None
    kind: str
    name: str
    started_at: datetime
    attributes: dict[str, Any] = field(default_factory=dict)
    status: str = "ok"

    def set_attribute(self, key: str, value: Any) -> None:
        self.attributes[key] = value

    def set_status(self, status: str) -> None:
        self.status = status

    def to_span(self, elapsed_ms: float) -> Span:
        return Span(
            trace_id=self.trace_id,
            span_id=self.span_id,
            parent_id=self.parent_id,
            kind=self.kind,
            name=self.name,
            started_at=self.started_at,
            elapsed_ms=elapsed_ms,
            status=self.status,
            attributes=dict(self.attributes),
        )


__all__ = ["Span", "SpanHandle"]
