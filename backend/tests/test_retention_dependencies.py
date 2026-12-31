from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import threading
import time
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.database import create_db_engine
from app.evaluation_service import (
    EvaluationRequest,
    create_evaluation_run,
    execute_run,
    get_evaluation_decision,
    get_evaluation_detail,
    list_evaluations,
)
import app.evaluation_service as evaluation_service
import app.trace_service as trace_service
from app.auth import Identity
from app.errors import APIError
from app.fixture_service import fixture_ref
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
from app.retention_service import purge_resources
from app.trace_service import ingest_trace_batch


@pytest.fixture
def engine(settings):
    database = create_db_engine(settings)
    Base.metadata.create_all(database)
    yield database
    database.dispose()


@pytest.fixture
def tenant(engine):
    value = f"retention-deps-{uuid4().hex}"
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


def _ref(label: str) -> str:
    return fixture_ref({"label": label, "nonce": uuid4().hex})


def _add_fixture(session: Session, tenant_id: str, ref: str, marker: str) -> None:
    session.add(
        Fixture(
            tenant_id=tenant_id,
            ref=ref,
            content={"marker": marker},
            payload_approved=True,
            redaction_state="redacted",
            expires_at=datetime.now(timezone.utc) + timedelta(days=1),
            created_by="retention-test",
        )
    )


def _arm(ref: str | None, *, tool_ref: str | None = None) -> dict:
    value = {
        "app_revision": "app-1",
        "prompt_revision": "prompt-1",
        "model": "model-1",
        "provider_revision": "provider-1",
    }
    if ref is not None:
        value["adapter"] = {"type": "fixture", "ref": ref}
    else:
        value["adapter"] = {"type": "http", "url": "https://example.invalid/adapter"}
        value["payload_approval"] = {"approved": True, "redaction_state": "redacted"}
    if tool_ref is not None:
        value["tool_fixtures"] = {"tool": tool_ref}
    return value


def _seed_run(
    session: Session,
    tenant_id: str,
    label: str,
    *,
    case_dependency: bool = False,
    adapter_dependency: bool = False,
    tool_dependency: bool = False,
    output_dependency: bool = False,
    trace_dependency: bool = False,
) -> dict:
    now = datetime.now(timezone.utc)
    dataset_id = f"dataset-{label}-{uuid4().hex}"
    case_id = f"case-{label}-{uuid4().hex}"
    baseline_ref = _ref(f"{label}-baseline")
    case_ref = _ref(f"{label}-case") if case_dependency else None
    tool_ref = _ref(f"{label}-tool") if tool_dependency else None
    output_ref = _ref(f"{label}-output")
    span_ref = _ref(f"{label}-span") if trace_dependency else None
    trace_id = f"trace-{label}-{uuid4().hex}" if trace_dependency else None
    _add_fixture(session, tenant_id, baseline_ref, f"purged-content-{label}-baseline")
    if case_ref is not None:
        _add_fixture(session, tenant_id, case_ref, f"purged-content-{label}-case")
    if tool_ref is not None:
        _add_fixture(session, tenant_id, tool_ref, f"purged-content-{label}-tool")
    _add_fixture(session, tenant_id, output_ref, f"purged-content-{label}-output")
    if span_ref is not None:
        _add_fixture(session, tenant_id, span_ref, f"purged-content-{label}-span")
    if trace_id is not None:
        session.add(
            Trace(
                tenant_id=tenant_id,
                trace_id=trace_id,
                state="complete",
                first_seen_at=now,
                last_seen_at=now,
                expires_at=now + timedelta(days=30),
            )
        )
        session.flush()
        session.add(
            Span(
                tenant_id=tenant_id,
                trace_id=trace_id,
                span_id="root",
                parent_id=None,
                kind="request",
                name="root",
                started_at=now,
                elapsed_ms=1,
                status="ok",
                attributes={},
                payload_ref=span_ref,
                payload_approved=True,
                redaction_state="redacted",
            )
        )

    session.add(Dataset(tenant_id=tenant_id, id=dataset_id, name=dataset_id, current_revision=1, created_by="test"))
    session.add(DatasetRevision(tenant_id=tenant_id, dataset_id=dataset_id, revision=1, manifest_hash="manifest", case_count=1, created_by="test"))
    session.flush()
    session.add(
        CaseVersion(
            tenant_id=tenant_id,
            id=case_id,
            revision=1,
            dataset_id=dataset_id,
            dataset_revision=1,
            category="access",
            input={"marker": f"permanent-case-content-{label}"},
            expected={},
            permitted_refs=[],
            fixture_ref=case_ref,
            source_trace_id=trace_id,
            redaction_state="redacted",
            payload_approved=True,
            mandatory=True,
            created_by="test",
        )
    )
    session.flush()
    request = EvaluationRequest.model_validate(
        {
            "dataset": {"id": dataset_id, "revision": 1},
            "baseline": _arm(baseline_ref),
            "candidate": _arm(None, tool_ref=tool_ref),
            "rubric_revision": 1,
            "grader_revision": "grader-1",
            "gate": {"policy_revision": 1, "tolerance_points": 0, "mandatory_categories": []},
        }
    )
    run = create_evaluation_run(session, tenant_id=tenant_id, request=request, created_by="test")
    candidate = session.scalar(
        select(CaseExecution).where(
            CaseExecution.tenant_id == tenant_id,
            CaseExecution.run_id == run.id,
            CaseExecution.arm == "candidate",
        )
    )
    candidate.state = "complete"
    candidate.output = output_ref
    candidate.completed_at = now
    if output_dependency:
        # The explicit target is this execution's governed HTTP output ref.
        candidate.output = output_ref
    session.flush()
    return {
        "run_id": run.id,
        "dataset_id": dataset_id,
        "case_id": case_id,
        "baseline_ref": baseline_ref,
        "case_ref": case_ref,
        "tool_ref": tool_ref,
        "output_ref": output_ref,
        "span_ref": span_ref,
        "trace_id": trace_id,
    }


