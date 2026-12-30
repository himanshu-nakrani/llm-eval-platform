"""Add decision initiator attribution and identifier-withholding audit state.

Revision ID: 0003_decision_initiator
Revises: 0002_decision_actor
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003_decision_initiator"
down_revision: str | None = "0002_decision_actor"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "decision",
        sa.Column("initiated_by", sa.String(length=128), nullable=True),
    )
    op.execute(
        """
        UPDATE decision AS decision
        SET initiated_by = eval_run.created_by
        FROM eval_run
        WHERE eval_run.tenant_id = decision.tenant_id
          AND eval_run.id = decision.run_id
        """
    )
    op.alter_column(
        "decision",
        "initiated_by",
        existing_type=sa.String(length=128),
        nullable=False,
    )
    op.add_column(
        "case_execution",
        sa.Column(
            "identifiers_withheld",
            sa.Boolean(),
            server_default=sa.text("FALSE"),
            nullable=False,
        ),
    )
    op.add_column(
        "decision",
        sa.Column(
            "identifiers_withheld",
            sa.Boolean(),
            server_default=sa.text("FALSE"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("decision", "identifiers_withheld")
    op.drop_column("case_execution", "identifiers_withheld")
    op.drop_column("decision", "initiated_by")
