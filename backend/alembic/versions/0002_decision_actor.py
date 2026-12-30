"""Add immutable decision actor attribution.

Revision ID: 0002_decision_actor
Revises: 0001_initial
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_decision_actor"
down_revision: str | None = "0001_initial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # PostgreSQL backfills existing rows with the legacy actor. Altering the
    # default afterwards affects only decisions created by the eval runner.
    op.add_column(
        "decision",
        sa.Column(
            "created_by",
            sa.String(length=128),
            server_default="system:legacy",
            nullable=False,
        ),
    )
    op.alter_column(
        "decision",
        "created_by",
        server_default="system:eval-runner",
        existing_type=sa.String(length=128),
        existing_nullable=False,
    )


def downgrade() -> None:
    op.drop_column("decision", "created_by")
