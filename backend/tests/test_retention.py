from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.auth import Identity
from app.config import Settings
from app.database import create_db_engine, get_db
from app.evaluation_service import EvaluationRequest, create_evaluation_run, execute_run
import app.evaluation_service as evaluation_service
from app.errors import APIError
from app.fixture_service import fixture_ref, store_fixture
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
    RetentionTombstone,
    Review,
    Score,
    Span,
    Trace,
)
from app.retention_service import list_tombstones, purge_expired
from app.trace_service import ingest_trace_batch


@pytest.fixture
def engine(settings):
    database = create_db_engine(settings)
    Base.metadata.create_all(database)
    yield database
    database.dispose()


@pytest.fixture
def tenant(engine):
    value = f"retention-{uuid4().hex}"
    yield value
    with Session(engine) as session:
        with session.begin():
            for model in (
                Score,
                Review,
                Decision,
                Calibration,
                CaseExecution,
                IdempotencyRecord,
                RetentionTombstone,
                EvalRun,
                Span,
                Trace,
                Fixture,
                CaseVersion,
                DatasetRevision,
                Dataset,
            ):
                session.execute(delete(model).where(model.tenant_id == value))


def _identity(tenant_id: str) -> Identity:
    return Identity(
        tenant_id=tenant_id,
        roles=frozenset({"reviewer", "reader"}),
        reviewer_id="retention-reviewer",
    )


def _add_fixture(session: Session, tenant_id: str, content: dict, expires_at: datetime) -> str:
    ref = fixture_ref(content)
    session.add(
        Fixture(
            tenant_id=tenant_id,
            ref=ref,
            content=content,
            payload_approved=True,
            redaction_state="redacted",
            expires_at=expires_at,
            created_by="retention-test",
        )
    )
    return ref


def _span(trace_id: str, span_id: str, now: datetime, **overrides) -> dict:
    value = {
        "trace_id": trace_id,
        "span_id": span_id,
        "parent_id": None,
        "kind": "request",
        "name": "retention-test",
        "started_at": now,
        "elapsed_ms": 1.0,
        "status": "ok",
        "attributes": {},
    }
    value.update(overrides)
    return value


def test_nondefault_direct_and_trace_ttl_preserve_existing_expiry(engine, tenant) -> None:
    now = datetime(2026, 2, 1, tzinfo=timezone.utc)
    identity = _identity(tenant)
    with Session(engine, expire_on_commit=False) as session:
        with session.begin():
            first = store_fixture(
                session,
                identity,
                {"value": "direct"},
                True,
                "redacted",
                now=now,
                payload_ttl_days=3,
            )
            second = store_fixture(
                session,
                identity,
                {"value": "direct"},
                True,
                "redacted",
                now=now + timedelta(days=1),
                payload_ttl_days=9,
            )
            assert first.expires_at == now + timedelta(days=3)
            assert second.expires_at == first.expires_at

            ingest_trace_batch(
                session,
                identity,
                [
                    _span(
                        "trace-ttl",
                        "root",
                        now,
                        payload={"value": "trace"},
                        payload_approved=True,
                        redaction_state="redacted",
                    )
                ],
                clock=lambda: now,
                payload_ttl_days=4,
                trace_ttl_days=10,
            )
            trace = session.scalar(
                select(Trace).where(Trace.tenant_id == tenant, Trace.trace_id == "trace-ttl")
            )
            span = session.scalar(
                select(Span).where(
                    Span.tenant_id == tenant,
                    Span.trace_id == "trace-ttl",
                    Span.span_id == "root",
                )
            )
            payload = session.scalar(
                select(Fixture).where(Fixture.tenant_id == tenant, Fixture.ref == span.payload_ref)
            )
            original_trace_expiry = trace.expires_at
            assert original_trace_expiry == now + timedelta(days=10)
            assert payload.expires_at == now + timedelta(days=4)

            ingest_trace_batch(
                session,
                identity,
                [_span("trace-ttl", "late", now + timedelta(days=1), kind="tool")],
                clock=lambda: now + timedelta(days=1),
                payload_ttl_days=8,
                trace_ttl_days=99,
            )
            session.refresh(trace)
            assert trace.expires_at == original_trace_expiry


