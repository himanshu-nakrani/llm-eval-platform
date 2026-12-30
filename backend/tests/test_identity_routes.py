from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import Settings, get_settings
from app.errors import install_correlation_id_middleware, install_error_handlers
from app.identity_routes import router


@pytest.fixture
def identity_client(settings: Settings) -> Iterator[TestClient]:
    application = FastAPI()
    install_error_handlers(application)
    install_correlation_id_middleware(application)
    application.include_router(router)
    application.dependency_overrides[get_settings] = lambda: settings
    with TestClient(application, raise_server_exceptions=False) as test_client:
        yield test_client


def test_whoami_returns_only_the_server_resolved_identity(
    identity_client: TestClient,
) -> None:
    response = identity_client.get(
        "/v1/whoami?tenant_id=tenant-b&reviewer_id=client-controlled",
        headers={
            "X-API-Key": "test-reviewer-key",
            "X-Tenant-ID": "tenant-b",
            "X-Reviewer-ID": "client-controlled",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"tenant_id", "roles", "reviewer_id"}
    assert body["tenant_id"] == "tenant-a"
    assert body["roles"] == ["reader", "reviewer"]
    assert body["reviewer_id"].startswith("reviewer_")
    assert body["reviewer_id"] != "client-controlled"
    assert "test-reviewer-key" not in response.text

    other = identity_client.get(
        "/v1/whoami",
        headers={"X-API-Key": "other-tenant-key", "X-Tenant-ID": "tenant-a"},
    )
    assert other.status_code == 200
    assert other.json()["tenant_id"] == "tenant-b"
    assert other.json()["reviewer_id"] != body["reviewer_id"]


def test_whoami_rejects_missing_and_invalid_keys_without_reflection(
    identity_client: TestClient,
) -> None:
    for headers in ({}, {"X-API-Key": "wrong-key"}):
        response = identity_client.get("/v1/whoami", headers=headers)

        assert response.status_code == 401
        body = response.json()
        assert set(body) == {"error"}
        assert set(body["error"]) == {"code", "message", "correlation_id"}
        assert body["error"]["code"] == "unauthorized"
        assert body["error"]["message"] == "Missing or invalid API key"
        assert body["error"]["correlation_id"] == response.headers["X-Correlation-ID"]
        assert "wrong-key" not in response.text
        assert "tenant-a" not in response.text
        assert "tenant-b" not in response.text
