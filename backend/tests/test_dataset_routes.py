from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
from typing import Any, Iterator
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.auth import authenticate_api_key
from app.config import Settings
from app.database import create_db_engine, get_db
from app.main import create_app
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


@dataclass(slots=True)
class RouteEnv:
    client: TestClient
    engine: Engine
    settings: Settings
    tenant_a: str
    tenant_b: str


@pytest.fixture
def engine(settings) -> Iterator[Engine]:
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
def route_env(engine: Engine, settings: Settings) -> Iterator[RouteEnv]:
    tenant_a = f"dataset-routes-a-{uuid4().hex}"
    tenant_b = f"dataset-routes-b-{uuid4().hex}"
    route_settings = Settings(
        _env_file=None,
        database_url=settings.database_url,
        llm_eval_api_keys={
            "dataset-route-a-key": {
                "tenant_id": tenant_a,
                "roles": ["reviewer", "reader"],
            },
            "dataset-route-b-key": {
                "tenant_id": tenant_b,
                "roles": ["reviewer", "reader"],
            },
        },
    )
    application = create_app(route_settings)

    def override_db() -> Iterator[Session]:
        with Session(engine, expire_on_commit=False) as session:
            yield session

    application.dependency_overrides[get_db] = override_db
    with TestClient(application, raise_server_exceptions=False) as client:
        yield RouteEnv(client, engine, route_settings, tenant_a, tenant_b)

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
                session.execute(
                    delete(model).where(model.tenant_id.in_([tenant_a, tenant_b]))
                )


def _headers(env: RouteEnv, idempotency_key: str, tenant: str = "a") -> dict[str, str]:
    return {
        "X-API-Key": f"dataset-route-{tenant}-key",
        "Idempotency-Key": idempotency_key,
    }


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


def _create_dataset(env: RouteEnv, dataset_id: str = "dataset", tenant: str = "a"):
    response = env.client.post(
        "/v1/datasets",
        headers=_headers(env, f"create-{dataset_id}-{tenant}-{uuid4().hex}", tenant),
        json={"id": dataset_id, "name": "Dataset"},
    )
    assert response.status_code == 201, response.text
    return response


def _create_revision(
    env: RouteEnv,
    cases,
    dataset_id: str = "dataset",
    tenant: str = "a",
    key: str | None = None,
):
    return env.client.post(
        f"/v1/datasets/{dataset_id}/revisions",
        headers=_headers(env, key or f"revision-{uuid4().hex}", tenant),
        json={"cases": cases},
    )


