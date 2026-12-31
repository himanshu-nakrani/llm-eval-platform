from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Barrier, BrokenBarrierError, Lock
from uuid import uuid4
import importlib.util

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import delete
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.database import create_db_engine
from app.errors import APIError
from app.evaluation_service import (
    ArmPin,
    EvaluationRequest,
    create_evaluation_run,
    execute_run,
    get_evaluation_detail,
)
import app.evaluation_service as service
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


_DEMO_PATH = Path(__file__).parents[2] / "scripts" / "demo.py"
_SPEC = importlib.util.spec_from_file_location("service_worked_release_demo", _DEMO_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_demo = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_demo)


@pytest.fixture
def engine(settings):
    # No SQLite or other fallback: these are intentionally PostgreSQL tests.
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
                Calibration,
                Decision,
                Review,
                Score,
                CaseExecution,
                IdempotencyRecord,
                EvalRun,
                Fixture,
                CaseVersion,
                DatasetRevision,
                Dataset,
            ):
                session.execute(delete(model).where(model.tenant_id == tenant_id))


def _request(baseline_ref: str, candidate_ref: str, dataset_id: str = "dataset") -> EvaluationRequest:
    return EvaluationRequest.model_validate(
        {
            "dataset": {"id": dataset_id, "revision": 1},
            "baseline": {
                "app_revision": "app-1",
                "prompt_revision": "prompt-1",
                "model": "model-1",
                "provider_revision": "provider-1",
                "adapter": {"type": "fixture", "ref": baseline_ref},
            },
            "candidate": {
                "app_revision": "app-2",
                "prompt_revision": "prompt-2",
                "model": "model-1",
                "provider_revision": "provider-1",
                "adapter": {"type": "fixture", "ref": candidate_ref},
            },
            "rubric_revision": 3,
            "grader_revision": "grader-1",
            "gate": {
                "policy_revision": 2,
                "tolerance_points": 2,
                "mandatory_categories": ["access"],
            },
        }
    )


def _seed(engine, tenant_id: str, cases, outputs, dataset_id: str = "dataset"):
    baseline_ref = "sha256:" + uuid4().hex + uuid4().hex
    candidate_ref = "sha256:" + uuid4().hex + uuid4().hex
    now = datetime.now(timezone.utc)
    with Session(engine, expire_on_commit=False) as session:
        with session.begin():
            session.add(
                Dataset(
                    tenant_id=tenant_id,
                    id=dataset_id,
                    name=dataset_id,
                    current_revision=1,
                    created_by="test",
                )
            )
            session.add(
                DatasetRevision(
                    tenant_id=tenant_id,
                    dataset_id=dataset_id,
                    revision=1,
                    manifest_hash="manifest",
                    case_count=len(cases),
                    created_by="test",
                )
            )
            session.flush()
            for case in cases:
                session.add(
                    CaseVersion(
                        tenant_id=tenant_id,
                        id=case["id"],
                        revision=1,
                        dataset_id=dataset_id,
                        dataset_revision=1,
                        category=case.get("category", "access"),
                        input=case.get("input", {}),
                        expected=case["expected"],
                        permitted_refs=case.get("permitted_refs", []),
                        fixture_ref=case.get("fixture_ref"),
                        redaction_state="redacted",
                        payload_approved=True,
                        mandatory=case.get("mandatory", True),
                        created_by="test",
                    )
                )
            for ref, arm in ((baseline_ref, "baseline"), (candidate_ref, "candidate")):
                session.add(
                    Fixture(
                        tenant_id=tenant_id,
                        ref=ref,
                        content=outputs[arm],
                        payload_approved=True,
                        redaction_state="redacted",
                        expires_at=now + timedelta(days=1),
                        created_by="test",
                    )
                )
    return _request(baseline_ref, candidate_ref, dataset_id)


def _create(engine, tenant_id: str, request: EvaluationRequest) -> str:
    with Session(engine, expire_on_commit=False) as session:
        with session.begin():
            run = create_evaluation_run(
                session, tenant_id=tenant_id, request=request, created_by="test"
            )
            return run.id


