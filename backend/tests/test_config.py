from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.config import DEFAULT_DATABASE_URL, Settings


def test_default_database_is_postgresql(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    settings = Settings(_env_file=None, llm_eval_api_keys={})
    assert settings.database_url == DEFAULT_DATABASE_URL
    assert settings.database_url.startswith("postgresql")


def test_sqlite_is_rejected_instead_of_used_as_a_fallback() -> None:
    with pytest.raises(ValidationError, match="PostgreSQL"):
        Settings(
            _env_file=None,
            database_url="sqlite:///llm-eval.db",
            llm_eval_api_keys={},
        )


def test_api_key_configuration_must_map_keys_to_tenant_and_roles() -> None:
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            database_url=DEFAULT_DATABASE_URL,
            llm_eval_api_keys='{"key": {"tenant_id": "tenant-a"}}',
        )
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            database_url=DEFAULT_DATABASE_URL,
            llm_eval_api_keys='["not-an-object"]',
        )
