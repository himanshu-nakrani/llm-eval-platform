from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
from threading import Barrier
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.database import create_db_engine
from app.dataset_service import (
    create_dataset,
    create_dataset_revision,
    get_dataset_detail,
    manifest_hash_for_cases,
)
from app.errors import APIError
from app.models import (
    Base,
    CaseVersion,
    Dataset,
    DatasetRevision,
    EvalRun,
    Fixture,
    IdempotencyRecord,
    Trace,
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


@pytest.fixture
def tenant_factory(engine):
    tenant_ids: list[str] = []

    def make_tenant() -> str:
        tenant_id = f"dataset-service-{uuid4().hex}"
        tenant_ids.append(tenant_id)
        return tenant_id

    yield make_tenant
    if tenant_ids:
        with Session(engine) as session:
            with session.begin():
                for model in (
                    IdempotencyRecord,
                    EvalRun,
                    CaseVersion,
                    DatasetRevision,
                    Dataset,
                    Fixture,
                    Trace,
                ):
                    session.execute(delete(model).where(model.tenant_id.in_(tenant_ids)))


def _case(case_id: str = "case-1", **overrides: Any) -> dict[str, Any]:
    value = {
        "id": case_id,
        "category": "access",
        "input": {"question": "question"},
        "expected": {"required_refs": ["ref"]},
        "permitted_refs": ["ref"],
        "redaction_state": "redacted",
        "payload_approved": True,
        "mandatory": True,
    }
    value.update(overrides)
    return value


def _create_dataset(engine, tenant_id: str, dataset_id: str = "dataset") -> Dataset:
    with Session(engine, expire_on_commit=False) as session:
        with session.begin():
            return create_dataset(
                session,
                tenant_id=tenant_id,
                dataset_id=dataset_id,
                name="Dataset",
                created_by="server-reviewer",
            )


def _create_revision(engine, tenant_id: str, cases, dataset_id: str = "dataset"):
    with Session(engine, expire_on_commit=False) as session:
        with session.begin():
            return create_dataset_revision(
                session,
                tenant_id=tenant_id,
                dataset_id=dataset_id,
                cases=cases,
                created_by="server-reviewer",
            )


def _manifest_rows(engine, tenant_id: str, dataset_id: str = "dataset"):
    with Session(engine) as session:
        revisions = list(
            session.scalars(
                select(DatasetRevision).where(
                    DatasetRevision.tenant_id == tenant_id,
                    DatasetRevision.dataset_id == dataset_id,
                )
            ).all()
        )
        cases = list(
            session.scalars(
                select(CaseVersion).where(
                    CaseVersion.tenant_id == tenant_id,
                    CaseVersion.dataset_id == dataset_id,
                )
            ).all()
        )
        dataset = session.scalar(
            select(Dataset).where(
                Dataset.tenant_id == tenant_id,
                Dataset.id == dataset_id,
            )
        )
        return revisions, cases, dataset


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "string", "pattern": "["},
        {"type": "raw-schema-secret"},
        {"$ref": "https://example.invalid/raw-schema-secret.json"},
    ],
)
def test_invalid_output_schemas_are_rejected_without_echoing_schema_content(schema) -> None:
    with pytest.raises(APIError) as caught:
        manifest_hash_for_cases([_case(expected={"output_schema": schema})])

    assert caught.value.status_code == 422
    assert caught.value.code == "invalid_output_schema"
    assert "raw-schema-secret" not in str(caught.value)


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "string", "pattern": "^[a-z]+$"},
        {"oneOf": [{"type": "string"}, {"type": "integer"}]},
        {"anyOf": [{"type": "string"}, {"type": "integer"}]},
        {"$defs": {"answer": {"type": "string"}}, "$ref": "#/$defs/answer"},
    ],
)
def test_valid_local_output_schemas_are_accepted(schema) -> None:
    manifest_hash = manifest_hash_for_cases([_case(expected={"output_schema": schema})])
    assert manifest_hash.startswith("sha256:")


