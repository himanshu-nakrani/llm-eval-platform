from __future__ import annotations

import logging
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app import trace_routes
from app.config import Settings
from app.database import create_db_engine, get_db
from app.main import create_app
from app.models import Base, Fixture, IdempotencyRecord, Span, Trace
from app.trace_routes import FixedWindowRateLimiter

TENANTS = ("tenant-a", "tenant-b")


@pytest.fixture
def engine(settings):
    database = create_db_engine(settings)
    Base.metadata.create_all(database)
    yield database
    database.dispose()


def _clean(engine) -> None:
    with Session(engine) as session:
        with session.begin():
            session.execute(delete(Span).where(Span.tenant_id.in_(TENANTS)))
            session.execute(delete(Trace).where(Trace.tenant_id.in_(TENANTS)))
            session.execute(
                delete(IdempotencyRecord).where(
                    IdempotencyRecord.tenant_id.in_(TENANTS)
                )
            )
            session.execute(delete(Fixture).where(Fixture.tenant_id.in_(TENANTS)))


@pytest.fixture(autouse=True)
def clean_database(engine):
    _clean(engine)
    yield
    _clean(engine)


@pytest.fixture
def trace_settings(settings: Settings) -> Settings:
    return Settings(
        _env_file=None,
        database_url=settings.database_url,
        llm_eval_api_keys={
            "test-reviewer-key": {
                "tenant_id": "tenant-a",
                "roles": ["reviewer", "reader"],
            },
            "test-reader-key": {
                "tenant_id": "tenant-a",
                "roles": ["reader"],
            },
            "test-ingest-key": {
                "tenant_id": "tenant-a",
                "roles": ["ingest"],
            },
            "other-tenant-key": {
                "tenant_id": "tenant-b",
                "roles": ["reviewer", "reader"],
            },
        },
    )


@pytest.fixture
def trace_env(engine, trace_settings: Settings):
    application = create_app(trace_settings)

    def override_get_db():
        with Session(engine, expire_on_commit=False) as session:
            yield session

    application.dependency_overrides[get_db] = override_get_db
    with TestClient(application, raise_server_exceptions=False) as client:
        yield client, application


def _headers(
    api_key: str = "test-reviewer-key", idempotency_key: str | None = None
) -> dict[str, str]:
    return {
        "X-API-Key": api_key,
        "Idempotency-Key": idempotency_key or uuid4().hex,
    }


def _span(span_id: str = "root", **overrides) -> dict:
    value = {
        "trace_id": "trace",
        "span_id": span_id,
        "parent_id": None,
        "kind": "request" if span_id == "root" else "tool",
        "name": span_id,
        "started_at": "2026-01-01T00:00:00+00:00",
        "elapsed_ms": 1,
        "status": "ok",
        "attributes": {"route": "/ask"},
    }
    value.update(overrides)
    return value


def _post(client: TestClient, spans: list[dict], **header_overrides):
    headers = _headers(**header_overrides)
    return client.post(
        "/v1/trace-batches", json={"spans": spans}, headers=headers
    )


def test_batch_idempotency_replay_conflict_and_exact_dedupe(trace_env) -> None:
    client, _ = trace_env
    body = [_span(trace_id=f"idem-{uuid4().hex}")]
    key = uuid4().hex

    first = _post(client, body, idempotency_key=key)
    assert first.status_code == 202
    assert first.json()["accepted"] == 1
    assert first.json()["duplicates"] == 0

    replay = _post(client, body, idempotency_key=key)
    assert replay.status_code == 202
    assert replay.json() == first.json()

    changed = [dict(body[0], status="error")]
    conflict = _post(client, changed, idempotency_key=key)
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "idempotency_conflict"
    assert conflict.headers["X-Correlation-ID"] == conflict.json()["error"]["correlation_id"]

    duplicate = _post(client, body)
    assert duplicate.status_code == 202
    assert duplicate.json()["accepted"] == 0
    assert duplicate.json()["duplicates"] == 1
    assert duplicate.json()["trace_ids"] == first.json()["trace_ids"]


def test_rate_limit_returns_correlation_safe_429_and_retry_after(trace_env) -> None:
    client, application = trace_env
    now = [0.0]
    application.state.trace_rate_limiter = FixedWindowRateLimiter(
        limit=1,
        window_seconds=60,
        span_limit=100,
        clock=lambda: now[0],
    )
    first = _post(client, [_span(trace_id="rate-one")])
    assert first.status_code == 202

    limited = _post(client, [_span(trace_id="rate-two")])
    assert limited.status_code == 429
    assert limited.headers["Retry-After"] == "60"
    error = limited.json()["error"]
    assert error["code"] == "rate_limited"
    assert error["correlation_id"] == limited.headers["X-Correlation-ID"]
    assert "rate-two" not in limited.text

    now[0] = 60.0
    allowed = _post(client, [_span(trace_id="rate-three")])
    assert allowed.status_code == 202


