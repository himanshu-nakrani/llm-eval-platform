"""Content-addressed, tenant-scoped storage for approved redacted fixtures."""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import Identity
from app.errors import APIError
from app.models import Fixture, RetentionTombstone
from app.privacy import SanitizationResult, sanitize_sensitive_data

FIXTURE_TTL_DAYS = 7
FIXTURE_TTL = timedelta(days=FIXTURE_TTL_DAYS)


@dataclass(frozen=True, slots=True)
class FixtureStoreResult:
    """The stored row together with the second-pass sanitization metadata.

    The counts are intentionally returned separately: the shared Fixture
    schema stores content and governance state, not request-specific filter
    counters.  Direct properties keep the result convenient for trace and
    dataset services while ``fixture`` remains available for ORM callers.
    """

    fixture: Fixture
    sanitization: SanitizationResult

    @property
    def content(self) -> dict[str, Any]:
        return self.sanitization.content

    @property
    def sanitized_content(self) -> dict[str, Any]:
        return self.sanitization.content

    @property
    def dropped_fields(self) -> int:
        return self.sanitization.dropped_fields

    @property
    def redacted_fields(self) -> int:
        return self.sanitization.redacted_fields

    @property
    def ref(self) -> str:
        return self.fixture.ref

    @property
    def tenant_id(self) -> str:
        return self.fixture.tenant_id

    @property
    def expires_at(self) -> datetime:
        return self.fixture.expires_at

    @property
    def created_at(self) -> datetime:
        return self.fixture.created_at

    @property
    def created_by(self) -> str:
        return self.fixture.created_by

    @property
    def payload_approved(self) -> bool:
        return self.fixture.payload_approved

    @property
    def redaction_state(self) -> str:
        return self.fixture.redaction_state


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def canonical_json(content: Mapping[str, Any]) -> str:
    """Return the one canonical JSON representation used for fixture refs."""

    return json.dumps(
        content,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def canonical_json_bytes(content: Mapping[str, Any]) -> bytes:
    return canonical_json(content).encode("utf-8")


def _ref_for_canonical(canonical: bytes) -> str:
    digest = hashlib.sha256(canonical).hexdigest()
    return f"sha256:{digest}"


def fixture_ref(content: Mapping[str, Any]) -> str:
    """Compute a SHA-256 content address from canonical UTF-8 JSON."""

    return _ref_for_canonical(canonical_json_bytes(content))


def canonical_fixture_ref(content: Mapping[str, Any]) -> str:
    """Descriptive alias for callers that prefer an explicit function name."""

    return fixture_ref(content)


def _validate_governance(payload_approved: bool, redaction_state: str) -> None:
    # Identity checks are intentional: truthy values such as 1 are not
    # explicit JSON true approval when this helper is called directly.
    if payload_approved is not True:
        raise APIError(
            422,
            "payload_approval_required",
            "Explicit payload approval is required",
        )
    if redaction_state != "redacted":
        raise APIError(
            422,
            "redaction_state_required",
            "Payload must be explicitly marked as redacted",
        )


def _content_error() -> APIError:
    # Do not include exception text or a representation of the supplied
    # content: either can contain customer data.
    return APIError(
        422,
        "invalid_fixture_content",
        "Fixture content must be a JSON object with finite JSON values",
    )


def _canonical_or_error(content: Mapping[str, Any]) -> bytes:
    try:
        return canonical_json_bytes(content)
    except (TypeError, ValueError, RecursionError):
        raise _content_error() from None


def _same_canonical_content(left: bytes, right: Mapping[str, Any]) -> bool:
    try:
        right_bytes = canonical_json_bytes(right)
    except (TypeError, ValueError, RecursionError):
        return False
    return hmac.compare_digest(left, right_bytes)


def _is_approved(fixture: Fixture) -> bool:
    return (
        fixture.payload_approved is True
        and fixture.redaction_state == "redacted"
    )


def _is_expired(fixture: Fixture, now: datetime) -> bool:
    return _as_utc(fixture.expires_at) <= _as_utc(now)


def _existing_result(
    fixture: Fixture,
    canonical: bytes,
    sanitization: SanitizationResult,
    now: datetime,
) -> FixtureStoreResult:
    if not _is_approved(fixture) or not _same_canonical_content(
        canonical, fixture.content
    ):
        # A ref is an immutable address.  Never update an existing row to make
        # a caller's content fit it, including when the existing row is bad.
        raise APIError(
            409,
            "fixture_content_conflict",
            "Fixture reference already exists with different content",
        )
    if _is_expired(fixture, now):
        raise APIError(409, "fixture_expired", "Fixture retention period has elapsed")
    # Return the persisted representation, while retaining the counts from
    # this call's second pass for the caller's response/audit metadata.
    return FixtureStoreResult(
        fixture=fixture,
        sanitization=SanitizationResult(
            content=fixture.content,
            dropped_fields=sanitization.dropped_fields,
            redacted_fields=sanitization.redacted_fields,
        ),
    )


def _resolve_owner(
    identity: Identity | None,
    tenant_id: str | None,
    reviewer_id: str | None,
    *,
    creating: bool,
) -> tuple[str, str]:
    """Resolve trusted internal owner fields or an authenticated Identity."""

    if identity is not None:
        if not isinstance(identity, Identity):
            raise TypeError("identity must be an Identity")
        if tenant_id is not None and tenant_id != identity.tenant_id:
            raise ValueError("Conflicting fixture tenant identity")
        if reviewer_id is not None and reviewer_id != identity.reviewer_id:
            raise ValueError("Conflicting fixture reviewer identity")
        return identity.tenant_id, identity.reviewer_id
    if not tenant_id:
        raise TypeError("identity or tenant_id is required")
    if creating and not reviewer_id:
        raise TypeError("identity or reviewer_id is required")
    return tenant_id, reviewer_id or ""


def _ensure_not_purged(session: Session, tenant_id: str, ref: str) -> None:
    tombstone = session.scalar(
        select(RetentionTombstone.tenant_id).where(
            RetentionTombstone.tenant_id == tenant_id,
            RetentionTombstone.resource_type == "fixture",
            RetentionTombstone.resource_id == ref,
        )
    )
    if tombstone is not None:
        raise APIError(409, "fixture_purged", "Fixture has been purged")


def store_fixture(
    session: Session,
    identity: Identity | None = None,
    content: Mapping[str, Any] | None = None,
    payload_approved: bool = False,
    redaction_state: str = "unredacted",
    *,
    tenant_id: str | None = None,
    reviewer_id: str | None = None,
    now: datetime | None = None,
    payload_ttl_days: int = FIXTURE_TTL_DAYS,
) -> FixtureStoreResult:
    """Sanitize and get-or-create a fixture in the caller's transaction.

    ``Identity`` is preferred at the API boundary.  The keyword owner form is
    for internal services following the repository's tenant_id/reviewer_id
    convention; those values must likewise be server-resolved by the caller.
    Governance is checked before querying, adding, or flushing anything.  The
    caller controls commit/rollback so fixture creation can share the
    idempotency transaction used by the route.
    """

    if (
        isinstance(payload_ttl_days, bool)
        or not isinstance(payload_ttl_days, int)
        or payload_ttl_days <= 0
    ):
        raise ValueError("payload_ttl_days must be a positive integer")
    _validate_governance(payload_approved, redaction_state)
    tenant_id, reviewer_id = _resolve_owner(
        identity, tenant_id, reviewer_id, creating=True
    )
    if not isinstance(content, Mapping):
        raise _content_error()

    # This is the mandatory second pass, even if a trace/dataset caller has
    # already sanitized its input.
    try:
        sanitization = sanitize_sensitive_data(content)
    except (RecursionError, TypeError, ValueError):
        raise _content_error() from None
    sanitized_content = sanitization.content
    if not isinstance(sanitized_content, dict):
        raise _content_error()
    canonical = _canonical_or_error(sanitized_content)
    ref = _ref_for_canonical(canonical)
    created_at = _as_utc(now) if now is not None else _utc_now()

    statement = select(Fixture).where(
        Fixture.tenant_id == tenant_id,
        Fixture.ref == ref,
    )
    existing = session.scalar(statement.with_for_update())
    if existing is not None:
        if existing.tenant_id != tenant_id:
            raise APIError(404, "not_found", "Resource not found")
        _ensure_not_purged(session, tenant_id, ref)
        return _existing_result(existing, canonical, sanitization, created_at)

    _ensure_not_purged(session, tenant_id, ref)
    fixture = Fixture(
        tenant_id=tenant_id,
        ref=ref,
        content=sanitized_content,
        payload_approved=True,
        redaction_state="redacted",
        created_by=reviewer_id,
        created_at=created_at,
        expires_at=created_at + timedelta(days=payload_ttl_days),
    )
    try:
        # A savepoint lets a concurrent creator of the same address be
        # resolved by re-reading the winner without rolling back the caller's
        # surrounding idempotency transaction.
        with session.begin_nested():
            session.add(fixture)
            session.flush()
    except IntegrityError:
        existing = session.scalar(statement.with_for_update())
        if existing is None:
            _ensure_not_purged(session, tenant_id, ref)
            raise
        if existing.tenant_id != tenant_id:
            raise APIError(404, "not_found", "Resource not found") from None
        _ensure_not_purged(session, tenant_id, ref)
        return _existing_result(existing, canonical, sanitization, created_at)

    return FixtureStoreResult(fixture=fixture, sanitization=sanitization)


def get_fixture(
    session: Session,
    identity: Identity | None = None,
    ref: str | None = None,
    *,
    tenant_id: str | None = None,
    now: datetime | None = None,
) -> Fixture | None:
    """Return only an approved, unexpired fixture owned by the caller.

    Missing, cross-tenant, expired, and improperly governed rows are all
    indistinguishable to callers.  The route translates ``None`` to its safe
    404 response; no expiry deletion or other write is performed here.
    """

    tenant_id, _ = _resolve_owner(identity, tenant_id, None, creating=False)
    statement = select(Fixture).where(
        Fixture.tenant_id == tenant_id,
        Fixture.ref == ref,
    )
    fixture = session.scalar(statement)
    if (
        fixture is None
        or fixture.tenant_id != tenant_id
        or not _is_approved(fixture)
    ):
        return None
    current_time = _as_utc(now) if now is not None else _utc_now()
    if _is_expired(fixture, current_time):
        return None
    return fixture


__all__ = [
    "FIXTURE_TTL",
    "FIXTURE_TTL_DAYS",
    "FixtureStoreResult",
    "canonical_fixture_ref",
    "canonical_json",
    "canonical_json_bytes",
    "fixture_ref",
    "get_fixture",
    "store_fixture",
]
