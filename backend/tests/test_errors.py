from __future__ import annotations

from uuid import UUID

from fastapi.testclient import TestClient


def test_health_gets_a_generated_correlation_id(client: TestClient) -> None:
    for path in ("/health", "/v1/health"):
        response = client.get(path)
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}
        correlation_id = response.headers["X-Correlation-ID"]
        assert str(UUID(correlation_id)) == correlation_id


def test_error_envelope_preserves_valid_correlation_id(client: TestClient) -> None:
    response = client.get(
        "/test/error", headers={"X-Correlation-ID": "corr-test-123"}
    )

    assert response.status_code == 409
    assert response.headers["X-Correlation-ID"] == "corr-test-123"
    assert response.json() == {
        "error": {
            "code": "test_conflict",
            "message": "Conflict for correlation test",
            "correlation_id": "corr-test-123",
        }
    }


def test_framework_routing_errors_use_the_envelope(client: TestClient) -> None:
    response = client.get("/not-a-route", headers={"X-Correlation-ID": "corr-404"})
    assert response.status_code == 404
    assert response.headers["X-Correlation-ID"] == "corr-404"
    assert response.json() == {
        "error": {
            "code": "not_found",
            "message": "Not Found",
            "correlation_id": "corr-404",
        }
    }


def test_validation_and_unhandled_errors_use_the_same_envelope(client: TestClient) -> None:
    validation = client.get("/test/validation?value=not-an-int")
    assert validation.status_code == 422
    assert validation.json()["error"]["code"] == "validation_error"
    assert validation.json()["error"]["correlation_id"] == validation.headers["X-Correlation-ID"]

    unhandled = client.get("/test/unhandled")
    assert unhandled.status_code == 500
    assert unhandled.json() == {
        "error": {
            "code": "internal_error",
            "message": "An internal error occurred",
            "correlation_id": unhandled.headers["X-Correlation-ID"],
        }
    }
    assert "sensitive internal detail" not in unhandled.text
