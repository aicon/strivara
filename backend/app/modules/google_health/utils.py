"""OAuth2 helpers, credential resolution, and token lifecycle for Google Health."""

from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import requests

import core.async_bridge as core_async_bridge
import core.config as core_config
import core.cryptography as core_cryptography
import core.logger as core_logger
import modules.notifications.integration_service as notifications_integration
import modules.users.users_integrations.crud as user_integrations_crud
import modules.users.users_integrations.schema as user_integrations_schema
import modules.websocket.integration_service as websocket_integration
from core.database import SessionLocal

logger = core_logger.get_logger(__name__)

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105 — public OAuth endpoint URL
GOOGLE_REVOKE_URL = "https://oauth2.googleapis.com/revoke"

ACTIVITY_SCOPE = "https://www.googleapis.com/auth/googlehealth.activity_and_fitness.readonly"
LOCATION_SCOPE = "https://www.googleapis.com/auth/googlehealth.location.readonly"
METRICS_SCOPE = "https://www.googleapis.com/auth/googlehealth.health_metrics_and_measurements.readonly"
SLEEP_SCOPE = "https://www.googleapis.com/auth/googlehealth.sleep.readonly"

PHASE1_SCOPES: tuple[str, ...] = (
    ACTIVITY_SCOPE,
    LOCATION_SCOPE,
    METRICS_SCOPE,
)

OAUTH_SCOPES: tuple[str, ...] = (
    ACTIVITY_SCOPE,
    LOCATION_SCOPE,
    METRICS_SCOPE,
    SLEEP_SCOPE,
)

SCOPE_KEY_MAP: tuple[tuple[str, str], ...] = (
    ("activity", ACTIVITY_SCOPE),
    ("location", LOCATION_SCOPE),
    ("metrics", METRICS_SCOPE),
    ("sleep", SLEEP_SCOPE),
)

_OAUTH_TIMEOUT_SECONDS = 30
_TOKEN_REFRESH_MARGIN = timedelta(minutes=5)


class GoogleHealthAuthError(RuntimeError):
    """Raised when Google Health OAuth authentication or token refresh permanently fails."""


class GoogleHealthConfigError(RuntimeError):
    """Raised when no per-user or server-level Google Health OAuth client is configured."""


def has_server_client_credentials() -> bool:
    """Return True when server-level Google Health client credentials are configured."""
    return bool(core_config.settings.GOOGLE_HEALTH_CLIENT_ID and core_config.settings.GOOGLE_HEALTH_CLIENT_SECRET)


def get_redirect_uri() -> str:
    """Return the canonical Google Health OAuth2 callback URI for this Strivara instance."""
    host = core_config.settings.STRIVARA_HOST.rstrip("/")
    return f"{host}/google-health/callback"


def generate_oauth_state() -> str:
    """Generate a cryptographically secure random CSRF state string."""
    return secrets.token_hex(24)


def resolve_client_credentials(
    user_integrations: user_integrations_schema.UsersIntegrationsRead | None,
) -> tuple[str, str]:
    """Resolve Google Health OAuth2 client credentials for a user.

    Per-user encrypted credentials take precedence; if absent, falls back to
    ``GOOGLE_HEALTH_CLIENT_ID`` and ``GOOGLE_HEALTH_CLIENT_SECRET`` from server
    settings.

    Args:
        user_integrations: The user's integrations DTO, or ``None``.

    Returns:
        Tuple of ``(client_id, client_secret)`` in plaintext.

    Raises:
        GoogleHealthConfigError: When neither per-user nor server credentials are set.
    """
    if (
        user_integrations is not None
        and user_integrations.google_health_client_id
        and user_integrations.google_health_client_secret
    ):
        client_id = core_cryptography.decrypt_token_fernet(user_integrations.google_health_client_id)
        client_secret = core_cryptography.decrypt_token_fernet(user_integrations.google_health_client_secret)
        if client_id and client_secret:
            return client_id, client_secret

    if core_config.settings.GOOGLE_HEALTH_CLIENT_ID and core_config.settings.GOOGLE_HEALTH_CLIENT_SECRET:
        return core_config.settings.GOOGLE_HEALTH_CLIENT_ID, core_config.settings.GOOGLE_HEALTH_CLIENT_SECRET

    raise GoogleHealthConfigError(
        "Google Health OAuth client credentials are not configured. "
        "Provide a Client ID and Client Secret in Settings or configure server defaults."
    )


def get_missing_scope_keys(
    user_integrations: user_integrations_schema.UsersIntegrationsRead | None,
) -> list[str]:
    """Return canonical scope keys (``activity``, ``location``, ``metrics``, ``sleep``) missing from a linked token.

    Returns an empty list when Google Health is not linked.
    """
    if user_integrations is None or not user_integrations.google_health_token:
        return []
    granted = set((user_integrations.google_health_scopes or "").split())
    return [key for key, scope in SCOPE_KEY_MAP if scope not in granted]


def has_sleep_scope(scopes: str | None) -> bool:
    """Return True when the granted scope string includes the Google Health sleep scope."""
    if not scopes:
        return False
    return SLEEP_SCOPE in scopes.split()


def is_missing_sleep_scope(
    user_integrations: user_integrations_schema.UsersIntegrationsRead | None,
) -> bool:
    """Return True when Google Health is linked but the sleep scope has not been granted."""
    return "sleep" in get_missing_scope_keys(user_integrations)


