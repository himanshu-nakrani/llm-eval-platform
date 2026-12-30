from __future__ import annotations

from collections.abc import Iterator
import os

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.auth import Identity, get_current_identity, require_roles
from app.config import Settings
from app.errors import APIError
from app.main import create_app


@pytest.fixture
def settings() -> Settings:
    return Settings(
        _env_file=None,
        database_url=os.environ.get(
            "LLM_EVAL_TEST_DATABASE_URL",
            "postgresql+psycopg://postgres:postgres@localhost:5432/llm_eval_test",
        ),
        llm_eval_api_keys={
            "test-reviewer-key": {
                "tenant_id": "tenant-a",
                "roles": ["reviewer", "reader"],
            },
            "test-reader-key": {"tenant_id": "tenant-a", "roles": ["reader"]},
            "other-tenant-key": {"tenant_id": "tenant-b", "roles": ["reviewer"]},
        },
    )


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    application = create_app(settings)

    @application.get("/test/identity")
    def test_identity(
        tenant_id: str | None = None,
        reviewer_id: str | None = None,
        identity: Identity = Depends(get_current_identity),
    ) -> dict[str, object]:
        return {
            "tenant_id": identity.tenant_id,
            "roles": sorted(identity.roles),
            "reviewer_id": identity.reviewer_id,
        }

    @application.get("/test/reviewer")
    def test_reviewer(
        identity: Identity = Depends(require_roles("reviewer")),
    ) -> dict[str, str]:
        return {"reviewer_id": identity.reviewer_id}

    @application.get("/test/error")
    def test_error() -> None:
        raise APIError(409, "test_conflict", "Conflict for correlation test")

    @application.get("/test/unhandled")
    def test_unhandled() -> None:
        raise RuntimeError("sensitive internal detail")

    @application.get("/test/validation")
    def test_validation(value: int) -> dict[str, int]:
        return {"value": value}

    return application


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client