def _http_request(dataset_id: str) -> EvaluationRequest:
    arm = {
        "app_revision": "app-1",
        "prompt_revision": "prompt-1",
        "model": "model-1",
        "provider_revision": "provider-1",
        "adapter": {"type": "http", "url": "https://example.invalid/adapter"},
        "payload_approval": {"approved": True, "redaction_state": "redacted"},
    }
    return EvaluationRequest.model_validate(
        {
            "dataset": {"id": dataset_id, "revision": 1},
            "baseline": arm,
            "candidate": arm,
            "rubric_revision": 1,
            "grader_revision": "grader-1",
            "gate": {"policy_revision": 1, "tolerance_points": 0, "mandatory_categories": []},
        }
    )


def _seed_http_run(session: Session, tenant_id: str, dataset_id: str) -> str:
    session.add(Dataset(tenant_id=tenant_id, id=dataset_id, name=dataset_id, current_revision=1, created_by="test"))
    session.add(DatasetRevision(tenant_id=tenant_id, dataset_id=dataset_id, revision=1, manifest_hash="manifest", case_count=1, created_by="test"))
    session.flush()
    session.add(
        CaseVersion(
            tenant_id=tenant_id,
            id="case-1",
            revision=1,
            dataset_id=dataset_id,
            dataset_revision=1,
            category="access",
            input={"question": "fictitious"},
            expected={
                "required_refs": [],
                "forbidden_refs": [],
                "allowed_tools": [],
                "expected_tool_calls": [],
                "required_abstention": False,
                "max_latency_ms": 1000,
                "max_cost": 10,
                "output_schema": {
                    "type": "object",
                    "required": ["answer"],
                    "properties": {"answer": {"type": "string", "minLength": 1}},
                },
            },
            permitted_refs=[],
            redaction_state="redacted",
            payload_approved=True,
            mandatory=True,
            created_by="test",
        )
    )
    session.flush()
    run = create_evaluation_run(
        session,
        tenant_id=tenant_id,
        request=_http_request(dataset_id),
        created_by="retention-test",
    )
    return run.id


def test_approved_http_outputs_use_nondefault_ttl(engine, tenant, monkeypatch) -> None:
    dataset_id = f"dataset-{uuid4().hex}"
    with Session(engine) as session:
        with session.begin():
            run_id = _seed_http_run(session, tenant, dataset_id)

    calls = []

    def fake_post(url, *, json, timeout):
        calls.append(url)
        output = {
            "output": {"answer": "fictitious answer"},
            "citations": [],
            "abstained": False,
            "tool_calls": [],
            "spans": [],
            "latency_ms": 1,
            "cost": 0.1,
            "tokens_in": 1,
            "tokens_out": 1,
            "provider_error": None,
        }
        return httpx.Response(200, json=output, request=httpx.Request("POST", url))

    monkeypatch.setattr(evaluation_service.httpx, "post", fake_post)
    execute_run(tenant, run_id, engine=engine, payload_ttl_days=5)

    assert len(calls) == 2
    with Session(engine) as session:
        executions = session.scalars(
            select(CaseExecution).where(CaseExecution.tenant_id == tenant, CaseExecution.run_id == run_id)
        ).all()
        refs = {execution.output for execution in executions}
        assert len(refs) == 2
        fixtures = session.scalars(select(Fixture).where(Fixture.tenant_id == tenant, Fixture.ref.in_(refs))).all()
        assert len(fixtures) == 2
        assert all(fixture.expires_at - fixture.created_at == timedelta(days=5) for fixture in fixtures)


