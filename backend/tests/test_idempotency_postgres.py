from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import os
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import Response
from sqlalchemy import delete, select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import Settings
from app.database import create_db_engine, get_db
from app.main import create_app
from app.models import Base, Dataset, IdempotencyRecord

DATABASE_URL = os.environ.get("LLM_EVAL_TEST_DATABASE_URL")


@dataclass(frozen=True, slots=True)
class RouteEnv:
    engine: Engine
    settings: Settings
    tenant_a: str
    tenant_b: str
    key_a: str
    key_b: str


@dataclass(frozen=True, slots=True)
class PostSpec:
    api_key: str
    idempotency_key: str
    body: dict[str, str]


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    if DATABASE_URL is None:
        raise pytest.UsageError("LLM_EVAL_TEST_DATABASE_URL is required for PostgreSQL integration tests")
    database = create_db_engine(
        Settings(
            _env_file=None,
            database_url=DATABASE_URL,
            llm_eval_api_keys={},
        )
    )
    try:
        with database.connect():
            pass
        Base.metadata.create_all(database)
    except SQLAlchemyError as exc:
        database.dispose()
        pytest.fail(f"PostgreSQL test connection failed ({type(exc).__name__})", pytrace=False)
    try:
        yield database
    finally:
        database.dispose()


@pytest.fixture
def route_env(engine: Engine) -> Iterator[RouteEnv]:
    tenant_a = f"idempotency-p1-a-{uuid4().hex}"
    tenant_b = f"idempotency-p1-b-{uuid4().hex}"
    key_a = f"idempotency-p1-key-a-{uuid4().hex}"
    key_b = f"idempotency-p1-key-b-{uuid4().hex}"
    settings = Settings(
        _env_file=None,
        database_url=DATABASE_URL,
        llm_eval_api_keys={
            key_a: {"tenant_id": tenant_a, "roles": ["reviewer"]},
            key_b: {"tenant_id": tenant_b, "roles": ["reviewer"]},
        },
    )
    env = RouteEnv(engine, settings, tenant_a, tenant_b, key_a, key_b)
    try:
        yield env
    finally:
        with Session(engine) as session:
            with session.begin():
                for model in (IdempotencyRecord, Dataset):
                    session.execute(
                        delete(model).where(
                            model.tenant_id.in_([tenant_a, tenant_b])
                        )
                    )


def _application(env: RouteEnv) -> FastAPI:
    application = create_app(env.settings, recover_on_startup=False)

    def override_db() -> Iterator[Session]:
        with Session(env.engine, expire_on_commit=False) as session:
            yield session

    application.dependency_overrides[get_db] = override_db
    return application


def _concurrent_posts(env: RouteEnv, specs: list[PostSpec]) -> list[Response]:
    barrier = Barrier(len(specs))

    def post(spec: PostSpec) -> Response:
        # Each writer gets an independent app/client/session, but the same real
        # PostgreSQL engine. The barrier releases both HTTP requests together.
        with TestClient(
            _application(env), raise_server_exceptions=False
        ) as client:
            barrier.wait(timeout=10)
            return client.post(
                "/v1/datasets",
                headers={
                    "X-API-Key": spec.api_key,
                    "Idempotency-Key": spec.idempotency_key,
                },
                json=spec.body,
            )

    with ThreadPoolExecutor(max_workers=len(specs)) as pool:
        futures = [pool.submit(post, spec) for spec in specs]
        return [future.result(timeout=30) for future in futures]


def test_concurrent_identical_first_writers_replay_one_response_and_row(
    route_env: RouteEnv,
) -> None:
    # Arrange
    env = route_env
    key = "identical-first-writers"
    body = {"id": "shared-dataset", "name": "Shared dataset"}
    specs = [PostSpec(env.key_a, key, body) for _ in range(2)]

    # Act
    responses = _concurrent_posts(env, specs)

    # Assert
    assert [response.status_code for response in responses] == [201, 201], [
        response.text for response in responses
    ]
    assert responses[0].json() == responses[1].json()
    with Session(env.engine) as session:
        datasets = session.scalars(
            select(Dataset).where(Dataset.tenant_id == env.tenant_a)
        ).all()
        records = session.scalars(
            select(IdempotencyRecord).where(
                IdempotencyRecord.tenant_id == env.tenant_a,
                IdempotencyRecord.key == key,
            )
        ).all()
        assert len(datasets) == 1
        assert datasets[0].id == body["id"]
        assert len(records) == 1
        assert records[0].status_code == 201
        assert records[0].response == responses[0].json()


def test_concurrent_changed_bodies_have_one_winner_and_no_loser_write(
    route_env: RouteEnv,
) -> None:
    # Arrange
    env = route_env
    key = "changed-first-writers"
    bodies = [
        {"id": "dataset-a", "name": "Dataset A"},
        {"id": "dataset-b", "name": "Dataset B"},
    ]
    specs = [PostSpec(env.key_a, key, body) for body in bodies]

    # Act
    responses = _concurrent_posts(env, specs)

    # Assert
    assert sorted(response.status_code for response in responses) == [201, 409], [
        response.text for response in responses
    ]
    winner_index = next(
        index for index, response in enumerate(responses) if response.status_code == 201
    )
    winner = responses[winner_index]
    conflict = responses[1 - winner_index]
    loser_body = bodies[1 - winner_index]
    assert conflict.json()["error"]["code"] == "idempotency_conflict"
    with Session(env.engine) as session:
        dataset_ids = set(
            session.scalars(
                select(Dataset.id).where(Dataset.tenant_id == env.tenant_a)
            ).all()
        )
        records = session.scalars(
            select(IdempotencyRecord).where(
                IdempotencyRecord.tenant_id == env.tenant_a,
                IdempotencyRecord.key == key,
            )
        ).all()
        assert dataset_ids == {winner.json()["id"]}
        assert loser_body["id"] not in dataset_ids
        assert len(records) == 1
        assert records[0].response == winner.json()


def test_same_key_in_two_tenants_creates_independent_records(
    route_env: RouteEnv,
) -> None:
    # Arrange
    env = route_env
    key = "shared-across-tenants"
    specs = [
        PostSpec(
            env.key_a,
            key,
            {"id": "tenant-a-dataset", "name": "Tenant A dataset"},
        ),
        PostSpec(
            env.key_b,
            key,
            {"id": "tenant-b-dataset", "name": "Tenant B dataset"},
        ),
    ]

    # Act
    responses = _concurrent_posts(env, specs)

    # Assert
    assert [response.status_code for response in responses] == [201, 201], [
        response.text for response in responses
    ]
    with Session(env.engine) as session:
        request_hashes = []
        for tenant, response, dataset_id in (
            (env.tenant_a, responses[0], "tenant-a-dataset"),
            (env.tenant_b, responses[1], "tenant-b-dataset"),
        ):
            dataset_ids = session.scalars(
                select(Dataset.id).where(Dataset.tenant_id == tenant)
            ).all()
            records = session.scalars(
                select(IdempotencyRecord).where(
                    IdempotencyRecord.tenant_id == tenant,
                    IdempotencyRecord.key == key,
                )
            ).all()
            assert list(dataset_ids) == [dataset_id]
            assert len(records) == 1
            assert records[0].response == response.json()
            request_hashes.append(records[0].request_hash)
        assert request_hashes[0] != request_hashes[1]

