"""WebView ticket database model (table: ``webview_tickets``)."""

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from core.database import Base

if TYPE_CHECKING:
    from modules.auth.sessions.models import UsersSessions
    from modules.users.users.models import Users


class WebviewTicket(Base):
    """
    Short-lived opaque ticket for native→WebView session handoff.

    Only the SHA-256 hash of the ticket is stored. The raw ticket is
    returned once to the native client and redeemed by the SPA.

    Attributes:
        id: Primary key.
        ticket_hash: SHA-256 hex digest of the opaque ticket.
        user_id: User the ticket authenticates.
        native_session_id: Native session that issued the ticket.
        created_at: Creation timestamp.
        expires_at: Expiry (typically 30–60 seconds).
        consumed_at: Redemption timestamp; NULL while pending.
    """

    __tablename__ = "webview_tickets"

    id: Mapped[int] = mapped_column(
        primary_key=True,
        autoincrement=True,
    )
    ticket_hash: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        unique=True,
        comment="SHA-256 hex digest of the opaque ticket",
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="User the ticket authenticates",
    )
    native_session_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users_sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="Native session that issued the ticket",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        comment="Ticket creation timestamp",
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        comment="Ticket expiry (short-lived, 30–60s)",
    )
    consumed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="When the ticket was redeemed; NULL if pending",
    )

    user: Mapped["Users"] = relationship()
    native_session: Mapped["UsersSessions"] = relationship()
