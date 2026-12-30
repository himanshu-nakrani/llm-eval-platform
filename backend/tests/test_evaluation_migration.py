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
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateSchema, DropSchema

from app.config import get_settings
from app.models import Decision


_BACKEND = Path(__file__).parents[1]


def _base_migration_url() -> URL:
    raw_url = os.environ.get("LLM_EVAL_TEST_DATABASE_URL")
    if raw_url is None or not raw_url.strip():
        raise pytest.UsageError(
            "LLM_EVAL_TEST_DATABASE_URL is required for migration tests; "
            "set it to a PostgreSQL URL for a disposable test database"
        )
    return make_url(raw_url)


def _public_schema_snapshot(connection) -> set[tuple[str, ...]]:
    rows = connection.execute(
        text(
            """
            SELECT 'schema', n.oid::text, n.nspname, pg_get_userbyid(n.nspowner)
            FROM pg_namespace AS n
            WHERE n.nspname = 'public'
            UNION ALL
            SELECT 'relation', c.oid::text, c.relname, pg_get_userbyid(c.relowner)
            FROM pg_class AS c
            JOIN pg_namespace AS n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public'
            """
        )
    )
    return {tuple(row) for row in rows}


@pytest.fixture
def migration_engine(monkeypatch: pytest.MonkeyPatch) -> Iterator[Engine]:
    base_url = _base_migration_url()
    schema_name = f"eval_migration_{uuid4().hex}"
    admin_engine = create_engine(base_url, pool_pre_ping=True)
    engine: Engine | None = None
    schema_created = False
    try:
        with admin_engine.begin() as connection:
            public_schema_before = _public_schema_snapshot(connection)
            connection.execute(CreateSchema(schema_name))
        schema_created = True

        derived_url = base_url.set(
            query={**base_url.query, "options": f"-csearch_path={schema_name}"}
        )
        derived_url_string = derived_url.render_as_string(hide_password=False)
        engine = create_engine(derived_url, pool_pre_ping=True)
        monkeypatch.setenv("DATABASE_URL", derived_url_string)
        monkeypatch.setenv("LLM_EVAL_TEST_DATABASE_URL", derived_url_string)
        get_settings.cache_clear()
        with engine.connect() as connection:
            current_schema = connection.execute(text("SELECT current_schema()")).scalar_one()
            assert current_schema == schema_name
        yield engine
    finally:
        try:
            if schema_created:
                with admin_engine.begin() as connection:
                    connection.execute(DropSchema(schema_name, cascade=True))
                with admin_engine.connect() as connection:
                    schema_exists = connection.execute(
                        text(
                            "SELECT EXISTS ("
                            "SELECT 1 FROM pg_namespace WHERE nspname = :schema_name"
                            ")"
                        ),
                        {"schema_name": schema_name},
                    ).scalar_one()
                    assert schema_exists is False
                    assert _public_schema_snapshot(connection) == public_schema_before
        finally:
            if engine is not None:
                engine.dispose()
            admin_engine.dispose()
            get_settings.cache_clear()


def _alembic_config(database_url: URL) -> Config:
    config = Config(str(_BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(_BACKEND / "alembic"))
    config.set_main_option(
        "sqlalchemy.url",
        database_url.render_as_string(hide_password=False).replace("%", "%%"),
    )
    return config


def test_migration_url_requires_explicit_test_database(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LLM_EVAL_TEST_DATABASE_URL", raising=False)
    with pytest.raises(pytest.UsageError, match="LLM_EVAL_TEST_DATABASE_URL"):
        _base_migration_url()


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
    config = _alembic_config(migration_engine.url)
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


def test_calibration_prompt_pins_upgrade_legacy_rows_and_downgrade(
    migration_engine: Engine,
) -> None:
    config = _alembic_config(migration_engine.url)
    command.upgrade(config, "0003_decision_initiator")
    with migration_engine.begin() as connection:
        connection.execute(
            text(
                """
                INSERT INTO calibration
                    (tenant_id, id, grader_revision, rubric_revision, metrics,
                     sample_size, held_out_agreement, created_by)
                VALUES
                    ('tenant-a', 'calibration-legacy', 'grader-1', 3,
                     '{"automated_quality_approval": true}'::jsonb,
                     100, 1.0, 'reviewer')
                """
            )
        )

    command.upgrade(config, "0004_calibration_prompt_pins")
    columns = {
        column["name"]: column
        for column in inspect(migration_engine).get_columns("calibration")
    }
    assert columns["baseline_prompt_revision"]["nullable"] is True
    assert columns["candidate_prompt_revision"]["nullable"] is True
    with migration_engine.connect() as connection:
        legacy = connection.execute(
            text(
                "SELECT baseline_prompt_revision, candidate_prompt_revision "
                "FROM calibration WHERE tenant_id = 'tenant-a' "
                "AND id = 'calibration-legacy'"
            )
        ).one()
        assert tuple(legacy) == (None, None)
        connection.execute(
            text(
                """
                INSERT INTO calibration
                    (tenant_id, id, grader_revision, rubric_revision,
                     baseline_prompt_revision, candidate_prompt_revision, metrics,
                     sample_size, held_out_agreement, created_by)
                VALUES
                    ('tenant-a', 'calibration-pinned', 'grader-1', 3,
                     'prompt-1', 'prompt-2',
                     '{"automated_quality_approval": true}'::jsonb,
                     100, 1.0, 'reviewer')
                """
            )
        )
        connection.commit()
    indexes = {
        index["name"]: index["column_names"]
        for index in inspect(migration_engine).get_indexes("calibration")
    }
    assert indexes["ix_calibration_pins"] == [
        "tenant_id",
        "grader_revision",
        "rubric_revision",
        "baseline_prompt_revision",
        "candidate_prompt_revision",
    ]

    command.downgrade(config, "0003_decision_initiator")
    columns = {
        column["name"]
        for column in inspect(migration_engine).get_columns("calibration")
    }
    assert "baseline_prompt_revision" not in columns
    assert "candidate_prompt_revision" not in columns
    indexes = {
        index["name"]: index["column_names"]
        for index in inspect(migration_engine).get_indexes("calibration")
    }
    assert indexes["ix_calibration_pins"] == [
        "tenant_id",
        "grader_revision",
        "rubric_revision",
    ]
