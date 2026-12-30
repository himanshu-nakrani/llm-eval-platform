from __future__ import annotations

from collections.abc import Iterator
import os
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Decision


_MIGRATION_URL = os.environ.get(
    "LLM_EVAL_MIGRATION_DATABASE_URL",
    "postgresql+psycopg://llm_eval:llm_eval@localhost:5432/llm_eval_sec_eval_migration",
)
_BACKEND = Path(__file__).parents[1]


@pytest.fixture
def migration_engine(monkeypatch: pytest.MonkeyPatch) -> Iterator[Engine]:
    engine = create_engine(_MIGRATION_URL, pool_pre_ping=True)
    try:
        with engine.connect():
            pass
    except SQLAlchemyError:
        engine.dispose()
        pytest.skip("PostgreSQL migration test database is unavailable")

    monkeypatch.setenv("DATABASE_URL", _MIGRATION_URL)
    monkeypatch.setenv("LLM_EVAL_TEST_DATABASE_URL", _MIGRATION_URL)
    get_settings.cache_clear()
    with engine.begin() as connection:
        connection.execute(text("DROP SCHEMA public CASCADE"))
        connection.execute(text("CREATE SCHEMA public"))
    try:
        yield engine
    finally:
        with engine.begin() as connection:
            connection.execute(text("DROP SCHEMA public CASCADE"))
            connection.execute(text("CREATE SCHEMA public"))
        get_settings.cache_clear()
        engine.dispose()


def _alembic_config() -> Config:
    config = Config(str(_BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(_BACKEND / "alembic"))
    config.set_main_option("sqlalchemy.url", _MIGRATION_URL.replace("%", "%%"))
    return config


def _seed_run(connection, run_id: str, creator: str) -> None:
    connection.execute(
        text(
            """
            INSERT INTO dataset (tenant_id, id, name, created_by)
            VALUES ('tenant-a', :dataset_id, :dataset_id, 'test')
            """
        ),
        {"dataset_id": f"dataset-{run_id}"},
    )
    connection.execute(
        text(
            """
            INSERT INTO dataset_revision
                (tenant_id, dataset_id, revision, manifest_hash, created_by, case_count)
            VALUES
                ('tenant-a', :dataset_id, 1, 'manifest', 'test', 0)
            """
        ),
        {"dataset_id": f"dataset-{run_id}"},
    )
    connection.execute(
        text(
            """
            INSERT INTO eval_run
                (tenant_id, id, dataset_id, dataset_revision, baseline, candidate,
                 rubric_revision, grader_revision, gate_policy_revision, gate_policy,
                 created_by)
            VALUES
                ('tenant-a', :run_id, :dataset_id, 1, '{}'::jsonb, '{}'::jsonb,
                 1, 'grader-1', 1, '{}'::jsonb, :creator)
            """
        ),
        {
            "run_id": run_id,
            "dataset_id": f"dataset-{run_id}",
            "creator": creator,
        },
    )


def test_decision_initiator_upgrade_backfill_default_and_downgrade(
    migration_engine: Engine,
) -> None:
    config = _alembic_config()
    command.upgrade(config, "0002_decision_actor")
    with migration_engine.begin() as connection:
        _seed_run(connection, "run-1", "owner-1")
        _seed_run(connection, "run-2", "owner-2")
        connection.execute(
            text(
                """
                INSERT INTO decision
                    (tenant_id, run_id, policy_revision, decision, failed_rules,
                     example_case_ids, completed, expected)
                VALUES
                    ('tenant-a', 'run-1', 1, 'allowed', '[]'::jsonb,
                     '[]'::jsonb, 0, 0)
                """
            )
        )

    command.upgrade(config, "0003_decision_initiator")
    with migration_engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT initiated_by, created_by FROM decision "
                "WHERE tenant_id = 'tenant-a' AND run_id = 'run-1'"
            )
        ).one()
        assert row.initiated_by == "owner-1"
        assert row.created_by == "system:eval-runner"
    columns = {column["name"]: column for column in inspect(migration_engine).get_columns("decision")}
    assert columns["initiated_by"]["nullable"] is False
    assert columns["identifiers_withheld"]["nullable"] is False
    execution_columns = {
        column["name"] for column in inspect(migration_engine).get_columns("case_execution")
    }
    assert "identifiers_withheld" in execution_columns

    with Session(migration_engine) as session:
        with session.begin():
            session.add(
                Decision(
                    tenant_id="tenant-a",
                    run_id="run-2",
                    policy_revision=1,
                    decision="allowed",
                    failed_rules=[],
                    example_case_ids=[],
                    completed=0,
                    expected=0,
                    initiated_by="owner-2",
                )
            )
        stored = session.query(Decision).filter_by(tenant_id="tenant-a", run_id="run-2").one()
        assert stored.created_by == "system:eval-runner"
        assert stored.initiated_by == "owner-2"
        assert stored.identifiers_withheld is False

    command.downgrade(config, "0002_decision_actor")
    decision_columns = {
        column["name"] for column in inspect(migration_engine).get_columns("decision")
    }
    assert "initiated_by" not in decision_columns
    assert "identifiers_withheld" not in decision_columns
    assert "identifiers_withheld" not in {
        column["name"] for column in inspect(migration_engine).get_columns("case_execution")
    }
