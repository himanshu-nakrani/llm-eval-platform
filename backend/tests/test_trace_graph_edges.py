from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.config import Settings
from app.database import create_db_engine, get_db
from app.main import create_app
from app.models import Base, IdempotencyRecord, Span, Trace

INGEST_KEY = "testgen-trace-ingest-key"
READER_KEY = "testgen-trace-reader-key"
START = datetime(2026, 1, 1, tzinfo=timezone.utc)


@pytest.fixture
def trace_env(settings: Settings) -> Iterator[tuple[TestClient, list[datetime]]]:
    # Arrange an isolated tenant and public ingest/reader credentials per test.
    tenant_id = f"testgen-trace-{uuid4().hex}"
    engine = create_db_engine(settings)
    Base.metadata.create_all(engine)
    trace_settings = Settings(
        _env_file=None,
        database_url=settings.database_url,
        llm_eval_api_keys={
            INGEST_KEY: {"tenant_id": tenant_id, "roles": ["ingest"]},
            READER_KEY: {"tenant_id": tenant_id, "roles": ["reader"]},
        },
    )
    application = create_app(trace_settings)

    def override_get_db() -> Iterator[Session]:
        with Session(engine, expire_on_commit=False) as session:
            yield session

    application.dependency_overrides[get_db] = override_get_db
    now = [START]
    application.state.trace_clock = lambda: now[0]
    try:
        with TestClient(application, raise_server_exceptions=False) as client:
            yield client, now
    finally:
        # Delete only rows belonging to this test's unique tenant.
        with Session(engine) as session:
            with session.begin():
                session.execute(delete(Span).where(Span.tenant_id == tenant_id))
                session.execute(delete(Trace).where(Trace.tenant_id == tenant_id))
                session.execute(
                    delete(IdempotencyRecord).where(
                        IdempotencyRecord.tenant_id == tenant_id
                    )
                )
        engine.dispose()


def _span(
    trace_id: str,
    span_id: str,
    *,
    parent_id: str | None = None,
    kind: str = "tool",
) -> dict[str, object]:
    return {
        "trace_id": trace_id,
        "span_id": span_id,
        "parent_id": parent_id,
        "kind": kind,
        "name": span_id,
        "started_at": START.isoformat(),
        "elapsed_ms": 1.0,
        "status": "ok",
        "attributes": {},
    }


def _ingest(client: TestClient, spans: list[dict[str, object]]) -> None:
    response = client.post(
        "/v1/trace-batches",
        json={"spans": spans},
        headers={"X-API-Key": INGEST_KEY, "Idempotency-Key": uuid4().hex},
    )
    assert response.status_code == 202
    assert response.json()["accepted"] == len(spans)
    assert response.json()["duplicates"] == 0


def _detail(client: TestClient, trace_id: str) -> dict:
    response = client.get(
        f"/v1/traces/{trace_id}", headers={"X-API-Key": READER_KEY}
    )
    assert response.status_code == 200
    return response.json()


def test_public_ingest_and_read_complete_disordered_graph(trace_env) -> None:
    # Arrange a valid graph whose children arrive before their parents.
    client, _ = trace_env
    trace_id = f"complete-{uuid4().hex}"
    spans = [
        _span(trace_id, "leaf", parent_id="child"),
        _span(trace_id, "root", kind="request"),
        _span(trace_id, "child", parent_id="root"),
    ]

    # Act: ingest and read through the public HTTP API.
    _ingest(client, spans)
    detail = _detail(client, trace_id)

    # Assert: every parent link is retained and the graph completes honestly.
    assert detail["trace"]["state"] == "complete"
    assert detail["trace"]["root_span_id"] == "root"
    assert detail["trace"]["span_count"] == 3
    assert {
        span["span_id"]: span["parent_id"] for span in detail["spans"]
    } == {span["span_id"]: span["parent_id"] for span in spans}

    listed = client.get("/v1/traces", headers={"X-API-Key": READER_KEY})
    assert listed.status_code == 200
    assert listed.json()["traces"][0]["state"] == "complete"
    assert listed.json()["traces"][0]["span_count"] == 3


def test_public_read_tracks_missing_parent_until_late_root_arrives(trace_env) -> None:
    # Arrange a child whose request root has not arrived.
    client, now = trace_env
    trace_id = f"late-root-{uuid4().hex}"
    _ingest(client, [_span(trace_id, "child", parent_id="root")])

    # Act / assert: a new incomplete graph is open, then partial at the time boundary.
    assert _detail(client, trace_id)["trace"]["state"] == "open"
    now[0] = START + timedelta(seconds=120)
    partial = _detail(client, trace_id)["trace"]
    assert partial["state"] == "partial"
    assert partial["root_span_id"] is None

    # Act / assert: the late root resolves the same public trace to complete.
    _ingest(client, [_span(trace_id, "root", kind="request")])
    complete = _detail(client, trace_id)["trace"]
    assert complete["state"] == "complete"
    assert complete["root_span_id"] == "root"
    assert complete["span_count"] == 2


@pytest.mark.parametrize("cycle", ["self", "multi-node"])
@pytest.mark.xfail(
    strict=True,
    reason="TESTGEN-TRACE-001: cyclic components must be partial/invalid, never complete",
)
def test_public_read_rejects_cyclic_graph(trace_env, cycle: str) -> None:
    # Arrange a valid request root plus a disconnected cyclic component.
    client, now = trace_env
    trace_id = f"cycle-{cycle}-{uuid4().hex}"
    cyclic_spans = (
        [_span(trace_id, "self", parent_id="self")]
        if cycle == "self"
        else [
            _span(trace_id, "cycle-a", parent_id="cycle-b"),
            _span(trace_id, "cycle-b", parent_id="cycle-a"),
        ]
    )
    _ingest(
        client,
        [_span(trace_id, "root", kind="request"), *cyclic_spans],
    )
    now[0] = START + timedelta(seconds=121)

    # Act / assert: public detail must not call a cyclic graph complete.
    trace = _detail(client, trace_id)["trace"]
    assert trace["state"] == "partial"
    assert trace["completed_at"] is None


@pytest.mark.xfail(
    strict=True,
    reason="TESTGEN-TRACE-002: multiple request roots are ambiguous and must not be silently completed",
)
def test_public_read_rejects_multiple_request_roots(trace_env) -> None:
    # Arrange two parentless request spans in one trace.
    client, now = trace_env
    trace_id = f"roots-{uuid4().hex}"
    _ingest(
        client,
        [
            _span(trace_id, "root-a", kind="request"),
            _span(trace_id, "root-b", kind="request"),
        ],
    )
    now[0] = START + timedelta(seconds=121)

    # Act / assert: public detail exposes ambiguity instead of choosing a root.
    trace = _detail(client, trace_id)["trace"]
    assert trace["state"] == "partial"
    assert trace["root_span_id"] is None
    assert trace["completed_at"] is None
