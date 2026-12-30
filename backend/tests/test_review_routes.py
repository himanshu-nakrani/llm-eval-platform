from __future__ import annotations

import json
import os
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import func, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.auth import authenticate_api_key
from app.config import Settings, get_settings
from app.database import create_db_engine, get_db
from app.errors import install_correlation_id_middleware, install_error_handlers
from app.models import (
    Base,
    CaseVersion,
    Dataset,
    DatasetRevision,
    Decision,
    EvalRun,
    Review,
    Score,
)
from app.review_routes import ReviewCreateRequest, router
from app.review_service import (
    latest_candidate_adjudications,
    summarize_deterministic_evidence,
)

RAW_INPUT = "raw-customer-input-must-not-leak"
RAW_EXPECTED = "raw-expected-output-must-not-leak"
RAW_EVIDENCE = "raw-grader-evidence-must-not-leak"
REVIEWER_HEADERS = {"X-API-Key": "test-reviewer-key"}
OTHER_TENANT_HEADERS = {"X-API-Key": "other-tenant-key"}


def _clean_database(engine: Engine) -> None:
    tables = ", ".join(f'"{table.name}"' for table in Base.metadata.sorted_tables)
    with engine.begin() as connection:
        connection.execute(text(f"TRUNCATE TABLE {tables} CASCADE"))


@pytest.fixture
def review_engine(settings: Settings) -> Iterator[Engine]:
    database_url = os.environ.get("LLM_EVAL_TEST_DATABASE_URL", settings.database_url)
    engine = create_db_engine(settings.model_copy(update={"database_url": database_url}))
    try:
        with engine.connect():
            pass
    except SQLAlchemyError:
        engine.dispose()
        pytest.skip("PostgreSQL test database is unavailable")

    Base.metadata.create_all(engine)
    _clean_database(engine)
    yield engine
    _clean_database(engine)
    engine.dispose()


@pytest.fixture
def db_session(review_engine: Engine) -> Iterator[Session]:
    with Session(review_engine, expire_on_commit=False) as session:
        yield session


@pytest.fixture
def review_client(review_engine: Engine, settings: Settings) -> Iterator[TestClient]:
    application = FastAPI()
    install_error_handlers(application)
    install_correlation_id_middleware(application)
    application.include_router(router)

    def override_get_db() -> Iterator[Session]:
        yield from _request_session(review_engine)

    application.dependency_overrides[get_db] = override_get_db
    application.dependency_overrides[get_settings] = lambda: settings
    with TestClient(application, raise_server_exceptions=False) as client:
        yield client


def _request_session(engine: Engine) -> Iterator[Session]:
    with Session(engine, expire_on_commit=False) as session:
        yield session


def _seed_run(
    session: Session,
    *,
    tenant_id: str = "tenant-a",
    run_id: str = "run-1",
    case_id: str = "case-1",
    category: str = "access",
    with_score: bool = True,
) -> None:
    dataset_id = f"dataset-{run_id}"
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
            manifest_hash=f"manifest-{run_id}",
            created_by="test",
            case_count=1,
        )
    )
    session.flush()
    session.add(
        CaseVersion(
            tenant_id=tenant_id,
            id=case_id,
            revision=1,
            dataset_id=dataset_id,
            dataset_revision=1,
            category=category,
            input={"value": RAW_INPUT},
            expected={"value": RAW_EXPECTED},
            permitted_refs=["doc-1"],
            redaction_state="redacted",
            payload_approved=True,
            mandatory=False,
            created_by="test",
        )
    )
    session.add(
        EvalRun(
            tenant_id=tenant_id,
            id=run_id,
            dataset_id=dataset_id,
            dataset_revision=1,
            baseline={"model": "baseline"},
            candidate={"model": "candidate"},
            rubric_revision=1,
            grader_revision="grader-1",
            gate_policy_revision=1,
            gate_policy={},
            app_revision="app-1",
            state="complete",
            expected_cases=1,
            completed_cases=1,
            non_replayable=False,
            created_by="test",
        )
    )
    session.flush()
    if with_score:
        session.add(
            Score(
                tenant_id=tenant_id,
                run_id=run_id,
                case_id=case_id,
                case_revision=1,
                arm="candidate",
                attempt=1,
                check_kind="deterministic",
                grader_revision="grader-1",
                value=0.0,
                evidence={"failed_rules": ["output_schema"]},
            )
        )
    session.add(
        Decision(
            tenant_id=tenant_id,
            run_id=run_id,
            policy_revision=1,
            decision="needs_review",
            failed_rules=[],
            example_case_ids=[],
            completed=1,
            expected=1,
            created_by="system:eval-runner",
            initiated_by="test",
        )
    )
    session.commit()


