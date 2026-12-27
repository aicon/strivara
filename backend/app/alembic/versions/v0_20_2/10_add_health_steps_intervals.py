"""Add step_intervals JSON column to health_steps table.

Revision ID: j7f2a5b48c60
Revises: i6e1f4a37b59
Create Date: 2026-12-27

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "j7f2a5b48c60"
down_revision: str | None = "i6e1f4a37b59"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "health_steps",
        sa.Column(
            "step_intervals",
            sa.JSON(),
            nullable=True,
            comment="Cached per-interval step counts from provider reconcile (e.g., Google Health)",
        ),
    )


def downgrade() -> None:
    op.drop_column("health_steps", "step_intervals")