def build_authorization_url(
    client_id: str,
    state: str,
    *,
    redirect_uri: str | None = None,
) -> str:
    """Build the Google OAuth2 authorization URL for Google Health scopes.

    Args:
        client_id: Google OAuth2 client ID.
        state: CSRF state token persisted for the user.
        redirect_uri: Optional callback URI override.

    Returns:
        Full authorization URL to redirect the browser to.
    """
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri or get_redirect_uri(),
        "response_type": "code",
        "scope": " ".join(OAUTH_SCOPES),
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
        "state": state,
    }
    return f"{GOOGLE_AUTH_URL}?{urlencode(params)}"


def parse_token_response(payload: dict[str, Any]) -> tuple[str, str | None, datetime, str | None]:
    """Extract normalized token fields from a Google OAuth2 token response.

    Args:
        payload: JSON dictionary returned by Google's token endpoint.

    Returns:
        Tuple of ``(access_token, refresh_token, expires_at, scopes)``.

    Raises:
        GoogleHealthAuthError: If ``access_token`` is missing.
    """
    access_token = payload.get("access_token")
    if not access_token or not isinstance(access_token, str):
        raise GoogleHealthAuthError("Google OAuth token response missing access_token")
    refresh_token = payload.get("refresh_token")
    if refresh_token is not None and not isinstance(refresh_token, str):
        refresh_token = None
    expires_in_raw = payload.get("expires_in", 3600)
    try:
        expires_in = max(60, int(expires_in_raw))
    except (TypeError, ValueError):
        expires_in = 3600
    expires_at = datetime.now(UTC) + timedelta(seconds=expires_in)
    scopes = payload.get("scope")
    if scopes is not None and not isinstance(scopes, str):
        scopes = None
    return access_token, refresh_token, expires_at, scopes


def exchange_code_for_tokens(
    client_id: str,
    client_secret: str,
    code: str,
    *,
    redirect_uri: str | None = None,
) -> dict[str, Any]:
    """Exchange an authorization code for Google OAuth2 access & refresh tokens.

    Args:
        client_id: Google OAuth2 client ID.
        client_secret: Google OAuth2 client secret.
        code: Authorization code from the OAuth callback.
        redirect_uri: Callback URI matching the authorization request.

    Returns:
        Parsed JSON token payload from Google.

    Raises:
        GoogleHealthAuthError: If Google rejects the code exchange.
    """
    response = requests.post(
        GOOGLE_TOKEN_URL,
        data={
            "client_id": client_id,
            "client_secret": client_secret,
            "code": code,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri or get_redirect_uri(),
        },
        timeout=_OAUTH_TIMEOUT_SECONDS,
    )
    if response.status_code >= 400:
        raise GoogleHealthAuthError(f"Token exchange failed: HTTP {response.status_code}")
    return response.json()


def refresh_access_token(
    client_id: str,
    client_secret: str,
    refresh_token: str,
) -> dict[str, Any]:
    """Refresh an expired Google OAuth2 access token using the refresh token.

    Args:
        client_id: Google OAuth2 client ID.
        client_secret: Google OAuth2 client secret.
        refresh_token: Stored refresh token.

    Returns:
        Parsed JSON token payload from Google.

    Raises:
        GoogleHealthAuthError: If Google rejects the refresh (e.g. ``invalid_grant``).
    """
    response = requests.post(
        GOOGLE_TOKEN_URL,
        data={
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        },
        timeout=_OAUTH_TIMEOUT_SECONDS,
    )
    if response.status_code >= 400:
        raise GoogleHealthAuthError(f"Token refresh failed: HTTP {response.status_code}")
    return response.json()


def revoke_token_best_effort(token: str | None) -> None:
    """Attempt to revoke a Google OAuth2 token; never raises on failure."""
    if not token:
        return
    try:
        requests.post(
            GOOGLE_REVOKE_URL,
            data={"token": token},
            timeout=_OAUTH_TIMEOUT_SECONDS,
        )
    except Exception as err:
        logger.info(f"Best-effort Google Health token revoke failed: {type(err).__name__}")


def token_needs_refresh(expires_at: datetime | None) -> bool:
    """Return True when the access token is expired or within the refresh margin."""
    if expires_at is None:
        return True
    aware = expires_at.replace(tzinfo=UTC) if expires_at.tzinfo is None else expires_at.astimezone(UTC)
    return datetime.now(UTC) >= aware - _TOKEN_REFRESH_MARGIN


def unlink_expired_account(user_id: int) -> None:
    """Unlink a Google Health account whose token failed permanently and notify the user.

    Mirrors Garmin Connect's expired-token flow: writes the unlink and notification
    row in one short session, then dispatches the WebSocket push onto the main loop.

    Args:
        user_id: The user whose Google Health account to unlink.
    """
    with SessionLocal() as db:
        user_integrations_crud.unlink_google_health_account(user_id, db, clear_client=False)
        notification, ws_message = notifications_integration.create_google_health_token_expired_notification(
            user_id, db
        )
    core_async_bridge.dispatch(
        websocket_integration.push_to_user(user_id, {"message": ws_message, "notification_id": notification.id})
    )
