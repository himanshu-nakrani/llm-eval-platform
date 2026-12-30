from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from fastapi import Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.errors import APIError
from app.models import IdempotencyRecord


def require_idempotency_key(request: Request) -> str:
    key = request.headers.get("Idempotency-Key", "").strip()
    if not key:
        raise APIError(400, "missing_idempotency_key", "Idempotency-Key header is required")
    if len(key) > 255:
        raise APIError(400, "invalid_idempotency_key", "Idempotency-Key is too long")
    return key


def canonical_request_hash(*, method: str, path: str, body: Any) -> str:
    """Hash method, path (including query), and canonical JSON body."""

    canonical = json.dumps(
        {
            "method": method.upper(),
            "path": path,
            "body": jsonable_encoder(body),
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def fingerprint_request(request: Request, body: Any) -> str:
    path = request.url.path
    if request.url.query:
        path = f"{path}?{request.url.query}"
    return canonical_request_hash(method=request.method, path=path, body=body)


def ensure_matching_request(record: IdempotencyRecord, request_hash: str) -> None:
    if not hmac.compare_digest(record.request_hash, request_hash):
        raise APIError(
            409,
            "idempotency_conflict",
            "Idempotency key was already used with a different request",
        )


def get_idempotency_record(
    session: Session,
    *,
    tenant_id: str,
    key: str,
    request_hash: str,
    for_update: bool = False,
) -> IdempotencyRecord | None:
    statement = select(IdempotencyRecord).where(
        IdempotencyRecord.tenant_id == tenant_id,
        IdempotencyRecord.key == key,
    )
    if for_update:
        statement = statement.with_for_update()
    record = session.scalar(statement)
    if record is not None:
        ensure_matching_request(record, request_hash)
    return record


@dataclass(slots=True)
class IdempotencyTransaction:
    session: Session
    tenant_id: str
    key: str
    request_hash: str
    record: IdempotencyRecord | None
    _completed: bool = False

    @property
    def replayed(self) -> bool:
        return self.record is not None

    @property
    def response(self) -> Any:
        if self.record is None:
            raise RuntimeError("A new idempotency transaction has no stored response")
        return self.record.response

    @property
    def status_code(self) -> int:
        if self.record is None:
            raise RuntimeError("A new idempotency transaction has no stored status")
        return self.record.status_code

    def replay_response(self) -> JSONResponse:
        return JSONResponse(content=self.response, status_code=self.status_code)

    def complete(self, response: Any, *, status_code: int = 200) -> None:
        """Store the exact JSON result in the same transaction as the resource write."""

        if self.replayed:
            raise RuntimeError("A replayed idempotency transaction cannot be completed")
        if self._completed:
            raise RuntimeError("Idempotency response was already completed")
        encoded = jsonable_encoder(response)
        if encoded is None:
            raise TypeError("Idempotency responses must be JSON values other than null")
        self.session.add(
            IdempotencyRecord(
                tenant_id=self.tenant_id,
                key=self.key,
                request_hash=self.request_hash,
                response=encoded,
                status_code=status_code,
            )
        )
        self._completed = True


@contextmanager
def idempotency_transaction(
    session: Session,
    *,
    tenant_id: str,
    key: str,
    request_hash: str,
) -> Iterator[IdempotencyTransaction]:
    """Serialize a tenant/key and atomically replay or record its JSON response.

    Call this before other database work in a router. New transactions must call
    ``complete`` after their resource writes; exceptions roll back both writes.
    """

    with session.begin():
        # PostgreSQL transaction-scoped advisory locks also serialize first writers,
        # where SELECT FOR UPDATE has no existing row to lock.
        session.execute(
            text(
                "SELECT pg_advisory_xact_lock("
                "hashtext(:tenant_id), hashtext(:key))"
            ),
            {"tenant_id": tenant_id, "key": key},
        )
        record = get_idempotency_record(
            session,
            tenant_id=tenant_id,
            key=key,
            request_hash=request_hash,
            for_update=True,
        )
        transaction = IdempotencyTransaction(
            session=session,
            tenant_id=tenant_id,
            key=key,
            request_hash=request_hash,
            record=record,
        )
        yield transaction
        if not transaction.replayed and not transaction._completed:
            raise RuntimeError("New idempotency transaction did not store a response")
