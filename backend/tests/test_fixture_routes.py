from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.auth import Identity
from app.config import Settings, get_settings
from app.database import get_db
from app.errors import APIError, install_correlation_id_middleware, install_error_handlers
from app.fixture_routes import router
from app.fixture_service import fixture_ref, store_fixture
from app.models import Fixture, IdempotencyRecord


class _FakeSession:
    """Small transactional test double; production storage remains PostgreSQL."""

    def __init__(self) -> None:
        self.fixture: Fixture | None = None
        self.idempotency_record: IdempotencyRecord | None = None
        self.added: list[Any] = []
        self.flush_count = 0

    @contextmanager
    def begin(self) -> Iterator[None]:
        yield

    @contextmanager
    def begin_nested(self) -> Iterator[None]:
        yield

    def execute(self, *args: Any, **kwargs: Any) -> None:
        return None

    def scalar(self, statement: Any) -> Any:
        description = statement.column_descriptions[0]
        entity = description.get("entity") or description.get("type")
        if entity is IdempotencyRecord:
            return self.idempotency_record
        if entity is Fixture:
            return self.fixture
        return None

    def add(self, instance: Any) -> None:
        self.added.append(instance)
        if isinstance(instance, Fixture):
            self.fixture = instance
        elif isinstance(instance, IdempotencyRecord):
            self.idempotency_record = instance

    def flush(self) -> None:
        self.flush_count += 1


@pytest.fixture
def fixture_env(settings: Settings) -> Iterator[tuple[TestClient, _FakeSession]]:
    session = _FakeSession()
    application = FastAPI()
    application.dependency_overrides[get_settings] = lambda: settings
    application.dependency_overrides[get_db] = lambda: session
    install_error_handlers(application)
    install_correlation_id_middleware(application)
    application.include_router(router)
    with TestClient(application, raise_server_exceptions=False) as client:
        yield client, session


def _headers(api_key: str = "test-reviewer-key", key: str = "fixture-key") -> dict[str, str]:
    return {"X-API-Key": api_key, "Idempotency-Key": key}


def _body(content: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "content": content if content is not None else {"message": "hello"},
        "payload_approved": True,
        "redaction_state": "redacted",
    }


def _post(client: TestClient, body: dict[str, Any], key: str = "fixture-key", api_key: str = "test-reviewer-key"):
    return client.post(
        "/v1/fixtures",
        json=body,
        headers=_headers(api_key=api_key, key=key),
    )


def test_post_sanitizes_before_persistence_and_sets_seven_day_ttl(
    fixture_env: tuple[TestClient, _FakeSession],
) -> None:
    client, session = fixture_env
    response = _post(
        client,
        _body(
            {
                "z": 1,
                "a": {"api_key": "raw-api-key", "message": "person@example.com"},
                "tokens_in": 4,
            }
        ),
    )

    assert response.status_code == 201
    body = response.json()
    assert set(body) == {
        "ref",
        "redaction_state",
        "payload_approved",
        "expires_at",
        "dropped_fields",
        "redacted_fields",
    }
    assert body["ref"].startswith("sha256:")
    assert body["redaction_state"] == "redacted"
    assert body["payload_approved"] is True
    assert body["dropped_fields"] == 1
    assert body["redacted_fields"] == 1
    assert session.fixture is not None
    stored = session.fixture
    assert stored.content == {
        "z": 1,
        "a": {"message": "[REDACTED_EMAIL]"},
        "tokens_in": 4,
    }
    assert stored.created_by.startswith("reviewer_")
    assert stored.expires_at - stored.created_at == timedelta(days=7)
    assert "raw-api-key" not in response.text
    assert "person@example.com" not in response.text


def test_post_uses_the_configured_payload_ttl(
    fixture_env: tuple[TestClient, _FakeSession], settings: Settings
) -> None:
    settings.payload_ttl_days = 3
    client, session = fixture_env
    response = _post(client, _body({"message": "ttl"}))

    assert response.status_code == 201
    assert session.fixture is not None
    assert session.fixture.expires_at - session.fixture.created_at == timedelta(days=3)


