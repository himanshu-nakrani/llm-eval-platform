from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.auth import Identity, get_current_identity
from app.database import create_db_engine, get_db
from app.evaluation_service import EvaluationRequest
import app.evaluation_service as service
from app.main import create_app
from app.models import (
    Base,
    Calibration,
    CaseExecution,
    CaseVersion,
    Dataset,
    DatasetRevision,
    Decision,
    EvalRun,
    Fixture,
    IdempotencyRecord,
    Review,
    Score,
)


@pytest.fixture
def engine(settings):
    database = create_db_engine(settings)
    try:
        with database.connect():
            pass
    except SQLAlchemyError as exc:
        database.dispose()
        pytest.skip(f"PostgreSQL test login unavailable ({type(exc).__name__})")
    Base.metadata.create_all(database)
    yield database
    database.dispose()


def _cleanup(engine, tenant_id: str) -> None:
    with Session(engine) as session:
        with session.begin():
            for model in (
                Calibration, Decision, Review, Score, CaseExecution,
                IdempotencyRecord, EvalRun, Fixture, CaseVersion,
                DatasetRevision, Dataset,
            ):
                session.execute(delete(model).where(model.tenant_id == tenant_id))


def _seed(engine, tenant_id: str):
    dataset_id = f"dataset-{uuid4().hex}"
    baseline_ref = "sha256:" + uuid4().hex + uuid4().hex
    candidate_ref = "sha256:" + uuid4().hex + uuid4().hex
    output = {
        "output": {"answer": "answer"},
        "citations": ["ref"],
        "abstained": False,
        "tool_calls": [],
        "spans": [],
        "latency_ms": 10,
        "cost": 0.1,
        "provider_error": None,
    }
    expected = {
        "required_refs": ["ref"],
        "forbidden_refs": ["forbidden"],
        "allowed_tools": [],
        "expected_tool_calls": [],
        "required_abstention": False,
        "max_latency_ms": 1000,
        "max_cost": 1,
        "output_schema": {
            "type": "object",
            "required": ["answer"],
            "properties": {"answer": {"type": "string", "minLength": 1}},
        },
    }
    with Session(engine) as session:
        with session.begin():
            session.add(Dataset(tenant_id=tenant_id, id=dataset_id, name=dataset_id, current_revision=1, created_by="test"))
            session.add(DatasetRevision(tenant_id=tenant_id, dataset_id=dataset_id, revision=1, manifest_hash="manifest", case_count=1, created_by="test"))
            session.flush()
            session.add(CaseVersion(tenant_id=tenant_id, id="case-1", revision=1, dataset_id=dataset_id, dataset_revision=1, category="access", input={"question": "q"}, expected=expected, permitted_refs=["ref"], redaction_state="redacted", payload_approved=True, mandatory=True, created_by="test"))
            for ref in (baseline_ref, candidate_ref):
                session.add(Fixture(tenant_id=tenant_id, ref=ref, content={"case-1": output}, payload_approved=True, redaction_state="redacted", expires_at=datetime.now(timezone.utc) + timedelta(days=1), created_by="test"))
    body = {
        "dataset": {"id": dataset_id, "revision": 1},
        "baseline": {"app_revision": "app-1", "prompt_revision": "p1", "model": "m", "provider_revision": "pr", "adapter": {"type": "fixture", "ref": baseline_ref}},
        "candidate": {"app_revision": "app-2", "prompt_revision": "p2", "model": "m", "provider_revision": "pr", "adapter": {"type": "fixture", "ref": candidate_ref}},
        "rubric_revision": 3,
        "grader_revision": "g",
        "gate": {"policy_revision": 2, "tolerance_points": 2, "mandatory_categories": ["access"]},
    }
    return body


def test_submission_idempotency_reports_and_tenant_isolation(engine, settings, monkeypatch):
    tenant_id = f"routes-{uuid4().hex}"
    current = {"tenant_id": tenant_id}
    monkeypatch.setattr(service, "get_engine", lambda: engine)
    application = create_app(settings)

    def override_db():
        with Session(engine, expire_on_commit=False) as session:
            yield session

    async def override_identity():
        return Identity(
            tenant_id=current["tenant_id"],
            roles=frozenset({"reviewer", "reader", "admin"}),
            reviewer_id="server-reviewer",
        )

    application.dependency_overrides[get_db] = override_db
    application.dependency_overrides[get_current_identity] = override_identity
    body = _seed(engine, tenant_id)
    key = f"key-{uuid4().hex}"
    headers = {"X-API-Key": "test-reviewer-key", "Idempotency-Key": key}
    try:
        with TestClient(application) as client:
            first = client.post("/v1/evaluations", json=body, headers=headers)
            assert first.status_code == 202, first.text
            accepted = first.json()
            assert accepted["state"] == "queued"
            assert accepted["expected_cases"] == 1
            run_id = accepted["run_id"]

            replay = client.post("/v1/evaluations", json=body, headers=headers)
            assert replay.status_code == 202
            assert replay.json() == accepted
            changed = dict(body)
            changed["rubric_revision"] = 4
            conflict = client.post("/v1/evaluations", json=changed, headers=headers)
            assert conflict.status_code == 409

            decision = client.get(f"/v1/evaluations/{run_id}/decision", headers={"X-API-Key": "test-reader-key"})
            assert decision.status_code == 200, decision.text
            assert decision.json()["decision"] == "allowed"
            assert decision.json()["completed"] == 1
            detail = client.get(f"/v1/evaluations/{run_id}", headers={"X-API-Key": "test-reader-key"})
            assert detail.status_code == 200
            assert detail.json()["baseline"]["prompt_revision"] == "p1"
            assert detail.json()["cases"][0]["outcome"] == "tie"
            listing = client.get("/v1/evaluations", headers={"X-API-Key": "test-reader-key"})
            assert listing.status_code == 200
            assert any(item["run_id"] == run_id for item in listing.json()["evaluations"])

            current["tenant_id"] = f"other-{uuid4().hex}"
            cross_tenant = client.get(f"/v1/evaluations/{run_id}", headers={"X-API-Key": "other-tenant-key"})
            assert cross_tenant.status_code == 404

            current["tenant_id"] = tenant_id
            missing = dict(body)
            missing["dataset"] = {"id": "missing", "revision": 99}
            missing_response = client.post(
                "/v1/evaluations",
                json=missing,
                headers={"X-API-Key": "test-reviewer-key", "Idempotency-Key": f"missing-{uuid4().hex}"},
            )
            assert missing_response.status_code == 422

            credential_body = deepcopy(body)
            credential_body["candidate"]["adapter"] = {
                "type": "http",
                "url": "https://user:password@example.test/evaluate",
            }
            credential_response = client.post(
                "/v1/evaluations",
                json=credential_body,
                headers={"X-API-Key": "test-reviewer-key", "Idempotency-Key": f"credential-{uuid4().hex}"},
            )
            assert credential_response.status_code == 422

            arbitrary_fixture_body = deepcopy(body)
            arbitrary_fixture_body["baseline"]["tool_fixtures"] = {
                "tool": {"nested": "raw-content"}
            }
            arbitrary_fixture_response = client.post(
                "/v1/evaluations",
                json=arbitrary_fixture_body,
                headers={"X-API-Key": "test-reviewer-key", "Idempotency-Key": f"arbitrary-{uuid4().hex}"},
            )
            assert arbitrary_fixture_response.status_code == 422
    finally:
        _cleanup(engine, tenant_id)