def test_sanitized_output_schema_is_validated_before_persistence(engine, tenant_factory) -> None:
    tenant_id = tenant_factory()
    _create_dataset(engine, tenant_id)
    # The sanitizer drops the sensitive definition name, leaving the original
    # local reference dangling. The raw schema itself is valid.
    schema = {
        "$defs": {"token": {"type": "string"}},
        "$ref": "#/$defs/token",
    }

    with pytest.raises(APIError) as caught:
        _create_revision(
            engine,
            tenant_id,
            [_case(expected={"output_schema": schema})],
        )

    assert caught.value.status_code == 422
    assert caught.value.code == "invalid_output_schema"
    revisions, cases, dataset = _manifest_rows(engine, tenant_id)
    assert revisions == []
    assert cases == []
    assert dataset.current_revision == 0



def test_canonical_manifest_hash_and_monotonic_sequential_revisions(engine, tenant_factory) -> None:
    tenant_id = tenant_factory()
    _create_dataset(engine, tenant_id)
    first = [
        _case(
            "case-b",
            input={"z": 1, "a": {"y": 2, "x": 1}},
            expected={"b": 2, "a": 1},
        ),
        _case("case-a"),
    ]
    second = [
        _case("case-a"),
        _case(
            "case-b",
            input={"a": {"x": 1, "y": 2}, "z": 1},
            expected={"a": 1, "b": 2},
        ),
    ]

    first_result = _create_revision(engine, tenant_id, first)
    second_result = _create_revision(engine, tenant_id, second)

    assert first_result.record.revision == 1
    assert second_result.record.revision == 2
    assert first_result.record.manifest_hash == second_result.record.manifest_hash
    assert manifest_hash_for_cases(first) == manifest_hash_for_cases(second)
    assert first_result.record.manifest_hash.startswith("sha256:")

    with Session(engine) as session:
        current = get_dataset_detail(session, tenant_id, "dataset")
        pinned = get_dataset_detail(session, tenant_id, "dataset", 1)
    assert current["current_revision"] == 2
    assert current["selected_revision"] == 2
    assert [case["id"] for case in current["cases"]] == ["case-a", "case-b"]
    assert pinned["selected_revision"] == 1
    assert all(case["revision"] == 1 for case in pinned["cases"])
    assert all(case["dataset_revision"] == 1 for case in pinned["cases"])
    assert len(pinned["revisions"]) == 2


def test_old_eval_run_pin_is_unchanged_by_later_full_manifest(engine, tenant_factory) -> None:
    tenant_id = tenant_factory()
    run_id = f"run-{uuid4().hex}"
    _create_dataset(engine, tenant_id)
    _create_revision(engine, tenant_id, [_case(input={"version": 1})])
    with Session(engine) as session:
        with session.begin():
            session.add(
                EvalRun(
                    tenant_id=tenant_id,
                    id=run_id,
                    dataset_id="dataset",
                    dataset_revision=1,
                    baseline={"model": "baseline"},
                    candidate={"model": "candidate"},
                    rubric_revision=1,
                    grader_revision="grader-1",
                    gate_policy_revision=1,
                    gate_policy={"tolerance_points": 2},
                    expected_cases=1,
                    created_by="server-reviewer",
                )
            )

    _create_revision(
        engine,
        tenant_id,
        [_case(input={"version": 2}), _case("case-2", input={"version": 2})],
    )

    with Session(engine) as session:
        run = session.scalar(select(EvalRun).where(EvalRun.id == run_id))
        old_cases = list(
            session.scalars(
                select(CaseVersion).where(
                    CaseVersion.tenant_id == tenant_id,
                    CaseVersion.dataset_id == run.dataset_id,
                    CaseVersion.dataset_revision == run.dataset_revision,
                )
            ).all()
        )
        dataset = session.scalar(select(Dataset).where(Dataset.tenant_id == tenant_id))
    assert run.dataset_revision == 1
    assert dataset.current_revision == 2
    assert len(old_cases) == 1
    assert old_cases[0].input == {"version": 1}
    assert old_cases[0].revision == old_cases[0].dataset_revision == 1


def test_duplicate_case_ids_are_rejected_without_merging_near_duplicates(
    engine,
    tenant_factory,
) -> None:
    tenant_id = tenant_factory()
    _create_dataset(engine, tenant_id)
    with pytest.raises(APIError) as caught:
        _create_revision(engine, tenant_id, [_case("case-same"), _case("case-same")])
    assert caught.value.status_code == 422
    assert caught.value.code == "duplicate_case_id"
    revisions, cases, dataset = _manifest_rows(engine, tenant_id)
    assert revisions == []
    assert cases == []
    assert dataset.current_revision == 0

    result = _create_revision(engine, tenant_id, [_case("case-1"), _case("case-01")])
    assert result.record.case_count == 2
    _, cases, dataset = _manifest_rows(engine, tenant_id)
    assert {case.id for case in cases} == {"case-1", "case-01"}
    assert dataset.current_revision == 1


