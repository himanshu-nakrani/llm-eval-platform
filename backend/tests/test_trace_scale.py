from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.auth import Identity
from app.database import create_db_engine
from app.models import Base, Span, Trace
from app.trace_service import ingest_trace_batch


@pytest.fixture
def engine(settings):
    database = create_db_engine(settings)
    Base.metadata.create_all(database)
    yield database
    database.dispose()


def test_ev01_ten_thousand_unique_plus_thousand_duplicates_random_order(engine) -> None:
    tenant_id = f"tenant-scale-{uuid4().hex}"
    trace_id = f"scale-{uuid4().hex}"
    identity = Identity(
        tenant_id=tenant_id,
        roles=frozenset({"ingest"}),
        reviewer_id="scale-ingest",
    )
    started = datetime(2026, 1, 1, tzinfo=timezone.utc)
    clock = lambda: started
    spans = []
    expected_parents = {}
    for index in range(10_000):
        span_id = f"span-{index:05d}"
        parent_id = None if index == 0 else f"span-{index - 1:05d}"
        expected_parents[span_id] = parent_id
        spans.append(
            {
                "trace_id": trace_id,
                "span_id": span_id,
                "parent_id": parent_id,
                "kind": "request" if index == 0 else ("retrieval", "tool", "model", "custom")[index % 4],
                "name": span_id,
                "started_at": started + timedelta(milliseconds=index),
                "elapsed_ms": 1,
                "status": "ok",
                "attributes": {"step": f"step-{index:05d}"},
            }
        )

    rng = random.Random(20261230)
    deliveries = spans + [spans[index] for index in rng.sample(range(10_000), 1_000)]
    rng.shuffle(deliveries)
    accepted = 0
    duplicates = 0
    try:
        for offset in range(0, len(deliveries), 1_000):
            batch = deliveries[offset : offset + 1_000]
            with Session(engine) as session:
                with session.begin():
                    result = ingest_trace_batch(
                        session,
                        identity,
                        batch,
                        clock=clock,
                        partial_after_seconds=120,
                    )
            accepted += result.accepted
            duplicates += result.duplicates
            assert result.trace_ids == (trace_id,)

        assert accepted == 10_000
        assert duplicates == 1_000
        with Session(engine) as session:
            count = session.scalar(
                select(func.count())
                .select_from(Span)
                .where(
                    Span.tenant_id == tenant_id,
                    Span.trace_id == trace_id,
                )
            )
            assert count == 10_000
            rows = session.execute(
                select(Span.span_id, Span.parent_id).where(
                    Span.tenant_id == tenant_id,
                    Span.trace_id == trace_id,
                )
            ).all()
            assert {row.span_id: row.parent_id for row in rows} == expected_parents
            trace = session.scalar(
                select(Trace).where(
                    Trace.tenant_id == tenant_id,
                    Trace.trace_id == trace_id,
                )
            )
            assert trace is not None
            assert trace.state == "complete"
            assert trace.root_span_id == "span-00000"
            assert trace.completed_at is not None
    finally:
        with Session(engine) as session:
            with session.begin():
                session.execute(delete(Span).where(Span.tenant_id == tenant_id))
                session.execute(delete(Trace).where(Trace.tenant_id == tenant_id))