def test_idempotent_replay_does_not_consume_rate_limit(
    trace_env, engine, monkeypatch
) -> None:
    client, application = trace_env
    ingest_calls = 0
    ingest = trace_routes.ingest_trace_batch

    def counted_ingest(*args, **kwargs):
        nonlocal ingest_calls
        ingest_calls += 1
        return ingest(*args, **kwargs)

    monkeypatch.setattr(trace_routes, "ingest_trace_batch", counted_ingest)
    application.state.trace_rate_limiter = FixedWindowRateLimiter(
        limit=1,
        window_seconds=60,
        span_limit=100,
    )
    trace_id = f"replay-rate-{uuid4().hex}"
    body = [_span(trace_id=trace_id)]
    key = uuid4().hex

    first = _post(client, body, idempotency_key=key)
    assert first.status_code == 202

    replay = _post(client, body, idempotency_key=key)
    assert replay.status_code == 202
    assert replay.json() == first.json()

    limited = _post(client, [_span(trace_id=f"new-{trace_id}")])
    assert limited.status_code == 429
    assert ingest_calls == 1

    with Session(engine) as session:
        stored_spans = session.scalar(
            select(func.count())
            .select_from(Span)
            .where(Span.tenant_id == "tenant-a", Span.trace_id == trace_id)
        )
        assert stored_spans == 1


def test_batch_cap_is_configurable_and_hard_capped_at_one_thousand(
    trace_env, monkeypatch
) -> None:
    client, _ = trace_env
    monkeypatch.setenv("LLM_EVAL_TRACE_MAX_BATCH_SPANS", "2")
    too_many = [
        _span("root", trace_id="small-cap"),
        _span("child-1", trace_id="small-cap", parent_id="root"),
        _span("child-2", trace_id="small-cap", parent_id="root"),
    ]
    response = _post(client, too_many)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "batch_too_large"

    monkeypatch.delenv("LLM_EVAL_TRACE_MAX_BATCH_SPANS")
    thousand_and_one = [
        _span(f"span-{index}", trace_id="hard-cap", kind="request")
        for index in range(1_001)
    ]
    response = _post(client, thousand_and_one)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "batch_too_large"


@pytest.mark.parametrize("api_key", ["test-ingest-key", "test-reader-key"])
def test_ingest_only_self_approval_cannot_persist_content(
    trace_env, engine, caplog, api_key: str
) -> None:
    client, _ = trace_env
    caplog.set_level(logging.DEBUG)
    marker = f"raw-customer-{uuid4().hex}"
    trace_id = f"self-approval-{uuid4().hex}"
    response = _post(
        client,
        [
            _span(
                trace_id=trace_id,
                payload={"customer": marker},
                payload_approved=True,
                redaction_state="redacted",
            )
        ],
        api_key=api_key,
    )
    assert response.status_code == 202
    assert response.json()["accepted"] == 1
    assert response.json()["discarded_payloads"] == 1
    assert marker not in response.text
    assert marker not in caplog.text

    detail = client.get(
        f"/v1/traces/{trace_id}", headers={"X-API-Key": "test-reviewer-key"}
    )
    assert detail.status_code == 200
    assert detail.json()["trace"]["payload_approved"] is False
    assert detail.json()["spans"][0]["payload_approved"] is False
    assert detail.json()["spans"][0]["payload_ref"] is None
    assert "payload" not in detail.json()["spans"][0]
    assert marker not in detail.text

    with Session(engine) as session:
        stored = session.scalar(
            select(Span).where(
                Span.tenant_id == "tenant-a", Span.trace_id == trace_id
            )
        )
        assert stored is not None
        assert stored.payload_ref is None
        assert stored.payload_approved is False
        assert marker not in str(stored.attributes)
        fixture_count = session.scalar(
            select(func.count())
            .select_from(Fixture)
            .where(Fixture.tenant_id == "tenant-a")
        )
        assert fixture_count == 0