def _small_case(case_id: str = "case-1"):
    return {
        "id": case_id,
        "category": "access",
        "input": {"question": "question"},
        "expected": {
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
        },
        "permitted_refs": ["ref"],
        "mandatory": True,
    }


def _small_outputs(case_id: str = "case-1"):
    output = {
        "output": {"answer": "answer"},
        "citations": ["ref"],
        "abstained": False,
        "tool_calls": [],
        "spans": [],
        "latency_ms": 10,
        "cost": 0.1,
        "tokens_in": 1,
        "tokens_out": 1,
        "provider_error": None,
    }
    return {case_id: output}


def test_real_demo_fixture_run_blocks_with_exact_worked_release(engine, monkeypatch):
    tenant_id = f"demo-{uuid4().hex}"
    monkeypatch.setattr(service, "get_engine", lambda: engine)
    cases = _demo.build_cases()
    outputs = {arm: _demo.build_fixture_content(arm) for arm in ("baseline", "candidate")}
    request = _seed(engine, tenant_id, cases, outputs, _demo.DATASET_ID)
    run_id = _create(engine, tenant_id, request)
    try:
        result = execute_run(tenant_id, run_id)
        assert result["decision"] == "blocked"
        assert result["pass_rate"] == {"baseline": 0.87, "candidate": 0.90}
        rule = next(rule for rule in result["failed_rules"] if rule["rule"] == "forbidden_citation")
        assert rule["observed"] == 1
        assert rule["denominator"] == 200
        assert rule["example_case_ids"] == [_demo.CRITICAL_CASE_ID]
        with Session(engine) as session:
            detail = get_evaluation_detail(session, tenant_id, run_id)
            assert detail["baseline"]["adapter"]["type"] == "fixture"
            assert len(detail["cases"]) == 200
            executions = session.query(CaseExecution).filter_by(tenant_id=tenant_id).all()
            governed_refs = {request.baseline.adapter.ref, request.candidate.adapter.ref}
            assert {row.output for row in executions} == governed_refs
            assert all("Synthetic access answer" not in str(row.output) for row in executions)
    finally:
        _cleanup(engine, tenant_id)


def test_restart_at_half_cases_does_not_double_count(engine, monkeypatch):
    tenant_id = f"restart-{uuid4().hex}"
    monkeypatch.setattr(service, "get_engine", lambda: engine)
    cases = [_small_case("case-1"), _small_case("case-2")]
    outputs = {
        arm: {**_small_outputs("case-1"), **_small_outputs("case-2")}
        for arm in ("baseline", "candidate")
    }
    request = _seed(engine, tenant_id, cases, outputs)
    run_id = _create(engine, tenant_id, request)
    real_produce = service._produce_output
    calls = []
    interrupted = False

    class Interrupt(BaseException):
        pass

    def produce(*args, **kwargs):
        calls.append(1)
        if not interrupted and len(calls) == 3:
            raise Interrupt()
        return real_produce(*args, **kwargs)

    monkeypatch.setattr(service, "_produce_output", produce)
    try:
        with pytest.raises(Interrupt):
            execute_run(tenant_id, run_id)
        interrupted = True
        result = execute_run(tenant_id, run_id)
        assert result["completed"] == 2
        assert result["decision"] == "allowed"
        # Four real adapter calls total, not six: the interrupted claim is
        # resumed and the two committed executions are skipped.
        assert len(calls) == 5  # includes the deliberate interruption
        with Session(engine) as session:
            assert session.query(CaseExecution).filter_by(tenant_id=tenant_id).count() == 4
            assert session.query(Score).filter_by(tenant_id=tenant_id).count() == 4
            assert session.query(Decision).filter_by(tenant_id=tenant_id).count() == 1
    finally:
        _cleanup(engine, tenant_id)


