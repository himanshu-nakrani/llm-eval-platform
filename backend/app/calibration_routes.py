from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.auth import Identity, get_tenant_object, require_roles
from app.calibration_service import (
    CALIBRATION_SAMPLE_SIZE,
    calibration_to_dict,
    create_calibration,
    latest_calibration,
)
from app.database import get_db
from app.errors import APIError
from app.idempotency import (
    fingerprint_request,
    idempotency_transaction,
    require_idempotency_key,
)
from app.models import Calibration

router = APIRouter(prefix="/v1/calibrations", tags=["calibration"])


class CalibrationExample(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=128)
    category: str = Field(min_length=1, max_length=128)
    expected: Literal["pass", "fail"]
    predicted: Literal["pass", "fail"]


class CalibrationCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    grader_revision: str = Field(min_length=1, max_length=128)
    rubric_revision: int = Field(ge=0)
    baseline_prompt_revision: str = Field(min_length=1, max_length=128)
    candidate_prompt_revision: str = Field(min_length=1, max_length=128)
    examples: list[CalibrationExample] = Field(
        min_length=CALIBRATION_SAMPLE_SIZE,
        max_length=CALIBRATION_SAMPLE_SIZE,
    )


@router.post("", status_code=201)
async def post_calibration(
    request: Request,
    payload: CalibrationCreateRequest,
    identity: Identity = Depends(require_roles("reviewer")),
    session: Session = Depends(get_db),
    idempotency_key: str = Depends(require_idempotency_key),
) -> JSONResponse:
    # Fingerprint the canonical raw JSON so any changed body conflicts, while
    # semantically identical JSON with different object key order replays.
    raw_body = await request.json()
    request_hash = fingerprint_request(request, raw_body)
    with idempotency_transaction(
        session,
        tenant_id=identity.tenant_id,
        key=idempotency_key,
        request_hash=request_hash,
    ) as transaction:
        if transaction.replayed:
            return transaction.replay_response()
        try:
            calibration = create_calibration(
                session,
                tenant_id=identity.tenant_id,
                created_by=identity.reviewer_id,
                grader_revision=payload.grader_revision,
                rubric_revision=payload.rubric_revision,
                baseline_prompt_revision=payload.baseline_prompt_revision,
                candidate_prompt_revision=payload.candidate_prompt_revision,
                examples=[
                    example.model_dump(mode="json")
                    for example in payload.examples
                ],
            )
        except ValueError as exc:
            raise APIError(422, "invalid_calibration", str(exc)) from exc
        response = calibration_to_dict(calibration)
        transaction.complete(response, status_code=201)
        return JSONResponse(content=response, status_code=201)


@router.get("")
def get_latest_calibration(
    grader_revision: str = Query(min_length=1, max_length=128),
    rubric_revision: int = Query(ge=0),
    baseline_prompt_revision: str = Query(min_length=1, max_length=128),
    candidate_prompt_revision: str = Query(min_length=1, max_length=128),
    identity: Identity = Depends(require_roles("reader", "reviewer")),
    session: Session = Depends(get_db),
) -> dict[str, object]:
    calibration = latest_calibration(
        session,
        tenant_id=identity.tenant_id,
        grader_revision=grader_revision,
        rubric_revision=rubric_revision,
        baseline_prompt_revision=baseline_prompt_revision,
        candidate_prompt_revision=candidate_prompt_revision,
    )
    if calibration is None:
        raise APIError(404, "not_found", "Calibration not found")
    return calibration_to_dict(calibration)


@router.get("/{calibration_id}")
def get_calibration(
    calibration_id: str,
    identity: Identity = Depends(require_roles("reader", "reviewer")),
    session: Session = Depends(get_db),
) -> dict[str, object]:
    calibration = get_tenant_object(
        session, Calibration, identity, id=calibration_id
    )
    return calibration_to_dict(calibration)
