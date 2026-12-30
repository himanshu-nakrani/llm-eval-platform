"""Pin both arm prompt revisions in calibration results.

Revision ID: 0004_calibration_prompt_pins
Revises: 0003_decision_initiator
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_calibration_prompt_pins"
down_revision: str | None = "0003_decision_initiator"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # NULL is intentional for legacy audit rows.  Exact lookup rejects these
    # rows, so they can never approve automation for an unpinned prompt pair.
    op.add_column(
        "calibration",
        sa.Column("baseline_prompt_revision", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "calibration",
        sa.Column("candidate_prompt_revision", sa.String(length=128), nullable=True),
    )
    op.drop_index("ix_calibration_pins", table_name="calibration")
    op.create_index(
        "ix_calibration_pins",
        "calibration",
        [
            "tenant_id",
            "grader_revision",
            "rubric_revision",
            "baseline_prompt_revision",
            "candidate_prompt_revision",
        ],
    )


def downgrade() -> None:
    op.drop_index("ix_calibration_pins", table_name="calibration")
    op.drop_column("calibration", "candidate_prompt_revision")
    op.drop_column("calibration", "baseline_prompt_revision")
    op.create_index(
        "ix_calibration_pins",
        "calibration",
        ["tenant_id", "grader_revision", "rubric_revision"],
    )
