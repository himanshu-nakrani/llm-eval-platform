"""HTTP routes for approved, redacted, short-lived fixture payloads."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, StrictBool
from sqlalchemy.orm import Session

from app.auth import Identity, require_roles
from app.config import Settings, get_settings
from app.database import get_db
from app.errors import APIError
from app.fixture_service import FixtureStoreResult, get_fixture, store_fixture
from app.idempotency import (
    fingerprint_request,
    idempotency_transaction,
    require_idempotency_key,
)

router = APIRouter(prefix="/v1", tags=["fixtures"])


class FixtureCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: dict[str, Any]
    payload_approved: StrictBool
    redaction_state: str


def _iso_utc(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    else:
        value = value.astimezone(timezone.utc)
    return value.isoformat()


def _validate_create(payload: FixtureCreateRequest) -> None:
    # Keep this check in the route as well as the service so rejected input
    # never enters the idempotency/resource transaction.
    if payload.payload_approved is not True:
        raise APIError(
            422,
            "payload_approval_required",
            "Explicit payload approval is required",
        )
    if payload.redaction_state != "redacted":
        raise APIError(
            422,
            "redaction_state_required",
            "Payload must be explicitly marked as redacted",
        )


def _create_response(result: FixtureStoreResult) -> dict[str, Any]:
    return {
        "ref": result.ref,
        "redaction_state": result.redaction_state,
        "payload_approved": result.payload_approved,
        "expires_at": _iso_utc(result.expires_at),
        "dropped_fields": result.dropped_fields,
        "redacted_fields": result.redacted_fields,
    }


@router.post("/fixtures", status_code=201)
async def create_fixture(
    request: Request,
    payload: FixtureCreateRequest,
    session: Session = Depends(get_db),
    identity: Identity = Depends(require_roles("reviewer")),
    settings: Settings = Depends(get_settings),
    idempotency_key: str = Depends(require_idempotency_key),
) -> JSONResponse:
    _validate_create(payload)
    # Fingerprint the submitted JSON, not a normalized model: every body
    # change conflicts, while canonical key-order changes still replay.
    submitted_body = await request.json()
    try:
        request_hash = fingerprint_request(request, submitted_body)
    except (TypeError, ValueError, RecursionError):
        # In particular, allow_nan=False must produce a safe 422 rather than
        # an unhandled serialization error containing request details.
        raise APIError(
            422,
            "invalid_fixture_content",
            "Fixture content must be a JSON object with finite JSON values",
        ) from None

    with idempotency_transaction(
        session,
        tenant_id=identity.tenant_id,
        key=idempotency_key,
        request_hash=request_hash,
    ) as transaction:
        if transaction.replayed:
            return transaction.replay_response()

        result = store_fixture(
            session,
            identity,
            payload.content,
            payload_approved=payload.payload_approved,
            redaction_state=payload.redaction_state,
            payload_ttl_days=settings.payload_ttl_days,
        )
        response = _create_response(result)
        transaction.complete(response, status_code=201)
        return JSONResponse(content=response, status_code=201)


@router.get("/fixtures/{ref}")
def read_fixture(
    ref: str,
    session: Session = Depends(get_db),
    identity: Identity = Depends(require_roles("reviewer", "reader")),
) -> dict[str, Any]:
    fixture = get_fixture(session, identity, ref)
    if fixture is None:
        raise APIError(404, "not_found", "Resource not found")
    return {
        "ref": fixture.ref,
        "content": fixture.content,
        "redaction_state": fixture.redaction_state,
        "payload_approved": fixture.payload_approved,
        "expires_at": _iso_utc(fixture.expires_at),
    }


__all__ = ["FixtureCreateRequest", "create_fixture", "read_fixture", "router"]