def test_dependency_closure_non_replayable_resume_and_audit_preservation(engine, tenant, monkeypatch) -> None:
    with Session(engine, expire_on_commit=False) as session:
        with session.begin():
            runs = {
                "case": _seed_run(session, tenant, "case", case_dependency=True),
                "adapter": _seed_run(session, tenant, "adapter", adapter_dependency=True),
                "tool": _seed_run(session, tenant, "tool", tool_dependency=True),
                "output": _seed_run(session, tenant, "output", output_dependency=True),
                "trace": _seed_run(session, tenant, "trace", trace_dependency=True),
            }
            # One finalized decision must remain byte-for-byte immutable in its
            # governed fields, while an unfinished run has a review audit row.
            completed_run = session.scalar(select(EvalRun).where(EvalRun.tenant_id == tenant, EvalRun.id == runs["case"]["run_id"]))
            completed_run.state = "complete"
            baseline = session.scalar(select(CaseExecution).where(CaseExecution.tenant_id == tenant, CaseExecution.run_id == completed_run.id, CaseExecution.arm == "baseline"))
            baseline.state = "complete"
            baseline.output = runs["case"]["baseline_ref"]
            session.add(
                Decision(
                    tenant_id=tenant,
                    run_id=completed_run.id,
                    policy_revision=1,
                    decision="allowed",
                    failed_rules=[],
                    example_case_ids=[],
                    completed=1,
                    expected=1,
                    created_by="system:eval-runner",
                    initiated_by="test",
                    identifiers_withheld=False,
                )
            )
            session.add(
                Review(
                    tenant_id=tenant,
                    id=f"review-{uuid4().hex}",
                    run_id=runs["adapter"]["run_id"],
                    case_id=runs["adapter"]["case_id"],
                    reviewer_id="reviewer-test",
                    reason="preserve-this-audit-review",
                    adjudicated_value="pass",
                )
            )
            session.flush()

            result = purge_resources(
                session,
                tenant_id=tenant,
                actor="reviewer-test",
                reason="reviewer_request",
                fixture_refs=[
                    runs["case"]["case_ref"],
                    runs["adapter"]["baseline_ref"],
                    runs["tool"]["tool_ref"],
                    runs["output"]["output_ref"],
                ],
                trace_ids=[runs["trace"]["trace_id"]],
            )
            expected_run_ids = {value["run_id"] for value in runs.values()}
            assert set(result["dependent_run_ids"]) == expected_run_ids
            repeated = purge_resources(
                session,
                tenant_id=tenant,
                actor="reviewer-test",
                reason="reviewer_request",
                fixture_refs=[
                    runs["case"]["case_ref"],
                    runs["adapter"]["baseline_ref"],
                    runs["tool"]["tool_ref"],
                    runs["output"]["output_ref"],
                ],
                trace_ids=[runs["trace"]["trace_id"]],
            )
            assert repeated["purged"] == []

    calls = []
    real_produce = evaluation_service._produce_output

    def recording_produce(*args, **kwargs):
        calls.append((args, kwargs))
        return real_produce(*args, **kwargs)

    monkeypatch.setattr(evaluation_service, "_produce_output", recording_produce)
    completed_decision = execute_run(tenant, runs["case"]["run_id"], engine=engine)
    unfinished_decision = execute_run(tenant, runs["adapter"]["run_id"], engine=engine)
    assert calls == []
    assert completed_decision["decision"] == "allowed"
    assert completed_decision["failed_rules"] == []
    assert completed_decision["non_replayable"] is True
    assert unfinished_decision["decision"] == "blocked"
    assert unfinished_decision["non_replayable"] is True
    assert any(rule.get("rule") == "retention_evidence_purged" for rule in unfinished_decision["failed_rules"])

    with Session(engine) as session:
        all_run_ids = {value["run_id"] for value in runs.values()}
        stored_runs = session.scalars(select(EvalRun).where(EvalRun.tenant_id == tenant, EvalRun.id.in_(all_run_ids))).all()
        assert len(stored_runs) == len(all_run_ids)
        assert all(run.non_replayable for run in stored_runs)
        assert session.scalar(select(func.count()).select_from(Dataset).where(Dataset.tenant_id == tenant)) == len(runs)
        assert session.scalar(select(func.count()).select_from(CaseVersion).where(CaseVersion.tenant_id == tenant)) == len(runs)
        assert session.scalar(select(func.count()).select_from(Review).where(Review.tenant_id == tenant)) == 1
        stored_completed = session.scalar(select(Decision).where(Decision.tenant_id == tenant, Decision.run_id == runs["case"]["run_id"]))
        assert stored_completed.decision == "allowed"
        assert stored_completed.failed_rules == []
        assert session.scalar(select(Trace).where(Trace.tenant_id == tenant, Trace.trace_id == runs["trace"]["trace_id"])) is None
        assert session.scalar(select(func.count()).select_from(Span).where(Span.tenant_id == tenant, Span.trace_id == runs["trace"]["trace_id"])) == 0

        deleted_refs = {
            runs["case"]["case_ref"],
            runs["adapter"]["baseline_ref"],
            runs["tool"]["tool_ref"],
            runs["output"]["output_ref"],
            runs["trace"]["span_ref"],
            *(value["output_ref"] for value in runs.values()),
        }
        remaining = session.scalars(select(Fixture.ref).where(Fixture.tenant_id == tenant, Fixture.ref.in_(deleted_refs))).all()
        assert set(remaining) == set()
        tombstones = session.scalars(select(RetentionTombstone).where(RetentionTombstone.tenant_id == tenant)).all()
        assert len(tombstones) == len({(row.resource_type, row.resource_id) for row in tombstones})
        assert all("purged-content" not in str(row.__dict__) for row in tombstones)
        case_audit = session.scalar(select(CaseVersion).where(CaseVersion.tenant_id == tenant, CaseVersion.dataset_id == runs["case"]["dataset_id"]))
        assert case_audit.input["marker"] == "permanent-case-content-case"

        detail = get_evaluation_detail(session, tenant, runs["case"]["run_id"])
        decision = get_evaluation_decision(session, tenant, runs["case"]["run_id"])
        listed = list_evaluations(session, tenant)
        assert detail["non_replayable"] is True
        assert decision["non_replayable"] is True
        assert all(item["non_replayable"] is True for item in listed["evaluations"])


