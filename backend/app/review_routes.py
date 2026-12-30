from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.orm import Session

from app.auth import Identity, require_roles
from app.database import get_db
from app.idempotency import (
    fingerprint_request,
    idempotency_transaction,
    require_idempotency_key,
)
from app.review_service import (
    MAX_REASON_LENGTH,
    append_review,
    list_reviews,
    serialize_review,
)

router = APIRouter(prefix="/v1", tags=["reviews"])


class ReviewCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: str = Field(min_length=1, max_length=128)
    adjudicated_value: Literal["pass", "fail"]
    reason: str = Field(min_length=1, max_length=MAX_REASON_LENGTH)

    @field_validator("run_id", "reason", mode="before")
    @classmethod
    def strip_and_require_nonblank(cls, value: Any) -> Any:
        if not isinstance(value, str):
            return value
        normalized = value.strip()
        if not normalized:
            raise ValueError("Value must not be blank")
        return normalized


ReviewerIdentity = Annotated[Identity, Depends(require_roles("reviewer"))]
ReaderIdentity = Annotated[Identity, Depends(require_roles("reviewer", "reader"))]
DatabaseSession = Annotated[Session, Depends(get_db)]
IdempotencyKey = Annotated[str, Depends(require_idempotency_key)]
RunFilter = Annotated[str | None, Query(min_length=1, max_length=128)]
CaseFilter = Annotated[str | None, Query(min_length=1, max_length=128)]


@router.post("/cases/{case_id}/reviews", status_code=201)
async def create_case_review(
    case_id: str,
    payload: ReviewCreateRequest,
    request: Request,
    session: DatabaseSession,
    identity: ReviewerIdentity,
    idempotency_key: IdempotencyKey,
) -> JSONResponse:
    # Fingerprint the submitted JSON, not the normalized model, so every body change conflicts.
    submitted_body = await request.json()
    request_hash = fingerprint_request(request, submitted_body)
    with idempotency_transaction(
        session,
        tenant_id=identity.tenant_id,
        key=idempotency_key,
        request_hash=request_hash,
    ) as transaction:
        if transaction.replayed:
            return transaction.replay_response()

        review = append_review(
            session,
            tenant_id=identity.tenant_id,
            reviewer_id=identity.reviewer_id,
            run_id=payload.run_id,
            case_id=case_id,
            adjudicated_value=payload.adjudicated_value,
            reason=payload.reason,
        )
        response = serialize_review(review)
        transaction.complete(response, status_code=201)
        return JSONResponse(content=response, status_code=201)


@router.get("/reviews")
def review_queue(
    session: DatabaseSession,
    identity: ReaderIdentity,
    run_id: RunFilter = None,
    case_id: CaseFilter = None,
) -> dict[str, list[dict[str, Any]]]:
    reviews = list_reviews(
        session,
        tenant_id=identity.tenant_id,
        run_id=run_id,
        case_id=case_id,
    )
    return {"reviews": reviews}


@router.get("/cases/{case_id}/reviews")
def case_review_history(
    case_id: str,
    session: DatabaseSession,
    identity: ReaderIdentity,
    run_id: RunFilter = None,
) -> dict[str, list[dict[str, Any]]]:
    reviews = list_reviews(
        session,
        tenant_id=identity.tenant_id,
        run_id=run_id,
        case_id=case_id,
    )
    return {"reviews": reviews}