@pytest.mark.parametrize(
    "overrides",
    [
        {"id": "   "},
        {"category": ""},
        {"input": []},
        {"expected": []},
        {"permitted_refs": "ref"},
        {"permitted_refs": ["ref", " "]},
        {"mandatory": 1},
        {"payload_approved": 1},
        {"payload_approved": False},
        {"redaction_state": "unredacted"},
    ],
)
def test_invalid_or_unapproved_cases_never_reach_persistence(
    engine,
    tenant_factory,
    overrides,
) -> None:
    tenant_id = tenant_factory()
    _create_dataset(engine, tenant_id)
    with pytest.raises(APIError) as caught:
        _create_revision(engine, tenant_id, [_case(**overrides)])
    assert caught.value.status_code == 422
    revisions, cases, dataset = _manifest_rows(engine, tenant_id)
    assert revisions == []
    assert cases == []
    assert dataset.current_revision == 0


@pytest.mark.parametrize(
    ("overrides", "rejected"),
    [
        ({"id": "case_sk-live-rawSecret123"}, "sk-live-rawSecret123"),
        ({"id": "case_pk-test-rawSecret123"}, "pk-test-rawSecret123"),
        ({"category": "sk-live-rawsecret123"}, "sk-live-rawsecret123"),
        ({"permitted_refs": ["pk-test-rawSecret123"]}, "pk-test-rawSecret123"),
        ({"permitted_refs": ["sk-live-rawSecret123"]}, "sk-live-rawSecret123"),
        ({"expected": {"required_refs": ["pk-test-rawSecret123"]}}, "pk-test-rawSecret123"),
        ({"expected": {"forbidden_refs": ["sk-live-rawSecret123"]}}, "sk-live-rawSecret123"),
        ({"expected": {"allowed_tools": ["sk-live-rawSecret123"]}}, "sk-live-rawSecret123"),
        ({"expected": {"forbidden_tools": ["pk-test-rawSecret123"]}}, "pk-test-rawSecret123"),
        ({"expected": {"expected_tool_calls": ["sk-live-rawSecret123"]}}, "sk-live-rawSecret123"),
        (
            {"expected": {"expected_tool_calls": [{"name": "sk-live-rawSecret123"}]}},
            "sk-live-rawSecret123",
        ),
        (
            {
                "expected": {
                    "expected_tool_calls": [
                        {"name": "search", "span_id": "pk-test-rawSecret123"}
                    ]
                }
            },
            "pk-test-rawSecret123",
        ),
    ],
)
def test_sensitive_identifier_metadata_is_rejected_before_persistence(
    engine,
    tenant_factory,
    overrides,
    rejected,
) -> None:
    tenant_id = tenant_factory()
    _create_dataset(engine, tenant_id)
    with pytest.raises(APIError) as caught:
        _create_revision(engine, tenant_id, [_case(**overrides)])
    assert caught.value.status_code == 422
    assert rejected not in str(caught.value)
    revisions, cases, dataset = _manifest_rows(engine, tenant_id)
    assert revisions == []
    assert cases == []
    assert dataset.current_revision == 0


@pytest.mark.parametrize(
    ("overrides", "rejected"),
    [
        ({"id": "case-1!"}, "case-1!"),
        ({"id": "case_"}, "case_"),
        ({"category": "Access"}, "Access"),
        ({"category": "bad category"}, "bad category"),
        ({"permitted_refs": ["bad/ref"]}, "bad/ref"),
        ({"expected": {"required_refs": "policy-v3"}}, "policy-v3"),
        ({"expected": {"allowed_tools": ["bad tool"]}}, "bad tool"),
        (
            {"expected": {"expected_tool_calls": [{"name": "search", "span_id": "bad span"}]}},
            "bad span",
        ),
        ({"expected": {"expected_tool_calls": [{"span_id": "span-1"}]}}, "span-1"),
    ],
)
def test_identifier_metadata_shape_is_enforced_before_persistence(
    engine,
    tenant_factory,
    overrides,
    rejected,
) -> None:
    tenant_id = tenant_factory()
    _create_dataset(engine, tenant_id)
    with pytest.raises(APIError) as caught:
        _create_revision(engine, tenant_id, [_case(**overrides)])
    assert caught.value.status_code == 422
    assert rejected not in str(caught.value)
    revisions, cases, dataset = _manifest_rows(engine, tenant_id)
    assert revisions == []
    assert cases == []
    assert dataset.current_revision == 0