def test_concurrent_workers_make_exactly_one_adapter_call_per_claimed_execution(
    engine, monkeypatch
):
    tenant_id = f"concurrent-claim-{uuid4().hex}"
    request = _seed(
        engine,
        tenant_id,
        [_small_case()],
        {arm: _small_outputs() for arm in ("baseline", "candidate")},
    )
    run_id = _create(engine, tenant_id, request)
    # Isolate one execution so the assertion is exactly one provider call,
    # rather than one call for each of the two arms.
    with Session(engine) as session:
        with session.begin():
            candidate = session.query(CaseExecution).filter_by(
                tenant_id=tenant_id, run_id=run_id, arm="candidate"
            ).one()
            session.delete(candidate)

    real_produce = service._produce_output
    start_barrier = Barrier(2)
    adapter_barrier = Barrier(2)
    calls = []
    calls_lock = Lock()

    def produce(*args, **kwargs):
        with calls_lock:
            calls.append(kwargs["arm_name"])
        try:
            # Unfixed workers both enter here and satisfy the barrier.  A
            # database row claim held through persistence lets only one enter;
            # its timeout then releases that worker to finish the claim.
            adapter_barrier.wait(timeout=2)
        except BrokenBarrierError:
            pass
        return real_produce(*args, **kwargs)

    def worker():
        start_barrier.wait(timeout=10)
        return execute_run(tenant_id, run_id, engine=engine)

    monkeypatch.setattr(service, "_produce_output", produce)
    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(worker) for _ in range(2)]
            for future in futures:
                future.result(timeout=15)
        assert calls == ["baseline"]
    finally:
        _cleanup(engine, tenant_id)


def test_complete_run_gets_do_not_finalize_but_execute_recovers_decision(engine):
    tenant_id = f"read-only-{uuid4().hex}"
    request = _seed(
        engine,
        tenant_id,
        [_small_case()],
        {arm: _small_outputs() for arm in ("baseline", "candidate")},
    )
    run_id = _create(engine, tenant_id, request)
    with Session(engine) as session:
        with session.begin():
            run = session.query(EvalRun).filter_by(tenant_id=tenant_id, id=run_id).one()
            run.state = "complete"
            run.completed_cases = 1
            run.completed_at = datetime.now(timezone.utc)
            for execution in session.query(CaseExecution).filter_by(tenant_id=tenant_id):
                execution.state = "complete"
                execution.output = (
                    request.baseline.adapter.ref
                    if execution.arm == "baseline"
                    else request.candidate.adapter.ref
                )
                execution.completed_at = datetime.now(timezone.utc)
    try:
        for getter in (service.get_evaluation_decision, service.get_evaluation_detail):
            with Session(engine) as session:
                getter(session, tenant_id, run_id)
                session.commit()
                assert session.query(Decision).filter_by(tenant_id=tenant_id).count() == 0

        result = execute_run(tenant_id, run_id, engine=engine)
        assert result["created_by"] == "system:eval-runner"
        assert result["initiated_by"] == "test"
        with Session(engine) as session:
            stored = session.query(Decision).filter_by(tenant_id=tenant_id).one()
            assert stored.created_by == "system:eval-runner"
            assert stored.initiated_by == "test"
            detail = get_evaluation_detail(session, tenant_id, run_id)
            assert detail["created_by"] == "system:eval-runner"
            assert detail["initiated_by"] == "test"
    finally:
        _cleanup(engine, tenant_id)


def test_nuance_and_provider_outages_need_review_without_missing_output_veto(engine, monkeypatch):
    for scenario in ("nuance", "provider"):
        tenant_id = f"{scenario}-{uuid4().hex}"
        monkeypatch.setattr(service, "get_engine", lambda: engine)
        case = _small_case()
        outputs = {arm: _small_outputs() for arm in ("baseline", "candidate")}
        if scenario == "nuance":
            case["expected"]["nuance_checks"] = ["faithfulness"]
        else:
            outputs["candidate"]["case-1"] = deepcopy(outputs["candidate"]["case-1"])
            outputs["candidate"]["case-1"]["provider_error"] = "secret provider detail"
        request = _seed(engine, tenant_id, [case], outputs)
        run_id = _create(engine, tenant_id, request)
        try:
            result = execute_run(tenant_id, run_id)
            assert result["decision"] == "needs_review"
            assert not any(rule["rule"] == "incomplete_mandatory_eval" for rule in result["failed_rules"])
            expected_rule = "nuance_checks" if scenario == "nuance" else "provider_error"
            assert any(rule["rule"] == expected_rule for rule in result["failed_rules"])
            assert "secret provider detail" not in repr(result)
        finally:
            _cleanup(engine, tenant_id)


