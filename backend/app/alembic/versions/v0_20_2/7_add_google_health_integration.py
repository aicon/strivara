"""Add Google Health OAuth2 integration columns and activity provider ID.

Revision ID: g4c9d2e15f37
Revises: f3b8c1d04e26
Create Date: 2026-12-27

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "g4c9d2e15f37"
down_revision: str | None = "f3b8c1d04e26"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "users_integrations",
        sa.Column(
            "google_health_client_id",
            sa.String(length=512),
            nullable=True,
            comment="Google Health OAuth client ID encrypted at rest with Fernet key",
        ),
    )
    op.add_column(
        "users_integrations",
        sa.Column(
            "google_health_client_secret",
            sa.String(length=512),
            nullable=True,
            comment="Google Health OAuth client secret encrypted at rest with Fernet key",
        ),
    )
    op.add_column(
        "users_integrations",
        sa.Column(
            "google_health_state",
            sa.String(length=64),
            nullable=True,
            comment="Google Health temporary CSRF state for OAuth link process",
        ),
    )
    op.add_column(
        "users_integrations",
        sa.Column(
            "google_health_token",
            sa.Text(),
            nullable=True,
            comment="Google Health OAuth access token encrypted at rest with Fernet key",
        ),
    )
    op.add_column(
        "users_integrations",
        sa.Column(
            "google_health_refresh_token",
            sa.Text(),
            nullable=True,
            comment="Google Health OAuth refresh token encrypted at rest with Fernet key",
        ),
    )
    op.add_column(
        "users_integrations",
        sa.Column(
            "google_health_token_expires_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="Google Health OAuth access token expiration timestamp",
        ),
    )
    op.add_column(
        "users_integrations",
        sa.Column(
            "google_health_scopes",
            sa.String(length=1024),
            nullable=True,
            comment="Space-separated Google Health OAuth scopes granted by the user",
        ),
    )
    op.add_column(
        "activities",
        sa.Column(
            "google_health_activity_id",
            sa.String(length=255),
            nullable=True,
            comment="Google Health exercise data point ID",
        ),
    )
    op.create_index(
        "ix_activities_google_health_activity_id",
        "activities",
        ["google_health_activity_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_activities_google_health_activity_id", table_name="activities")
    op.drop_column("activities", "google_health_activity_id")
    op.drop_column("users_integrations", "google_health_scopes")
    op.drop_column("users_integrations", "google_health_token_expires_at")
    op.drop_column("users_integrations", "google_health_refresh_token")
    op.drop_column("users_integrations", "google_health_token")
    op.drop_column("users_integrations", "google_health_state")
    op.drop_column("users_integrations", "google_health_client_secret")
    op.drop_column("users_integrations", "google_health_client_id")