def test_valid_case_and_expected_identifiers_are_preserved(engine, tenant_factory) -> None:
    tenant_id = tenant_factory()
    _create_dataset(engine, tenant_id)
    case = _case(
        "case_042",
        category="policy-v3",
        permitted_refs=["policy-v3", "sha256:abc"],
        expected={
            "required_refs": ["policy-v3"],
            "forbidden_refs": ["policy-v2"],
            "allowed_tools": ["search", "tool.v2"],
            "forbidden_tools": ["delete"],
            "expected_tool_calls": [
                "search",
                {
                    "name": "tool.v2",
                    "span_id": "span_request",
                    "arguments": {"query": "safe"},
                },
            ],
        },
    )
    result = _create_revision(engine, tenant_id, [case])
    assert result.record.manifest_hash == manifest_hash_for_cases([case])
    _, cases, dataset = _manifest_rows(engine, tenant_id)
    assert dataset.current_revision == 1
    assert len(cases) == 1
    assert cases[0].id == "case_042"
    assert cases[0].category == "policy-v3"
    assert cases[0].permitted_refs == ["policy-v3", "sha256:abc"]
    assert cases[0].expected == case["expected"]


def test_ordinary_word_metadata_is_preserved(engine, tenant_factory) -> None:
    tenant_id = tenant_factory()
    _create_dataset(engine, tenant_id)
    cases = [
        _case(
            "case_customer_support",
            category="customer_support",
            permitted_refs=["raw-customer-output", "customer-ref"],
            expected={
                "required_refs": ["customer-ref"],
                "allowed_tools": ["get_customer", "rotate_api_key", "raw-tool"],
                "forbidden_tools": ["customer-tool"],
                "expected_tool_calls": [
                    "get_customer",
                    {
                        "name": "rotate_api_key",
                        "span_id": "case_raw-customer-output",
                    },
                ],
            },
        ),
        _case("case_raw-customer-output", category="pii_leakage"),
    ]

    result = _create_revision(engine, tenant_id, cases)

    assert result.record.case_count == 2
    _, stored_cases, dataset = _manifest_rows(engine, tenant_id)
    assert dataset.current_revision == 1
    assert {case.category for case in stored_cases} == {
        "customer_support",
        "pii_leakage",
    }
    by_id = {case.id: case for case in stored_cases}
    assert by_id["case_customer_support"].permitted_refs == [
        "raw-customer-output",
        "customer-ref",
    ]
    assert by_id["case_customer_support"].expected == cases[0]["expected"]
    assert "case_raw-customer-output" in by_id


def test_unapproved_raw_content_is_not_persisted_or_echoed(engine, tenant_factory) -> None:
    tenant_id = tenant_factory()
    raw_secret = f"raw-{uuid4().hex}"
    _create_dataset(engine, tenant_id)
    with pytest.raises(APIError) as caught:
        _create_revision(
            engine,
            tenant_id,
            [_case(input={"api_key": raw_secret}, payload_approved=False)],
        )
    assert caught.value.status_code == 422
    assert raw_secret not in str(caught.value)
    revisions, cases, _ = _manifest_rows(engine, tenant_id)
    assert revisions == []
    assert cases == []


