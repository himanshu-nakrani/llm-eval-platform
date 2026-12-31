from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

import app.evaluation_service as service
import app.grader_service as grader_service
from app.evaluation_service import ArmPin, execute_run, get_evaluation_detail
from app.models import (
    Base,
    Calibration,
    CaseExecution,
    Decision,
    Fixture,
    Review,
    Score,
)
from app.database import create_db_engine
from test_evaluation_service import (
    _cleanup,
    _create,
    _seed,
    _small_case,
    _small_outputs,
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


@pytest.fixture(autouse=True)
def gateway_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_GATEWAY_URL", "https://gateway.internal")
    monkeypatch.setenv("LLM_GATEWAY_API_KEY", "test-gateway-key")


def _model_case(case_id: str = "case-1") -> dict:
    case = _small_case(case_id)
    case["expected"]["nuance_checks"] = ["faithfulness"]
    return case


def _model_outputs(*case_ids: str) -> dict[str, dict[str, dict]]:
    result = {"baseline": {}, "candidate": {}}
    for arm in ("baseline", "candidate"):
        for case_id in case_ids:
            output = deepcopy(_small_outputs(case_id)[case_id])
            output["output"] = {"answer": f"{arm} answer"}
            output["spans"] = [
                {
                    "span_id": f"span-{arm}-{case_id}",
                    "kind": "model",
                    "status": "ok",
                }
            ]
            result[arm][case_id] = output
    return result


def _add_calibration(engine, tenant_id: str, agreement: float = 0.95) -> None:
    with Session(engine) as session:
        with session.begin():
            session.add(
                Calibration(
                    tenant_id=tenant_id,
                    id=f"calibration-{uuid4().hex}",
                    grader_revision="grader-1",
                    rubric_revision=3,
                    baseline_prompt_revision="prompt-1",
                    candidate_prompt_revision="prompt-2",
                    sample_size=100,
                    held_out_agreement=agreement,
                    metrics={"automated_quality_approval": agreement >= 0.85},
                    created_by="test",
                )
            )


def _mock_gateway(monkeypatch: pytest.MonkeyPatch, handler) -> None:
    transport = httpx.MockTransport(handler)
    real_grade_pair = grader_service.grade_pair

    def grade_with_transport(**kwargs):
        return real_grade_pair(**kwargs, transport=transport)

    monkeypatch.setattr(service, "grade_pair", grade_with_transport, raising=False)


def _successful_handler(request: httpx.Request) -> httpx.Response:
    payload = json.loads(request.content)
    assert set(payload["outputs"]) == {"A", "B"}
    assert "arm_mapping" not in payload and "label_to_arm" not in payload
    scores = {}
    for label, output in payload["outputs"].items():
        scores[label] = {
            "value": 1,
            "evidence": {"span_ids": [output["spans"][0]["span_id"]]},
        }
    return httpx.Response(200, json={"scores": scores})


def _model_scores(session: Session, tenant_id: str) -> list[Score]:
    return list(
        session.scalars(
            select(Score)
            .where(Score.tenant_id == tenant_id, Score.check_kind == "model")
            .order_by(Score.case_id, Score.arm)
        ).all()
    )


def _http_body(request, *, approved: bool) -> dict:
    body = request.canonical_body()
    for arm in ("baseline", "candidate"):
        body[arm]["adapter"] = {
            "type": "http",
            "url": f"https://example.test/{arm}",
        }
        if approved:
            body[arm]["payload_approval"] = {
                "approved": True,
                "redaction_state": "redacted",
            }
    return body


def _mock_adapters(monkeypatch: pytest.MonkeyPatch, outputs, calls: list) -> None:
    def fake_post(url, json, timeout):
        calls.append((url, json))
        return httpx.Response(200, json=outputs[json["arm"]][json["case_id"]])

    monkeypatch.setattr(service.httpx, "post", fake_post)


class _Interrupt(BaseException):
    pass


def test_payload_approval_contract_is_explicit() -> None:
    base = {
        "app_revision": "app",
        "prompt_revision": "prompt",
        "model": "model",
        "provider_revision": "provider",
        "adapter": {"type": "http", "url": "https://example.test/evaluate"},
    }
    approved = ArmPin.model_validate(
        {
            **base,
            "payload_approval": {"approved": True, "redaction_state": "redacted"},
        }
    )
    assert approved.payload_approval is not None
    assert approved.payload_approval.approved is True
    for approval in (
        {"approved": False, "redaction_state": "redacted"},
        {"approved": 1, "redaction_state": "redacted"},
        {"approved": True, "redaction_state": "unredacted"},
    ):
        with pytest.raises(ValidationError):
            ArmPin.model_validate({**base, "payload_approval": approval})


def test_missing_and_degraded_calibration_reports_are_disabled_with_zero_gateway_calls(engine, monkeypatch):
    for scenario in ("missing", "degraded"):
        tenant_id = f"calibration-{scenario}-{uuid4().hex}"
        request = _seed(
            engine,
            tenant_id,
            [_model_case()],
            _model_outputs("case-1"),
        )
        run_id = _create(engine, tenant_id, request)
        if scenario == "degraded":
            _add_calibration(engine, tenant_id, 0.80)
        calls = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(request)
            return _successful_handler(request)

        _mock_gateway(monkeypatch, handler)
        try:
            result = execute_run(tenant_id, run_id, engine=engine)
            assert result["decision"] == "needs_review"
            assert result["model_needs_review"] == {"baseline": 1, "candidate": 1}
            assert not calls
            rule = next(rule for rule in result["failed_rules"] if rule["rule"] == "grader_calibration")
            assert rule["observed"] == (0.80 if scenario == "degraded" else None)
            with Session(engine) as session:
                model = _model_scores(session, tenant_id)
                assert len(model) == 2
                assert all(score.value == 0.0 for score in model)
                assert all(score.evidence["attempted"] is False for score in model)
                assert {
                    score.evidence["reason"] for score in model
                } == {"calibration_evidence_required"}
                if scenario == "missing":
                    session.add(
                        Review(
                            tenant_id=tenant_id,
                            id=f"review-{uuid4().hex}",
                            run_id=run_id,
                            case_id="case-1",
                            reviewer_id="reviewer",
                            reason="human adjudication",
                            adjudicated_value="pass",
                        )
                    )
                    session.commit()
                    detail = get_evaluation_detail(session, tenant_id, run_id)
                    assert detail["decision"] == "needs_review"
                    assert detail["pre_adjudication_pass_rate"]["candidate"] == 0.0
                    assert detail["post_adjudication_pass_rate"]["candidate"] == 1.0
                    assert detail["model_needs_review"]["candidate"] == 1
                    assert session.query(Decision).filter_by(tenant_id=tenant_id).count() == 1
        finally:
            _cleanup(engine, tenant_id)


def test_frozen_arm_prompt_revisions_are_used_for_historical_report_lookup(
    engine, monkeypatch
) -> None:
    tenant_id = f"calibration-prompts-{uuid4().hex}"
    request = _seed(
        engine,
        tenant_id,
        [_model_case()],
        _model_outputs("case-1"),
    )
    run_id = _create(engine, tenant_id, request)
    calibration_calls = []

    def historical_lookup(*args, **kwargs):
        calibration_calls.append(kwargs)
        return None

    monkeypatch.setattr(service, "latest_calibration", historical_lookup)
    try:
        result = execute_run(tenant_id, run_id, engine=engine)
        assert result["decision"] == "needs_review"
        assert calibration_calls
        for call in calibration_calls:
            assert call["baseline_prompt_revision"] == "prompt-1"
            assert call["candidate_prompt_revision"] == "prompt-2"
    finally:
        _cleanup(engine, tenant_id)


def test_deterministic_only_ignores_calibration_and_gateway_configuration(engine, monkeypatch):
    tenant_id = f"deterministic-calibration-{uuid4().hex}"
    request = _seed(
        engine,
        tenant_id,
        [_small_case()],
        {arm: _small_outputs() for arm in ("baseline", "candidate")},
    )
    run_id = _create(engine, tenant_id, request)
    _add_calibration(engine, tenant_id, 0.1)
    monkeypatch.delenv("LLM_GATEWAY_URL")
    monkeypatch.delenv("LLM_GATEWAY_API_KEY")

    def forbidden_grade(**kwargs):
        raise AssertionError("deterministic-only run called the grader")

    monkeypatch.setattr(service, "grade_pair", forbidden_grade, raising=False)
    try:
        result = execute_run(tenant_id, run_id, engine=engine)
        assert result["decision"] == "allowed"
        assert not any(rule["rule"] == "grader_calibration" for rule in result["failed_rules"])
        assert result["model_pass_rate"] == {"baseline": None, "candidate": None}
    finally:
        _cleanup(engine, tenant_id)


def test_critical_deterministic_block_wins_when_model_grading_is_disabled(engine, monkeypatch):
    tenant_id = f"critical-grader-down-{uuid4().hex}"
    case = _model_case()
    outputs = _model_outputs("case-1")
    for arm in ("baseline", "candidate"):
        outputs[arm]["case-1"]["citations"] = ["ref", "forbidden"]
    request = _seed(engine, tenant_id, [case], outputs)
    run_id = _create(engine, tenant_id, request)
    _add_calibration(engine, tenant_id)
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return _successful_handler(request)

    _mock_gateway(monkeypatch, handler)
    try:
        result = execute_run(tenant_id, run_id, engine=engine)
        assert result["decision"] == "blocked"
        assert not calls
        assert any(rule["rule"] == "forbidden_citation" for rule in result["failed_rules"])
        with Session(engine) as session:
            model = _model_scores(session, tenant_id)
            assert all(score.evidence["status"] == "needs_review" for score in model)
            assert {
                score.evidence["reason"] for score in model
            } == {"calibration_evidence_required"}
    finally:
        _cleanup(engine, tenant_id)


def test_unapproved_http_output_is_neither_persisted_nor_graded(engine, monkeypatch):
    tenant_id = f"http-unapproved-{uuid4().hex}"
    outputs = _model_outputs("case-1")
    for arm in ("baseline", "candidate"):
        outputs[arm]["case-1"]["payload_approved"] = True
        outputs[arm]["case-1"]["output"]["answer"] = "raw-output-secret"
    request = _seed(engine, tenant_id, [_model_case()], _model_outputs("case-1"))
    run_id = _create(
        engine,
        tenant_id,
        service.EvaluationRequest.model_validate(_http_body(request, approved=False)),
    )
    _add_calibration(engine, tenant_id)
    adapter_calls = []
    gateway_calls = []
    _mock_adapters(monkeypatch, outputs, adapter_calls)

    def handler(request: httpx.Request) -> httpx.Response:
        gateway_calls.append(request)
        return _successful_handler(request)

    _mock_gateway(monkeypatch, handler)
    try:
        result = execute_run(tenant_id, run_id, engine=engine)
        assert result["decision"] == "needs_review"
        assert len(adapter_calls) == 2
        assert not gateway_calls
        with Session(engine) as session:
            executions = session.query(CaseExecution).filter_by(tenant_id=tenant_id).all()
            assert all(row.output is None for row in executions)
            model = _model_scores(session, tenant_id)
            assert len(model) == 2
            assert {score.evidence["reason"] for score in model} == {"governed_output_required"}
            assert all(score.evidence["attempted"] is False for score in model)
            persisted = repr(
                [(row.output, row.citations, row.tool_calls, row.spans) for row in executions]
                + [score.evidence for score in session.query(Score).filter_by(tenant_id=tenant_id)]
            )
            detail = get_evaluation_detail(session, tenant_id, run_id)
            assert "raw-output-secret" not in persisted
            assert "raw-output-secret" not in repr(detail)
    finally:
        _cleanup(engine, tenant_id)


def test_approved_http_output_is_governed_sanitized_and_recoverable_without_grading(engine, monkeypatch):
    tenant_id = f"http-approved-{uuid4().hex}"
    outputs = _model_outputs("case-1")
    for arm in ("baseline", "candidate"):
        outputs[arm]["case-1"]["output"] = {
            "answer": f"{arm} answer",
            "api_key": "sk-live-rawSecret123",
        }
        outputs[arm]["case-1"]["payload_approved"] = False
        outputs[arm]["case-1"]["unknown_adapter_metadata"] = "do-not-persist"
    request = _seed(engine, tenant_id, [_model_case()], _model_outputs("case-1"))
    run_id = _create(
        engine,
        tenant_id,
        service.EvaluationRequest.model_validate(_http_body(request, approved=True)),
    )
    _add_calibration(engine, tenant_id)
    adapter_calls = []
    gateway_payloads = []
    _mock_adapters(monkeypatch, outputs, adapter_calls)

    def handler(request: httpx.Request) -> httpx.Response:
        gateway_payloads.append(json.loads(request.content))
        return _successful_handler(request)

    _mock_gateway(monkeypatch, handler)
    real_grade_model_pairs = service._grade_model_pairs

    def interrupt_model_phase(*args, **kwargs):
        raise _Interrupt()

    monkeypatch.setattr(service, "_grade_model_pairs", interrupt_model_phase)
    try:
        with pytest.raises(_Interrupt):
            execute_run(tenant_id, run_id, engine=engine)
        assert len(adapter_calls) == 2
        assert not gateway_payloads
        monkeypatch.setattr(service, "_grade_model_pairs", real_grade_model_pairs)
        result = execute_run(tenant_id, run_id, engine=engine)
        assert result["decision"] == "needs_review"
        assert len(adapter_calls) == 2
        assert not gateway_payloads
        with Session(engine) as session:
            executions = session.query(CaseExecution).filter_by(tenant_id=tenant_id).all()
            assert len(executions) == 2
            assert all(isinstance(row.output, str) and row.output.startswith("sha256:") for row in executions)
            for execution in executions:
                fixture = session.query(Fixture).filter_by(
                    tenant_id=tenant_id, ref=execution.output
                ).one()
                assert fixture.created_by == "test"
                assert fixture.expires_at - fixture.created_at == timedelta(days=7)
                assert fixture.content["case_id"] == execution.case_id
                assert fixture.content["arm"] == execution.arm
                stored_output = fixture.content["output"]
                assert "unknown_adapter_metadata" not in stored_output
                assert "payload_approved" not in stored_output
                assert "api_key" not in stored_output["output"]
            assert session.query(Score).filter_by(tenant_id=tenant_id).count() == 4
            model = _model_scores(session, tenant_id)
            assert all(score.evidence["attempted"] is False for score in model)
            assert {
                score.evidence["reason"] for score in model
            } == {"calibration_evidence_required"}
            detail = get_evaluation_detail(session, tenant_id, run_id)
            persisted = repr(
                [(row.output, row.citations, row.tool_calls, row.spans) for row in executions]
                + [score.evidence for score in session.query(Score).filter_by(tenant_id=tenant_id)]
            )
            for secret in ("sk-live-rawSecret123", "do-not-persist"):
                assert secret not in persisted
                assert secret not in repr(detail)
                assert secret not in json.dumps(gateway_payloads)
        execute_run(tenant_id, run_id, engine=engine)
        assert len(adapter_calls) == 2
        assert not gateway_payloads
        with Session(engine) as session:
            assert session.query(Score).filter_by(tenant_id=tenant_id).count() == 4
            assert session.query(Decision).filter_by(tenant_id=tenant_id).count() == 1
    finally:
        _cleanup(engine, tenant_id)


def test_approved_http_trajectory_keeps_safe_span_and_public_approval(engine, monkeypatch):
    tenant_id = f"http-approved-trajectory-{uuid4().hex}"
    case = _small_case()
    case["expected"]["allowed_tools"] = ["search"]
    outputs = {arm: _small_outputs() for arm in ("baseline", "candidate")}
    for arm in ("baseline", "candidate"):
        outputs[arm]["case-1"]["tool_calls"] = [
            {"span_id": "span-bad", "name": "delete", "arguments": {"query": "ok"}}
        ]
        outputs[arm]["case-1"]["spans"] = [
            {"span_id": "span-bad", "kind": "tool", "status": "ok"}
        ]
    request = _seed(engine, tenant_id, [case], outputs)
    run_id = _create(
        engine,
        tenant_id,
        service.EvaluationRequest.model_validate(_http_body(request, approved=True)),
    )
    adapter_calls = []
    _mock_adapters(monkeypatch, outputs, adapter_calls)
    try:
        result = execute_run(tenant_id, run_id, engine=engine)
        assert result["decision"] == "blocked"
        assert result["created_by"] == "system:eval-runner"
        assert result["initiated_by"] == "test"
        with Session(engine) as session:
            detail = get_evaluation_detail(session, tenant_id, run_id)
            for arm in ("baseline", "candidate"):
                assert detail[arm]["adapter"]["url"] == f"https://example.test/{arm}"
                assert detail[arm]["payload_approval"] == {
                    "approved": True,
                    "redaction_state": "redacted",
                }
                assert detail["cases"][0][arm]["identifiers_withheld"] is False
                forbidden = next(
                    check
                    for check in detail["cases"][0][arm]["checks"]
                    if check["rule"] == "forbidden_tool"
                )
                assert forbidden["example_span_ids"] == ["span-bad"]
                assert forbidden["evidence"]["first_divergence"]["span_id"] == "span-bad"
            executions = session.query(CaseExecution).filter_by(tenant_id=tenant_id).all()
            assert all(row.tool_calls[0]["span_id"] == "span-bad" for row in executions)
            assert all(row.tool_calls[0]["name"] == "delete" for row in executions)
            assert all(row.identifiers_withheld is False for row in executions)
    finally:
        _cleanup(engine, tenant_id)


def test_fixture_recovery_uses_refs_without_second_adapter_or_gateway_call(engine, monkeypatch):
    tenant_id = f"fixture-model-recovery-{uuid4().hex}"
    request = _seed(engine, tenant_id, [_model_case()], _model_outputs("case-1"))
    run_id = _create(engine, tenant_id, request)
    _add_calibration(engine, tenant_id)
    adapter_calls = []
    real_produce = service._produce_output

    def produce(*args, **kwargs):
        adapter_calls.append(1)
        return real_produce(*args, **kwargs)

    monkeypatch.setattr(service, "_produce_output", produce)
    gateway_calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        gateway_calls.append(request)
        return _successful_handler(request)

    _mock_gateway(monkeypatch, handler)
    real_grade_model_pairs = service._grade_model_pairs

    def interrupt_model_phase(*args, **kwargs):
        raise _Interrupt()

    monkeypatch.setattr(service, "_grade_model_pairs", interrupt_model_phase)
    monkeypatch.setattr(
        service,
        "get_engine",
        lambda: (_ for _ in ()).throw(AssertionError("explicit engine was not used")),
    )
    try:
        with pytest.raises(_Interrupt):
            execute_run(tenant_id, run_id, engine=engine)
        assert len(adapter_calls) == 2
        monkeypatch.setattr(service, "_grade_model_pairs", real_grade_model_pairs)
        assert service.resume_incomplete_runs(engine=engine) == [run_id]
        assert len(adapter_calls) == 2
        assert not gateway_calls
        with Session(engine) as session:
            assert session.query(CaseExecution).filter_by(tenant_id=tenant_id).count() == 2
            assert session.query(Score).filter_by(tenant_id=tenant_id).count() == 4
            assert session.query(Decision).filter_by(tenant_id=tenant_id).count() == 1
            assert {
                score.evidence["reason"] for score in _model_scores(session, tenant_id)
            } == {"calibration_evidence_required"}
            assert get_evaluation_detail(session, tenant_id, run_id)["decision"] == "needs_review"
        assert service.resume_incomplete_runs(engine=engine) == []
        assert len(adapter_calls) == 2
        assert not gateway_calls
    finally:
        _cleanup(engine, tenant_id)


def test_high_agreement_historical_calibration_disables_normal_model_gateway(
    engine, monkeypatch
) -> None:
    tenant_id = f"calibration-high-disabled-{uuid4().hex}"
    request = _seed(
        engine,
        tenant_id,
        [_model_case()],
        _model_outputs("case-1"),
    )
    run_id = _create(engine, tenant_id, request)
    _add_calibration(engine, tenant_id, 0.99)
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return _successful_handler(request)

    _mock_gateway(monkeypatch, handler)
    try:
        result = execute_run(tenant_id, run_id, engine=engine)

        assert result["decision"] == "needs_review"
        assert result["model_needs_review"] == {"baseline": 1, "candidate": 1}
        assert not calls
        rule = next(
            rule for rule in result["failed_rules"] if rule["rule"] == "grader_calibration"
        )
        assert rule["observed"] == 0.99
        with Session(engine) as session:
            scores = session.query(Score).filter_by(tenant_id=tenant_id).all()
            deterministic = [
                score for score in scores if score.check_kind == "deterministic"
            ]
            model = [score for score in scores if score.check_kind == "model"]
            assert len(deterministic) == 2
            assert len(model) == 2
            assert all(score.value == 0.0 for score in model)
            assert all(score.evidence["status"] == "needs_review" for score in model)
            assert all(score.evidence["attempted"] is False for score in model)
            assert {
                score.evidence["reason"] for score in model
            } == {"calibration_evidence_required"}
            assert all("grader_call_id" not in score.evidence for score in model)
            detail = get_evaluation_detail(session, tenant_id, run_id)
            assert detail["cases"][0]["outcome"] == "needs_review"
            assert "baseline answer" not in repr(detail)
            assert "candidate answer" not in repr(detail)
    finally:
        _cleanup(engine, tenant_id)
