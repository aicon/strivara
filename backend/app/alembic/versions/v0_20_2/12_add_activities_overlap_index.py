"""Add composite overlap-deduplication index on activities.

Revision ID: l9b4c7d60e82
Revises: k8a3b6c59d71
Create Date: 2027-01-02

"""

from collections.abc import Sequence

from alembic import op

revision: str = "l9b4c7d60e82"
down_revision: str | None = "k8a3b6c59d71"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "idx_activities_user_type_start_time",
        "activities",
        ["user_id", "activity_type", "start_time"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("idx_activities_user_type_start_time", table_name="activities")