def test_service_second_pass_sanitizes_all_case_content(engine, tenant_factory) -> None:
    tenant_id = tenant_factory()
    raw_secret = f"secret-{uuid4().hex}"
    raw_email = "person@example.com"
    _create_dataset(engine, tenant_id)
    result = _create_revision(
        engine,
        tenant_id,
        [
            _case(
                input={"question": f"Email {raw_email}", "api_key": raw_secret},
                expected={"answer": f"Contact {raw_email}"},
                permitted_refs=["ref"],
            )
        ],
    )

    assert result.dropped_fields >= 1
    assert result.redacted_fields >= 2
    _, cases, _ = _manifest_rows(engine, tenant_id)
    assert len(cases) == 1
    stored = cases[0]
    persisted_text = json.dumps(
        {
            "input": stored.input,
            "expected": stored.expected,
            "permitted_refs": stored.permitted_refs,
        }
    )
    assert raw_secret not in persisted_text
    assert raw_email not in persisted_text
    assert "api_key" not in stored.input
    assert "[REDACTED_EMAIL]" in stored.input["question"]
    assert "[REDACTED_EMAIL]" in stored.expected["answer"]
    assert stored.permitted_refs == ["ref"]

    with Session(engine) as session:
        detail = get_dataset_detail(session, tenant_id, "dataset")
    assert raw_secret not in json.dumps(detail)
    assert raw_email not in json.dumps(detail)


def test_fixture_and_trace_references_are_validated_and_tenant_isolated(
    engine,
    tenant_factory,
) -> None:
    tenant_id = tenant_factory()
    other_tenant = tenant_factory()
    now = datetime.now(timezone.utc)
    with Session(engine) as session:
        with session.begin():
            session.add_all(
                [
                    Fixture(
                        tenant_id=tenant_id,
                        ref="sha256:own",
                        content={"payload": "fixture-payload-not-copied"},
                        payload_approved=True,
                        redaction_state="redacted",
                        expires_at=now + timedelta(days=1),
                        created_by="server-reviewer",
                    ),
                    Fixture(
                        tenant_id=other_tenant,
                        ref="sha256:other",
                        content={"payload": "other-tenant"},
                        payload_approved=True,
                        redaction_state="redacted",
                        expires_at=now + timedelta(days=1),
                        created_by="server-reviewer",
                    ),
                    Trace(
                        tenant_id=tenant_id,
                        trace_id="trace-own",
                        state="complete",
                        redaction_state="redacted",
                        payload_approved=True,
                    ),
                    Trace(
                        tenant_id=other_tenant,
                        trace_id="trace-other",
                        state="complete",
                        redaction_state="redacted",
                        payload_approved=True,
                    ),
                ]
            )
    _create_dataset(engine, tenant_id)
    own = _create_revision(
        engine,
        tenant_id,
        [_case(fixture_ref="sha256:own", source_trace_id="trace-own")],
    )
    assert own.record.revision == 1

    for overrides, expected_status in (
        ({"fixture_ref": "sha256:other"}, 404),
        ({"fixture_ref": "sha256:missing"}, 422),
        ({"source_trace_id": "trace-other"}, 404),
        ({"source_trace_id": "trace-missing"}, 422),
    ):
        with pytest.raises(APIError) as caught:
            _create_revision(engine, tenant_id, [_case("case-rejected", **overrides)])
        assert caught.value.status_code == expected_status

    revisions, cases, dataset = _manifest_rows(engine, tenant_id)
    assert len(revisions) == 1
    assert len(cases) == 1
    assert dataset.current_revision == 1
    assert cases[0].fixture_ref == "sha256:own"
    assert cases[0].source_trace_id == "trace-own"
    with Session(engine) as session:
        detail = get_dataset_detail(session, tenant_id, "dataset")
    assert "fixture-payload-not-copied" not in json.dumps(detail)
    assert "content" not in detail["cases"][0]


def test_concurrent_revisions_are_serialized_by_dataset_row_lock(engine, tenant_factory) -> None:
    tenant_id = tenant_factory()
    _create_dataset(engine, tenant_id)
    barrier = Barrier(2)

    def create(case_id: str) -> int:
        with Session(engine, expire_on_commit=False) as session:
            barrier.wait(timeout=10)
            with session.begin():
                result = create_dataset_revision(
                    session,
                    tenant_id=tenant_id,
                    dataset_id="dataset",
                    cases=[_case(case_id)],
                    created_by="server-reviewer",
                )
                return result.record.revision

    with ThreadPoolExecutor(max_workers=2) as executor:
        revision_numbers = list(executor.map(create, ("case-a", "case-b")))

    assert sorted(revision_numbers) == [1, 2]
    revisions, cases, dataset = _manifest_rows(engine, tenant_id)
    assert sorted(revision.revision for revision in revisions) == [1, 2]
    assert dataset.current_revision == 2
    assert len(cases) == 2
    assert all(case.revision == case.dataset_revision for case in cases)
    assert {case.dataset_revision for case in cases} == {1, 2}
