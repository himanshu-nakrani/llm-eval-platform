from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    PrimaryKeyConstraint,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, declared_attr, mapped_column


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(column_0_label)s",
            "uq": "uq_%(table_name)s_%(column_0_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        }
    )


class TenantMixin:
    @declared_attr
    def tenant_id(cls) -> Mapped[str]:
        return mapped_column(String(128), nullable=False)


class CreatedAtMixin:
    @declared_attr
    def created_at(cls) -> Mapped[datetime]:
        return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class UpdatedAtMixin:
    @declared_attr
    def updated_at(cls) -> Mapped[datetime]:
        return mapped_column(
            DateTime(timezone=True),
            server_default=func.now(),
            onupdate=func.now(),
            nullable=False,
        )


class Span(TenantMixin, CreatedAtMixin, Base):
    __tablename__ = "span"
    __table_args__ = (
        PrimaryKeyConstraint("tenant_id", "trace_id", "span_id", name="pk_span"),
        CheckConstraint(
            "payload_ref IS NULL OR (payload_approved IS TRUE AND redaction_state = 'redacted')",
            name="approved_redacted_payload",
        ),
        Index("ix_span_trace_started", "tenant_id", "trace_id", "started_at"),
        Index("ix_span_kind_started", "tenant_id", "kind", "started_at"),
        ForeignKeyConstraint(
            ["tenant_id", "trace_id"],
            ["trace.tenant_id", "trace.trace_id"],
        ),
    )

    trace_id: Mapped[str] = mapped_column(String(128))
    span_id: Mapped[str] = mapped_column(String(128))
    parent_id: Mapped[str | None] = mapped_column(String(128))
    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    elapsed_ms: Mapped[float] = mapped_column(Float, nullable=False)
    status: Mapped[str] = mapped_column(String(64), nullable=False)
    attributes: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    payload_ref: Mapped[str | None] = mapped_column(String(128))
    payload_approved: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("FALSE")
    )
    redaction_state: Mapped[str] = mapped_column(
        String(32), nullable=False, default="redacted", server_default="redacted"
    )


class Trace(TenantMixin, Base):
    __tablename__ = "trace"
    __table_args__ = (
        PrimaryKeyConstraint("tenant_id", "trace_id", name="pk_trace"),
        CheckConstraint(
            "state IN ('open', 'complete', 'partial')", name="valid_trace_state"
        ),
        Index("ix_trace_state_seen", "tenant_id", "state", "first_seen_at"),
        Index("ix_trace_app_revision", "tenant_id", "app_revision", "first_seen_at"),
        Index("ix_trace_expiry", "tenant_id", "expires_at"),
    )

    trace_id: Mapped[str] = mapped_column(String(128))
    root_span_id: Mapped[str | None] = mapped_column(String(128))
    state: Mapped[str] = mapped_column(
        String(32), nullable=False, default="open", server_default="open"
    )
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=text("NOW() + INTERVAL '30 days'"),
        nullable=False,
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    app_revision: Mapped[str | None] = mapped_column(String(128))
    pseudonymous_actor_id: Mapped[str | None] = mapped_column(String(128))
    redaction_state: Mapped[str] = mapped_column(
        String(32), nullable=False, default="redacted", server_default="redacted"
    )
    payload_approved: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("FALSE")
    )


class Dataset(TenantMixin, CreatedAtMixin, UpdatedAtMixin, Base):
    """Mutable pointer to immutable dataset revisions; case content is never edited."""

    __tablename__ = "dataset"
    __table_args__ = (
        PrimaryKeyConstraint("tenant_id", "id", name="pk_dataset"),
        Index("ix_dataset_name", "tenant_id", "name"),
    )

    id: Mapped[str] = mapped_column(String(128))
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    current_revision: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    created_by: Mapped[str] = mapped_column(String(128), nullable=False)


