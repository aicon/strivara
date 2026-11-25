"""Remember activities a similarity skip refused to import.

Revision ID: f3b8c1d04e26
Revises: e1a7c3b92f04
Create Date: 2026-11-25

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "f3b8c1d04e26"
down_revision: str | None = "e1a7c3b92f04"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "activity_ingestion_jobs",
        sa.Column(
            "skipped_duplicates",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
            comment="Name and start of activities the similarity rule refused to import again",
        ),
    )


def downgrade() -> None:
    op.drop_column("activity_ingestion_jobs", "skipped_duplicates")
