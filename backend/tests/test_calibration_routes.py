from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.calibration_routes import router
from app.config import Settings, get_settings
from app.database import get_db
from app.errors import install_error_handlers
from app.models import Calibration, IdempotencyRecord


class FakeSession:
    """In-memory unit-test double; production remains PostgreSQL-only."""

    def __init__(self) -> None:
        self.calibrations: list[Calibration] = []
        self.idempotency_records: list[IdempotencyRecord] = []

    @contextmanager
    def begin(self) -> Iterator[None]:
        # The real transaction supplies PostgreSQL advisory locking/atomicity.
        yield

    def execute(self, *args: Any, **kwargs: Any) -> None:
        # The advisory-lock statement is irrelevant to this single-thread double.
        return None

    def add(self, instance: Calibration | IdempotencyRecord) -> None:
        if isinstance(instance, Calibration):
            self.calibrations.append(instance)
        elif isinstance(instance, IdempotencyRecord):
            self.idempotency_records.append(instance)
        else:
            raise AssertionError(f"Unexpected row type: {type(instance)}")

    def flush(self) -> None:
        for row in [*self.calibrations, *self.idempotency_records]:
            if row.created_at is None:
                row.created_at = datetime.now(UTC)

    def scalar(self, statement: Any) -> Calibration | IdempotencyRecord | None:
        entity = statement.column_descriptions[0]["entity"]
        if entity is Calibration:
            rows: list[Calibration | IdempotencyRecord] = list(self.calibrations)
        elif entity is IdempotencyRecord:
            rows = list(self.idempotency_records)
        else:
            raise AssertionError(f"Unexpected query entity: {entity}")

        matches = [row for row in rows if self._matches(row, statement)]
        if entity is Calibration and statement._order_by_clauses:
            matches.sort(
                key=lambda row: (
                    row.created_at or datetime.min.replace(tzinfo=UTC),
                    row.id,
                ),
                reverse=True,
            )
        return matches[0] if matches else None

    @staticmethod
    def _matches(row: Calibration | IdempotencyRecord, statement: Any) -> bool:
        for criterion in statement._where_criteria:
            column = criterion.left
            bind = criterion.right
            if not hasattr(column, "key") or not hasattr(bind, "value"):
                raise AssertionError("FakeSession only supports equality predicates")
            if getattr(row, column.key) != bind.value:
                return False
        return True


@pytest.fixture
def session() -> FakeSession:
    return FakeSession()


@pytest.fixture
def client(session: FakeSession) -> Iterator[TestClient]:
    application = FastAPI()
    install_error_handlers(application)
    application.include_router(router)
    settings = Settings(
        _env_file=None,
        database_url="postgresql+psycopg://test:test@localhost:5432/llm_eval_test",
        llm_eval_api_keys={
            "reviewer-a": {
                "tenant_id": "tenant-a",
                "roles": ["reviewer", "reader"],
            },
            "reader-a": {"tenant_id": "tenant-a", "roles": ["reader"]},
            "reviewer-b": {
                "tenant_id": "tenant-b",
                "roles": ["reviewer", "reader"],
            },
        },
    )
    application.dependency_overrides[get_settings] = lambda: settings

    def override_get_db() -> Iterator[FakeSession]:
        yield session

    application.dependency_overrides[get_db] = override_get_db
    with TestClient(application, raise_server_exceptions=False) as test_client:
        yield test_client


def _payload() -> dict[str, Any]:
    return {
        "grader_revision": "grader-v3",
        "rubric_revision": 7,
        "baseline_prompt_revision": "prompt-baseline-1",
        "candidate_prompt_revision": "prompt-candidate-1",
        "examples": [
            {
                "id": f"example-{index:03d}",
                "category": "faithfulness" if index % 2 == 0 else "tone",
                "expected": "pass" if index % 3 else "fail",
                "predicted": "pass" if index % 3 else "fail",
            }
            for index in range(100)
        ],
    }


def _post(
    client: TestClient,
    payload: dict[str, Any],
    *,
    api_key: str = "reviewer-a",
    idempotency_key: str = "calibration-key-1",
) -> Any:
    return client.post(
        "/v1/calibrations",
        json=payload,
        headers={"X-API-Key": api_key, "Idempotency-Key": idempotency_key},
    )


def test_post_persists_and_get_returns_tenant_scoped_calibration(
    client: TestClient, session: FakeSession
) -> None:
    response = _post(client, _payload())
    assert response.status_code == 201
    body = response.json()
    assert body["sample_size"] == 100
    assert body["baseline_prompt_revision"] == "prompt-baseline-1"
    assert body["candidate_prompt_revision"] == "prompt-candidate-1"
    assert body["held_out_agreement"] == 1.0
    assert body["automated_quality_approval"] is True
    assert body["metrics"]["automated_quality_approval"] is True
    assert len(body["metrics"]["split_ids"]["calibration"]) == 80
    assert len(body["metrics"]["split_ids"]["held_out"]) == 20
    assert body["created_by"].startswith("reviewer_")
    assert body["created_at"].endswith("Z")

    assert len(session.calibrations) == 1
    stored = session.calibrations[0]
    assert stored.tenant_id == "tenant-a"
    assert stored.created_by == body["created_by"]
    assert stored.baseline_prompt_revision == "prompt-baseline-1"
    assert stored.candidate_prompt_revision == "prompt-candidate-1"

    by_id = client.get(
        f"/v1/calibrations/{body['id']}",
        headers={"X-API-Key": "reader-a"},
    )
    assert by_id.status_code == 200
    assert by_id.json() == body

    latest = client.get(
        "/v1/calibrations",
        params={
            "grader_revision": "grader-v3",
            "rubric_revision": 7,
            "baseline_prompt_revision": "prompt-baseline-1",
            "candidate_prompt_revision": "prompt-candidate-1",
        },
        headers={"X-API-Key": "reader-a"},
    )
    assert latest.status_code == 200
    assert latest.json()["id"] == body["id"]


