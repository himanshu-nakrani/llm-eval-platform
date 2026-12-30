from __future__ import annotations

import json
from unittest.mock import Mock

import pytest
from fastapi import Request
from sqlalchemy.orm import Session

from app.errors import APIError
from app.idempotency import (
    IdempotencyTransaction,
    canonical_request_hash,
    fingerprint_request,
    get_idempotency_record,
    require_idempotency_key,
)
from app.models import IdempotencyRecord


def _request(key: str | None = None, query: bytes = b"") -> Request:
    headers = [] if key is None else [(b"idempotency-key", key.encode())]
    return Request(
        {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/v1/evaluations",
            "raw_path": b"/v1/evaluations",
            "query_string": query,
            "root_path": "",
            "headers": headers,
            "client": ("testclient", 123),
            "server": ("testserver", 80),
        }
    )


def test_request_hash_is_canonical_and_scope_sensitive() -> None:
    first = canonical_request_hash(
        method="post", path="/v1/datasets", body={"b": 2, "a": 1}
    )
    reordered = canonical_request_hash(
        method="POST", path="/v1/datasets", body={"a": 1, "b": 2}
    )
    changed = canonical_request_hash(
        method="POST", path="/v1/datasets", body={"a": 1, "b": 3}
    )
    other_path = canonical_request_hash(
        method="POST", path="/v1/other", body={"a": 1, "b": 2}
    )

    assert first == reordered
    assert first != changed
    assert first != other_path


def test_idempotency_key_is_required_and_query_is_fingerprinted() -> None:
    with pytest.raises(APIError) as missing:
        require_idempotency_key(_request())
    assert missing.value.status_code == 400
    assert missing.value.code == "missing_idempotency_key"

    request = _request("  key-123  ", query=b"source=ci")
    assert require_idempotency_key(request) == "key-123"
    with_query = fingerprint_request(request, {"dataset": {"id": "d"}})
    without_query = fingerprint_request(_request("key-123"), {"dataset": {"id": "d"}})
    assert with_query != without_query


def test_same_request_returns_original_record_and_changed_body_conflicts() -> None:
    request_hash = canonical_request_hash(
        method="POST", path="/v1/evaluations", body={"dataset": {"id": "d"}}
    )
    record = IdempotencyRecord(
        tenant_id="tenant-a",
        key="key-123",
        request_hash=request_hash,
        response={"run_id": "run-original", "state": "queued"},
        status_code=202,
    )
    session = Mock(spec=Session)
    session.scalar.return_value = record

    replayed = get_idempotency_record(
        session,
        tenant_id="tenant-a",
        key="key-123",
        request_hash=request_hash,
    )
    assert replayed is record

    with pytest.raises(APIError) as conflict:
        get_idempotency_record(
            session,
            tenant_id="tenant-a",
            key="key-123",
            request_hash="0" * 64,
        )
    assert conflict.value.status_code == 409
    assert conflict.value.code == "idempotency_conflict"


def test_new_transaction_stores_status_and_exact_json_response() -> None:
    session = Mock(spec=Session)
    transaction = IdempotencyTransaction(
        session=session,
        tenant_id="tenant-a",
        key="key-123",
        request_hash="a" * 64,
        record=None,
    )

    transaction.complete({"run_id": "run-1", "expected_cases": 2}, status_code=202)

    stored = session.add.call_args.args[0]
    assert stored.tenant_id == "tenant-a"
    assert stored.key == "key-123"
    assert stored.response == {"run_id": "run-1", "expected_cases": 2}
    assert stored.status_code == 202


def test_replay_response_uses_stored_result_and_status() -> None:
    record = IdempotencyRecord(
        tenant_id="tenant-a",
        key="key-123",
        request_hash="a" * 64,
        response={"run_id": "run-original"},
        status_code=202,
    )
    transaction = IdempotencyTransaction(
        session=Mock(spec=Session),
        tenant_id="tenant-a",
        key="key-123",
        request_hash="a" * 64,
        record=record,
    )

    response = transaction.replay_response()
    assert response.status_code == 202
    assert json.loads(response.body) == {"run_id": "run-original"}
