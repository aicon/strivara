"""Add Google Health automatic sync preference columns to users_integrations.

Revision ID: k8a3b6c59d71
Revises: j7f2a5b48c60
Create Date: 2027-01-02

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "k8a3b6c59d71"
down_revision: str | None = "j7f2a5b48c60"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "users_integrations",
        sa.Column(
            "google_health_sync_activities",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
            comment="Whether automatic Google Health activity sync is enabled",
        ),
    )
    op.add_column(
        "users_integrations",
        sa.Column(
            "google_health_sync_health",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
            comment="Whether automatic Google Health daily health data sync is enabled",
        ),
    )


def downgrade() -> None:
    op.drop_column("users_integrations", "google_health_sync_health")
    op.drop_column("users_integrations", "google_health_sync_activities")
