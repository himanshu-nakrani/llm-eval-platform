from __future__ import annotations

import random
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.auth import Identity
from app.database import create_db_engine
from app.errors import APIError
from app.fixture_service import FIXTURE_TTL
from app.models import Base, Fixture, Span, Trace
from app.trace_service import (
    MAX_BATCH_SPANS,
    get_trace_detail,
    ingest_trace_batch,
)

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
            session.execute(delete(Fixture).where(Fixture.tenant_id.in_(TENANTS)))


@pytest.fixture(autouse=True)
def clean_database(engine):
    _clean(engine)
    yield
    _clean(engine)


class FakeClock:
    def __init__(self, value: datetime) -> None:
        self.value = value

    def __call__(self) -> datetime:
        return self.value


def _identity(tenant_id: str = "tenant-a", *roles: str) -> Identity:
    return Identity(
        tenant_id=tenant_id,
        roles=frozenset(roles or ("reviewer", "reader")),
        reviewer_id=f"reviewer-{tenant_id}",
    )


def _span(
    span_id: str,
    *,
    trace_id: str = "trace",
    parent_id: str | None = None,
    kind: str = "tool",
    started_at: datetime | None = None,
    **overrides,
) -> dict:
    value = {
        "trace_id": trace_id,
        "span_id": span_id,
        "parent_id": parent_id,
        "kind": kind,
        "name": span_id,
        "started_at": started_at or datetime(2026, 1, 1, tzinfo=timezone.utc),
        "elapsed_ms": 1.0,
        "status": "ok",
        "attributes": {},
    }
    value.update(overrides)
    return value


def _ingest(engine, identity: Identity, spans: list[dict], clock: FakeClock):
    with Session(engine) as session:
        with session.begin():
            return ingest_trace_batch(session, identity, spans, clock=clock)


def _detail(engine, identity: Identity, trace_id: str, clock: FakeClock) -> dict:
    with Session(engine) as session:
        with session.begin():
            return get_trace_detail(session, identity, trace_id, clock=clock)


def test_random_child_before_parent_order_attaches_every_span(engine) -> None:
    clock = FakeClock(datetime(2026, 1, 1, tzinfo=timezone.utc))
    identity = _identity()
    trace_id = f"random-{uuid4().hex}"
    started = clock.value
    spans = [
        _span("root", trace_id=trace_id, kind="request", started_at=started),
        _span("retrieve", trace_id=trace_id, parent_id="root", kind="retrieval", started_at=started + timedelta(milliseconds=1)),
        _span("tool", trace_id=trace_id, parent_id="retrieve", started_at=started + timedelta(milliseconds=2)),
        _span("model", trace_id=trace_id, parent_id="tool", kind="model", started_at=started + timedelta(milliseconds=3)),
        _span("custom", trace_id=trace_id, parent_id="model", kind="custom.kind", started_at=started + timedelta(milliseconds=4)),
    ]
    random.Random(41).shuffle(spans)

    for span in spans:
        assert _ingest(engine, identity, [span], clock).accepted == 1

    detail = _detail(engine, identity, trace_id, clock)
    assert detail["state"] == "complete"
    assert detail["root_span_id"] == "root"
    assert detail["span_count"] == len(spans)
    assert [span["span_id"] for span in detail["spans"]] == [
        "root",
        "retrieve",
        "tool",
        "model",
        "custom",
    ]
    assert {span["span_id"]: span["parent_id"] for span in detail["spans"]} == {
        span["span_id"]: span["parent_id"] for span in spans
    }


def test_concurrent_duplicate_delivery_is_one_no_op_success(engine) -> None:
    identity = _identity()
    clock = FakeClock(datetime(2026, 1, 1, tzinfo=timezone.utc))
    trace_id = f"concurrent-{uuid4().hex}"
    span = _span("root", trace_id=trace_id, kind="request")
    workers = 4
    barrier = Barrier(workers)

    def deliver():
        with Session(engine) as session:
            barrier.wait()
            with session.begin():
                return ingest_trace_batch(
                    session, identity, [span], clock=clock
                ).as_dict()

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(lambda _: deliver(), range(workers)))

    assert sum(result["accepted"] for result in results) == 1
    assert sum(result["duplicates"] for result in results) == workers - 1
    assert all(result["trace_ids"] == [trace_id] for result in results)
    with Session(engine) as session:
        count = session.scalar(
            select(func.count()).select_from(Span).where(
                Span.tenant_id == identity.tenant_id,
                Span.trace_id == trace_id,
            )
        )
        assert count == 1


