"""Add trace expiry and content-free retention tombstones.

Revision ID: 0005_retention
Revises: 0004_calibration_prompt_pins
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005_retention"
down_revision: str | None = "0004_calibration_prompt_pins"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Pre-retention traces receive one original 30-day expiry derived from
    # first_seen_at.  Later configuration changes never rewrite this value.
    op.add_column(
        "trace",
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.execute(
        "UPDATE trace SET expires_at = first_seen_at + INTERVAL '30 days'"
    )
    op.alter_column(
        "trace",
        "expires_at",
        nullable=False,
        server_default=sa.text("NOW() + INTERVAL '30 days'"),
    )
    op.create_index("ix_trace_expiry", "trace", ["tenant_id", "expires_at"])

    op.create_table(
        "retention_tombstone",
        sa.Column("tenant_id", sa.String(length=128), nullable=False),
        sa.Column("resource_type", sa.String(length=16), nullable=False),
        sa.Column("resource_id", sa.String(length=128), nullable=False),
        sa.Column("reason", sa.String(length=32), nullable=False),
        sa.Column("actor", sa.String(length=128), nullable=False),
        sa.Column(
            "dependent_run_ids",
            postgresql.JSONB(),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint(
            "tenant_id", "resource_type", "resource_id", name="pk_retention_tombstone"
        ),
        sa.CheckConstraint(
            "resource_type IN ('fixture', 'trace')",
            name="ck_retention_tombstone_valid_retention_resource_type",
        ),
        sa.CheckConstraint(
            "reason IN ('reviewer_request', 'privacy_incident', 'legal_erasure', 'expired')",
            name="ck_retention_tombstone_valid_retention_reason",
        ),
    )
    op.create_index(
        "ix_retention_tombstone_created",
        "retention_tombstone",
        ["tenant_id", "created_at", "resource_type", "resource_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_retention_tombstone_created", table_name="retention_tombstone"
    )
    op.drop_table("retention_tombstone")
    op.drop_index("ix_trace_expiry", table_name="trace")
    op.drop_column("trace", "expires_at")