def test_creation_revalidates_a_purged_source_trace(engine, tenant) -> None:
    with Session(engine, expire_on_commit=False) as session:
        with session.begin():
            seeded = _seed_run(session, tenant, "source-replay", trace_dependency=True)
            request = EvaluationRequest.model_validate(
                {
                    "dataset": {"id": seeded["dataset_id"], "revision": 1},
                    "baseline": _arm(seeded["baseline_ref"]),
                    "candidate": _arm(None),
                    "rubric_revision": 1,
                    "grader_revision": "grader-1",
                    "gate": {
                        "policy_revision": 1,
                        "tolerance_points": 0,
                        "mandatory_categories": [],
                    },
                }
            )
            purge_resources(
                session,
                tenant_id=tenant,
                actor="reviewer-test",
                reason="reviewer_request",
                trace_ids=[seeded["trace_id"]],
            )

        with pytest.raises(APIError) as error:
            with session.begin():
                create_evaluation_run(
                    session,
                    tenant_id=tenant,
                    request=request,
                    created_by="test",
                )
        assert error.value.status_code in {409, 422}
        assert session.scalar(
            select(func.count()).select_from(EvalRun).where(
                EvalRun.tenant_id == tenant,
                EvalRun.dataset_id == seeded["dataset_id"],
            )
        ) == 1