def _add_review(
    session: Session,
    *,
    review_id: str,
    created_at: datetime,
    tenant_id: str = "tenant-a",
    run_id: str = "run-1",
    case_id: str = "case-1",
    value: str = "pass",
) -> None:
    session.add(
        Review(
            tenant_id=tenant_id,
            id=review_id,
            run_id=run_id,
            case_id=case_id,
            reviewer_id="reviewer_server",
            reason="Reviewer dispute",
            adjudicated_value=value,
            created_at=created_at,
        )
    )
    session.commit()


def _automated_row_snapshot(session: Session, tenant_id: str = "tenant-a") -> dict[str, list[str]]:
    parameters = {"tenant_id": tenant_id, "run_id": "run-1"}
    return {
        "scores": list(
            session.scalars(
                text(
                    "SELECT score::text FROM score "
                    "WHERE tenant_id = :tenant_id AND run_id = :run_id "
                    "ORDER BY case_id, arm, attempt, check_kind"
                ),
                parameters,
            ).all()
        ),
        "run": list(
            session.scalars(
                text(
                    "SELECT eval_run::text FROM eval_run "
                    "WHERE tenant_id = :tenant_id AND id = :run_id"
                ),
                parameters,
            ).all()
        ),
        "decision": list(
            session.scalars(
                text(
                    "SELECT decision::text FROM decision "
                    "WHERE tenant_id = :tenant_id AND run_id = :run_id"
                ),
                parameters,
            ).all()
        ),
    }


def _post_review(
    client: TestClient,
    payload: dict[str, Any],
    *,
    case_id: str = "case-1",
    key: str = "review-key-1",
    headers: dict[str, str] = REVIEWER_HEADERS,
) -> Any:
    return client.post(
        f"/v1/cases/{case_id}/reviews",
        json=payload,
        headers={**headers, "Idempotency-Key": key},
    )


def test_review_request_rejects_blank_reasons_and_client_identity_fields() -> None:
    valid = {"run_id": "run-1", "adjudicated_value": "pass", "reason": "Valid reason"}
    for change in (
        {"reason": "   "},
        {"reason": "x" * 2001},
        {"reviewer_id": "client-controlled"},
        {"tenant_id": "tenant-b"},
        {"adjudicated_value": "needs_review"},
    ):
        with pytest.raises(ValidationError):
            ReviewCreateRequest.model_validate({**valid, **change})

    parsed = ReviewCreateRequest.model_validate({**valid, "reason": "  Trimmed  "})
    assert parsed.reason == "Trimmed"


def test_evidence_summary_is_an_allowlist_not_a_payload_projection() -> None:
    summary = summarize_deterministic_evidence(
        {
            "failed_rules": [
                {"rule": "forbidden_citation", "observed": RAW_EVIDENCE}
            ],
            "passed_rules": ["output_schema"],
            "checks": [
                {"name": "output_schema", "passed": True},
                {"name": "forbidden_citation", "passed": False, "output": RAW_EVIDENCE},
            ],
            "threshold": 0,
            "observed": 1,
            "denominator": 1,
            "input": RAW_INPUT,
            "output": RAW_EVIDENCE,
            "summary": RAW_EVIDENCE,
        }
    )

    assert summary == {
        "failed_rules": ["forbidden_citation"],
        "passed_rules": ["output_schema"],
        "threshold": 0,
        "observed": 1,
        "denominator": 1,
        "check_counts": {"total": 2, "failed": 1},
    }
    encoded = json.dumps(summary)
    assert RAW_INPUT not in encoded
    assert RAW_EVIDENCE not in encoded


def test_review_append_preserves_scores_run_and_decision_byte_for_byte(
    review_client: TestClient, db_session: Session, settings: Settings
) -> None:
    _seed_run(db_session)
    before = _automated_row_snapshot(db_session)

    response = _post_review(
        review_client,
        {"run_id": "run-1", "adjudicated_value": "pass", "reason": "  Terse but correct.  "},
    )

    assert response.status_code == 201
    body = response.json()
    assert set(body) == {
        "id",
        "run_id",
        "case_id",
        "reviewer_id",
        "reason",
        "adjudicated_value",
        "created_at",
        "scope",
    }
    identity = authenticate_api_key("test-reviewer-key", settings)
    assert identity is not None
    assert body["reviewer_id"] == identity.reviewer_id
    assert body["reason"] == "Terse but correct."
    assert body["scope"] == "candidate"
    assert body["created_at"].endswith("Z")
    assert datetime.fromisoformat(body["created_at"].replace("Z", "+00:00")).tzinfo is not None
    assert _automated_row_snapshot(db_session) == before


