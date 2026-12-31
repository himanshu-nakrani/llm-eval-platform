from __future__ import annotations

import os
from typing import Any

import httpx
import pytest

from app.config import Settings
from app.main import create_app

DATABASE_URL = os.environ.get("LLM_EVAL_TEST_DATABASE_URL")

ROUTE_CASES = [
    ("POST", "/v1/trace-batches", {"spans": []}),
    ("GET", "/v1/traces", None),
    ("GET", "/v1/traces/trace-1", None),
    ("POST", "/v1/fixtures", {"content": {}, "payload_approved": True, "redaction_state": "redacted"}),
    ("GET", "/v1/fixtures/sha256:abc", None),
    ("POST", "/v1/datasets", {"id": "dataset-1", "name": "Dataset"}),
    ("POST", "/v1/datasets/dataset-1/revisions", {"cases": []}),
    ("GET", "/v1/datasets", None),
    ("GET", "/v1/datasets/dataset-1", None),
    ("POST", "/v1/evaluations", {}),
    ("GET", "/v1/evaluations", None),
    ("GET", "/v1/evaluations/run-1/decision", None),
    ("GET", "/v1/evaluations/run-1", None),
    ("POST", "/v1/cases/case-1/reviews", {"run_id": "run-1", "adjudicated_value": "pass", "reason": "reason"}),
    ("GET", "/v1/reviews", None),
    ("GET", "/v1/cases/case-1/reviews", None),
    ("POST", "/v1/retention/purge", {"fixture_refs": [], "trace_ids": [], "reason": "reviewer_request"}),
    ("GET", "/v1/retention/tombstones", None),
    (
        "GET",
        "/v1/calibrations?grader_revision=grader-v1&rubric_revision=1&baseline_prompt_revision=base-v1&candidate_prompt_revision=candidate-v1",
        None,
    ),
    ("GET", "/v1/calibrations/calibration-1", None),
    ("GET", "/v1/whoami", None),
]

DENIED_ROLE_CASES = [
    ("ingest", "GET", "/v1/traces"),
    ("ingest", "GET", "/v1/datasets"),
    ("ingest", "GET", "/v1/evaluations"),
    ("ingest", "GET", "/v1/reviews"),
    ("ingest", "GET", "/v1/retention/tombstones"),
    ("ingest", "POST", "/v1/fixtures"),
    ("ingest", "POST", "/v1/datasets"),
    ("ingest", "POST", "/v1/evaluations"),
    ("ingest", "POST", "/v1/cases/case-1/reviews"),
    ("ingest", "POST", "/v1/retention/purge"),
    ("reader", "POST", "/v1/fixtures"),
    ("reader", "POST", "/v1/datasets"),
    ("reader", "POST", "/v1/evaluations"),
    ("reader", "POST", "/v1/cases/case-1/reviews"),
    ("reader", "POST", "/v1/retention/purge"),
    ("admin", "GET", "/v1/fixtures/sha256:abc"),
    ("admin", "GET", "/v1/datasets/dataset-1"),
    ("admin", "POST", "/v1/fixtures"),
    ("admin", "POST", "/v1/datasets"),
    ("admin", "POST", "/v1/cases/case-1/reviews"),
    (
        "admin",
        "GET",
        "/v1/calibrations?grader_revision=grader-v1&rubric_revision=1&baseline_prompt_revision=base-v1&candidate_prompt_revision=candidate-v1",
    ),
    ("admin", "GET", "/v1/calibrations/calibration-1"),
]


def settings() -> Settings:
    if DATABASE_URL is None:
        raise pytest.UsageError("LLM_EVAL_TEST_DATABASE_URL is required for route authorization tests")
    return Settings(
        _env_file=None,
        database_url=DATABASE_URL,
        llm_eval_api_keys={
            "ingest-key": {"tenant_id": "tenant-a", "roles": ["ingest"]},
            "reader-key": {"tenant_id": "tenant-a", "roles": ["reader"]},
            "reviewer-key": {"tenant_id": "tenant-a", "roles": ["reviewer"]},
            "admin-key": {"tenant_id": "tenant-a", "roles": ["admin"]},
        },
    )


def body_for(method: str, path: str) -> Any:
    return next(
        (body for route_method, route_path, body in ROUTE_CASES if route_method == method and route_path == path),
        {},
    )


async def request(method: str, path: str, api_key: str | None) -> httpx.Response:
    application = create_app(settings())
    headers = {"Idempotency-Key": "authorization-matrix-key"}
    if api_key is not None:
        headers["X-API-Key"] = api_key
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=application, raise_app_exceptions=False),
            base_url="http://testserver",
        ) as client:
            return await client.request(
                method,
                path,
                headers=headers,
                json=body_for(method, path),
            )
    finally:
        if application.state.engine is not None:
            application.state.engine.dispose()


@pytest.mark.parametrize(("method", "path", "_body"), ROUTE_CASES)
async def test_every_protected_route_rejects_a_missing_api_key(
    method: str, path: str, _body: Any
) -> None:
    response = await request(method, path, None)

    assert response.status_code == 401
    assert response.headers.get("X-Correlation-ID")


@pytest.mark.parametrize(("role", "method", "path"), DENIED_ROLE_CASES)
async def test_route_specific_roles_reject_unprivileged_identities(
    role: str, method: str, path: str
) -> None:
    response = await request(method, path, f"{role}-key")

    assert response.status_code == 403
    assert response.headers.get("X-Correlation-ID")
