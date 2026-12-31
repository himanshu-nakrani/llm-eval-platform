from __future__ import annotations

import io
import logging
from unittest.mock import Mock

import pytest

import app.retention_worker as worker


@pytest.fixture(autouse=True)
def isolate_logging_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(worker.logging, "basicConfig", Mock())


class FakeEngine:
    def __init__(self) -> None:
        self.dispose_calls = 0

    def dispose(self) -> None:
        self.dispose_calls += 1


def _patch_engine(
    monkeypatch: pytest.MonkeyPatch, engine: FakeEngine
) -> tuple[object, Mock]:
    settings = object()
    get_settings = Mock(return_value=settings)
    create_engine = Mock(return_value=engine)
    monkeypatch.setattr(worker, "get_settings", get_settings)
    monkeypatch.setattr(worker, "create_db_engine", create_engine)
    return settings, create_engine


def test_once_is_required_before_engine_creation(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Arrange
    engine = FakeEngine()
    _, create_engine = _patch_engine(monkeypatch, engine)

    # Act
    with pytest.raises(SystemExit) as exit_info:
        worker.main([])

    # Assert
    assert exit_info.value.code == 2
    assert "--once is required" in capsys.readouterr().err
    create_engine.assert_not_called()
    assert engine.dispose_calls == 0


@pytest.mark.parametrize("batch_size", [1, 500])
def test_valid_bounded_batch_size_is_forwarded(
    monkeypatch: pytest.MonkeyPatch, batch_size: int
) -> None:
    # Arrange
    engine = FakeEngine()
    settings, create_engine = _patch_engine(monkeypatch, engine)
    purge = Mock(return_value={"fixture": 2, "trace": 3})
    monkeypatch.setattr(worker, "purge_expired", purge)

    # Act
    result = worker.main(["--once", "--batch-size", str(batch_size)])

    # Assert
    assert result == 0
    create_engine.assert_called_once_with(settings)
    purge.assert_called_once_with(engine=engine, batch_size=batch_size)


def test_engine_is_disposed_after_success(monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    engine = FakeEngine()
    _patch_engine(monkeypatch, engine)
    monkeypatch.setattr(
        worker, "purge_expired", Mock(return_value={"fixture": 0, "trace": 0})
    )

    # Act
    assert worker.main(["--once"]) == 0

    # Assert
    assert engine.dispose_calls == 1


def test_engine_is_disposed_when_purge_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange
    engine = FakeEngine()
    _patch_engine(monkeypatch, engine)
    failure = RuntimeError("purge failed")
    monkeypatch.setattr(worker, "purge_expired", Mock(side_effect=failure))

    # Act
    with pytest.raises(RuntimeError) as error:
        worker.main(["--once"])

    # Assert
    assert error.value is failure
    assert engine.dispose_calls == 1


def test_completion_log_contains_counts_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange
    engine = FakeEngine()
    _patch_engine(monkeypatch, engine)
    markers = [
        "fixture-resource-secret",
        "trace-resource-secret",
        "actor-secret",
        "reason-secret",
        "payload-secret",
    ]
    counts = {
        "fixture": 4,
        "trace": 5,
        "resource_ids": markers[:2],
        "actor": markers[2],
        "reason": markers[3],
        "payload": markers[4],
    }
    monkeypatch.setattr(worker, "purge_expired", Mock(return_value=counts))
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(message)s"))
    previous_level = worker.logger.level
    previous_propagate = worker.logger.propagate
    previous_disabled = worker.logger.disabled
    worker.logger.addHandler(handler)
    worker.logger.setLevel(logging.INFO)
    worker.logger.propagate = False
    worker.logger.disabled = False

    # Act
    try:
        assert worker.main(["--once"]) == 0
    finally:
        worker.logger.removeHandler(handler)
        worker.logger.setLevel(previous_level)
        worker.logger.propagate = previous_propagate
        worker.logger.disabled = previous_disabled

    # Assert
    messages = stream.getvalue()
    assert messages == "Retention expiry completed: fixtures=4 traces=5\n"
    assert all(marker not in messages for marker in markers)


@pytest.mark.parametrize("batch_size", [-1, 0, 501])
def test_out_of_range_batch_is_rejected_and_engine_is_disposed(
    monkeypatch: pytest.MonkeyPatch, batch_size: int
) -> None:
    # Arrange: the real purge boundary validates before it can use the fake engine.
    engine = FakeEngine()
    _patch_engine(monkeypatch, engine)

    # Act
    with pytest.raises(ValueError, match="batch_size must be between 1 and 500"):
        worker.main(["--once", "--batch-size", str(batch_size)])

    # Assert
    assert engine.dispose_calls == 1


def test_non_integer_batch_is_usage_error_before_engine_creation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange
    engine = FakeEngine()
    _, create_engine = _patch_engine(monkeypatch, engine)

    # Act
    with pytest.raises(SystemExit) as exit_info:
        worker.main(["--once", "--batch-size", "not-an-integer"])

    # Assert
    assert exit_info.value.code == 2
    create_engine.assert_not_called()
    assert engine.dispose_calls == 0