def test_recovery_never_resumes_non_replayable_runs(engine, tenant, monkeypatch) -> None:
    with Session(engine) as session:
        with session.begin():
            seeded = _seed_run(session, tenant, "recovery")
            run = session.scalar(
                select(EvalRun).where(
                    EvalRun.tenant_id == tenant,
                    EvalRun.id == seeded["run_id"],
                )
            )
            run.non_replayable = True
            run.state = "running"

    calls = []
    monkeypatch.setattr(
        evaluation_service,
        "execute_run",
        lambda tenant_id, run_id, **kwargs: calls.append((tenant_id, run_id)),
    )
    assert evaluation_service.resume_incomplete_runs(engine=engine) == []
    assert evaluation_service.resume_incomplete_runs(engine=engine) == []
    assert calls == []


def test_tombstone_reason_is_a_fixed_non_sensitive_code(engine, tenant) -> None:
    with Session(engine) as session:
        with session.begin():
            seeded = _seed_run(session, tenant, "reason")
        with pytest.raises(APIError) as error:
            with session.begin():
                purge_resources(
                    session,
                    tenant_id=tenant,
                    actor="reviewer-test",
                    reason="customer secret must not be persisted",
                    fixture_refs=[seeded["baseline_ref"]],
                )
        assert error.value.status_code == 422


def test_adapter_completion_racing_purge_cannot_leave_derivative_output(
    engine, tenant, monkeypatch
) -> None:
    with Session(engine) as session:
        with session.begin():
            seeded = _seed_run(session, tenant, "adapter-race")
            candidate = session.scalar(
                select(CaseExecution).where(
                    CaseExecution.tenant_id == tenant,
                    CaseExecution.run_id == seeded["run_id"],
                    CaseExecution.arm == "candidate",
                )
            )
            candidate.state = "queued"
            candidate.output = None
            candidate.completed_at = None
            candidate.provider_error = None

    entered_adapter = threading.Event()
    release_adapter = threading.Event()
    purge_started = threading.Event()
    stored_output_refs = []
    real_produce = evaluation_service._produce_output
    real_store = evaluation_service.store_fixture

    def controlled_produce(session, *, tenant_id, run, case, arm_name):
        if arm_name == "candidate":
            entered_adapter.set()
            assert release_adapter.wait(10)
            return evaluation_service.ArmOutput(
                output={"answer": "fictitious-race-output"},
                latency_ms=1,
            ), None
        return real_produce(
            session,
            tenant_id=tenant_id,
            run=run,
            case=case,
            arm_name=arm_name,
        )

    def recording_store(*args, **kwargs):
        result = real_store(*args, **kwargs)
        stored_output_refs.append(result.ref)
        return result

    monkeypatch.setattr(evaluation_service, "_produce_output", controlled_produce)
    monkeypatch.setattr(evaluation_service, "store_fixture", recording_store)

    def run_purge():
        with Session(engine, expire_on_commit=False) as session:
            with session.begin():
                purge_started.set()
                return purge_resources(
                    session,
                    tenant_id=tenant,
                    actor="reviewer-test",
                    reason="reviewer_request",
                    fixture_refs=[seeded["baseline_ref"]],
                )

    with ThreadPoolExecutor(max_workers=2) as pool:
        execution = pool.submit(
            lambda: execute_run(tenant, seeded["run_id"], engine=engine)
        )
        assert entered_adapter.wait(10)
        purge = pool.submit(run_purge)
        assert purge_started.wait(10)
        time.sleep(0.2)
        release_adapter.set()
        execution.result(timeout=15)
        purge.result(timeout=15)

    assert stored_output_refs
    with Session(engine) as session:
        remaining = session.scalars(
            select(Fixture.ref).where(
                Fixture.tenant_id == tenant,
                Fixture.ref.in_(stored_output_refs),
            )
        ).all()
        assert remaining == []
        tombstoned = session.scalars(
            select(RetentionTombstone.resource_id).where(
                RetentionTombstone.tenant_id == tenant,
                RetentionTombstone.resource_type == "fixture",
                RetentionTombstone.resource_id.in_(stored_output_refs),
            )
        ).all()
        assert set(tombstoned) == set(stored_output_refs)