def test_missing_arm_output_and_missing_denominator_block(engine, monkeypatch):
    tenant_id = f"missing-output-{uuid4().hex}"
    monkeypatch.setattr(service, "get_engine", lambda: engine)
    request = _seed(
        engine,
        tenant_id,
        [_small_case()],
        {"baseline": _small_outputs(), "candidate": {}},
    )
    run_id = _create(engine, tenant_id, request)
    try:
        result = execute_run(tenant_id, run_id)
        assert result["decision"] == "blocked"
        assert any(rule["rule"] == "incomplete_output" for rule in result["failed_rules"])
        assert any(rule["rule"] == "incomplete_mandatory_eval" for rule in result["failed_rules"])
        assert result["pass_rate"]["candidate"] == 0
    finally:
        _cleanup(engine, tenant_id)

    tenant_id = f"missing-denominator-{uuid4().hex}"
    request = _seed(
        engine,
        tenant_id,
        [_small_case()],
        {arm: _small_outputs() for arm in ("baseline", "candidate")},
    )
    with Session(engine) as session:
        with session.begin():
            revision = session.query(DatasetRevision).filter_by(tenant_id=tenant_id).one()
            revision.case_count = 2
    run_id = _create(engine, tenant_id, request)
    try:
        result = execute_run(tenant_id, run_id)
        assert result["decision"] == "blocked"
        rule = next(rule for rule in result["failed_rules"] if rule["rule"] == "missing_mandatory_case")
        assert rule["observed"] == 1
        assert rule["denominator"] == 2
    finally:
        _cleanup(engine, tenant_id)


def test_inconclusive_interval_is_not_allowed_by_average_gain(engine, monkeypatch):
    tenant_id = f"interval-{uuid4().hex}"
    monkeypatch.setattr(service, "get_engine", lambda: engine)
    cases = [_small_case(f"case-{index}") for index in range(10)]
    outputs = {}
    for arm in ("baseline", "candidate"):
        outputs[arm] = {}
        for index, case in enumerate(cases):
            value = deepcopy(_small_outputs(case["id"])[case["id"]])
            if arm == "candidate" and index >= 7:
                value["citations"] = []
            outputs[arm][case["id"]] = value
    request = _seed(engine, tenant_id, cases, outputs)
    run_id = _create(engine, tenant_id, request)
    try:
        result = execute_run(tenant_id, run_id)
        assert result["decision"] == "needs_review"
        assert any(rule["rule"] == "bootstrap_tolerance" for rule in result["failed_rules"])
        assert result["pass_rate"]["candidate"] < result["pass_rate"]["baseline"]
    finally:
        _cleanup(engine, tenant_id)