def test_unapproved_and_unredacted_payloads_never_reach_persistence_or_logs(
    trace_env, engine, caplog
) -> None:
    client, _ = trace_env
    caplog.set_level(logging.DEBUG)
    first_marker = f"unapproved-{uuid4().hex}"
    second_marker = f"unredacted-{uuid4().hex}"
    trace_id = f"discard-{uuid4().hex}"
    response = _post(
        client,
        [
            _span(
                trace_id=trace_id,
                payload={"text": first_marker},
                payload_approved=False,
                redaction_state="redacted",
            ),
            _span(
                "child",
                trace_id=trace_id,
                parent_id="root",
                payload={"text": second_marker},
                payload_approved=True,
                redaction_state="unredacted",
            ),
        ],
    )
    assert response.status_code == 202
    assert response.json()["discarded_payloads"] == 2
    assert first_marker not in response.text
    assert second_marker not in response.text
    assert first_marker not in caplog.text
    assert second_marker not in caplog.text

    with Session(engine) as session:
        spans = list(
            session.scalars(
                select(Span).where(
                    Span.tenant_id == "tenant-a", Span.trace_id == trace_id
                )
            )
        )
        assert len(spans) == 2
        assert all(span.payload_ref is None for span in spans)
        assert all(span.payload_approved is False for span in spans)
        assert first_marker not in str([span.attributes for span in spans])
        assert second_marker not in str([span.attributes for span in spans])
        fixtures = list(
            session.scalars(select(Fixture).where(Fixture.tenant_id == "tenant-a"))
        )
        assert fixtures == []
        assert first_marker not in str([fixture.content for fixture in fixtures])
        assert second_marker not in str([fixture.content for fixture in fixtures])

    detail = client.get(
        f"/v1/traces/{trace_id}", headers={"X-API-Key": "test-reviewer-key"}
    )
    assert detail.json()["trace"]["payload_approved"] is False
    assert detail.json()["trace"]["redaction_state"] == "unredacted"
    assert first_marker not in detail.text
    assert second_marker not in detail.text
    assert caplog.text.find(first_marker) == -1
    assert caplog.text.find(second_marker) == -1


def test_reviewer_approved_redacted_payload_flow_remains_available(trace_env) -> None:
    client, _ = trace_env
    trace_id = f"approved-{uuid4().hex}"
    response = _post(
        client,
        [
            _span(
                trace_id=trace_id,
                payload={"email": "person@example.com", "answer": "ok"},
                payload_approved=True,
                redaction_state="redacted",
            )
        ],
    )
    assert response.status_code == 202
    assert response.json()["discarded_payloads"] == 0
    detail = client.get(
        f"/v1/traces/{trace_id}", headers={"X-API-Key": "test-reviewer-key"}
    )
    assert detail.status_code == 200
    assert detail.json()["trace"]["payload_approved"] is True
    span = detail.json()["spans"][0]
    assert span["payload_ref"].startswith("sha256:")
    assert span["payload"] == {
        "email": "[REDACTED_EMAIL]",
        "answer": "ok",
    }
    assert "person@example.com" not in detail.text


def test_list_and_detail_include_ordered_spans_counts_and_governance(trace_env) -> None:
    client, application = trace_env
    now = [datetime(2026, 1, 1, tzinfo=timezone.utc)]
    application.state.trace_clock = lambda: now[0]
    first_trace = f"list-first-{uuid4().hex}"
    second_trace = f"list-second-{uuid4().hex}"
    first = _post(
        client,
        [
            _span(
                "root",
                trace_id=first_trace,
                started_at="2026-01-02T00:00:00+00:00",
                attributes={
                    "route": "/ask",
                    "app_revision": "app-1",
                    "pseudonymous_actor_id": "actor-1",
                },
            ),
            _span(
                "child",
                trace_id=first_trace,
                parent_id="root",
                started_at="2026-01-01T00:00:00+00:00",
            ),
        ],
    )
    assert first.status_code == 202
    now[0] = now[0].replace(microsecond=1)
    assert _post(client, [_span(trace_id=second_trace)]).status_code == 202

    listed = client.get(
        "/v1/traces", headers={"X-API-Key": "test-reviewer-key"}
    )
    assert listed.status_code == 200
    assert [trace["trace_id"] for trace in listed.json()["traces"]] == [
        first_trace,
        second_trace,
    ]
    summary = listed.json()["traces"][0]
    assert summary["span_count"] == 2
    assert summary["state"] == "complete"
    assert summary["root_span_id"] == "root"
    assert summary["app_revision"] == "app-1"
    assert summary["pseudonymous_actor_id"] == "actor-1"
    assert summary["payload_approved"] is False
    assert summary["redaction_state"] == "redacted"

    detail = client.get(
        f"/v1/traces/{first_trace}",
        headers={"X-API-Key": "test-reviewer-key"},
    )
    assert detail.status_code == 200
    assert detail.json()["trace"]["span_count"] == 2
    assert [span["span_id"] for span in detail.json()["spans"]] == [
        "child",
        "root",
    ]


