from __future__ import annotations

from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

from app.auth import Identity, get_tenant_object
from app.errors import APIError
from app.models import Dataset


def test_missing_and_invalid_api_keys_are_unauthorized(client: TestClient) -> None:
    for headers in ({}, {"X-API-Key": "wrong-key"}):
        response = client.get("/test/identity", headers=headers)
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "unauthorized"
        assert response.headers["X-Correlation-ID"]


def test_identity_and_reviewer_are_resolved_from_server_key(client: TestClient) -> None:
    response = client.get(
        "/test/identity?tenant_id=tenant-b&reviewer_id=client-controlled",
        headers={"X-API-Key": "test-reviewer-key", "X-Tenant-ID": "tenant-b"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["tenant_id"] == "tenant-a"
    assert body["roles"] == ["reader", "reviewer"]
    assert body["reviewer_id"].startswith("reviewer_")
    assert body["reviewer_id"] != "client-controlled"

    replay = client.get("/test/identity", headers={"X-API-Key": "test-reviewer-key"})
    assert replay.json()["reviewer_id"] == body["reviewer_id"]


def test_roles_are_tenant_scoped_and_enforced(client: TestClient) -> None:
    forbidden = client.get("/test/reviewer", headers={"X-API-Key": "test-reader-key"})
    assert forbidden.status_code == 403
    assert forbidden.json()["error"]["code"] == "forbidden"

    allowed = client.get("/test/reviewer", headers={"X-API-Key": "other-tenant-key"})
    assert allowed.status_code == 200
    assert allowed.json()["reviewer_id"].startswith("reviewer_")


def test_cross_tenant_and_missing_objects_both_return_404() -> None:
    identity = Identity(
        tenant_id="tenant-a", roles=frozenset({"reader"}), reviewer_id="reviewer_server"
    )
    session = Mock(spec=Session)

    session.scalar.return_value = Dataset(tenant_id="tenant-b", id="shared-id")
    with pytest.raises(APIError) as cross_tenant:
        get_tenant_object(session, Dataset, identity, id="shared-id")
    assert cross_tenant.value.status_code == 404
    statement = session.scalar.call_args.args[0]
    where_sql = str(
        statement.whereclause.compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )
    assert "tenant_id" in where_sql
    assert "tenant-a" in where_sql
    assert "shared-id" in where_sql

    session.scalar.return_value = None
    with pytest.raises(APIError) as missing:
        get_tenant_object(session, Dataset, identity, id="missing-id")
    assert missing.value.status_code == 404
    assert missing.value.code == "not_found"