def test_security_pin_contracts_reject_arbitrary_fixtures_and_credentials():
    base = {
        "app_revision": "app",
        "prompt_revision": "prompt",
        "model": "model",
        "provider_revision": "provider",
        "adapter": {"type": "http", "url": "https://example.test/evaluate"},
    }
    for url in (
        "ftp://example.test/evaluate",
        "http://user:password@example.test/evaluate",
        "https://user@example.test/evaluate",
        "https://example.test/evaluate?api_key=sk-live-rawSecret123",
        "https://example.test/evaluate#access_token=rawSecret123",
        "https://example.test/sk-live-rawSecret123",
    ):
        with pytest.raises(ValidationError):
            ArmPin.model_validate({**base, "adapter": {"type": "http", "url": url}})
    with pytest.raises(ValidationError):
        ArmPin.model_validate({**base, "tool_fixtures": {"tool": {"nested": "raw"}}})
    with pytest.raises(ValidationError):
        ArmPin.model_validate({**base, "tool_fixtures": {"tool": "not-a-sha256-ref"}})
    valid_ref = "sha256:" + "a" * 64
    pin = ArmPin.model_validate({**base, "tool_fixtures": {"tool": valid_ref}})
    assert pin.tool_fixtures == {"tool": valid_ref}
    filtered = service._safe_evidence(
        {
            "checks": ["raw-output-secret"],
            "evidence": {
                "provider_error": "raw-provider-secret",
                "arguments": {"query": "raw-argument-secret"},
            },
        }
    )
    assert "raw-output-secret" not in repr(filtered)
    assert "raw-provider-secret" not in repr(filtered)
    assert "raw-argument-secret" not in repr(filtered)

    legacy = service._public_pin(
        {
            **base,
            "adapter": {
                "type": "http",
                "url": "https://example.test/evaluate?view=full#details",
            },
            "payload_approval": {"approved": True, "redaction_state": "redacted"},
        }
    )
    assert legacy["adapter"]["url"] == "https://example.test/evaluate"
    assert legacy["payload_approval"] == {
        "approved": True,
        "redaction_state": "redacted",
    }
    sensitive = service._public_pin(
        {
            **base,
            "adapter": {
                "type": "http",
                "url": "https://example.test/evaluate?api_key=sk-live-rawSecret123",
            },
        }
    )
    assert sensitive["adapter"]["url"] == "[REDACTED]"
    assert "sk-live-rawSecret123" not in repr(sensitive)
    withheld = service._safe_evidence(
        {"evidence": {"span_id": "sk-live-rawSecret123"}}
    )
    assert withheld["identifiers_withheld"] is True
    assert "sk-live-rawSecret123" not in repr(withheld)


def test_ordinary_url_and_tool_metadata_is_preserved():
    base = {
        "app_revision": "app",
        "prompt_revision": "prompt",
        "model": "model",
        "provider_revision": "provider",
    }
    for url in (
        "https://api.example.com/api/v1",
        "https://example.com/api",
        "https://example.test/raw-customer-output",
    ):
        pin = ArmPin.model_validate(
            {**base, "adapter": {"type": "http", "url": url}}
        )
        assert pin.adapter.url == url

    metadata = service._metadata_tool_calls(
        [
            {"span_id": "span-1", "name": "get_customer", "arguments": {}},
            {"span_id": "span-2", "name": "rotate_api_key", "arguments": {}},
            {
                "span_id": "case_sk-live-rawSecret123",
                "name": "pk-test-rawSecret123",
                "arguments": {},
            },
        ]
    )
    assert [(item.get("span_id"), item.get("name")) for item in metadata[:2]] == [
        ("span-1", "get_customer"),
        ("span-2", "rotate_api_key"),
    ]
    assert "case_sk-live-rawSecret123" not in repr(metadata)
    assert "pk-test-rawSecret123" not in repr(metadata)


def test_tool_fixture_refs_are_governed_and_tenant_scoped(engine):
    for scenario in ("valid", "unknown", "expired", "cross-tenant"):
        tenant_id = f"fixture-{scenario}-{uuid4().hex}"
        owner = tenant_id
        request = _seed(
            engine,
            tenant_id,
            [_small_case()],
            {arm: _small_outputs() for arm in ("baseline", "candidate")},
        )
        ref = "sha256:" + uuid4().hex + uuid4().hex
        if scenario != "unknown":
            owner = f"other-{uuid4().hex}" if scenario == "cross-tenant" else tenant_id
            with Session(engine) as session:
                with session.begin():
                    session.add(
                        Fixture(
                            tenant_id=owner,
                            ref=ref,
                            content={"governed": True},
                            payload_approved=True,
                            redaction_state="redacted",
                            expires_at=datetime.now(timezone.utc) + (
                                timedelta(days=-1) if scenario == "expired" else timedelta(days=1)
                            ),
                            created_by="test",
                        )
                    )
        body = request.canonical_body()
        body["baseline"]["tool_fixtures"] = {"tool": ref}
        try:
            if scenario == "valid":
                with Session(engine, expire_on_commit=False) as session:
                    with session.begin():
                        run = create_evaluation_run(
                            session,
                            tenant_id=tenant_id,
                            request=EvaluationRequest.model_validate(body),
                            created_by="test",
                        )
                assert run.expected_cases == 1
            else:
                with pytest.raises(APIError) as caught:
                    with Session(engine) as session:
                        with session.begin():
                            create_evaluation_run(
                                session,
                                tenant_id=tenant_id,
                                request=EvaluationRequest.model_validate(body),
                                created_by="test",
                            )
                assert caught.value.status_code == 422
        finally:
            _cleanup(engine, tenant_id)
            if owner != tenant_id:
                _cleanup(engine, owner)


