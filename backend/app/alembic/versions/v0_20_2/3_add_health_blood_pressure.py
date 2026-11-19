"""Add a table for cuff blood-pressure readings.

Revision ID: c8d1e4a07b25
Revises: b7e2c4a91d06
Create Date: 2026-11-19 12:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c8d1e4a07b25"
down_revision: str | None = "b7e2c4a91d06"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the blood pressure table."""
    op.create_table(
        "health_blood_pressure",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False, comment="User ID that the reading belongs to"),
        sa.Column("measured_at", sa.DateTime(timezone=True), nullable=False, comment="UTC time of the cuff reading"),
        sa.Column("systolic", sa.Integer(), nullable=False, comment="Systolic pressure in mmHg"),
        sa.Column("diastolic", sa.Integer(), nullable=False, comment="Diastolic pressure in mmHg"),
        sa.Column("pulse", sa.Integer(), nullable=False, comment="Pulse in beats per minute"),
        sa.Column(
            "weight_kg",
            sa.Numeric(precision=6, scale=2),
            nullable=True,
            comment="Body weight in kilograms captured with this reading",
        ),
        sa.Column(
            "arrhythmia",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
            comment="Cuff flagged an irregular beat",
        ),
        sa.Column(
            "source",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'manual'"),
            comment="manual or omrolog",
        ),
        sa.Column(
            "external_id",
            sa.String(length=64),
            nullable=True,
            comment="OmroLog sync id; empty for a reading entered here",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_health_blood_pressure_user_id", "health_blood_pressure", ["user_id"])
    op.create_index("ix_health_blood_pressure_measured_at", "health_blood_pressure", ["measured_at"])
    op.create_index(
        "uq_health_blood_pressure_user_external",
        "health_blood_pressure",
        ["user_id", "external_id"],
        unique=True,
        postgresql_where=sa.text("external_id IS NOT NULL"),
        sqlite_where=sa.text("external_id IS NOT NULL"),
    )


def downgrade() -> None:
    """Drop the blood pressure table."""
    op.drop_index("uq_health_blood_pressure_user_external", table_name="health_blood_pressure")
    op.drop_index("ix_health_blood_pressure_measured_at", table_name="health_blood_pressure")
    op.drop_index("ix_health_blood_pressure_user_id", table_name="health_blood_pressure")
    op.drop_table("health_blood_pressure")