def test_late_parent_upgrades_partial_and_completion_is_honest(engine) -> None:
    identity = _identity()
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    clock = FakeClock(start)
    trace_id = f"late-{uuid4().hex}"
    child = _span("child", trace_id=trace_id, parent_id="root")
    root = _span("root", trace_id=trace_id, kind="request")

    assert _ingest(engine, identity, [child], clock).accepted == 1
    assert _detail(engine, identity, trace_id, clock)["state"] == "open"

    clock.value = start + timedelta(seconds=119)
    assert _detail(engine, identity, trace_id, clock)["state"] == "open"
    clock.value = start + timedelta(seconds=120)
    partial = _detail(engine, identity, trace_id, clock)
    assert partial["state"] == "partial"
    assert partial["root_span_id"] is None
    assert partial["completed_at"] is None

    clock.value = start + timedelta(seconds=121)
    _ingest(engine, identity, [root], clock)
    complete = _detail(engine, identity, trace_id, clock)
    assert complete["state"] == "complete"
    assert complete["root_span_id"] == "root"
    assert complete["completed_at"] == clock.value.isoformat()
    assert complete["span_count"] == 2
    assert {
        span["span_id"]: span["parent_id"] for span in complete["spans"]
    }["child"] == "root"

    clock.value = start + timedelta(seconds=122)
    _ingest(
        engine,
        identity,
        [_span("new-orphan", trace_id=trace_id, parent_id="absent")],
        clock,
    )
    regressed = _detail(engine, identity, trace_id, clock)
    assert regressed["state"] == "partial"
    assert regressed["completed_at"] is None
    assert regressed["span_count"] == 3


def test_missing_root_becomes_partial_on_read_without_sleeping(engine) -> None:
    identity = _identity()
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    clock = FakeClock(start)
    trace_id = f"missing-root-{uuid4().hex}"
    _ingest(engine, identity, [_span("tool", trace_id=trace_id)], clock)
    assert _detail(engine, identity, trace_id, clock)["state"] == "open"
    clock.value = start + timedelta(seconds=120)
    detail = _detail(engine, identity, trace_id, clock)
    assert detail["state"] == "partial"
    assert detail["root_span_id"] is None


def test_reviewer_approved_payload_uses_fixture_ref_and_ttl(engine) -> None:
    identity = _identity()
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    clock = FakeClock(start)
    trace_id = f"payload-{uuid4().hex}"
    raw_email = "customer@example.com"
    raw_key = "sk-live-customer-secret"
    result = _ingest(
        engine,
        identity,
        [
            _span(
                "root",
                trace_id=trace_id,
                kind="request",
                payload={"email": raw_email, "api_key": raw_key, "answer": "ok"},
                payload_approved=True,
                redaction_state="redacted",
            )
        ],
        clock,
    )
    assert result.discarded_payloads == 0

    with Session(engine) as session:
        span = session.scalar(
            select(Span).where(
                Span.tenant_id == identity.tenant_id,
                Span.trace_id == trace_id,
            )
        )
        assert span is not None
        assert span.payload_ref is not None
        assert span.payload_ref.startswith("sha256:")
        assert span.payload_approved is True
        fixture = session.scalar(
            select(Fixture).where(
                Fixture.tenant_id == identity.tenant_id,
                Fixture.ref == span.payload_ref,
            )
        )
        assert fixture is not None
        assert fixture.expires_at == start + FIXTURE_TTL
        assert fixture.content == {
            "email": "[REDACTED_EMAIL]",
            "answer": "ok",
        }
        assert raw_email not in str(fixture.content)
        assert raw_key not in str(fixture.content)
        ref = span.payload_ref

    visible = _detail(engine, identity, trace_id, clock)
    assert visible["payload_approved"] is True
    assert visible["spans"][0]["payload"] == fixture.content

    clock.value = start + FIXTURE_TTL
    expired = _detail(engine, identity, trace_id, clock)
    assert expired["spans"][0]["payload_ref"] == ref
    assert "payload" not in expired["spans"][0]


def test_scalar_payload_is_wrapped_before_sanitization(engine) -> None:
    identity = _identity()
    clock = FakeClock(datetime(2026, 1, 1, tzinfo=timezone.utc))
    trace_id = f"scalar-{uuid4().hex}"
    _ingest(
        engine,
        identity,
        [
            _span(
                "root",
                trace_id=trace_id,
                kind="request",
                payload="person@example.com",
                payload_approved=True,
                redaction_state="redacted",
            )
        ],
        clock,
    )
    detail = _detail(engine, identity, trace_id, clock)
    assert detail["spans"][0]["payload"] == {"value": "[REDACTED_EMAIL]"}


