from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.config import Settings, require_database_url
from app.database import create_db_engine

VALID_DATABASE_URL = (
    "postgresql+psycopg://llm_eval:llm_eval@localhost:5432/llm_eval_sec_config"
)


@pytest.fixture(autouse=True)
def clear_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)


def test_database_url_is_optional_until_a_connection_is_attempted() -> None:
    settings = Settings(_env_file=None, llm_eval_api_keys={})

    assert settings.database_url is None
    with pytest.raises(ValueError, match="DATABASE_URL is required"):
        require_database_url(settings)


def test_database_engine_requires_an_explicit_url() -> None:
    settings = Settings(_env_file=None, llm_eval_api_keys={})

    with pytest.raises(ValueError, match="DATABASE_URL is required"):
        create_db_engine(settings)


def test_valid_postgresql_url_builds_a_database_engine() -> None:
    settings = Settings(
        _env_file=None,
        database_url=VALID_DATABASE_URL,
        llm_eval_api_keys={},
    )

    assert require_database_url(settings) == VALID_DATABASE_URL
    engine = create_db_engine(settings)
    try:
        assert engine.url.get_backend_name() == "postgresql"
        assert engine.url.database == "llm_eval_sec_config"
    finally:
        engine.dispose()


def test_sqlite_is_rejected_instead_of_used_as_a_fallback() -> None:
    with pytest.raises(ValidationError, match="PostgreSQL"):
        Settings(
            _env_file=None,
            database_url="sqlite:///llm-eval.db",
            llm_eval_api_keys={},
        )


def test_connection_boundary_rechecks_the_postgresql_url() -> None:
    settings = Settings(_env_file=None, llm_eval_api_keys={}).model_copy(
        update={"database_url": "sqlite:///llm-eval.db"}
    )

    with pytest.raises(ValueError, match="PostgreSQL"):
        require_database_url(settings)


def test_api_key_configuration_must_map_keys_to_tenant_and_roles() -> None:
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            llm_eval_api_keys='{"key": {"tenant_id": "tenant-a"}}',
        )
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            llm_eval_api_keys='["not-an-object"]',
        )
