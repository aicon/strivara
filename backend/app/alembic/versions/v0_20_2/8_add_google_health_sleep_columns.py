"""Add Google Health sleep ID and HRV RMSSD columns to health_sleep.

Revision ID: h5d0e3f26a48
Revises: g4c9d2e15f37
Create Date: 2026-12-27

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "h5d0e3f26a48"
down_revision: str | None = "g4c9d2e15f37"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "health_sleep",
        sa.Column(
            "google_health_sleep_id",
            sa.String(length=250),
            nullable=True,
            comment="External Google Health sleep ID",
        ),
    )
    op.add_column(
        "health_sleep",
        sa.Column(
            "hrv_rmssd",
            sa.Float(),
            nullable=True,
            comment="Nightly heart rate variability RMSSD in milliseconds",
        ),
    )


def downgrade() -> None:
    op.drop_column("health_sleep", "hrv_rmssd")
    op.drop_column("health_sleep", "google_health_sleep_id")
