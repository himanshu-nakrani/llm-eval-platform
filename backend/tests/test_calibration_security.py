from __future__ import annotations

from typing import Any

import pytest

from app.auth import Identity
from app.calibration_routes import get_latest_calibration
from app.errors import APIError


class RecordingSession:
    """Record lookup attempts without requiring a database."""

    def __init__(self) -> None:
        self.queries = 0

    def scalar(self, _statement: Any) -> None:
        self.queries += 1
        return None


@pytest.fixture
def session() -> RecordingSession:
    return RecordingSession()


@pytest.fixture
def identity() -> Identity:
    return Identity(
        tenant_id="tenant-a",
        roles=frozenset({"reviewer", "reader"}),
        reviewer_id="reviewer-a",
    )


def pins() -> dict[str, str | int]:
    return {
        "grader_revision": "grader-v1",
        "rubric_revision": 3,
        "baseline_prompt_revision": "baseline-v1",
        "candidate_prompt_revision": "candidate-v1",
    }


def test_ordinary_pins_reach_the_exact_calibration_lookup(
    session: RecordingSession, identity: Identity
) -> None:
    with pytest.raises(APIError) as caught:
        get_latest_calibration(**pins(), identity=identity, session=session)

    assert caught.value.status_code == 404
    assert session.queries == 1


@pytest.mark.parametrize(
    "field",
    ["grader_revision", "baseline_prompt_revision", "candidate_prompt_revision"],
)
@pytest.mark.parametrize(
    "marker",
    ["sk-live-rawSecret123", "api_key=raw-string-key", "person@example.com"],
)
@pytest.mark.xfail(
    reason=(
        "TESTGEN-CALIB-001: credential-shaped calibration pins must be "
        "rejected before lookup and must not enter query URLs"
    ),
    strict=True,
)
def test_credential_shaped_pins_are_rejected_before_calibration_lookup(
    session: RecordingSession,
    identity: Identity,
    field: str,
    marker: str,
) -> None:
    request_pins = pins()
    request_pins[field] = marker

    with pytest.raises(APIError) as caught:
        get_latest_calibration(**request_pins, identity=identity, session=session)

    assert caught.value.status_code == 422
    assert session.queries == 0
    assert marker not in str(caught.value)
