"""CRUD operations for WebView tickets."""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import CursorResult, delete, select, update
from sqlalchemy.orm import Session

import core.decorators as core_decorators
import modules.auth.sessions.webview_tickets.models as webview_ticket_models
import modules.auth.sessions.webview_tickets.schema as webview_ticket_schema


@core_decorators.handle_db_errors
def create_ticket(
    ticket: webview_ticket_schema.WebviewTicketCreate,
    db: Session,
    *,
    commit: bool = True,
) -> webview_ticket_models.WebviewTicket:
    """
    Persist a hashed WebView ticket.

    Args:
        ticket: Ticket create payload (hash only).
        db: Database session.
        commit: Whether to commit immediately.

    Returns:
        Created ticket row.
    """
    row = webview_ticket_models.WebviewTicket(**ticket.model_dump())
    db.add(row)
    if commit:
        db.commit()
        db.refresh(row)
    else:
        db.flush()
    return row


@core_decorators.handle_db_errors
def get_ticket_by_hash(
    ticket_hash: str,
    db: Session,
) -> webview_ticket_models.WebviewTicket | None:
    """Load a ticket by its SHA-256 hash."""
    stmt = select(webview_ticket_models.WebviewTicket).where(
        webview_ticket_models.WebviewTicket.ticket_hash == ticket_hash
    )
    return db.execute(stmt).scalar_one_or_none()


@core_decorators.handle_db_errors
def invalidate_pending_tickets_for_native_session(
    native_session_id: str,
    db: Session,
    *,
    commit: bool = True,
) -> int:
    """
    Mark all pending tickets for a native session as consumed now.

    Used when issuing a new ticket so older unused tickets cannot race.
    """
    now = datetime.now(UTC)
    stmt = (
        update(webview_ticket_models.WebviewTicket)
        .where(
            webview_ticket_models.WebviewTicket.native_session_id == native_session_id,
            webview_ticket_models.WebviewTicket.consumed_at.is_(None),
        )
        .values(consumed_at=now)
    )
    result: CursorResult[Any] = db.execute(stmt)
    if commit:
        db.commit()
    return result.rowcount


@core_decorators.handle_db_errors
def try_consume_ticket(
    ticket_hash: str,
    db: Session,
) -> webview_ticket_models.WebviewTicket | None:
    """
    Atomically consume a pending, non-expired ticket.

    Returns the ticket row if this caller won the race, otherwise None
    (already consumed, expired, or missing). Does not commit.

    Note: expiry is checked in Python after load when needed; the SQL
    ``expires_at > now`` uses a naive/aware-safe bound via ``utcnow``
    string comparison on SQLite by binding an aware UTC datetime that
    SQLAlchemy adapts. Pre-check in ``exchange_webview_ticket`` already
    rejects expired tickets before calling this.
    """
    now = datetime.now(UTC)
    bind = db.get_bind()
    # SQLite DateTime(timezone=True) round-trips as naive UTC walls.
    expiry_bound = (
        now.replace(tzinfo=None)
        if bind is not None and bind.dialect.name == "sqlite"
        else now
    )
    stmt = (
        update(webview_ticket_models.WebviewTicket)
        .where(
            webview_ticket_models.WebviewTicket.ticket_hash == ticket_hash,
            webview_ticket_models.WebviewTicket.consumed_at.is_(None),
            webview_ticket_models.WebviewTicket.expires_at > expiry_bound,
        )
        .values(consumed_at=now)
    )
    result: CursorResult[Any] = db.execute(stmt)
    if result.rowcount != 1:
        return None
    return get_ticket_by_hash(ticket_hash, db)


@core_decorators.handle_db_errors
def delete_tickets_for_native_session(
    native_session_id: str,
    db: Session,
    *,
    commit: bool = True,
) -> int:
    """Delete all tickets issued by a native session."""
    stmt = delete(webview_ticket_models.WebviewTicket).where(
        webview_ticket_models.WebviewTicket.native_session_id == native_session_id
    )
    result: CursorResult[Any] = db.execute(stmt)
    if commit:
        db.commit()
    return result.rowcount
