"""Tenant-scoped evaluation submission and report routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.auth import Identity, require_roles
from app.config import Settings, get_settings
from app.database import get_db
from app.errors import APIError
from app.idempotency import fingerprint_request, idempotency_transaction, require_idempotency_key
from app.evaluation_service import (
    ArmOutput,
    ArmPin,
    DatasetPin,
    EvaluationRequest,
    FixtureAdapter,
    GatePin,
    HTTPAdapter,
    create_evaluation_run,
    execute_run,
    get_evaluation_decision,
    get_evaluation_detail,
    list_evaluations,
)


router = APIRouter(prefix="/v1/evaluations", tags=["evaluations"])


@router.post("", status_code=202)
async def submit_evaluation(
    request: Request,
    background_tasks: BackgroundTasks,
    session: Session = Depends(get_db),
    identity: Identity = Depends(require_roles("reviewer", "admin")),
    settings: Settings = Depends(get_settings),
) -> JSONResponse:
    """Validate all pins, atomically create the frozen run, then queue work."""

    try:
        body = await request.json()
    except (ValueError, TypeError):
        raise APIError(422, "validation_error", "Request validation failed") from None
    try:
        payload = EvaluationRequest.model_validate(body)
    except ValidationError:
        raise APIError(422, "validation_error", "Request validation failed") from None

    key = require_idempotency_key(request)
    try:
        request_hash = fingerprint_request(request, body)
    except (TypeError, ValueError, RecursionError):
        raise APIError(422, "validation_error", "Request validation failed") from None
    with idempotency_transaction(
        session,
        tenant_id=identity.tenant_id,
        key=key,
        request_hash=request_hash,
    ) as transaction:
        if transaction.replayed:
            return transaction.replay_response()
        run = create_evaluation_run(
            session,
            tenant_id=identity.tenant_id,
            request=payload,
            created_by=identity.reviewer_id,
        )
        response = {
            "run_id": run.id,
            "state": "queued",
            "expected_cases": run.expected_cases,
        }
        transaction.complete(response, status_code=202)

    # Add work only for a new transaction.  Replays return the exact original
    # response and cannot enqueue a duplicate execution.
    background_tasks.add_task(
        execute_run,
        identity.tenant_id,
        run.id,
        engine=request.app.state.get_engine(),
        payload_ttl_days=settings.payload_ttl_days,
    )
    return JSONResponse(content=response, status_code=202)


@router.get("")
def list_evaluation_runs(
    session: Session = Depends(get_db),
    identity: Identity = Depends(require_roles("reader", "reviewer", "admin")),
) -> dict[str, Any]:
    return list_evaluations(session, identity.tenant_id)


@router.get("/{run_id}/decision")
def evaluation_decision(
    run_id: str,
    session: Session = Depends(get_db),
    identity: Identity = Depends(require_roles("reader", "reviewer", "admin")),
) -> dict[str, Any]:
    return get_evaluation_decision(session, identity.tenant_id, run_id)


@router.get("/{run_id}")
def evaluation_detail(
    run_id: str,
    session: Session = Depends(get_db),
    identity: Identity = Depends(require_roles("reader", "reviewer", "admin")),
) -> dict[str, Any]:
    return get_evaluation_detail(session, identity.tenant_id, run_id)
