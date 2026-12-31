from __future__ import annotations

from sqlalchemy.dialects.postgresql import JSONB

from app.models import Base


def test_all_required_tables_are_mapped() -> None:
    assert set(Base.metadata.tables) == {
        "span",
        "trace",
        "dataset",
        "dataset_revision",
        "case_version",
        "eval_run",
        "score",
        "review",
        "decision",
        "fixture",
        "idempotency_record",
        "case_execution",
        "calibration",
        "retention_tombstone",
    }


def test_tenant_scoped_composite_keys_match_the_contract() -> None:
    expected_keys = {
        "span": ["tenant_id", "trace_id", "span_id"],
        "trace": ["tenant_id", "trace_id"],
        "dataset": ["tenant_id", "id"],
        "dataset_revision": ["tenant_id", "dataset_id", "revision"],
        "case_version": ["tenant_id", "id", "revision"],
        "eval_run": ["tenant_id", "id"],
        "score": ["tenant_id", "run_id", "case_id", "arm", "attempt", "check_kind"],
        "review": ["tenant_id", "id"],
        "decision": ["tenant_id", "run_id"],
        "fixture": ["tenant_id", "ref"],
        "idempotency_record": ["tenant_id", "key"],
        "case_execution": ["tenant_id", "run_id", "case_id", "arm", "attempt"],
        "calibration": ["tenant_id", "id"],
        "retention_tombstone": ["tenant_id", "resource_type", "resource_id"],
    }
    for table_name, columns in expected_keys.items():
        table = Base.metadata.tables[table_name]
        assert list(table.primary_key.columns.keys()) == columns


def test_structured_contract_fields_use_jsonb() -> None:
    jsonb_columns = {
        "span": ["attributes"],
        "dataset_revision": [],
        "case_version": ["input", "expected", "permitted_refs"],
        "eval_run": ["baseline", "candidate", "gate_policy"],
        "score": ["evidence"],
        "decision": ["failed_rules", "example_case_ids"],
        "fixture": ["content"],
        "idempotency_record": ["response"],
        "case_execution": ["output", "citations", "tool_calls", "spans"],
        "calibration": ["metrics"],
        "retention_tombstone": ["dependent_run_ids"],
    }
    for table_name, column_names in jsonb_columns.items():
        table = Base.metadata.tables[table_name]
        for column_name in column_names:
            assert isinstance(table.c[column_name].type, JSONB)