def test_creation_racing_purge_is_rejected_or_marked_non_replayable(
    engine, tenant, monkeypatch
) -> None:
    with Session(engine) as session:
        with session.begin():
            seeded = _seed_run(session, tenant, "creation-race", trace_dependency=True)
    request = EvaluationRequest.model_validate(
        {
            "dataset": {"id": seeded["dataset_id"], "revision": 1},
            "baseline": _arm(seeded["baseline_ref"]),
            "candidate": _arm(None),
            "rubric_revision": 1,
            "grader_revision": "grader-1",
            "gate": {
                "policy_revision": 1,
                "tolerance_points": 0,
                "mandatory_categories": [],
            },
        }
    )
    entered_creation = threading.Event()
    release_creation = threading.Event()
    purge_started = threading.Event()
    real_hash = evaluation_service._execution_request_hash

    def controlled_hash(*args, **kwargs):
        if not entered_creation.is_set():
            entered_creation.set()
            assert release_creation.wait(10)
        return real_hash(*args, **kwargs)

    monkeypatch.setattr(evaluation_service, "_execution_request_hash", controlled_hash)

    def create():
        try:
            with Session(engine, expire_on_commit=False) as session:
                with session.begin():
                    run = create_evaluation_run(
                        session,
                        tenant_id=tenant,
                        request=request,
                        created_by="test",
                    )
                    return "created", run.id
        except APIError as error:
            return "rejected", error.status_code

    def purge():
        with Session(engine, expire_on_commit=False) as session:
            with session.begin():
                purge_started.set()
                return purge_resources(
                    session,
                    tenant_id=tenant,
                    actor="reviewer-test",
                    reason="reviewer_request",
                    trace_ids=[seeded["trace_id"]],
                )

    with ThreadPoolExecutor(max_workers=2) as pool:
        creation = pool.submit(create)
        assert entered_creation.wait(10)
        purge_result = pool.submit(purge)
        assert purge_started.wait(10)
        time.sleep(0.2)
        release_creation.set()
        outcome, value = creation.result(timeout=15)
        purge_result.result(timeout=15)

    with Session(engine) as session:
        runs = session.scalars(
            select(EvalRun).where(
                EvalRun.tenant_id == tenant,
                EvalRun.dataset_id == seeded["dataset_id"],
            )
        ).all()
        if outcome == "created":
            created = session.scalar(
                select(EvalRun).where(
                    EvalRun.tenant_id == tenant,
                    EvalRun.id == value,
                )
            )
            assert created is not None
            assert created.non_replayable is True
        else:
            assert outcome == "rejected"
            assert value in {409, 422}
            assert len(runs) == 1
        assert session.scalar(
            select(Trace).where(
                Trace.tenant_id == tenant,
                Trace.trace_id == seeded["trace_id"],
            )
        ) is None