def test_expiry_worker_physically_deletes_spans_before_traces_and_payloads(engine, tenant) -> None:
    now = datetime(2026, 3, 1, tzinfo=timezone.utc)
    secret = "fictitious-purged-payload-marker"
    with Session(engine) as session:
        with session.begin():
            expired_ref = _add_fixture(session, tenant, {"secret": secret}, now - timedelta(seconds=1))
            control_ref = _add_fixture(session, tenant, {"value": "control"}, now + timedelta(days=1))
            session.add(
                Trace(
                    tenant_id=tenant,
                    trace_id="expired-trace",
                    state="complete",
                    first_seen_at=now - timedelta(days=31),
                    last_seen_at=now - timedelta(days=31),
                    expires_at=now - timedelta(seconds=1),
                )
            )
            session.add(
                Trace(
                    tenant_id=tenant,
                    trace_id="control-trace",
                    state="open",
                    first_seen_at=now,
                    last_seen_at=now,
                    expires_at=now + timedelta(days=1),
                )
            )
            session.flush()
            for span_id in ("root", "child"):
                session.add(
                    Span(
                        tenant_id=tenant,
                        trace_id="expired-trace",
                        span_id=span_id,
                        parent_id=None if span_id == "root" else "root",
                        kind="request" if span_id == "root" else "tool",
                        name=span_id,
                        started_at=now - timedelta(days=31),
                        elapsed_ms=1,
                        status="ok",
                        attributes={},
                        payload_ref=expired_ref if span_id == "child" else None,
                        payload_approved=span_id == "child",
                        redaction_state="redacted",
                    )
                )

    counts = purge_expired(engine=engine, now=now, batch_size=1)
    assert counts["fixture"] >= 1
    assert counts["trace"] >= 1
    with Session(engine) as session:
        assert session.scalar(select(Fixture).where(Fixture.tenant_id == tenant, Fixture.ref == expired_ref)) is None
        assert session.scalar(select(Fixture).where(Fixture.tenant_id == tenant, Fixture.ref == control_ref)) is not None
        assert session.scalar(select(Trace).where(Trace.tenant_id == tenant, Trace.trace_id == "expired-trace")) is None
        assert session.scalar(select(Trace).where(Trace.tenant_id == tenant, Trace.trace_id == "control-trace")) is not None
        assert session.scalar(select(func.count()).select_from(Span).where(Span.tenant_id == tenant, Span.trace_id == "expired-trace")) == 0
        tombstones = session.scalars(select(RetentionTombstone).where(RetentionTombstone.tenant_id == tenant)).all()
        assert {(row.resource_type, row.resource_id) for row in tombstones} >= {
            ("fixture", expired_ref),
            ("trace", "expired-trace"),
        }
        assert all(secret not in str(row.__dict__) for row in tombstones)


