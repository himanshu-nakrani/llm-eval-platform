"""Additive HTTP API for reviewer purge and reader tombstone access."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.auth import Identity, require_roles
from app.database import get_db
from app.errors import APIError
from app.idempotency import (
    fingerprint_request,
    idempotency_transaction,
    require_idempotency_key,
)
from app.retention_service import list_tombstones, purge_resources

router = APIRouter(prefix="/v1/retention", tags=["retention"])


class RetentionPurgeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: Literal["reviewer_request", "privacy_incident", "legal_erasure"]
    fixture_refs: list[str] = Field(default_factory=list, max_length=100)
    trace_ids: list[str] = Field(default_factory=list, max_length=100)


@router.post("/purge")
async def purge_retention_resources(
    request: Request,
    payload: RetentionPurgeRequest,
    session: Session = Depends(get_db),
    identity: Identity = Depends(require_roles("reviewer", "admin")),
    idempotency_key: str = Depends(require_idempotency_key),
) -> JSONResponse:
    try:
        submitted_body = await request.json()
        request_hash = fingerprint_request(request, submitted_body)
    except (TypeError, ValueError, RecursionError):
        raise APIError(
            422, "invalid_retention_request", "Retention request validation failed"
        ) from None

    with idempotency_transaction(
        session,
        tenant_id=identity.tenant_id,
        key=idempotency_key,
        request_hash=request_hash,
    ) as transaction:
        if transaction.replayed:
            return transaction.replay_response()
        response = purge_resources(
            session,
            tenant_id=identity.tenant_id,
            actor=identity.reviewer_id,
            reason=payload.reason,
            fixture_refs=payload.fixture_refs,
            trace_ids=payload.trace_ids,
        )
        transaction.complete(response, status_code=200)
        return JSONResponse(content=response, status_code=200)


@router.get("/tombstones")
def read_retention_tombstones(
    session: Session = Depends(get_db),
    identity: Identity = Depends(require_roles("reader", "reviewer", "admin")),
) -> dict[str, Any]:
    with session.begin():
        tombstones = list_tombstones(session, tenant_id=identity.tenant_id)
    return {"tombstones": tombstones}


__all__ = ["RetentionPurgeRequest", "purge_retention_resources", "read_retention_tombstones", "router"]
