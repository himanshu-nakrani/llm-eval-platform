"""HTTP routes for tenant-scoped datasets and immutable revisions."""

from __future__ import annotations

from typing import Any, TypeVar

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

import app.dataset_service as dataset_service
from app.auth import Identity, require_roles
from app.database import get_db
from app.dataset_service import CaseInput, DatasetCreateRequest, DatasetRevisionRequest
from app.errors import APIError
from app.idempotency import (
    fingerprint_request,
    idempotency_transaction,
    require_idempotency_key,
)

router = APIRouter(prefix="/v1/datasets", tags=["datasets"])

ModelT = TypeVar("ModelT", bound=dataset_service.ContractModel)


async def _request_fingerprint(request: Request) -> tuple[Any, str]:
    try:
        body = await request.json()
        request_hash = fingerprint_request(request, body)
    except (TypeError, ValueError, RecursionError):
        raise APIError(422, "validation_error", "Request validation failed") from None
    return body, request_hash


def _validate_payload(body: Any, model: type[ModelT]) -> ModelT:
    try:
        return model.model_validate(body)
    except (TypeError, ValueError, RecursionError):
        # Pydantic ValidationError is a ValueError. Keep all parser details and
        # submitted values out of the response and logs.
        raise APIError(422, "validation_error", "Request validation failed") from None


@router.post("", status_code=201)
async def create_dataset(
    request: Request,
    session: Session = Depends(get_db),
    identity: Identity = Depends(require_roles("reviewer")),
    idempotency_key: str = Depends(require_idempotency_key),
) -> JSONResponse:
    body, request_hash = await _request_fingerprint(request)
    with idempotency_transaction(
        session,
        tenant_id=identity.tenant_id,
        key=idempotency_key,
        request_hash=request_hash,
    ) as transaction:
        if transaction.replayed:
            return transaction.replay_response()
        payload = _validate_payload(body, DatasetCreateRequest)
        dataset = dataset_service.create_dataset(
            session,
            tenant_id=identity.tenant_id,
            dataset_id=payload.id,
            name=payload.name,
            created_by=identity.reviewer_id,
        )
        response = dataset_service.serialize_dataset(dataset)
        transaction.complete(response, status_code=201)
        return JSONResponse(content=response, status_code=201)


@router.get("")
def list_datasets(
    session: Session = Depends(get_db),
    identity: Identity = Depends(require_roles("reviewer", "reader")),
) -> dict[str, Any]:
    return dataset_service.list_datasets(session, identity.tenant_id)


@router.post("/{dataset_id}/revisions", status_code=201)
async def create_dataset_revision(
    dataset_id: str,
    request: Request,
    session: Session = Depends(get_db),
    identity: Identity = Depends(require_roles("reviewer")),
    idempotency_key: str = Depends(require_idempotency_key),
) -> JSONResponse:
    body, request_hash = await _request_fingerprint(request)
    with idempotency_transaction(
        session,
        tenant_id=identity.tenant_id,
        key=idempotency_key,
        request_hash=request_hash,
    ) as transaction:
        if transaction.replayed:
            return transaction.replay_response()
        payload = _validate_payload(body, DatasetRevisionRequest)
        result = dataset_service.create_dataset_revision(
            session,
            tenant_id=identity.tenant_id,
            dataset_id=dataset_id,
            cases=payload.cases,
            created_by=identity.reviewer_id,
        )
        response = dataset_service.serialize_revision(
            result.record,
            dropped_fields=result.dropped_fields,
            redacted_fields=result.redacted_fields,
        )
        transaction.complete(response, status_code=201)
        return JSONResponse(content=response, status_code=201)


@router.get("/{dataset_id}")
def dataset_detail(
    dataset_id: str,
    revision: int | None = None,
    session: Session = Depends(get_db),
    identity: Identity = Depends(require_roles("reviewer", "reader")),
) -> dict[str, Any]:
    return dataset_service.get_dataset_detail(
        session,
        identity.tenant_id,
        dataset_id,
        revision,
    )


__all__ = [
    "CaseInput",
    "DatasetCreateRequest",
    "DatasetRevisionRequest",
    "create_dataset",
    "create_dataset_revision",
    "dataset_detail",
    "list_datasets",
    "router",
]