def test_routes_pin_selected_revision_and_isolate_tenants(route_env: RouteEnv) -> None:
    env = route_env
    created = _create_dataset(env)
    identity = authenticate_api_key("dataset-route-a-key", env.settings)
    assert identity is not None
    assert created.json()["created_by"] == identity.reviewer_id
    assert created.json()["current_revision"] == 0

    first = _create_revision(env, [_case(input={"version": 1})], key="revision-1")
    assert first.status_code == 201, first.text
    assert first.json()["dataset_id"] == "dataset"
    assert first.json()["revision"] == 1
    assert first.json()["case_count"] == 1
    assert first.json()["manifest_hash"].startswith("sha256:")
    assert first.json()["created_by"] == identity.reviewer_id
    assert "dropped_fields" in first.json()
    assert "redacted_fields" in first.json()

    second = _create_revision(
        env,
        [_case(input={"version": 2}), _case("case-2")],
        key="revision-2",
    )
    assert second.status_code == 201, second.text
    assert second.json()["revision"] == 2
    assert second.json()["case_count"] == 2

    list_a = env.client.get("/v1/datasets", headers={"X-API-Key": "dataset-route-a-key"})
    list_b = env.client.get("/v1/datasets", headers={"X-API-Key": "dataset-route-b-key"})
    assert list_a.status_code == 200
    assert list_b.status_code == 200
    assert [item["id"] for item in list_a.json()["datasets"]] == ["dataset"]
    assert list_a.json()["datasets"][0]["current_revision"] == 2
    assert list_b.json() == {"datasets": []}
    assert "cases" not in list_a.json()["datasets"][0]

    current = env.client.get(
        "/v1/datasets/dataset", headers={"X-API-Key": "dataset-route-a-key"}
    )
    pinned = env.client.get(
        "/v1/datasets/dataset?revision=1",
        headers={"X-API-Key": "dataset-route-a-key"},
    )
    missing = env.client.get(
        "/v1/datasets/dataset?revision=99",
        headers={"X-API-Key": "dataset-route-a-key"},
    )
    cross_tenant = env.client.get(
        "/v1/datasets/dataset", headers={"X-API-Key": "dataset-route-b-key"}
    )
    assert current.status_code == 200
    assert current.json()["selected_revision"] == 2
    assert {case["id"] for case in current.json()["cases"]} == {"case-1", "case-2"}
    assert all(case["dataset_revision"] == 2 for case in current.json()["cases"])
    assert pinned.status_code == 200
    assert pinned.json()["current_revision"] == 2
    assert pinned.json()["selected_revision"] == 1
    assert len(pinned.json()["cases"]) == 1
    assert pinned.json()["cases"][0]["input"] == {"version": 1}
    assert pinned.json()["cases"][0]["revision"] == 1
    assert len(pinned.json()["revisions"]) == 2
    assert missing.status_code == 404
    assert cross_tenant.status_code == 404

    cross_tenant_write = _create_revision(env, [_case()], tenant="b")
    assert cross_tenant_write.status_code == 404
    # Client-selected IDs are scoped by the server-resolved tenant, not global.
    assert _create_dataset(env, tenant="b").status_code == 201


def test_dataset_post_replays_exact_response_and_rejects_conflicts(route_env: RouteEnv) -> None:
    env = route_env
    key = f"dataset-key-{uuid4().hex}"
    body = {"id": "dataset", "name": "Original"}
    first = env.client.post("/v1/datasets", headers=_headers(env, key), json=body)
    replay = env.client.post("/v1/datasets", headers=_headers(env, key), json=body)
    reordered = env.client.post(
        "/v1/datasets",
        headers=_headers(env, key),
        json={"name": "Original", "id": "dataset"},
    )
    changed = env.client.post(
        "/v1/datasets",
        headers=_headers(env, key),
        json={"id": "dataset", "name": "Changed"},
    )
    duplicate = env.client.post(
        "/v1/datasets",
        headers=_headers(env, f"new-{key}"),
        json=body,
    )
    schema_invalid_change = env.client.post(
        "/v1/datasets",
        headers=_headers(env, key),
        json={"id": "dataset"},
    )

    assert first.status_code == 201
    assert replay.status_code == 201
    assert reordered.status_code == 201
    assert replay.json() == first.json()
    assert reordered.json() == first.json()
    assert replay.status_code == first.status_code
    assert changed.status_code == 409
    assert changed.json()["error"]["code"] == "idempotency_conflict"
    assert schema_invalid_change.status_code == 409
    assert schema_invalid_change.json()["error"]["code"] == "idempotency_conflict"
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "dataset_conflict"

    with Session(env.engine) as session:
        datasets = list(session.scalars(select(Dataset).where(Dataset.tenant_id == env.tenant_a)).all())
        records = list(
            session.scalars(
                select(IdempotencyRecord).where(IdempotencyRecord.tenant_id == env.tenant_a)
            ).all()
        )
    assert len(datasets) == 1
    assert len(records) == 1


