"""Initial tenant-scoped evaluation platform schema.

Revision ID: 0001_initial
Revises:
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _tenant_id() -> sa.Column:
    return sa.Column("tenant_id", sa.String(length=128), nullable=False)


def _created_at() -> sa.Column:
    return sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    )


def _updated_at() -> sa.Column:
    return sa.Column(
        "updated_at",
        sa.DateTime(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    )


def upgrade() -> None:
    op.create_table(
        "trace",
        _tenant_id(),
        sa.Column("trace_id", sa.String(length=128), nullable=False),
        sa.Column("root_span_id", sa.String(length=128), nullable=True),
        sa.Column("state", sa.String(length=32), server_default="open", nullable=False),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("app_revision", sa.String(length=128), nullable=True),
        sa.Column("pseudonymous_actor_id", sa.String(length=128), nullable=True),
        sa.Column("redaction_state", sa.String(length=32), server_default="redacted", nullable=False),
        sa.Column("payload_approved", sa.Boolean(), server_default=sa.text("FALSE"), nullable=False),
        sa.PrimaryKeyConstraint("tenant_id", "trace_id", name="pk_trace"),
        sa.CheckConstraint(
            "state IN ('open', 'complete', 'partial')",
            name="ck_trace_valid_trace_state",
        ),
    )
    op.create_index("ix_trace_state_seen", "trace", ["tenant_id", "state", "first_seen_at"])
    op.create_index("ix_trace_app_revision", "trace", ["tenant_id", "app_revision", "first_seen_at"])

    op.create_table(
        "span",
        _tenant_id(),
        sa.Column("trace_id", sa.String(length=128), nullable=False),
        sa.Column("span_id", sa.String(length=128), nullable=False),
        sa.Column("parent_id", sa.String(length=128), nullable=True),
        sa.Column("kind", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=256), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("elapsed_ms", sa.Float(), nullable=False),
        sa.Column("status", sa.String(length=64), nullable=False),
        sa.Column("attributes", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("payload_ref", sa.String(length=128), nullable=True),
        sa.Column("payload_approved", sa.Boolean(), server_default=sa.text("FALSE"), nullable=False),
        sa.Column("redaction_state", sa.String(length=32), server_default="redacted", nullable=False),
        _created_at(),
        sa.PrimaryKeyConstraint("tenant_id", "trace_id", "span_id", name="pk_span"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "trace_id"],
            ["trace.tenant_id", "trace.trace_id"],
            name="fk_span_tenant_id_trace",
        ),
        sa.CheckConstraint(
            "payload_ref IS NULL OR (payload_approved IS TRUE AND redaction_state = 'redacted')",
            name="ck_span_approved_redacted_payload",
        ),
    )
    op.create_index("ix_span_trace_started", "span", ["tenant_id", "trace_id", "started_at"])
    op.create_index("ix_span_kind_started", "span", ["tenant_id", "kind", "started_at"])

    op.create_table(
        "dataset",
        _tenant_id(),
        sa.Column("id", sa.String(length=128), nullable=False),
        sa.Column("name", sa.String(length=256), nullable=False),
        sa.Column("current_revision", sa.Integer(), server_default="0", nullable=False),
        sa.Column("created_by", sa.String(length=128), nullable=False),
        _created_at(),
        _updated_at(),
        sa.PrimaryKeyConstraint("tenant_id", "id", name="pk_dataset"),
    )
    op.create_index("ix_dataset_name", "dataset", ["tenant_id", "name"])

    op.create_table(
        "dataset_revision",
        _tenant_id(),
        sa.Column("dataset_id", sa.String(length=128), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("manifest_hash", sa.String(length=128), nullable=False),
        sa.Column("created_by", sa.String(length=128), nullable=False),
        sa.Column("case_count", sa.Integer(), server_default="0", nullable=False),
        _created_at(),
        sa.PrimaryKeyConstraint("tenant_id", "dataset_id", "revision", name="pk_dataset_revision"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "dataset_id"],
            ["dataset.tenant_id", "dataset.id"],
            name="fk_dataset_revision_tenant_id_dataset",
        ),
    )
    op.create_index(
        "ix_dataset_revision_created",
        "dataset_revision",
        ["tenant_id", "dataset_id", "created_at"],
    )

    op.create_table(
        "fixture",
        _tenant_id(),
        sa.Column("ref", sa.String(length=128), nullable=False),
        sa.Column("content", postgresql.JSONB(), nullable=False),
        sa.Column("payload_approved", sa.Boolean(), nullable=False),
        sa.Column("redaction_state", sa.String(length=32), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(length=128), nullable=False),
        _created_at(),
        sa.PrimaryKeyConstraint("tenant_id", "ref", name="pk_fixture"),
        sa.CheckConstraint(
            "payload_approved IS TRUE AND redaction_state = 'redacted'",
            name="ck_fixture_approved_redacted_fixture",
        ),
    )
    op.create_index("ix_fixture_expiry", "fixture", ["tenant_id", "expires_at"])

    op.create_table(
        "case_version",
        _tenant_id(),
        sa.Column("id", sa.String(length=128), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("dataset_id", sa.String(length=128), nullable=False),
        sa.Column("dataset_revision", sa.Integer(), nullable=False),
        sa.Column("category", sa.String(length=128), nullable=False),
        sa.Column("input", postgresql.JSONB(), nullable=False),
        sa.Column("expected", postgresql.JSONB(), nullable=False),
        sa.Column("permitted_refs", postgresql.JSONB(), nullable=False),
        sa.Column("fixture_ref", sa.String(length=128), nullable=True),
        sa.Column("source_trace_id", sa.String(length=128), nullable=True),
        sa.Column("redaction_state", sa.String(length=32), nullable=False),
        sa.Column("payload_approved", sa.Boolean(), nullable=False),
        sa.Column("mandatory", sa.Boolean(), server_default=sa.text("FALSE"), nullable=False),
        sa.Column("created_by", sa.String(length=128), nullable=False),
        _created_at(),
        sa.PrimaryKeyConstraint("tenant_id", "id", "revision", name="pk_case_version"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "dataset_id", "dataset_revision"],
            [
                "dataset_revision.tenant_id",
                "dataset_revision.dataset_id",
                "dataset_revision.revision",
            ],
            name="fk_case_version_tenant_id_dataset_revision",
        ),
        sa.CheckConstraint(
            "payload_approved IS TRUE AND redaction_state = 'redacted'",
            name="ck_case_version_approved_redacted_case",
        ),
    )
    op.create_index(
        "ix_case_dataset_revision",
        "case_version",
        ["tenant_id", "dataset_id", "dataset_revision"],
    )
    op.create_index("ix_case_category", "case_version", ["tenant_id", "category"])
    op.create_index("ix_case_source_trace", "case_version", ["tenant_id", "source_trace_id"])

    op.create_table(
        "eval_run",
        _tenant_id(),
        sa.Column("id", sa.String(length=128), nullable=False),
        sa.Column("dataset_id", sa.String(length=128), nullable=False),
        sa.Column("dataset_revision", sa.Integer(), nullable=False),
        sa.Column("baseline", postgresql.JSONB(), nullable=False),
        sa.Column("candidate", postgresql.JSONB(), nullable=False),
        sa.Column("rubric_revision", sa.Integer(), nullable=False),
        sa.Column("grader_revision", sa.String(length=128), nullable=False),
        sa.Column("gate_policy_revision", sa.Integer(), nullable=False),
        sa.Column("gate_policy", postgresql.JSONB(), nullable=False),
        sa.Column("app_revision", sa.String(length=128), nullable=True),
        sa.Column("state", sa.String(length=32), server_default="queued", nullable=False),
        sa.Column("expected_cases", sa.Integer(), server_default="0", nullable=False),
        sa.Column("completed_cases", sa.Integer(), server_default="0", nullable=False),
        sa.Column("non_replayable", sa.Boolean(), server_default=sa.text("FALSE"), nullable=False),
        sa.Column("created_by", sa.String(length=128), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        _created_at(),
        _updated_at(),
        sa.PrimaryKeyConstraint("tenant_id", "id", name="pk_eval_run"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "dataset_id", "dataset_revision"],
            [
                "dataset_revision.tenant_id",
                "dataset_revision.dataset_id",
                "dataset_revision.revision",
            ],
            name="fk_eval_run_tenant_id_dataset_revision",
        ),
        sa.CheckConstraint(
            "state IN ('queued', 'running', 'complete', 'failed')",
            name="ck_eval_run_valid_run_state",
        ),
    )
    op.create_index(
        "ix_eval_run_state_created", "eval_run", ["tenant_id", "state", "created_at"]
    )
    op.create_index(
        "ix_eval_run_dataset",
        "eval_run",
        ["tenant_id", "dataset_id", "dataset_revision"],
    )

    op.create_table(
        "score",
        _tenant_id(),
        sa.Column("run_id", sa.String(length=128), nullable=False),
        sa.Column("case_id", sa.String(length=128), nullable=False),
        sa.Column("case_revision", sa.Integer(), nullable=False),
        sa.Column("arm", sa.String(length=32), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("check_kind", sa.String(length=32), nullable=False),
        sa.Column("grader_revision", sa.String(length=128), nullable=False),
        sa.Column("value", sa.Float(), nullable=False),
        sa.Column("evidence", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        _created_at(),
        sa.PrimaryKeyConstraint(
            "tenant_id",
            "run_id",
            "case_id",
            "arm",
            "attempt",
            "check_kind",
            name="pk_score",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "run_id"],
            ["eval_run.tenant_id", "eval_run.id"],
            name="fk_score_tenant_id_eval_run",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "case_id", "case_revision"],
            ["case_version.tenant_id", "case_version.id", "case_version.revision"],
            name="fk_score_tenant_id_case_version",
        ),
        sa.CheckConstraint(
            "arm IN ('baseline', 'candidate')", name="ck_score_valid_score_arm"
        ),
        sa.CheckConstraint(
            "check_kind IN ('deterministic', 'model', 'human')",
            name="ck_score_valid_score_check_kind",
        ),
    )
    op.create_index("ix_score_run_case", "score", ["tenant_id", "run_id", "case_id"])
    op.create_index("ix_score_run_arm", "score", ["tenant_id", "run_id", "arm"])

    op.create_table(
        "review",
        _tenant_id(),
        sa.Column("id", sa.String(length=128), nullable=False),
        sa.Column("run_id", sa.String(length=128), nullable=False),
        sa.Column("case_id", sa.String(length=128), nullable=False),
        sa.Column("reviewer_id", sa.String(length=128), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("adjudicated_value", sa.String(length=16), nullable=False),
        _created_at(),
        sa.PrimaryKeyConstraint("tenant_id", "id", name="pk_review"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "run_id"],
            ["eval_run.tenant_id", "eval_run.id"],
            name="fk_review_tenant_id_eval_run",
        ),
        sa.CheckConstraint(
            "adjudicated_value IN ('pass', 'fail')",
            name="ck_review_valid_adjudicated_value",
        ),
    )
    op.create_index("ix_review_run_case", "review", ["tenant_id", "run_id", "case_id"])
    op.create_index(
        "ix_review_reviewer_created", "review", ["tenant_id", "reviewer_id", "created_at"]
    )

    op.create_table(
        "decision",
        _tenant_id(),
        sa.Column("run_id", sa.String(length=128), nullable=False),
        sa.Column("policy_revision", sa.Integer(), nullable=False),
        sa.Column("decision", sa.String(length=32), nullable=False),
        sa.Column("failed_rules", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("example_case_ids", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("completed", sa.Integer(), nullable=False),
        sa.Column("expected", sa.Integer(), nullable=False),
        _created_at(),
        sa.PrimaryKeyConstraint("tenant_id", "run_id", name="pk_decision"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "run_id"],
            ["eval_run.tenant_id", "eval_run.id"],
            name="fk_decision_tenant_id_eval_run",
        ),
        sa.CheckConstraint(
            "decision IN ('pending', 'allowed', 'blocked', 'needs_review')",
            name="ck_decision_valid_decision",
        ),
    )
    op.create_index("ix_decision_created", "decision", ["tenant_id", "created_at"])

    op.create_table(
        "idempotency_record",
        _tenant_id(),
        sa.Column("key", sa.String(length=255), nullable=False),
        sa.Column("request_hash", sa.String(length=64), nullable=False),
        sa.Column("response", postgresql.JSONB(), nullable=False),
        sa.Column("status_code", sa.Integer(), nullable=False),
        _created_at(),
        sa.PrimaryKeyConstraint("tenant_id", "key", name="pk_idempotency_record"),
    )
    op.create_index(
        "ix_idempotency_created", "idempotency_record", ["tenant_id", "created_at"]
    )

    op.create_table(
        "case_execution",
        _tenant_id(),
        sa.Column("run_id", sa.String(length=128), nullable=False),
        sa.Column("case_id", sa.String(length=128), nullable=False),
        sa.Column("case_revision", sa.Integer(), nullable=False),
        sa.Column("arm", sa.String(length=32), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(length=32), server_default="queued", nullable=False),
        sa.Column("request_hash", sa.String(length=64), nullable=False),
        sa.Column("output", postgresql.JSONB(), nullable=True),
        sa.Column("citations", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("abstained", sa.Boolean(), nullable=True),
        sa.Column("tool_calls", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("spans", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("latency_ms", sa.Float(), nullable=True),
        sa.Column("cost", sa.Float(), nullable=True),
        sa.Column("tokens_in", sa.Integer(), nullable=True),
        sa.Column("tokens_out", sa.Integer(), nullable=True),
        sa.Column("provider_error", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        _created_at(),
        _updated_at(),
        sa.PrimaryKeyConstraint(
            "tenant_id",
            "run_id",
            "case_id",
            "arm",
            "attempt",
            name="pk_case_execution",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "run_id"],
            ["eval_run.tenant_id", "eval_run.id"],
            name="fk_case_execution_tenant_id_eval_run",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "case_id", "case_revision"],
            ["case_version.tenant_id", "case_version.id", "case_version.revision"],
            name="fk_case_execution_tenant_id_case_version",
        ),
        sa.CheckConstraint(
            "arm IN ('baseline', 'candidate')",
            name="ck_case_execution_valid_execution_arm",
        ),
        sa.CheckConstraint(
            "state IN ('queued', 'running', 'complete', 'failed')",
            name="ck_case_execution_valid_execution_state",
        ),
    )
    op.create_index(
        "ix_case_execution_run_state",
        "case_execution",
        ["tenant_id", "run_id", "state"],
    )

    op.create_table(
        "calibration",
        _tenant_id(),
        sa.Column("id", sa.String(length=128), nullable=False),
        sa.Column("grader_revision", sa.String(length=128), nullable=False),
        sa.Column("rubric_revision", sa.Integer(), nullable=False),
        sa.Column("metrics", postgresql.JSONB(), nullable=False),
        sa.Column("sample_size", sa.Integer(), nullable=False),
        sa.Column("held_out_agreement", sa.Float(), nullable=True),
        sa.Column("created_by", sa.String(length=128), nullable=False),
        _created_at(),
        sa.PrimaryKeyConstraint("tenant_id", "id", name="pk_calibration"),
    )
    op.create_index(
        "ix_calibration_pins",
        "calibration",
        ["tenant_id", "grader_revision", "rubric_revision"],
    )


def downgrade() -> None:
    op.drop_index("ix_calibration_pins", table_name="calibration")
    op.drop_table("calibration")
    op.drop_index("ix_case_execution_run_state", table_name="case_execution")
    op.drop_table("case_execution")
    op.drop_index("ix_idempotency_created", table_name="idempotency_record")
    op.drop_table("idempotency_record")
    op.drop_index("ix_decision_created", table_name="decision")
    op.drop_table("decision")
    op.drop_index("ix_review_reviewer_created", table_name="review")
    op.drop_index("ix_review_run_case", table_name="review")
    op.drop_table("review")
    op.drop_index("ix_score_run_arm", table_name="score")
    op.drop_index("ix_score_run_case", table_name="score")
    op.drop_table("score")
    op.drop_index("ix_eval_run_dataset", table_name="eval_run")
    op.drop_index("ix_eval_run_state_created", table_name="eval_run")
    op.drop_table("eval_run")
    op.drop_index("ix_case_source_trace", table_name="case_version")
    op.drop_index("ix_case_category", table_name="case_version")
    op.drop_index("ix_case_dataset_revision", table_name="case_version")
    op.drop_table("case_version")
    op.drop_index("ix_fixture_expiry", table_name="fixture")
    op.drop_table("fixture")
    op.drop_index("ix_dataset_revision_created", table_name="dataset_revision")
    op.drop_table("dataset_revision")
    op.drop_index("ix_dataset_name", table_name="dataset")
    op.drop_table("dataset")
    op.drop_index("ix_span_kind_started", table_name="span")
    op.drop_index("ix_span_trace_started", table_name="span")
    op.drop_table("span")
    op.drop_index("ix_trace_app_revision", table_name="trace")
    op.drop_index("ix_trace_state_seen", table_name="trace")
    op.drop_table("trace")