class DatasetRevision(TenantMixin, CreatedAtMixin, Base):
    """Append-only immutable dataset manifest."""

    __tablename__ = "dataset_revision"
    __table_args__ = (
        PrimaryKeyConstraint("tenant_id", "dataset_id", "revision", name="pk_dataset_revision"),
        ForeignKeyConstraint(
            ["tenant_id", "dataset_id"],
            ["dataset.tenant_id", "dataset.id"],
        ),
        Index("ix_dataset_revision_created", "tenant_id", "dataset_id", "created_at"),
    )

    dataset_id: Mapped[str] = mapped_column(String(128))
    revision: Mapped[int] = mapped_column(Integer)
    manifest_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    created_by: Mapped[str] = mapped_column(String(128), nullable=False)
    case_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )


class CaseVersion(TenantMixin, CreatedAtMixin, Base):
    """Append-only case content pinned to an immutable dataset revision."""

    __tablename__ = "case_version"
    __table_args__ = (
        PrimaryKeyConstraint("tenant_id", "id", "revision", name="pk_case_version"),
        CheckConstraint(
            "payload_approved IS TRUE AND redaction_state = 'redacted'",
            name="approved_redacted_case",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "dataset_id", "dataset_revision"],
            [
                "dataset_revision.tenant_id",
                "dataset_revision.dataset_id",
                "dataset_revision.revision",
            ],
        ),
        Index(
            "ix_case_dataset_revision",
            "tenant_id",
            "dataset_id",
            "dataset_revision",
        ),
        Index("ix_case_category", "tenant_id", "category"),
        Index("ix_case_source_trace", "tenant_id", "source_trace_id"),
    )

    id: Mapped[str] = mapped_column(String(128))
    revision: Mapped[int] = mapped_column(Integer)
    dataset_id: Mapped[str] = mapped_column(String(128), nullable=False)
    dataset_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    category: Mapped[str] = mapped_column(String(128), nullable=False)
    input: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    expected: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    permitted_refs: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    fixture_ref: Mapped[str | None] = mapped_column(String(128))
    source_trace_id: Mapped[str | None] = mapped_column(String(128))
    redaction_state: Mapped[str] = mapped_column(String(32), nullable=False)
    payload_approved: Mapped[bool] = mapped_column(Boolean, nullable=False)
    mandatory: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("FALSE")
    )
    created_by: Mapped[str] = mapped_column(String(128), nullable=False)


class EvalRun(TenantMixin, CreatedAtMixin, UpdatedAtMixin, Base):
    __tablename__ = "eval_run"
    __table_args__ = (
        PrimaryKeyConstraint("tenant_id", "id", name="pk_eval_run"),
        CheckConstraint(
            "state IN ('queued', 'running', 'complete', 'failed')",
            name="valid_run_state",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "dataset_id", "dataset_revision"],
            [
                "dataset_revision.tenant_id",
                "dataset_revision.dataset_id",
                "dataset_revision.revision",
            ],
        ),
        Index("ix_eval_run_state_created", "tenant_id", "state", "created_at"),
        Index("ix_eval_run_dataset", "tenant_id", "dataset_id", "dataset_revision"),
    )

    id: Mapped[str] = mapped_column(String(128))
    dataset_id: Mapped[str] = mapped_column(String(128), nullable=False)
    dataset_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    baseline: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    candidate: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    rubric_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    grader_revision: Mapped[str] = mapped_column(String(128), nullable=False)
    gate_policy_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    gate_policy: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    app_revision: Mapped[str | None] = mapped_column(String(128))
    state: Mapped[str] = mapped_column(
        String(32), nullable=False, default="queued", server_default="queued"
    )
    expected_cases: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    completed_cases: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    non_replayable: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("FALSE")
    )
    created_by: Mapped[str] = mapped_column(String(128), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Score(TenantMixin, CreatedAtMixin, Base):
    """Append-only automated or human score; adjudication never updates this row."""

    __tablename__ = "score"
    __table_args__ = (
        PrimaryKeyConstraint(
            "tenant_id", "run_id", "case_id", "arm", "attempt", "check_kind", name="pk_score"
        ),
        CheckConstraint(
            "arm IN ('baseline', 'candidate')", name="valid_score_arm"
        ),
        CheckConstraint(
            "check_kind IN ('deterministic', 'model', 'human')",
            name="valid_score_check_kind",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "run_id"], ["eval_run.tenant_id", "eval_run.id"]
        ),
        ForeignKeyConstraint(
            ["tenant_id", "case_id", "case_revision"],
            ["case_version.tenant_id", "case_version.id", "case_version.revision"],
        ),
        Index("ix_score_run_case", "tenant_id", "run_id", "case_id"),
        Index("ix_score_run_arm", "tenant_id", "run_id", "arm"),
    )

    run_id: Mapped[str] = mapped_column(String(128))
    case_id: Mapped[str] = mapped_column(String(128))
    case_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    arm: Mapped[str] = mapped_column(String(32))
    attempt: Mapped[int] = mapped_column(Integer)
    check_kind: Mapped[str] = mapped_column(String(32))
    grader_revision: Mapped[str] = mapped_column(String(128), nullable=False)
    value: Mapped[float] = mapped_column(Float, nullable=False)
    evidence: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )


class Review(TenantMixin, CreatedAtMixin, Base):
    """Append-only reviewer adjudication with a server-resolved reviewer ID."""

    __tablename__ = "review"
    __table_args__ = (
        PrimaryKeyConstraint("tenant_id", "id", name="pk_review"),
        CheckConstraint(
            "adjudicated_value IN ('pass', 'fail')", name="valid_adjudicated_value"
        ),
        ForeignKeyConstraint(
            ["tenant_id", "run_id"], ["eval_run.tenant_id", "eval_run.id"]
        ),
        Index("ix_review_run_case", "tenant_id", "run_id", "case_id"),
        Index("ix_review_reviewer_created", "tenant_id", "reviewer_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(128))
    run_id: Mapped[str] = mapped_column(String(128), nullable=False)
    case_id: Mapped[str] = mapped_column(String(128), nullable=False)
    reviewer_id: Mapped[str] = mapped_column(String(128), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    adjudicated_value: Mapped[str] = mapped_column(String(16), nullable=False)


class Decision(TenantMixin, CreatedAtMixin, Base):
    """Append-only immutable gate result for an evaluation run."""

    __tablename__ = "decision"
    __table_args__ = (
        PrimaryKeyConstraint("tenant_id", "run_id", name="pk_decision"),
        CheckConstraint(
            "decision IN ('pending', 'allowed', 'blocked', 'needs_review')",
            name="valid_decision",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "run_id"], ["eval_run.tenant_id", "eval_run.id"]
        ),
        Index("ix_decision_created", "tenant_id", "created_at"),
    )

    run_id: Mapped[str] = mapped_column(String(128))
    policy_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    decision: Mapped[str] = mapped_column(String(32), nullable=False)
    failed_rules: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    example_case_ids: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    completed: Mapped[int] = mapped_column(Integer, nullable=False)
    expected: Mapped[int] = mapped_column(Integer, nullable=False)
    created_by: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        default="system:eval-runner",
        server_default="system:eval-runner",
    )
    initiated_by: Mapped[str] = mapped_column(String(128), nullable=False)
    identifiers_withheld: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("FALSE")
    )


class Fixture(TenantMixin, CreatedAtMixin, Base):
    __tablename__ = "fixture"
    __table_args__ = (
        PrimaryKeyConstraint("tenant_id", "ref", name="pk_fixture"),
        CheckConstraint(
            "payload_approved IS TRUE AND redaction_state = 'redacted'",
            name="approved_redacted_fixture",
        ),
        Index("ix_fixture_expiry", "tenant_id", "expires_at"),
    )

    ref: Mapped[str] = mapped_column(String(128))
    content: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    payload_approved: Mapped[bool] = mapped_column(Boolean, nullable=False)
    redaction_state: Mapped[str] = mapped_column(String(32), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_by: Mapped[str] = mapped_column(String(128), nullable=False)


class RetentionTombstone(TenantMixin, CreatedAtMixin, Base):
    """Content-free audit record for a physically purged diagnostic resource."""

    __tablename__ = "retention_tombstone"
    __table_args__ = (
        PrimaryKeyConstraint(
            "tenant_id", "resource_type", "resource_id", name="pk_retention_tombstone"
        ),
        CheckConstraint(
            "resource_type IN ('fixture', 'trace')", name="valid_retention_resource_type"
        ),
        CheckConstraint(
            "reason IN ('reviewer_request', 'privacy_incident', 'legal_erasure', 'expired')",
            name="valid_retention_reason",
        ),
        Index(
            "ix_retention_tombstone_created",
            "tenant_id",
            "created_at",
            "resource_type",
            "resource_id",
        ),
    )

    resource_type: Mapped[str] = mapped_column(String(16))
    resource_id: Mapped[str] = mapped_column(String(128))
    reason: Mapped[str] = mapped_column(String(32), nullable=False)
    actor: Mapped[str] = mapped_column(String(128), nullable=False)
    dependent_run_ids: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )


class IdempotencyRecord(TenantMixin, CreatedAtMixin, Base):
    __tablename__ = "idempotency_record"
    __table_args__ = (
        PrimaryKeyConstraint("tenant_id", "key", name="pk_idempotency_record"),
        Index("ix_idempotency_created", "tenant_id", "created_at"),
    )

    key: Mapped[str] = mapped_column(String(255))
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    response: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    status_code: Mapped[int] = mapped_column(Integer, nullable=False)


class CaseExecution(TenantMixin, CreatedAtMixin, UpdatedAtMixin, Base):
    """Restart-safe arm attempt; its composite key prevents duplicate execution."""

    __tablename__ = "case_execution"
    __table_args__ = (
        PrimaryKeyConstraint(
            "tenant_id", "run_id", "case_id", "arm", "attempt", name="pk_case_execution"
        ),
        CheckConstraint(
            "arm IN ('baseline', 'candidate')", name="valid_execution_arm"
        ),
        CheckConstraint(
            "state IN ('queued', 'running', 'complete', 'failed')",
            name="valid_execution_state",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "run_id"], ["eval_run.tenant_id", "eval_run.id"]
        ),
        ForeignKeyConstraint(
            ["tenant_id", "case_id", "case_revision"],
            ["case_version.tenant_id", "case_version.id", "case_version.revision"],
        ),
        Index("ix_case_execution_run_state", "tenant_id", "run_id", "state"),
    )

    run_id: Mapped[str] = mapped_column(String(128))
    case_id: Mapped[str] = mapped_column(String(128))
    case_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    arm: Mapped[str] = mapped_column(String(32))
    attempt: Mapped[int] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(
        String(32), nullable=False, default="queued", server_default="queued"
    )
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    output: Mapped[Any | None] = mapped_column(JSONB)
    citations: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    abstained: Mapped[bool | None] = mapped_column(Boolean)
    tool_calls: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    spans: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    latency_ms: Mapped[float | None] = mapped_column(Float)
    cost: Mapped[float | None] = mapped_column(Float)
    tokens_in: Mapped[int | None] = mapped_column(Integer)
    tokens_out: Mapped[int | None] = mapped_column(Integer)
    provider_error: Mapped[str | None] = mapped_column(Text)
    identifiers_withheld: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("FALSE")
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Calibration(TenantMixin, CreatedAtMixin, Base):
    """Append-only grader/rubric/prompt-pair calibration and its audit actor."""

    __tablename__ = "calibration"
    __table_args__ = (
        PrimaryKeyConstraint("tenant_id", "id", name="pk_calibration"),
        Index(
            "ix_calibration_pins",
            "tenant_id",
            "grader_revision",
            "rubric_revision",
            "baseline_prompt_revision",
            "candidate_prompt_revision",
        ),
    )

    id: Mapped[str] = mapped_column(String(128))
    grader_revision: Mapped[str] = mapped_column(String(128), nullable=False)
    rubric_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    # Nullable solely so pre-prompt-pin rows can remain as non-approving audit
    # history.  Creation and exact lookup require both revisions.
    baseline_prompt_revision: Mapped[str | None] = mapped_column(String(128), nullable=True)
    candidate_prompt_revision: Mapped[str | None] = mapped_column(String(128), nullable=True)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    sample_size: Mapped[int] = mapped_column(Integer, nullable=False)
    held_out_agreement: Mapped[float | None] = mapped_column(Float)
    created_by: Mapped[str] = mapped_column(String(128), nullable=False)