def test_revision_idempotency_and_rejected_raw_content_is_atomic(route_env: RouteEnv) -> None:
    env = route_env
    _create_dataset(env)
    key = f"revision-key-{uuid4().hex}"
    body = {"cases": [_case(input={"b": 2, "a": 1})]}
    first = env.client.post(
        "/v1/datasets/dataset/revisions", headers=_headers(env, key), json=body
    )
    reordered_body = {
        "cases": [
            {
                "mandatory": True,
                "payload_approved": True,
                "redaction_state": "redacted",
                "permitted_refs": ["ref"],
                "expected": {"required_refs": ["ref"]},
                "input": {"a": 1, "b": 2},
                "category": "access",
                "id": "case-1",
            }
        ]
    }
    replay = env.client.post(
        "/v1/datasets/dataset/revisions",
        headers=_headers(env, key),
        json=reordered_body,
    )
    changed = _create_revision(env, [_case(input={"changed": True})], key=key)
    schema_invalid_change = env.client.post(
        "/v1/datasets/dataset/revisions",
        headers=_headers(env, key),
        json={"cases": []},
    )

    assert first.status_code == 201, first.text
    assert replay.status_code == 201
    assert replay.json() == first.json()
    assert replay.status_code == first.status_code
    assert changed.status_code == 409
    assert changed.json()["error"]["code"] == "idempotency_conflict"
    assert schema_invalid_change.status_code == 409
    assert schema_invalid_change.json()["error"]["code"] == "idempotency_conflict"

    raw_secret = f"raw-{uuid4().hex}"
    rejected = _create_revision(
        env,
        [_case(input={"api_key": raw_secret}, payload_approved=False)],
    )
    duplicate_ids = _create_revision(env, [_case("case-duplicate"), _case("case-duplicate")])
    assert rejected.status_code == 422
    assert raw_secret not in rejected.text
    assert duplicate_ids.status_code == 422
    assert duplicate_ids.json()["error"]["code"] == "duplicate_case_id"

    with Session(env.engine) as session:
        revisions = list(
            session.scalars(
                select(DatasetRevision).where(DatasetRevision.tenant_id == env.tenant_a)
            ).all()
        )
        cases = list(
            session.scalars(
                select(CaseVersion).where(CaseVersion.tenant_id == env.tenant_a)
            ).all()
        )
        dataset = session.scalar(select(Dataset).where(Dataset.tenant_id == env.tenant_a))
    assert len(revisions) == 1
    assert len(cases) == 1
    assert dataset.current_revision == 1
    assert raw_secret not in json.dumps(cases[0].input)


def test_sensitive_identifier_metadata_is_rejected_without_echo_or_writes(
    route_env: RouteEnv,
) -> None:
    env = route_env
    _create_dataset(env)
    attempts = [
        (_case("case_sk-live-rawSecret123"), "sk-live-rawSecret123"),
        (_case("case_pk-test-rawSecret123"), "pk-test-rawSecret123"),
        (_case(category="sk-live-rawsecret123"), "sk-live-rawsecret123"),
        (_case(permitted_refs=["pk-test-rawSecret123"]), "pk-test-rawSecret123"),
        (_case(permitted_refs=["sk-live-rawSecret123"]), "sk-live-rawSecret123"),
        (
            _case(expected={"required_refs": ["pk-test-rawSecret123"]}),
            "pk-test-rawSecret123",
        ),
        (_case(expected={"forbidden_refs": ["sk-live-rawSecret123"]}), "sk-live-rawSecret123"),
        (_case(expected={"allowed_tools": ["sk-live-rawSecret123"]}), "sk-live-rawSecret123"),
        (
            _case(
                expected={
                    "expected_tool_calls": [
                        {"name": "search", "span_id": "pk-test-rawSecret123"}
                    ]
                }
            ),
            "pk-test-rawSecret123",
        ),
    ]
    for case, rejected in attempts:
        response = _create_revision(env, [case])
        assert response.status_code == 422
        assert rejected not in response.text

    with Session(env.engine) as session:
        revisions = list(
            session.scalars(
                select(DatasetRevision).where(DatasetRevision.tenant_id == env.tenant_a)
            ).all()
        )
        cases = list(
            session.scalars(
                select(CaseVersion).where(CaseVersion.tenant_id == env.tenant_a)
            ).all()
        )
        dataset = session.scalar(select(Dataset).where(Dataset.tenant_id == env.tenant_a))
    assert revisions == []
    assert cases == []
    assert dataset.current_revision == 0

    valid = _create_revision(
        env,
        [
            _case(
                "case_042",
                category="customer_support",
                expected={
                    "required_refs": ["policy-v3"],
                    "forbidden_refs": ["policy-v2"],
                    "allowed_tools": ["search", "get_customer", "rotate_api_key"],
                    "expected_tool_calls": [
                        {"name": "search", "span_id": "span_request"},
                        {"name": "get_customer", "span_id": "span_customer"},
                        {"name": "rotate_api_key", "span_id": "span_rotation"},
                    ],
                },
                permitted_refs=["policy-v3", "raw-customer-output"],
            ),
            _case("case_raw-customer-output", category="pii_leakage"),
        ],
    )
    assert valid.status_code == 201, valid.text