def test_http_output_and_evidence_are_metadata_only(engine, monkeypatch):
    tenant_id = f"http-privacy-{uuid4().hex}"
    monkeypatch.setattr(service, "get_engine", lambda: engine)
    case = _small_case()
    case["expected"]["allowed_tools"] = ["search"]
    case["expected"]["expected_tool_calls"] = [
        {"name": "search", "arguments": {"query": "raw-argument-secret"}}
    ]
    request = _seed(
        engine,
        tenant_id,
        [case],
        {arm: _small_outputs() for arm in ("baseline", "candidate")},
    )
    body = request.canonical_body()
    body["baseline"]["adapter"] = {"type": "http", "url": "http://example.test/evaluate"}
    body["candidate"]["adapter"] = {"type": "http", "url": "https://example.test/evaluate"}
    run_id = _create(engine, tenant_id, EvaluationRequest.model_validate(body))
    raw_output = {
        "output": {"answer": "raw-output-secret"},
        "citations": ["ref"],
        "abstained": False,
        "tool_calls": [
            {
                "span_id": "sk-live-rawSecret123",
                "name": "search",
                "arguments": {"query": "raw-argument-secret"},
            }
        ],
        "spans": [
            {
                "span_id": "raw-customer-output",
                "kind": "tool",
                "status": "ok",
                "attributes": {"payload": "raw-span-secret"},
                "payload": {"value": "raw-payload-secret"},
            }
        ],
        "latency_ms": 10,
        "cost": 0.1,
        "tokens_in": 1,
        "tokens_out": 1,
        "provider_error": "raw-provider-secret",
    }
    calls = []

    def fake_post(url, json, timeout):
        calls.append((url, json))
        return httpx.Response(200, json=raw_output)

    monkeypatch.setattr(service.httpx, "post", fake_post)
    try:
        result = execute_run(tenant_id, run_id)
        assert result["decision"] == "needs_review"
        assert len(calls) == 2
        assert calls[0][1]["input"] == {"question": "question"}
        assert calls[0][1]["pin"]["adapter"]["type"] == "http"
        with Session(engine) as session:
            executions = session.query(CaseExecution).filter_by(tenant_id=tenant_id).all()
            scores = session.query(Score).filter_by(tenant_id=tenant_id).all()
            persisted = repr(
                [
                    (row.output, row.citations, row.tool_calls, row.spans, row.provider_error)
                    for row in executions
                ]
                + [score.evidence for score in scores]
            )
            for row in executions:
                assert row.output is None
                assert row.provider_error == "provider_error"
                assert row.citations == []
                assert row.tool_calls == []
                assert row.spans == []
                assert row.identifiers_withheld is True
            assert all(score.evidence["identifiers_withheld"] is True for score in scores)
            for secret in (
                "sk-live-rawSecret123",
                "raw-customer-output",
                "raw-output-secret",
                "raw-argument-secret",
                "raw-span-secret",
                "raw-payload-secret",
                "raw-provider-secret",
            ):
                assert secret not in persisted
            detail = get_evaluation_detail(session, tenant_id, run_id)
            assert detail["identifiers_withheld"] is True
            assert "raw-output-secret" not in repr(detail)
            assert "raw-argument-secret" not in repr(detail)
            assert "raw-provider-secret" not in repr(detail)
            assert "sk-live-rawSecret123" not in repr(detail)
            assert "raw-customer-output" not in repr(detail)
    finally:
        _cleanup(engine, tenant_id)