def test_review_requires_role_key_valid_reason_and_no_client_identity(
    review_client: TestClient, db_session: Session
) -> None:
    _seed_run(db_session)
    valid = {"run_id": "run-1", "adjudicated_value": "pass", "reason": "Valid reason"}

    missing_key = review_client.post(
        "/v1/cases/case-1/reviews", json=valid, headers=REVIEWER_HEADERS
    )
    assert missing_key.status_code == 400
    assert missing_key.json()["error"]["code"] == "missing_idempotency_key"

    forbidden = _post_review(
        review_client, valid, headers={"X-API-Key": "test-reader-key"}
    )
    assert forbidden.status_code == 403

    for change in (
        {"reason": " \n\t "},
        {"reason": "x" * 2001},
        {"reviewer_id": "client-controlled"},
        {"tenant_id": "tenant-b"},
    ):
        response = _post_review(review_client, {**valid, **change})
        assert response.status_code == 422
        assert response.json()["error"]["message"] == "Request validation failed"
        assert "client-controlled" not in response.text
        assert "tenant-b" not in response.text

    assert db_session.scalar(select(func.count()).select_from(Review)) == 0


def test_review_idempotency_replays_exact_result_and_conflicts_on_any_body_change(
    review_client: TestClient, db_session: Session
) -> None:
    _seed_run(db_session)
    payload = {"run_id": "run-1", "adjudicated_value": "pass", "reason": "Original reason"}

    first = _post_review(review_client, payload)
    replay = _post_review(review_client, payload)
    conflict = _post_review(review_client, {**payload, "reason": "Original reason "})

    assert first.status_code == 201
    assert replay.status_code == first.status_code
    assert replay.json() == first.json()
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "idempotency_conflict"
    assert db_session.scalar(select(func.count()).select_from(Review)) == 1


def test_multiple_reviews_are_append_only_and_latest_derives_candidate_outcome(
    review_client: TestClient, db_session: Session
) -> None:
    _seed_run(db_session)
    before = _automated_row_snapshot(db_session)
    first = _post_review(
        review_client,
        {"run_id": "run-1", "adjudicated_value": "pass", "reason": "First decision"},
        key="review-key-first",
    )
    second = _post_review(
        review_client,
        {"run_id": "run-1", "adjudicated_value": "fail", "reason": "Second decision"},
        key="review-key-second",
    )

    assert first.status_code == second.status_code == 201
    assert first.json()["id"] != second.json()["id"]
    assert db_session.scalar(select(func.count()).select_from(Review)) == 2
    assert _automated_row_snapshot(db_session) == before

    history = review_client.get(
        "/v1/cases/case-1/reviews", headers=REVIEWER_HEADERS
    )
    assert history.status_code == 200
    assert [item["id"] for item in history.json()["reviews"]] == [
        second.json()["id"],
        first.json()["id"],
    ]

    latest = latest_candidate_adjudications(db_session, "tenant-a", "run-1")
    assert latest["case-1"].id == second.json()["id"]
    assert latest["case-1"].adjudicated_value == "fail"
    automated_value = db_session.scalar(
        select(Score.value).where(
            Score.tenant_id == "tenant-a",
            Score.run_id == "run-1",
            Score.case_id == "case-1",
            Score.arm == "candidate",
            Score.check_kind == "deterministic",
        )
    )
    assert automated_value == 0.0


def test_latest_derivation_uses_created_at_then_id_and_tenant_scope(
    db_session: Session,
) -> None:
    _seed_run(db_session)
    _seed_run(db_session, tenant_id="tenant-b", run_id="run-1", case_id="case-1")
    earlier = datetime(2026, 1, 1, tzinfo=timezone.utc)
    tied = earlier + timedelta(minutes=1)
    _add_review(db_session, review_id="review-z", created_at=earlier, value="pass")
    _add_review(db_session, review_id="review-a", created_at=tied, value="pass")
    _add_review(db_session, review_id="review-b", created_at=tied, value="fail")
    _add_review(
        db_session,
        review_id="review-other-tenant",
        created_at=tied + timedelta(minutes=1),
        tenant_id="tenant-b",
        value="pass",
    )

    latest = latest_candidate_adjudications(db_session, "tenant-a", "run-1")

    assert latest["case-1"].id == "review-b"
    assert latest["case-1"].adjudicated_value == "fail"


