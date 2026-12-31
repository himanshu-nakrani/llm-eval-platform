from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.calibration_routes import router
from app.config import Settings, get_settings
from app.database import get_db
from app.errors import install_error_handlers
from app.models import Calibration


class FakeSession:
    """In-memory unit-test double; production remains PostgreSQL-only."""

    def __init__(self) -> None:
        self.calibrations: list[Calibration] = []

    def add(self, instance: Calibration) -> None:
        if not isinstance(instance, Calibration):
            raise AssertionError(f"Unexpected row type: {type(instance)}")
        self.calibrations.append(instance)

    def flush(self) -> None:
        for row in self.calibrations:
            if row.created_at is None:
                row.created_at = datetime.now(UTC)

    def scalar(self, statement: Any) -> Calibration | None:
        entity = statement.column_descriptions[0]["entity"]
        if entity is not Calibration:
            raise AssertionError(f"Unexpected query entity: {entity}")
        matches = [row for row in self.calibrations if self._matches(row, statement)]
        if statement._order_by_clauses:
            matches.sort(
                key=lambda row: (
                    row.created_at or datetime.min.replace(tzinfo=UTC),
                    row.id,
                ),
                reverse=True,
            )
        return matches[0] if matches else None

    @staticmethod
    def _matches(row: Calibration, statement: Any) -> bool:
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


def _post(client: TestClient, payload: dict[str, Any]) -> Any:
    return client.post(
        "/v1/calibrations",
        json=payload,
        headers={"X-API-Key": "reviewer-a", "Idempotency-Key": "calibration-key-1"},
    )


def _pins(**overrides: Any) -> dict[str, Any]:
    pins = {
        "grader_revision": "grader-v3",
        "rubric_revision": 7,
        "baseline_prompt_revision": "prompt-baseline-1",
        "candidate_prompt_revision": "prompt-candidate-1",
    }
    pins.update(overrides)
    return pins


def _historical_calibration(
    calibration_id: str,
    *,
    tenant_id: str = "tenant-a",
    agreement: float = 1.0,
    created_at: datetime | None = None,
    **pin_overrides: Any,
) -> Calibration:
    pins = _pins(**pin_overrides)
    return Calibration(
        tenant_id=tenant_id,
        id=calibration_id,
        grader_revision=pins["grader_revision"],
        rubric_revision=pins["rubric_revision"],
        baseline_prompt_revision=pins["baseline_prompt_revision"],
        candidate_prompt_revision=pins["candidate_prompt_revision"],
        sample_size=100,
        held_out_agreement=agreement,
        metrics={
            "automated_quality_approval": agreement >= 0.85,
            "held_out_agreement": agreement,
            "split_ids": {
                "calibration": [f"calibration-{index}" for index in range(80)],
                "held_out": [f"held-out-{index}" for index in range(20)],
            },
        },
        created_by="historical-reviewer",
        created_at=created_at or datetime(2025, 1, 1, tzinfo=UTC),
    )


def _seed(session: FakeSession, calibration: Calibration) -> Calibration:
    session.add(calibration)
    session.flush()
    return calibration


def test_removed_post_rejects_old_100_label_payload_without_appending(
    client: TestClient, session: FakeSession
) -> None:
    response = _post(client, _payload())

    assert response.status_code == 405
    assert session.calibrations == []


def test_historical_get_returns_tenant_scoped_disabled_report(
    client: TestClient, session: FakeSession
) -> None:
    stored = _seed(session, _historical_calibration("calibration-historical"))

    by_id = client.get(
        f"/v1/calibrations/{stored.id}",
        headers={"X-API-Key": "reader-a"},
    )
    assert by_id.status_code == 200
    body = by_id.json()
    assert body["sample_size"] == 100
    assert body["baseline_prompt_revision"] == "prompt-baseline-1"
    assert body["candidate_prompt_revision"] == "prompt-candidate-1"
    assert body["held_out_agreement"] == 1.0
    assert body["automated_quality_approval"] is False
    assert body["approval_reason"] == "calibration_evidence_required"
    assert body["metrics"]["automated_quality_approval"] is True
    assert len(body["metrics"]["split_ids"]["calibration"]) == 80
    assert len(body["metrics"]["split_ids"]["held_out"]) == 20
    assert body["created_by"] == "historical-reviewer"
    assert body["created_at"].endswith("Z")

    latest = client.get(
        "/v1/calibrations",
        params=_pins(),
        headers={"X-API-Key": "reader-a"},
    )
    assert latest.status_code == 200
    assert latest.json() == body


def test_cross_tenant_ids_and_pins_return_404(
    client: TestClient, session: FakeSession
) -> None:
    first = _seed(session, _historical_calibration("calibration-tenant-a"))

    cross_tenant_get = client.get(
        f"/v1/calibrations/{first.id}",
        headers={"X-API-Key": "reviewer-b"},
    )
    assert cross_tenant_get.status_code == 404
    cross_tenant_latest = client.get(
        "/v1/calibrations",
        params=_pins(),
        headers={"X-API-Key": "reviewer-b"},
    )
    assert cross_tenant_latest.status_code == 404

    other = _seed(
        session,
        _historical_calibration("calibration-tenant-b", tenant_id="tenant-b"),
    )
    own_tenant = client.get(
        f"/v1/calibrations/{other.id}",
        headers={"X-API-Key": "reviewer-b"},
    )
    assert own_tenant.status_code == 200
    assert own_tenant.json()["id"] == other.id
    assert len(session.calibrations) == 2


def test_latest_query_uses_exact_four_pins_and_historical_recency(
    client: TestClient, session: FakeSession
) -> None:
    created_at = datetime(2025, 1, 1, tzinfo=UTC)
    _seed(session, _historical_calibration("calibration-first", created_at=created_at))
    second = _seed(
        session,
        _historical_calibration(
            "calibration-second",
            agreement=0.80,
            created_at=created_at + timedelta(hours=1),
        ),
    )
    _seed(
        session,
        _historical_calibration(
            "calibration-other-rubric",
            created_at=created_at + timedelta(hours=2),
            rubric_revision=8,
        ),
    )
    _seed(
        session,
        _historical_calibration(
            "calibration-other-prompt",
            created_at=created_at + timedelta(hours=3),
            candidate_prompt_revision="prompt-candidate-2",
        ),
    )

    latest = client.get(
        "/v1/calibrations",
        params=_pins(),
        headers={"X-API-Key": "reader-a"},
    )
    assert latest.status_code == 200
    assert latest.json()["id"] == second.id
    assert latest.json()["automated_quality_approval"] is False
    assert latest.json()["metrics"]["automated_quality_approval"] is False

    for override in (
        {"grader_revision": "grader-missing"},
        {"rubric_revision": 99},
        {"baseline_prompt_revision": "prompt-missing"},
        {"candidate_prompt_revision": "prompt-missing"},
    ):
        missing = client.get(
            "/v1/calibrations",
            params=_pins(**override),
            headers={"X-API-Key": "reader-a"},
        )
        assert missing.status_code == 404