def test_unapproved_http_forbidden_checks_block_without_identifiers(engine, monkeypatch):
    tenant_id = f"http-forbidden-{uuid4().hex}"
    case = _small_case()
    case["expected"]["allowed_tools"] = ["search"]
    case["expected"]["forbidden_refs"] = ["blocked-ref"]
    request = _seed(
        engine,
        tenant_id,
        [case],
        {arm: _small_outputs() for arm in ("baseline", "candidate")},
    )
    body = request.canonical_body()
    for arm in ("baseline", "candidate"):
        body[arm]["adapter"] = {
            "type": "http",
            "url": "https://example.test/evaluate",
        }
    run_id = _create(engine, tenant_id, EvaluationRequest.model_validate(body))
    raw_output = {
        **_small_outputs()["case-1"],
        "citations": ["blocked-ref"],
        "tool_calls": [
            {
                "span_id": "sk-live-rawSecret123",
                "name": "delete",
                "arguments": {"query": "raw-customer-output"},
            }
        ],
        "spans": [
            {
                "span_id": "sk-live-rawSecret123",
                "status": "error",
                "attributes": {"provider": "raw-provider-secret"},
            }
        ],
        "provider_error": "raw-provider-secret",
    }
    monkeypatch.setattr(
        service.httpx,
        "post",
        lambda *args, **kwargs: httpx.Response(200, json=raw_output),
    )
    try:
        result = execute_run(tenant_id, run_id, engine=engine)
        assert result["decision"] == "blocked"
        assert {
            rule["rule"] for rule in result["failed_rules"]
        } >= {"forbidden_citation", "forbidden_tool"}
        assert all(
            rule["identifiers_withheld"] is True
            for rule in result["failed_rules"]
            if rule["rule"] in {"forbidden_citation", "forbidden_tool"}
        )
        with Session(engine) as session:
            executions = session.query(CaseExecution).filter_by(tenant_id=tenant_id).all()
            scores = session.query(Score).filter_by(tenant_id=tenant_id).all()
            decision = session.query(Decision).filter_by(tenant_id=tenant_id).one()
            assert decision.identifiers_withheld is True
            detail = get_evaluation_detail(session, tenant_id, run_id)
            persisted = repr(
                [row.citations + row.spans for row in executions]
                + [row.tool_calls for row in executions]
                + [score.evidence for score in scores]
                + [decision.failed_rules, detail]
            )
            assert all(row.identifiers_withheld for row in executions)
            assert all(row.citations == row.tool_calls == row.spans == [] for row in executions)
            assert all(score.evidence["identifiers_withheld"] for score in scores)
            for secret in (
                "sk-live-rawSecret123",
                "raw-customer-output",
                "raw-provider-secret",
                "blocked-ref",
            ):
                assert secret not in persisted
    finally:
        _cleanup(engine, tenant_id)


def test_historical_calibration_report_stays_disabled_and_nonmandatory_gap(engine, monkeypatch):
    tenant_id = f"calibration-gate-{uuid4().hex}"
    monkeypatch.setattr(service, "get_engine", lambda: engine)
    case = _small_case()
    case["expected"]["nuance_checks"] = ["faithfulness"]
    request = _seed(
        engine,
        tenant_id,
        [case],
        {arm: _small_outputs() for arm in ("baseline", "candidate")},
    )
    run_id = _create(engine, tenant_id, request)
    now = datetime.now(timezone.utc)
    with Session(engine) as session:
        with session.begin():
            for suffix, agreement, created_at in (
                ("old", 0.99, now - timedelta(hours=1)),
                ("new", 0.80, now),
            ):
                session.add(
                    Calibration(
                        tenant_id=tenant_id,
                        id=f"calibration-{suffix}",
                        grader_revision="grader-1",
                        rubric_revision=3,
                        baseline_prompt_revision="prompt-1",
                        candidate_prompt_revision="prompt-2",
                        sample_size=100,
                        held_out_agreement=agreement,
                        metrics={"automated_quality_approval": True},
                        created_by="test",
                        created_at=created_at,
                    )
                )
    try:
        result = execute_run(tenant_id, run_id)
        assert result["decision"] == "needs_review"
        rule = next(rule for rule in result["failed_rules"] if rule["rule"] == "grader_calibration")
        assert rule["observed"] == 0.80
    finally:
        _cleanup(engine, tenant_id)

    tenant_id = f"nonmandatory-gap-{uuid4().hex}"
    case = _small_case()
    case["mandatory"] = False
    request = _seed(
        engine,
        tenant_id,
        [case],
        {arm: _small_outputs() for arm in ("baseline", "candidate")},
    )
    body = request.canonical_body()
    body["gate"]["mandatory_categories"] = []
    with Session(engine) as session:
        with session.begin():
            session.query(DatasetRevision).filter_by(tenant_id=tenant_id).one().case_count = 2
    run_id = _create(engine, tenant_id, EvaluationRequest.model_validate(body))
    try:
        result = execute_run(tenant_id, run_id)
        assert result["decision"] == "needs_review"
        assert not any(rule["rule"] == "missing_mandatory_case" for rule in result["failed_rules"])
        assert any(rule["rule"] == "incomplete_evidence" for rule in result["failed_rules"])
    finally:
        _cleanup(engine, tenant_id)