def test_invalid_sanitized_output_schema_has_no_route_persistence(route_env: RouteEnv) -> None:
    env = route_env
    _create_dataset(env)
    schema = {
        "$defs": {"token": {"type": "string"}},
        "$ref": "#/$defs/token",
    }

    response = _create_revision(
        env,
        [_case(expected={"output_schema": schema})],
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_output_schema"
    with Session(env.engine) as session:
        revisions = list(
            session.scalars(
                select(DatasetRevision).where(DatasetRevision.tenant_id == env.tenant_a)
            ).all()
        )
        cases = list(
            session.scalars(
                select(CaseVersion).where(CaseVersion.tenant_id == env.tenant_a)
            ).all()
        )
        dataset = session.scalar(
            select(Dataset).where(Dataset.tenant_id == env.tenant_a)
        )
    assert revisions == []
    assert cases == []
    assert dataset.current_revision == 0


def test_dataset_ids_are_route_safe_and_credential_free(route_env: RouteEnv) -> None:
    env = route_env
    for index, dataset_id in enumerate(("team/dataset", "../dataset", "sk-live-rawSecret123")):
        response = env.client.post(
            "/v1/datasets",
            headers=_headers(env, f"invalid-dataset-{index}-{uuid4().hex}"),
            json={"id": dataset_id, "name": "Dataset"},
        )
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "invalid_dataset_id"

    with Session(env.engine) as session:
        assert session.scalars(
            select(Dataset).where(Dataset.tenant_id == env.tenant_a)
        ).all() == []

    assert _create_dataset(env, "sourceful-rag").status_code == 201


def test_list_and_detail_never_include_referenced_fixture_payload(route_env: RouteEnv) -> None:
    env = route_env
    payload_marker = f"fixture-payload-{uuid4().hex}"
    with Session(env.engine) as session:
        with session.begin():
            session.add(
                Fixture(
                    tenant_id=env.tenant_a,
                    ref="sha256:route-fixture",
                    content={"payload": payload_marker},
                    payload_approved=True,
                    redaction_state="redacted",
                    expires_at=datetime.now(timezone.utc) + timedelta(days=1),
                    created_by="server-reviewer",
                )
            )
    _create_dataset(env)
    created = _create_revision(env, [_case(fixture_ref="sha256:route-fixture")])
    assert created.status_code == 201, created.text

    listed = env.client.get("/v1/datasets", headers={"X-API-Key": "dataset-route-a-key"})
    detail = env.client.get(
        "/v1/datasets/dataset", headers={"X-API-Key": "dataset-route-a-key"}
    )
    assert listed.status_code == 200
    assert detail.status_code == 200
    assert payload_marker not in listed.text
    assert payload_marker not in detail.text
    assert detail.json()["cases"][0]["fixture_ref"] == "sha256:route-fixture"
    assert "content" not in detail.json()["cases"][0]
