from __future__ import annotations

from collections.abc import Iterator
import os
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine, URL, make_url
from sqlalchemy.schema import CreateSchema, DropSchema

from app.config import get_settings

_BACKEND = Path(__file__).parents[1]


def _base_migration_url() -> URL:
    raw_url = os.environ.get("LLM_EVAL_TEST_DATABASE_URL")
    if raw_url is None or not raw_url.strip():
        raise pytest.UsageError("LLM_EVAL_TEST_DATABASE_URL is required for migration tests")
    return make_url(raw_url)


@pytest.fixture
def migration_engine(monkeypatch: pytest.MonkeyPatch) -> Iterator[Engine]:
    base_url = _base_migration_url()
    schema_name = f"retention_migration_{uuid4().hex}"
    admin_engine = create_engine(base_url, pool_pre_ping=True)
    engine: Engine | None = None
    try:
        with admin_engine.begin() as connection:
            connection.execute(CreateSchema(schema_name))
        derived_url = base_url.set(
            query={**base_url.query, "options": f"-csearch_path={schema_name}"}
        )
        derived = derived_url.render_as_string(hide_password=False)
        engine = create_engine(derived_url, pool_pre_ping=True)
        monkeypatch.setenv("DATABASE_URL", derived)
        monkeypatch.setenv("LLM_EVAL_TEST_DATABASE_URL", derived)
        get_settings.cache_clear()
        yield engine
    finally:
        with admin_engine.begin() as connection:
            connection.execute(DropSchema(schema_name, cascade=True))
        if engine is not None:
            engine.dispose()
        admin_engine.dispose()
        get_settings.cache_clear()


def _config(url: URL) -> Config:
    config = Config(str(_BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(_BACKEND / "alembic"))
    config.set_main_option(
        "sqlalchemy.url", url.render_as_string(hide_password=False).replace("%", "%%")
    )
    return config


def test_retention_migration_preserves_fixture_expiry_and_downgrades(migration_engine: Engine) -> None:
    config = _config(migration_engine.url)
    command.upgrade(config, "0004_calibration_prompt_pins")
    original_fixture_expiry = "2020-01-03 04:05:06+00"
    with migration_engine.begin() as connection:
        connection.execute(
            text(
                """
                INSERT INTO trace (tenant_id, trace_id, first_seen_at, last_seen_at)
                VALUES ('tenant-a', 'legacy-trace', '2020-01-01 00:00:00+00',
                        '2020-01-02 00:00:00+00')
                """
            )
        )
        connection.execute(
            text(
                """
                INSERT INTO fixture
                    (tenant_id, ref, content, payload_approved, redaction_state,
                     expires_at, created_by)
                VALUES
                    ('tenant-a', :ref, '{\"value\":\"fictitious\"}'::jsonb,
                     TRUE, 'redacted', :expires_at, 'test')
                """
            ),
            {"ref": "sha256:" + "0" * 64, "expires_at": original_fixture_expiry},
        )

    command.upgrade(config, "0005_retention")
    with migration_engine.connect() as connection:
        trace_expiry = connection.execute(
            text("SELECT expires_at FROM trace WHERE tenant_id = 'tenant-a' AND trace_id = 'legacy-trace'")
        ).scalar_one()
        assert trace_expiry.isoformat() == "2020-01-31T00:00:00+00:00"
        fixture_expiry = connection.execute(
            text("SELECT expires_at FROM fixture WHERE tenant_id = 'tenant-a'")
        ).scalar_one()
        assert fixture_expiry.isoformat() == "2020-01-03T04:05:06+00:00"
        connection.execute(
            text(
                """
                INSERT INTO retention_tombstone
                    (tenant_id, resource_type, resource_id, reason, actor, dependent_run_ids)
                VALUES
                    ('tenant-a', 'fixture', :ref, 'reviewer_request', 'reviewer',
                     '[\"run-1\"]'::jsonb)
                """
            ),
            {"ref": "sha256:" + "0" * 64},
        )
        connection.commit()

    trace_columns = {column["name"]: column for column in inspect(migration_engine).get_columns("trace")}
    assert trace_columns["expires_at"]["nullable"] is False
    assert inspect(migration_engine).has_table("retention_tombstone")
    tombstone_columns = {
        column["name"] for column in inspect(migration_engine).get_columns("retention_tombstone")
    }
    assert tombstone_columns == {
        "tenant_id",
        "resource_type",
        "resource_id",
        "reason",
        "actor",
        "dependent_run_ids",
        "created_at",
    }

    command.downgrade(config, "0004_calibration_prompt_pins")
    assert not inspect(migration_engine).has_table("retention_tombstone")
    assert "expires_at" not in {
        column["name"] for column in inspect(migration_engine).get_columns("trace")
    }
    with migration_engine.connect() as connection:
        assert connection.execute(
            text("SELECT expires_at FROM fixture WHERE tenant_id = 'tenant-a'")
        ).scalar_one().isoformat() == "2020-01-03T04:05:06+00:00"
