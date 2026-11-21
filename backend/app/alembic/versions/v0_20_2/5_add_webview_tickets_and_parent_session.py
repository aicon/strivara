"""Add webview_tickets and users_sessions.parent_session_id.

Revision ID: e1a7c3b92f04
Revises: d9f2a6b81c37
Create Date: 2026-11-21

Supports mobile WebView ticket exchange (1:1 native→web linkage).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e1a7c3b92f04"
down_revision: str | None = "d9f2a6b81c37"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "users_sessions",
        sa.Column(
            "parent_session_id",
            sa.String(length=36),
            nullable=True,
            comment="Native parent session for WebView child sessions",
        ),
    )
    op.create_foreign_key(
        "fk_users_sessions_parent_session_id",
        "users_sessions",
        "users_sessions",
        ["parent_session_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "ix_users_sessions_parent_session_id",
        "users_sessions",
        ["parent_session_id"],
    )

    op.create_table(
        "webview_tickets",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "ticket_hash",
            sa.String(length=64),
            nullable=False,
            comment="SHA-256 hex digest of the opaque ticket",
        ),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
            comment="User the ticket authenticates",
        ),
        sa.Column(
            "native_session_id",
            sa.String(length=36),
            sa.ForeignKey("users_sessions.id", ondelete="CASCADE"),
            nullable=False,
            comment="Native session that issued the ticket",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            comment="Ticket creation timestamp",
        ),
        sa.Column(
            "expires_at",
            sa.DateTime(timezone=True),
            nullable=False,
            comment="Ticket expiry (short-lived, 30–60s)",
        ),
        sa.Column(
            "consumed_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="When the ticket was redeemed; NULL if pending",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("ticket_hash", name="uq_webview_tickets_ticket_hash"),
    )
    op.create_index(
        "ix_webview_tickets_native_session_id",
        "webview_tickets",
        ["native_session_id"],
    )
    op.create_index(
        "ix_webview_tickets_user_id",
        "webview_tickets",
        ["user_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_webview_tickets_user_id", table_name="webview_tickets")
    op.drop_index("ix_webview_tickets_native_session_id", table_name="webview_tickets")
    op.drop_table("webview_tickets")
    op.drop_index("ix_users_sessions_parent_session_id", table_name="users_sessions")
    op.drop_constraint(
        "fk_users_sessions_parent_session_id",
        "users_sessions",
        type_="foreignkey",
    )
    op.drop_column("users_sessions", "parent_session_id")
