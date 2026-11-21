"""Auth-domain errors with stable RFC 9457 ``type`` slugs.

Slug convention matches ``core.exceptions.DomainError``: lowercase
kebab-case (e.g. ``session-not-found``). Clients match
``type`` == ``urn:strivara:error:{code}`` — there is no separate
``error_code`` body field unless added as a Problem Details extension.
"""

from fastapi import status

from core.exceptions import DomainError


class AuthenticationError(DomainError):
    """Authenticated credential was refused (generic 401)."""

    status_code = status.HTTP_401_UNAUTHORIZED
    code = "unauthorized"
    title = "Unauthorized"
    default_detail = "Unauthorized"
    headers: dict[str, str] = {"WWW-Authenticate": "Bearer"}


class SessionNotFoundError(AuthenticationError):
    """Refresh/ticket path: session row missing or expired in DB."""

    code = "session-not-found"
    title = "Unauthorized"
    default_detail = "Session not found"


class SessionRevokedError(AuthenticationError):
    """Session was explicitly revoked."""

    code = "session-revoked"
    title = "Unauthorized"
    default_detail = "Session revoked"


class RefreshTokenInvalidError(AuthenticationError):
    """Refresh JWT/hash invalid or reuse outside grace."""

    code = "refresh-token-invalid"
    title = "Unauthorized"
    default_detail = "Invalid refresh token"


class AccessTokenExpiredError(AuthenticationError):
    """Access JWT expired — client should refresh, not wipe session."""

    code = "access-token-expired"
    title = "Unauthorized"
    default_detail = "Access token expired"


class TicketInvalidError(AuthenticationError):
    """WebView ticket missing, forged, or wrong user."""

    code = "ticket-invalid"
    title = "Unauthorized"
    default_detail = "Invalid webview ticket"


class TicketExpiredError(AuthenticationError):
    """WebView ticket past expires_at."""

    code = "ticket-expired"
    title = "Unauthorized"
    default_detail = "Webview ticket expired"


class TicketConsumedError(AuthenticationError):
    """WebView ticket already redeemed."""

    code = "ticket-consumed"
    title = "Unauthorized"
    default_detail = "Webview ticket already used"