def test_purge_api_is_idempotent_and_cross_tenant_missing_creates_no_tombstone(engine, settings, tenant) -> None:
    other_tenant = f"retention-other-{uuid4().hex}"
    api_settings = Settings(
        _env_file=None,
        database_url=settings.database_url,
        llm_eval_api_keys={
            "retention-reviewer-key": {"tenant_id": tenant, "roles": ["reviewer", "reader"]},
            "retention-reader-key": {"tenant_id": tenant, "roles": ["reader"]},
            "retention-other-key": {"tenant_id": other_tenant, "roles": ["reviewer", "reader"]},
        },
    )
    application = create_app(api_settings, recover_on_startup=False)
    application.state.get_engine = lambda: engine

    def override_db():
        with Session(engine, expire_on_commit=False) as session:
            yield session

    application.dependency_overrides[get_db] = override_db
    secret = "fictitious-api-payload-marker"
    with Session(engine) as session:
        with session.begin():
            ref = _add_fixture(session, tenant, {"value": secret}, datetime.now(timezone.utc) + timedelta(days=1))
    body = {"reason": "reviewer_request", "fixture_refs": [ref], "trace_ids": []}
    try:
        with TestClient(application, raise_server_exceptions=False) as client:
            cross = client.post(
                "/v1/retention/purge",
                json=body,
                headers={"X-API-Key": "retention-other-key", "Idempotency-Key": "cross-key"},
            )
            assert cross.status_code == 404
            with Session(engine) as session:
                assert session.scalar(select(Fixture).where(Fixture.tenant_id == tenant, Fixture.ref == ref)) is not None
                assert session.scalar(select(func.count()).select_from(RetentionTombstone).where(RetentionTombstone.tenant_id.in_([tenant, other_tenant]))) == 0

            headers = {"X-API-Key": "retention-reviewer-key", "Idempotency-Key": "purge-key"}
            first = client.post("/v1/retention/purge", json=body, headers=headers)
            assert first.status_code == 200
            assert secret not in first.text
            replay = client.post("/v1/retention/purge", json=body, headers=headers)
            assert replay.status_code == first.status_code
            assert replay.json() == first.json()
            repeated = client.post(
                "/v1/retention/purge",
                json=body,
                headers={"X-API-Key": "retention-reviewer-key", "Idempotency-Key": "different-key"},
            )
            assert repeated.status_code == 200
            assert repeated.json()["purged"] == []
            with Session(engine) as session:
                with pytest.raises(APIError) as purged_error:
                    with session.begin():
                        store_fixture(
                            session,
                            _identity(tenant),
                            {"value": secret},
                            True,
                            "redacted",
                        )
                assert purged_error.value.status_code == 409

            listed = client.get("/v1/retention/tombstones", headers={"X-API-Key": "retention-reader-key"})
            assert listed.status_code == 200
            assert len(listed.json()["tombstones"]) == 1
            assert listed.json()["tombstones"][0]["resource_id"] == ref
            assert secret not in listed.text
            cross_listed = client.get("/v1/retention/tombstones", headers={"X-API-Key": "retention-other-key"})
            assert cross_listed.json() == {"tombstones": []}

            with Session(engine) as session:
                with session.begin():
                    now = datetime.now(timezone.utc)
                    session.add(
                        Trace(
                            tenant_id=tenant,
                            trace_id="purged-trace",
                            state="complete",
                            first_seen_at=now,
                            last_seen_at=now,
                            expires_at=now + timedelta(days=1),
                        )
                    )
            trace_purge = client.post(
                "/v1/retention/purge",
                json={"reason": "reviewer_request", "fixture_refs": [], "trace_ids": ["purged-trace"]},
                headers={"X-API-Key": "retention-reviewer-key", "Idempotency-Key": "trace-purge-key"},
            )
            assert trace_purge.status_code == 200
            ingested = client.post(
                "/v1/trace-batches",
                json={
                    "spans": [
                        {
                            "trace_id": "purged-trace",
                            "span_id": "after-purge",
                            "parent_id": None,
                            "kind": "request",
                            "name": "after-purge",
                            "started_at": datetime.now(timezone.utc).isoformat(),
                            "elapsed_ms": 1,
                            "status": "ok",
                            "attributes": {},
                        }
                    ]
                },
                headers={"X-API-Key": "retention-reviewer-key", "Idempotency-Key": "purged-ingest-key"},
            )
            assert ingested.status_code == 409
            assert "trace_purged" in ingested.text

            missing = client.post(
                "/v1/retention/purge",
                json={"reason": "reviewer_request", "fixture_refs": ["sha256:" + "0" * 64], "trace_ids": []},
                headers={"X-API-Key": "retention-reviewer-key", "Idempotency-Key": "missing-key"},
            )
            assert missing.status_code == 404
            invalid_reason = client.post(
                "/v1/retention/purge",
                json={"reason": "customer secret narrative", "fixture_refs": [ref], "trace_ids": []},
                headers={"X-API-Key": "retention-reviewer-key", "Idempotency-Key": "invalid-reason-key"},
            )
            assert invalid_reason.status_code == 422
            assert "customer secret narrative" not in invalid_reason.text
        with Session(engine) as session:
            assert session.scalar(select(Fixture).where(Fixture.tenant_id == tenant, Fixture.ref == ref)) is None
            assert session.scalar(select(func.count()).select_from(RetentionTombstone).where(RetentionTombstone.tenant_id == tenant)) == 2
            assert session.scalar(select(func.count()).select_from(RetentionTombstone).where(RetentionTombstone.tenant_id == other_tenant)) == 0
    finally:
        with Session(engine) as session:
            with session.begin():
                for model in (IdempotencyRecord, RetentionTombstone, Fixture):
                    session.execute(delete(model).where(model.tenant_id == other_tenant))


def test_tombstone_listing_redacts_legacy_unsafe_fields() -> None:
    row = SimpleNamespace(
        resource_type="fixture",
        resource_id="not-a-fixture-ref",
        reason="customer secret narrative",
        actor="sk-live-rawSecret123",
        created_at=datetime.now(timezone.utc),
        dependent_run_ids=["run-1", "run/1", "sk-live-rawSecret123"],
    )

    class ScalarResult:
        def all(self):
            return [row]

    class SessionStub:
        def scalars(self, _statement):
            return ScalarResult()

    projected = list_tombstones(SessionStub(), tenant_id="tenant-a")

    assert projected == [
        {
            "resource_type": "fixture",
            "resource_id": "redacted",
            "reason": "redacted",
            "actor": "redacted",
            "created_at": row.created_at.isoformat(),
            "dependent_run_ids": ["run-1"],
        }
    ]
    assert "rawSecret123" not in str(projected)
    assert "customer secret" not in str(projected)