def test_attribute_allowlist_drop_counts_and_second_pass(engine) -> None:
    identity = _identity()
    clock = FakeClock(datetime(2026, 1, 1, tzinfo=timezone.utc))
    trace_id = f"attributes-{uuid4().hex}"
    result = _ingest(
        engine,
        identity,
        [
            _span(
                "root",
                trace_id=trace_id,
                kind="request",
                attributes={
                    "route": "person@example.com",
                    "tokens_in": 12,
                    "authorization": "raw-authorization",
                    "customer_text": "raw-customer",
                    "step": "step-1",
                    "tokens_out": 3,
                    "secret": "raw-secret",
                },
            )
        ],
        clock,
    )
    assert result.dropped_attributes == 4
    detail = _detail(engine, identity, trace_id, clock)
    attributes = detail["spans"][0]["attributes"]
    assert attributes == {
        "tokens_in": 12,
        "step": "step-1",
        "tokens_out": 3,
    }
    assert "person@example.com" not in str(attributes)
    assert "raw-authorization" not in str(attributes)
    assert "raw-customer" not in str(attributes)
    assert "raw-secret" not in str(attributes)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("trace_id", "case_sk-live-rawSecret123"),
        ("span_id", "pk-test-rawSecret123"),
        ("parent_id", "raw customer"),
        ("kind", "raw customer"),
        ("status", "sk-test-rawSecret123"),
        ("name", "raw customer text"),
        ("name", "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjMifQ.signature"),
        ("redaction_state", "pk-live-rawSecret123"),
        ("elapsed_ms", -0.1),
        ("elapsed_ms", float("nan")),
        ("elapsed_ms", float("inf")),
        ("elapsed_ms", True),
    ],
)
def test_invalid_envelope_metadata_rejects_batch_before_persistence(
    engine, field: str, value
) -> None:
    identity = _identity()
    clock = FakeClock(datetime(2026, 1, 1, tzinfo=timezone.utc))
    marker = "raw-customer-text"
    span = _span(
        "root",
        trace_id=f"invalid-{uuid4().hex}",
        kind="request",
        payload={"text": marker},
        payload_approved=True,
    )
    span[field] = value

    with Session(engine) as session:
        with pytest.raises(APIError) as caught:
            with session.begin():
                ingest_trace_batch(session, identity, [span], clock=clock)

    assert caught.value.status_code == 422
    assert caught.value.code == "validation_error"
    assert marker not in str(caught.value)
    if isinstance(value, str):
        assert value not in str(caught.value)
    with Session(engine) as session:
        for model in (Span, Trace, Fixture):
            count = session.scalar(
                select(func.count())
                .select_from(model)
                .where(model.tenant_id == identity.tenant_id)
            )
            assert count == 0


def test_invalid_allowed_attribute_values_are_dropped_and_counted(engine) -> None:
    identity = _identity("tenant-a", "ingest")
    clock = FakeClock(datetime(2026, 1, 1, tzinfo=timezone.utc))
    trace_id = f"invalid-attributes-{uuid4().hex}"
    marker = "pk-test-rawSecret123"
    secret = "sk-live-rawSecret123"
    invalid = {
        "route": f"/ask/{marker}",
        "step": secret,
        "model": marker,
        "provider_revision": "free form",
        "tokens_in": -1,
        "tokens_out": float("nan"),
        "cost": float("inf"),
        "app_revision": marker,
        "pseudonymous_actor_id": True,
    }

    result = _ingest(
        engine,
        identity,
        [_span("root", trace_id=trace_id, kind="request", attributes=invalid)],
        clock,
    )

    assert result.accepted == 1
    assert result.dropped_attributes == len(invalid)
    detail = _detail(engine, identity, trace_id, clock)
    assert detail["spans"][0]["attributes"] == {}
    assert marker not in str(detail)
    assert secret not in str(detail)


def test_valid_allowed_attribute_shapes_are_preserved(engine) -> None:
    identity = _identity("tenant-a", "ingest")
    clock = FakeClock(datetime(2026, 1, 1, tzinfo=timezone.utc))
    trace_id = f"valid-attributes-{uuid4().hex}"
    attributes = {
        "route": "/ask",
        "step": "step-0001",
        "model": "model-v1",
        "provider_revision": "provider-v1",
        "tokens_in": 12,
        "tokens_out": 3.5,
        "cost": 0.0,
        "app_revision": "app-1",
        "pseudonymous_actor_id": "actor-1",
    }

    result = _ingest(
        engine,
        identity,
        [
            _span(
                "root",
                trace_id=trace_id,
                kind="request",
                attributes=attributes,
            )
        ],
        clock,
    )

    assert result.accepted == 1
    assert result.dropped_attributes == 0
    detail = _detail(engine, identity, trace_id, clock)
    assert detail["spans"][0]["attributes"] == attributes


@pytest.mark.parametrize("route", ["/api/v1", "/auth/callback"])
def test_ordinary_route_paths_are_valid_attributes(engine, route: str) -> None:
    identity = _identity("tenant-a", "ingest")
    clock = FakeClock(datetime(2026, 1, 1, tzinfo=timezone.utc))
    trace_id = f"ordinary-route-{uuid4().hex}"

    result = _ingest(
        engine,
        identity,
        [_span("root", trace_id=trace_id, attributes={"route": route})],
        clock,
    )

    assert result.accepted == 1
    assert result.dropped_attributes == 0
    detail = _detail(engine, identity, trace_id, clock)
    assert detail["spans"][0]["attributes"] == {"route": route}


def test_service_enforces_thousand_span_batch_cap(engine) -> None:
    identity = _identity()
    clock = FakeClock(datetime(2026, 1, 1, tzinfo=timezone.utc))
    spans = [
        _span(f"span-{index}", trace_id="too-large", kind="request")
        for index in range(MAX_BATCH_SPANS + 1)
    ]
    with Session(engine) as session:
        with session.begin():
            with pytest.raises(APIError) as caught:
                ingest_trace_batch(session, identity, spans, clock=clock)
    assert caught.value.status_code == 422
    assert caught.value.code == "batch_too_large"