def test_cross_tenant_detail_is_404_and_dedupe_is_tenant_scoped(trace_env, engine) -> None:
    client, _ = trace_env
    trace_id = f"tenant-{uuid4().hex}"
    span = _span(trace_id=trace_id)
    assert _post(client, [span]).status_code == 202

    missing = client.get(
        f"/v1/traces/{trace_id}", headers={"X-API-Key": "other-tenant-key"}
    )
    assert missing.status_code == 404
    other_list = client.get(
        "/v1/traces", headers={"X-API-Key": "other-tenant-key"}
    )
    assert other_list.status_code == 200
    assert other_list.json() == {"traces": []}

    other = _post(client, [span], api_key="other-tenant-key")
    assert other.status_code == 202
    assert other.json()["accepted"] == 1
    with Session(engine) as session:
        count = session.scalar(
            select(func.count()).select_from(Span).where(Span.trace_id == trace_id)
        )
        assert count == 2


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("trace_id", "case_sk-live-rawSecret123"),
        ("span_id", "pk-test-rawSecret123"),
        ("parent_id", "raw customer"),
        ("kind", "raw customer"),
        ("status", "sk-test-rawSecret123"),
        ("name", "raw customer text"),
        ("name", "pk-live-rawSecret123"),
    ],
)
def test_ingest_only_invalid_envelope_metadata_never_leaks(
    trace_env, engine, caplog, field: str, value: str
) -> None:
    client, _ = trace_env
    caplog.set_level(logging.DEBUG)
    marker = "raw-customer-text"
    span = _span(
        trace_id=f"invalid-{uuid4().hex}",
        payload={"text": marker},
        payload_approved=True,
    )
    span[field] = value

    response = _post(client, [span], api_key="test-ingest-key")

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
    assert marker not in response.text
    assert value not in response.text
    assert marker not in caplog.text
    assert value not in caplog.text
    with Session(engine) as session:
        for model in (Span, Trace, Fixture, IdempotencyRecord):
            count = session.scalar(
                select(func.count())
                .select_from(model)
                .where(model.tenant_id == "tenant-a")
            )
            assert count == 0


def test_ingest_only_raw_route_and_attribute_values_are_dropped_without_leaks(
    trace_env, engine, caplog
) -> None:
    client, _ = trace_env
    caplog.set_level(logging.DEBUG)
    marker = f"pk-test-{uuid4().hex}"
    secret = "sk-live-rawSecret123"
    trace_id = f"safe-{uuid4().hex}"
    invalid = {
        "route": f"/ask/{marker}",
        "step": secret,
        "model": marker,
        "provider_revision": "free form",
        "tokens_in": -1,
        "tokens_out": "3",
        "cost": True,
        "app_revision": marker,
        "pseudonymous_actor_id": "raw actor",
    }

    response = _post(
        client,
        [
            _span(
                trace_id=trace_id,
                attributes=invalid,
                payload={"text": marker},
                payload_approved=True,
            )
        ],
        api_key="test-ingest-key",
    )

    assert response.status_code == 202
    assert response.json()["accepted"] == 1
    assert response.json()["dropped_attributes"] == len(invalid)
    assert response.json()["discarded_payloads"] == 1
    assert marker not in response.text
    assert secret not in response.text

    detail = client.get(
        f"/v1/traces/{trace_id}", headers={"X-API-Key": "test-reviewer-key"}
    )
    assert detail.status_code == 200
    assert detail.json()["spans"][0]["attributes"] == {}
    assert marker not in detail.text
    assert secret not in detail.text

    with Session(engine) as session:
        stored = session.scalar(
            select(Span).where(
                Span.tenant_id == "tenant-a", Span.trace_id == trace_id
            )
        )
        assert stored is not None
        assert stored.attributes == {}
        assert stored.payload_ref is None
        assert marker not in str(stored.__dict__)
        assert secret not in str(stored.__dict__)
        fixture_count = session.scalar(
            select(func.count())
            .select_from(Fixture)
            .where(Fixture.tenant_id == "tenant-a")
        )
        assert fixture_count == 0
    assert marker not in caplog.text
    assert secret not in caplog.text


def test_validation_errors_do_not_echo_raw_payload(trace_env, caplog) -> None:
    client, _ = trace_env
    caplog.set_level(logging.DEBUG)
    marker = f"invalid-raw-{uuid4().hex}"
    content = (
        '{"spans":[{"trace_id":"invalid","span_id":"root","parent_id":null,'
        '"kind":"request","name":"root","started_at":"2026-01-01T00:00:00Z",'
        f'"elapsed_ms":NaN,"status":"ok","attributes":{{}},"payload":"{marker}"}}]}}'
    )
    response = client.post(
        "/v1/trace-batches",
        content=content,
        headers={**_headers(), "Content-Type": "application/json"},
    )
    assert response.status_code == 422
    assert marker not in response.text
    assert marker not in caplog.text