def test_unapproved_or_unredacted_content_is_rejected_before_any_write(
    fixture_env: tuple[TestClient, _FakeSession],
) -> None:
    client, session = fixture_env
    for field, value in (("payload_approved", False), ("redaction_state", "raw")):
        body = _body({"message": "raw-customer-text", "password": "raw-password"})
        body[field] = value
        response = _post(client, body, key=f"rejected-{field}")
        assert response.status_code == 422
        assert "raw-customer-text" not in response.text
        assert "raw-password" not in response.text

    assert session.fixture is None
    assert session.added == []
    assert session.flush_count == 0


def test_post_replays_exact_response_and_conflicts_on_changed_body(
    fixture_env: tuple[TestClient, _FakeSession],
) -> None:
    client, session = fixture_env
    original = _body({"a": 1, "nested": {"value": "original"}})
    first = _post(client, original, key="replay-key")
    reordered = {
        "redaction_state": "redacted",
        "payload_approved": True,
        "content": {"nested": {"value": "original"}, "a": 1},
    }
    replay = _post(client, reordered, key="replay-key")

    assert first.status_code == 201
    assert replay.status_code == first.status_code
    assert replay.content == first.content
    assert len([item for item in session.added if isinstance(item, Fixture)]) == 1

    changed = _body({"a": 2, "nested": {"value": "original"}})
    conflict = _post(client, changed, key="replay-key")
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "idempotency_conflict"
    assert session.fixture is not None
    assert session.fixture.content["a"] == 1


def test_canonical_refs_are_stable_and_existing_content_is_never_overwritten() -> None:
    session = _FakeSession()
    identity = Identity(
        tenant_id="tenant-a", roles=frozenset({"reviewer"}), reviewer_id="reviewer_server"
    )
    created = datetime(2026, 1, 1, tzinfo=timezone.utc)
    first = store_fixture(
        session, identity, {"b": 2, "a": 1}, True, "redacted", now=created
    )
    second = store_fixture(
        session,
        content={"a": 1, "b": 2},
        tenant_id=identity.tenant_id,
        reviewer_id=identity.reviewer_id,
        payload_approved=True,
        redaction_state="redacted",
        now=created + timedelta(days=1),
    )

    assert first.ref == second.ref == fixture_ref({"a": 1, "b": 2})
    assert second.expires_at == first.expires_at
    assert len([item for item in session.added if isinstance(item, Fixture)]) == 1

    conflicting = Fixture(
        tenant_id="tenant-a",
        ref=first.ref,
        content={"a": 999},
        payload_approved=True,
        redaction_state="redacted",
        created_by="reviewer_server",
        created_at=created,
        expires_at=created + timedelta(days=7),
    )
    session.fixture = conflicting
    with pytest.raises(APIError) as error:
        store_fixture(session, identity, {"a": 1, "b": 2}, True, "redacted", now=created)
    assert error.value.status_code == 409
    assert conflicting.content == {"a": 999}


def test_get_is_reader_accessible_tenant_isolated_and_hides_expired(
    fixture_env: tuple[TestClient, _FakeSession],
) -> None:
    client, session = fixture_env
    created = _post(client, _body({"message": "hello@example.com"}))
    assert created.status_code == 201
    ref = created.json()["ref"]

    reader = client.get(f"/v1/fixtures/{ref}", headers={"X-API-Key": "test-reader-key"})
    assert reader.status_code == 200
    assert reader.json()["content"] == {"message": "[REDACTED_EMAIL]"}
    assert "hello@example.com" not in reader.text

    cross_tenant = client.get(
        f"/v1/fixtures/{ref}", headers={"X-API-Key": "other-tenant-key"}
    )
    assert cross_tenant.status_code == 404

    assert session.fixture is not None
    session.fixture.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    expired = client.get(f"/v1/fixtures/{ref}", headers={"X-API-Key": "test-reviewer-key"})
    assert expired.status_code == 404


def test_reader_cannot_approve_new_payloads(
    fixture_env: tuple[TestClient, _FakeSession],
) -> None:
    client, session = fixture_env
    response = _post(client, _body(), api_key="test-reader-key")
    assert response.status_code == 403
    assert session.fixture is None
    assert session.added == []
