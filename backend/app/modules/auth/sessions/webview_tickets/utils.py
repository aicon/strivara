"""WebView ticket issue and exchange helpers."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import Request, Response
from sqlalchemy import text
from sqlalchemy.orm import Session

import core.logger as core_logger
import modules.auth._internal.password_hasher as auth_password_hasher
import modules.auth._internal.token_manager as auth_token_manager
import modules.auth.constants as auth_constants
import modules.auth.exceptions as auth_exceptions
import modules.auth.sessions.crud as auth_sessions_crud
import modules.auth.sessions.utils as auth_sessions_utils
import modules.auth.sessions.webview_tickets.crud as webview_ticket_crud
import modules.auth.sessions.webview_tickets.schema as webview_ticket_schema
import modules.auth.token_hashing as token_hashing
import modules.auth.utils as auth_utils
import modules.users.users.crud as users_crud

logger = core_logger.get_logger(__name__)


def _as_utc(value: datetime) -> datetime:
    """Normalize DB datetimes; SQLite often returns naive UTC walls."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _dialect_name(db: Session) -> str:
    bind = db.get_bind()
    return bind.dialect.name if bind is not None else ""


def begin_exchange_transaction(db: Session) -> None:
    """
    Start a write-capable transaction suitable for exchange locking.

    PostgreSQL/MySQL rely on ``SELECT … FOR UPDATE`` after this.
    SQLite needs ``BEGIN IMMEDIATE`` because ``FOR UPDATE`` is ignored.
    """
    dialect = _dialect_name(db)
    if dialect == "sqlite":
        # Drop any auto-begun txn so BEGIN IMMEDIATE is the real start.
        if db.in_transaction():
            db.rollback()
        db.execute(text("BEGIN IMMEDIATE"))
    elif not db.in_transaction():
        db.begin()


def issue_webview_ticket(
    *,
    user_id: int,
    native_session_id: str,
    db: Session,
) -> tuple[str, int]:
    """
    Issue a short-lived WebView ticket bound to a native session.

    Invalidates prior pending tickets for the same native session.

    Args:
        user_id: Authenticated user id from the access token.
        native_session_id: Session id (``sid``) from the access token.
        db: Database session.

    Returns:
        ``(raw_ticket, expires_in_seconds)``.

    Raises:
        SessionNotFoundError: Native session missing or expired.
    """
    native = auth_sessions_crud.get_session_by_id_not_expired(native_session_id, db)
    if native is None or native.user_id != user_id:
        raise auth_exceptions.SessionNotFoundError()

    if not native.refresh_token:
        raise auth_exceptions.SessionNotFoundError(
            detail="Native session incomplete; tokens not exchanged",
        )

    webview_ticket_crud.invalidate_pending_tickets_for_native_session(
        native_session_id, db, commit=False
    )

    raw_ticket, ticket_hash = token_hashing.generate_token_and_hash()
    now = datetime.now(UTC)
    expires_in = auth_constants.WEBVIEW_TICKET_TTL_SECONDS
    expires_at = now + timedelta(seconds=expires_in)

    webview_ticket_crud.create_ticket(
        webview_ticket_schema.WebviewTicketCreate(
            ticket_hash=ticket_hash,
            user_id=user_id,
            native_session_id=native_session_id,
            created_at=now,
            expires_at=expires_at,
        ),
        db,
        commit=True,
    )
    return raw_ticket, expires_in


def exchange_webview_ticket(
    *,
    ticket: str,
    response: Response,
    request: Request,
    password_hasher: auth_password_hasher.PasswordHasher,
    token_manager: auth_token_manager.TokenManager,
    db: Session,
) -> dict:
    """
    Redeem a WebView ticket into a new web session (1:1 with native).

    Locks the native parent session, atomically consumes the ticket,
    revokes prior child web sessions, then mints a new web token family.

    Args:
        ticket: Raw opaque ticket from the SPA.
        response: HTTP response (receives Set-Cookie).
        request: Incoming request (device metadata).
        password_hasher: Hasher for the new refresh token.
        token_manager: JWT minting helper.
        db: Database session.

    Returns:
        Web ``TokenResponse`` body (access + csrf; refresh as cookie).

    Raises:
        TicketInvalidError / TicketExpiredError / TicketConsumedError /
        SessionNotFoundError on failure.
    """
    ticket_hash = token_hashing.sha256_hex(ticket)

    begin_exchange_transaction(db)

    try:
        existing = webview_ticket_crud.get_ticket_by_hash(ticket_hash, db)
        if existing is None:
            raise auth_exceptions.TicketInvalidError()
        if existing.consumed_at is not None:
            raise auth_exceptions.TicketConsumedError()
        now = datetime.now(UTC)
        if _as_utc(existing.expires_at) <= now:
            raise auth_exceptions.TicketExpiredError()

        native = auth_sessions_crud.get_session_by_id_for_update(
            existing.native_session_id, db
        )
        if (
            native is None
            or _as_utc(native.expires_at) <= now
            or native.user_id != existing.user_id
        ):
            raise auth_exceptions.SessionNotFoundError()

        consumed = webview_ticket_crud.try_consume_ticket(ticket_hash, db)
        if consumed is None:
            # Lost the race to a parallel exchange of the same ticket.
            raise auth_exceptions.TicketConsumedError()

        auth_sessions_crud.delete_child_sessions_by_parent(
            native.id, db, commit=False
        )

        user = users_crud.get_user_by_id(existing.user_id, db)
        if user is None:
            raise auth_exceptions.SessionNotFoundError(detail="User not found")

        (
            session_id,
            access_token_exp,
            access_token,
            refresh_token_exp,
            refresh_token,
            csrf_token,
        ) = auth_utils.create_tokens(user, token_manager)

        # Match password login: csrf_token_hash stays None so the first
        # /refresh bootstraps CSRF binding; the body still carries csrf.
        auth_sessions_utils.create_session(
            session_id,
            user,
            request,
            refresh_token,
            password_hasher,
            db,
            parent_session_id=native.id,
            commit=False,
        )

        db.commit()
    except Exception:
        db.rollback()
        raise

    return auth_utils.build_token_response(
        response,
        "web",
        session_id,
        access_token,
        access_token_exp,
        refresh_token,
        refresh_token_exp,
        csrf_token,
    )