def test_idempotency_replays_exact_response_and_rejects_changed_body(
    client: TestClient, session: FakeSession
) -> None:
    payload = _payload()
    first = _post(client, payload)
    assert first.status_code == 201

    reordered = {
        "examples": payload["examples"],
        "rubric_revision": payload["rubric_revision"],
        "grader_revision": payload["grader_revision"],
        "baseline_prompt_revision": payload["baseline_prompt_revision"],
        "candidate_prompt_revision": payload["candidate_prompt_revision"],
    }
    replay = client.post(
        "/v1/calibrations",
        content=json.dumps(reordered),
        headers={
            "Content-Type": "application/json",
            "X-API-Key": "reviewer-a",
            "Idempotency-Key": "calibration-key-1",
        },
    )
    assert replay.status_code == first.status_code
    assert replay.content == first.content
    assert len(session.calibrations) == 1
    assert len(session.idempotency_records) == 1

    changed = _payload()
    changed["grader_revision"] = "grader-v4"
    conflict = _post(client, changed)
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "idempotency_conflict"
    assert len(session.calibrations) == 1

    missing_key = client.post(
        "/v1/calibrations",
        json=payload,
        headers={"X-API-Key": "reviewer-a"},
    )
    assert missing_key.status_code == 400
    assert missing_key.json()["error"]["code"] == "missing_idempotency_key"


def test_sample_size_and_unique_id_validation_do_not_append(
    client: TestClient, session: FakeSession
) -> None:
    too_short = _payload()
    too_short["examples"] = too_short["examples"][:99]
    response = _post(client, too_short)
    assert response.status_code == 422

    duplicate = _payload()
    duplicate["examples"][-1]["id"] = duplicate["examples"][0]["id"]
    response = _post(client, duplicate, idempotency_key="calibration-key-2")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_calibration"
    assert session.calibrations == []


def test_prompt_pins_are_required(
    client: TestClient, session: FakeSession
) -> None:
    payload = _payload()
    del payload["baseline_prompt_revision"]
    response = _post(client, payload)
    assert response.status_code == 422
    assert session.calibrations == []


def test_cross_tenant_ids_and_pins_return_404_and_keys_are_tenant_scoped(
    client: TestClient, session: FakeSession
) -> None:
    first = _post(client, _payload())
    calibration_id = first.json()["id"]

    cross_tenant_get = client.get(
        f"/v1/calibrations/{calibration_id}",
        headers={"X-API-Key": "reviewer-b"},
    )
    assert cross_tenant_get.status_code == 404
    cross_tenant_latest = client.get(
        "/v1/calibrations",
        params={
            "grader_revision": "grader-v3",
            "rubric_revision": 7,
            "baseline_prompt_revision": "prompt-baseline-1",
            "candidate_prompt_revision": "prompt-candidate-1",
        },
        headers={"X-API-Key": "reviewer-b"},
    )
    assert cross_tenant_latest.status_code == 404

    other_tenant = _post(
        client,
        _payload(),
        api_key="reviewer-b",
        idempotency_key="calibration-key-1",
    )
    assert other_tenant.status_code == 201
    assert other_tenant.json()["id"] != calibration_id
    assert len(session.calibrations) == 2
    assert {row.tenant_id for row in session.calibrations} == {
        "tenant-a",
        "tenant-b",
    }


def test_latest_query_uses_exact_pins_and_append_only_recency(
    client: TestClient,
) -> None:
    first = _post(client, _payload(), idempotency_key="calibration-key-1")
    second_payload = _payload()
    second_payload["examples"][0]["predicted"] = (
        "fail" if second_payload["examples"][0]["expected"] == "pass" else "pass"
    )
    second = _post(client, second_payload, idempotency_key="calibration-key-2")
    other_pin_payload = _payload()
    other_pin_payload["rubric_revision"] = 8
    other_pin = _post(
        client, other_pin_payload, idempotency_key="calibration-key-3"
    )
    other_prompt_payload = _payload()
    other_prompt_payload["candidate_prompt_revision"] = "prompt-candidate-2"
    other_prompt = _post(
        client, other_prompt_payload, idempotency_key="calibration-key-4"
    )
    assert len(
        {
            first.json()["id"],
            second.json()["id"],
            other_pin.json()["id"],
            other_prompt.json()["id"],
        }
    ) == 4

    latest = client.get(
        "/v1/calibrations",
        params={
            "grader_revision": "grader-v3",
            "rubric_revision": 7,
            "baseline_prompt_revision": "prompt-baseline-1",
            "candidate_prompt_revision": "prompt-candidate-1",
        },
        headers={"X-API-Key": "reader-a"},
    )
    assert latest.status_code == 200
    assert latest.json()["id"] == second.json()["id"]

    missing = client.get(
        "/v1/calibrations",
        params={
            "grader_revision": "grader-v3",
            "rubric_revision": 99,
            "baseline_prompt_revision": "prompt-baseline-1",
            "candidate_prompt_revision": "prompt-candidate-1",
        },
        headers={"X-API-Key": "reader-a"},
    )
    assert missing.status_code == 404

    wrong_prompt = client.get(
        "/v1/calibrations",
        params={
            "grader_revision": "grader-v3",
            "rubric_revision": 7,
            "baseline_prompt_revision": "prompt-missing",
            "candidate_prompt_revision": "prompt-candidate-1",
        },
        headers={"X-API-Key": "reader-a"},
    )
    assert wrong_prompt.status_code == 404
