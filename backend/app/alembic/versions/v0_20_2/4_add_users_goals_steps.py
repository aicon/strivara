"""Add users_goals.goal_steps for activity step goals.

Revision ID: d9f2a6b81c37
Revises: c8d1e4a07b25
Create Date: 2026-11-20

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d9f2a6b81c37"
down_revision: str | None = "c8d1e4a07b25"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "users_goals",
        sa.Column(
            "goal_steps",
            sa.Integer(),
            nullable=True,
            comment="Goal step count from foot activities (e.g. 8000 steps)",
        ),
    )


def downgrade() -> None:
    op.drop_column("users_goals", "goal_steps")
