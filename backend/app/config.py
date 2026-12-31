from __future__ import annotations

import json
from functools import lru_cache
from typing import Any, Mapping

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url


class ApiKeyEntry(BaseModel):
    """Server-side identity configuration for one API key."""

    model_config = ConfigDict(extra="forbid")

    tenant_id: str = Field(min_length=1, max_length=128)
    roles: frozenset[str]

    @field_validator("roles")
    @classmethod
    def validate_roles(cls, roles: frozenset[str]) -> frozenset[str]:
        if any(not role or not role.strip() for role in roles):
            raise ValueError("API-key roles must be non-empty strings")
        return frozenset(role.strip() for role in roles)


@lru_cache(maxsize=16)
def parse_api_keys(raw: str) -> dict[str, ApiKeyEntry]:
    """Parse and validate the LLM_EVAL_API_KEYS JSON object."""

    try:
        value = json.loads(raw)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValueError("LLM_EVAL_API_KEYS must be a valid JSON object") from exc

    if not isinstance(value, dict):
        raise ValueError("LLM_EVAL_API_KEYS must be a JSON object")

    entries: dict[str, ApiKeyEntry] = {}
    for key, entry in value.items():
        if not isinstance(key, str) or not key:
            raise ValueError("LLM_EVAL_API_KEYS keys must be non-empty strings")
        if not isinstance(entry, dict):
            raise ValueError("Each LLM_EVAL_API_KEYS entry must be an object")
        entries[key] = ApiKeyEntry.model_validate(entry)
    return entries


def ensure_postgresql_url(value: str) -> str:
    """Reject non-PostgreSQL URLs instead of falling back to another database."""

    try:
        url = make_url(value)
    except Exception as exc:
        raise ValueError("DATABASE_URL must be a valid PostgreSQL URL") from exc
    if url.get_backend_name() != "postgresql" or not url.database:
        raise ValueError(
            "DATABASE_URL must be a PostgreSQL URL, for example "
            "postgresql+psycopg://user:password@host:5432/database"
        )
    return value


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "llm-eval-platform"
    environment: str = "development"
    database_url: str | None = None
    llm_eval_api_keys: str = "{}"
    payload_ttl_days: int = Field(default=7, gt=0)
    trace_ttl_days: int = Field(default=30, gt=0)
    trace_partial_after_seconds: int = Field(default=120, gt=0)

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return ensure_postgresql_url(value)

    @field_validator("llm_eval_api_keys", mode="before")
    @classmethod
    def validate_api_keys(cls, value: Any) -> str:
        if isinstance(value, Mapping):
            raw = json.dumps(value, separators=(",", ":"))
        elif isinstance(value, str):
            raw = value
        else:
            raise ValueError("LLM_EVAL_API_KEYS must be a JSON object")
        parse_api_keys(raw)
        return raw

    @property
    def api_key_entries(self) -> dict[str, ApiKeyEntry]:
        return parse_api_keys(self.llm_eval_api_keys)


def require_database_url(settings: Settings) -> str:
    """Require an explicit PostgreSQL URL at the connection boundary."""

    value = settings.database_url
    if value is None or not value.strip():
        raise ValueError(
            "DATABASE_URL is required; set it to a valid PostgreSQL URL "
            "before connecting or running migrations"
        )
    return ensure_postgresql_url(value)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