def test_queue_filters_summarizes_latest_deterministic_score_without_payload_leakage(
    review_client: TestClient, db_session: Session
) -> None:
    _seed_run(db_session, category="access")
    db_session.add_all(
        [
            Score(
                tenant_id="tenant-a",
                run_id="run-1",
                case_id="case-1",
                case_revision=1,
                arm="candidate",
                attempt=2,
                check_kind="deterministic",
                grader_revision="grader-1",
                value=1.0,
                evidence={
                    "failed_rules": [
                        {"rule": "forbidden_citation", "observed": RAW_EVIDENCE}
                    ],
                    "passed_rules": ["output_schema"],
                    "checks": [
                        {"name": "output_schema", "passed": True},
                        {"name": "forbidden_citation", "passed": False},
                    ],
                    "input": RAW_INPUT,
                    "output": RAW_EVIDENCE,
                },
                created_at=datetime(2026, 1, 2, tzinfo=timezone.utc),
            ),
            Score(
                tenant_id="tenant-a",
                run_id="run-1",
                case_id="case-1",
                case_revision=1,
                arm="candidate",
                attempt=2,
                check_kind="model",
                grader_revision="grader-1",
                value=0.0,
                evidence={"output": RAW_EVIDENCE},
            ),
            Score(
                tenant_id="tenant-a",
                run_id="run-1",
                case_id="case-1",
                case_revision=1,
                arm="baseline",
                attempt=2,
                check_kind="deterministic",
                grader_revision="grader-1",
                value=0.0,
                evidence={"output": RAW_EVIDENCE},
            ),
        ]
    )
    db_session.commit()
    _add_review(
        db_session,
        review_id="review-old",
        created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    _add_review(
        db_session,
        review_id="review-new",
        created_at=datetime(2026, 1, 2, tzinfo=timezone.utc),
        value="fail",
    )

    response = review_client.get(
        "/v1/reviews?run_id=run-1&case_id=case-1", headers=REVIEWER_HEADERS
    )

    assert response.status_code == 200
    reviews = response.json()["reviews"]
    assert [item["id"] for item in reviews] == ["review-new", "review-old"]
    assert all(item["scope"] == "candidate" for item in reviews)
    assert all(item["case_category"] == "access" for item in reviews)
    assert reviews[0]["automated_score"] == {
        "value": 1.0,
        "case_revision": 1,
        "attempt": 2,
        "evidence_summary": {
            "failed_rules": ["forbidden_citation"],
            "passed_rules": ["output_schema"],
            "check_counts": {"total": 2, "failed": 1},
        },
    }
    for sensitive in (RAW_INPUT, RAW_EXPECTED, RAW_EVIDENCE):
        assert sensitive not in response.text
    assert "input" not in reviews[0]
    assert "expected" not in reviews[0]
    assert "evidence" not in reviews[0]["automated_score"]


def test_cross_tenant_ids_and_filter_values_return_404(
    review_client: TestClient, db_session: Session
) -> None:
    _seed_run(db_session, tenant_id="tenant-a", run_id="run-a", case_id="case-a")
    _seed_run(db_session, tenant_id="tenant-b", run_id="run-b", case_id="case-b")
    payload = {"run_id": "run-a", "adjudicated_value": "fail", "reason": "Dispute"}

    cross_tenant_run = _post_review(
        review_client, payload, case_id="case-a", headers=OTHER_TENANT_HEADERS
    )
    cross_tenant_case = _post_review(
        review_client,
        {**payload, "run_id": "run-b"},
        case_id="case-a",
        headers=OTHER_TENANT_HEADERS,
    )
    filtered_run = review_client.get(
        "/v1/reviews?run_id=run-a", headers=OTHER_TENANT_HEADERS
    )
    filtered_case = review_client.get(
        "/v1/reviews?case_id=case-a", headers=OTHER_TENANT_HEADERS
    )
    history = review_client.get(
        "/v1/cases/case-a/reviews", headers=OTHER_TENANT_HEADERS
    )

    for response in (cross_tenant_run, cross_tenant_case, filtered_run, filtered_case, history):
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "not_found"
    assert db_session.scalar(select(func.count()).select_from(Review)) == 0


def test_case_must_belong_to_the_runs_pinned_dataset_revision(
    review_client: TestClient, db_session: Session
) -> None:
    _seed_run(db_session)
    db_session.add(
        DatasetRevision(
            tenant_id="tenant-a",
            dataset_id="dataset-run-1",
            revision=2,
            manifest_hash="manifest-2",
            created_by="test",
            case_count=1,
        )
    )
    db_session.flush()
    db_session.add(
        CaseVersion(
            tenant_id="tenant-a",
            id="case-from-revision-2",
            revision=1,
            dataset_id="dataset-run-1",
            dataset_revision=2,
            category="access",
            input={"value": RAW_INPUT},
            expected={"value": RAW_EXPECTED},
            permitted_refs=[],
            redaction_state="redacted",
            payload_approved=True,
            mandatory=False,
            created_by="test",
        )
    )
    db_session.commit()

    response = _post_review(
        review_client,
        {"run_id": "run-1", "adjudicated_value": "pass", "reason": "Wrong version"},
        case_id="case-from-revision-2",
    )

    assert response.status_code == 404
    assert db_session.scalar(select(func.count()).select_from(Review)) == 0