def test_ingest_racing_purge_never_leaves_dangling_payloads(
    engine, tenant, monkeypatch
) -> None:
    now = datetime.now(timezone.utc)
    with Session(engine) as session:
        with session.begin():
            seeded = _seed_run(session, tenant, "ingest-race", trace_dependency=True)
    entered_store = threading.Event()
    release_store = threading.Event()
    purge_started = threading.Event()
    stored_refs = []
    real_store = trace_service.store_fixture

    def controlled_store(*args, **kwargs):
        entered_store.set()
        assert release_store.wait(10)
        result = real_store(*args, **kwargs)
        stored_refs.append(result.ref)
        return result

    monkeypatch.setattr(trace_service, "store_fixture", controlled_store)
    identity = Identity(
        tenant_id=tenant,
        roles=frozenset({"reviewer"}),
        reviewer_id="reviewer-test",
    )
    span = {
        "trace_id": seeded["trace_id"],
        "span_id": "race-span",
        "parent_id": "root",
        "kind": "tool",
        "name": "race-span",
        "started_at": now.isoformat(),
        "elapsed_ms": 1,
        "status": "ok",
        "attributes": {},
        "payload": {"value": "fictitious-race-payload"},
        "payload_approved": True,
        "redaction_state": "redacted",
    }

    def ingest():
        try:
            with Session(engine, expire_on_commit=False) as session:
                with session.begin():
                    ingest_trace_batch(
                        session,
                        identity,
                        [span],
                        clock=lambda: now,
                    )
                    return "accepted"
        except APIError as error:
            return error.status_code

    def purge():
        with Session(engine, expire_on_commit=False) as session:
            with session.begin():
                purge_started.set()
                return purge_resources(
                    session,
                    tenant_id=tenant,
                    actor="reviewer-test",
                    reason="reviewer_request",
                    trace_ids=[seeded["trace_id"]],
                )

    with ThreadPoolExecutor(max_workers=2) as pool:
        ingestion = pool.submit(ingest)
        assert entered_store.wait(10)
        purge_result = pool.submit(purge)
        assert purge_started.wait(10)
        time.sleep(0.2)
        release_store.set()
        outcome = ingestion.result(timeout=15)
        purge_result.result(timeout=15)

    assert outcome == "accepted"
    assert stored_refs
    with Session(engine) as session:
        assert session.scalar(
            select(Trace).where(
                Trace.tenant_id == tenant,
                Trace.trace_id == seeded["trace_id"],
            )
        ) is None
        assert session.scalar(
            select(func.count()).select_from(Span).where(
                Span.tenant_id == tenant,
                Span.trace_id == seeded["trace_id"],
            )
        ) == 0
        assert session.scalars(
            select(Fixture.ref).where(
                Fixture.tenant_id == tenant,
                Fixture.ref.in_(stored_refs),
            )
        ).all() == []
        tombstoned = session.scalars(
            select(RetentionTombstone.resource_id).where(
                RetentionTombstone.tenant_id == tenant,
                RetentionTombstone.resource_type == "fixture",
                RetentionTombstone.resource_id.in_(stored_refs),
            )
        ).all()
        assert set(tombstoned) == set(stored_refs)


def test_purge_finalizes_queued_dependent_run_without_a_worker(engine, tenant) -> None:
    with Session(engine, expire_on_commit=False) as session:
        with session.begin():
            seeded = _seed_run(session, tenant, "purge-finalize")
            purge_resources(
                session,
                tenant_id=tenant,
                actor="reviewer-test",
                reason="reviewer_request",
                fixture_refs=[seeded["baseline_ref"]],
            )

        run = session.scalar(
            select(EvalRun).where(
                EvalRun.tenant_id == tenant,
                EvalRun.id == seeded["run_id"],
            )
        )
        assert run.non_replayable is True
        assert run.state == "failed"
        decision = get_evaluation_decision(session, tenant, seeded["run_id"])
        assert decision["non_replayable"] is True
        assert any(
            rule.get("rule") == "retention_evidence_purged"
            for rule in decision["failed_rules"]
        )

    assert evaluation_service.resume_incomplete_runs(engine=engine) == []
    assert evaluation_service.resume_incomplete_runs(engine=engine) == []