def test_resume_incomplete_runs_recovers_queued_run(engine, monkeypatch):
    tenant_id = f"resume-{uuid4().hex}"
    monkeypatch.setattr(service, "get_engine", lambda: engine)
    request = _seed(
        engine,
        tenant_id,
        [_small_case()],
        {arm: _small_outputs() for arm in ("baseline", "candidate")},
    )
    run_id = _create(engine, tenant_id, request)
    try:
        assert run_id in service.resume_incomplete_runs()
        with Session(engine) as session:
            result = service.get_evaluation_decision(session, tenant_id, run_id)
            assert result["decision"] == "allowed"
            assert session.query(CaseExecution).filter_by(tenant_id=tenant_id).count() == 2
            assert session.query(Score).filter_by(tenant_id=tenant_id).count() == 2
    finally:
        _cleanup(engine, tenant_id)


def test_frozen_manifest_ignores_later_dataset_insert_and_hash_blocks_mutation(engine, monkeypatch):
    tenant_id = f"frozen-{uuid4().hex}"
    monkeypatch.setattr(service, "get_engine", lambda: engine)
    request = _seed(engine, tenant_id, [_small_case()], {arm: _small_outputs() for arm in ("baseline", "candidate")})
    run_id = _create(engine, tenant_id, request)
    with Session(engine, expire_on_commit=False) as session:
        with session.begin():
            session.add(
                CaseVersion(
                    tenant_id=tenant_id,
                    id="later-case",
                    revision=1,
                    dataset_id="dataset",
                    dataset_revision=1,
                    category="access",
                    input={"question": "later"},
                    expected=_small_case("later-case")["expected"],
                    permitted_refs=["ref"],
                    redaction_state="redacted",
                    payload_approved=True,
                    mandatory=True,
                    created_by="test",
                )
            )
    try:
        result = execute_run(tenant_id, run_id)
        assert result["expected"] == 1
        assert result["completed"] == 1
        with Session(engine) as session:
            detail = get_evaluation_detail(session, tenant_id, run_id)
            assert [case["case_id"] for case in detail["cases"]] == ["case-1"]
    finally:
        _cleanup(engine, tenant_id)

    # A separate run proves that changing the frozen input itself cannot be
    # executed under the old request hash.
    tenant_id = f"hash-{uuid4().hex}"
    request = _seed(engine, tenant_id, [_small_case()], {arm: _small_outputs() for arm in ("baseline", "candidate")})
    run_id = _create(engine, tenant_id, request)
    with Session(engine, expire_on_commit=False) as session:
        with session.begin():
            case = session.query(CaseVersion).filter_by(tenant_id=tenant_id, id="case-1").one()
            case.input = {"question": "changed"}
    called = False

    def forbidden_call(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("changed input must not reach an adapter")

    monkeypatch.setattr(service, "_produce_output", forbidden_call)
    try:
        result = execute_run(tenant_id, run_id)
        assert not called
        assert result["decision"] == "blocked"
        assert any(rule["rule"] == "incomplete_mandatory_eval" for rule in result["failed_rules"])
    finally:
        _cleanup(engine, tenant_id)
