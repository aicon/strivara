"""2: remember which activity steps were copied onto a daily total

An activity delete no longer has the activity row to read steps from, and a
redelivered create must not add the same steps twice. ``health_activity_steps``
is that memory. It has no foreign key to ``activities`` so the row is still
there when the delete event runs.

Revision ID: b7e2c4a91d06
Revises: a1c0e0d4b782
Create Date: 2026-11-19 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b7e2c4a91d06"
down_revision: str | None = "a1c0e0d4b782"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the activity-step contribution table."""
    op.create_table(
        "health_activity_steps",
        sa.Column("activity_id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column(
            "user_id",
            sa.Integer(),
            nullable=False,
            comment="User ID that the contributed steps belong to",
        ),
        sa.Column("date", sa.Date(), nullable=False, comment="Local calendar date the steps were added to"),
        sa.Column("steps", sa.Integer(), nullable=False, comment="Step count copied from the activity"),
        sa.Column(
            "released",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
            comment="True once the user cleared the daily total these steps fed",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("activity_id"),
    )
    op.create_index("ix_health_activity_steps_user_date", "health_activity_steps", ["user_id", "date"], unique=False)


def downgrade() -> None:
    """Drop the activity-step contribution table."""
    op.drop_index("ix_health_activity_steps_user_date", table_name="health_activity_steps")
    op.drop_table("health_activity_steps")
