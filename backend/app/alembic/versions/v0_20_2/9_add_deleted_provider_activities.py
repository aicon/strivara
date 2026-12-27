"""Add deleted_provider_activities table for tombstone tracking.

Revision ID: i6e1f4a37b59
Revises: h5d0e3f26a48
Create Date: 2026-12-27

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "i6e1f4a37b59"
down_revision: str | None = "h5d0e3f26a48"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "deleted_provider_activities",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "user_id",
            sa.Integer(),
            nullable=False,
            comment="User ID who deleted the provider activity",
        ),
        sa.Column(
            "provider",
            sa.String(length=32),
            nullable=False,
            comment="Provider identifier (e.g., google_health, garminconnect, strava)",
        ),
        sa.Column(
            "external_id",
            sa.String(length=255),
            nullable=False,
            comment="External activity ID from the provider",
        ),
        sa.Column(
            "deleted_at",
            sa.DateTime(timezone=True),
            nullable=False,
            comment="Timestamp when the activity was deleted by the user",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "user_id",
            "provider",
            "external_id",
            name="uq_deleted_provider_activities_user_provider_ext",
        ),
    )
    op.create_index(
        "ix_deleted_provider_activities_user_id",
        "deleted_provider_activities",
        ["user_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_deleted_provider_activities_user_id", table_name="deleted_provider_activities")
    op.drop_table("deleted_provider_activities")
