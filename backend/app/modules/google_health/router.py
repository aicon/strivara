"""FastAPI router for Google Health API v4 OAuth2 linking and activity sync."""

from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Annotated

import jasil.providers as platform_providers
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Security, status
from sqlalchemy.orm import Session

import core.cryptography as core_cryptography
import core.database as core_database
import core.dependencies as core_dependencies
import core.exceptions as core_exceptions
import core.logger as core_logger
import core.rate_limit as core_rate_limit
import modules.activities.activity_ingestion.integration_service as activity_ingestion_integration
import modules.activities.activity_ingestion.schema as activity_ingestion_schema
import modules.auth.dependencies as auth_dependencies
import modules.google_health.health_utils as google_health_health_utils
import modules.google_health.provider_registry as google_health_provider_registry
import modules.google_health.schema as google_health_schema
import modules.google_health.utils as google_health_utils
import modules.users.users_integrations.crud as user_integrations_crud

logger = core_logger.get_logger(__name__)

router = APIRouter()

_MAX_SYNC_RANGE_DAYS = 365


def _validate_sync_date_range(start_date: date, end_date: date) -> None:
    """Ensure ``start_date <= end_date`` and the range does not exceed 365 days."""
    if start_date > end_date:
        raise core_exceptions.InvalidInputError("start_date must not be after end_date")
    if (end_date - start_date).days > _MAX_SYNC_RANGE_DAYS:
        raise core_exceptions.InvalidInputError(f"Date range must not exceed {_MAX_SYNC_RANGE_DAYS} days")


@router.get(
    "/config",
    response_model=google_health_schema.GoogleHealthConfigResponse,
)
def google_health_config(
    _validate_access_token: Annotated[
        Callable,
        Depends(auth_dependencies.validate_access_token),
    ],
    _check_scopes: Annotated[
        Callable,
        Security(auth_dependencies.check_scopes, scopes=["profile"]),
    ],
    token_user_id: Annotated[
        int,
        Depends(auth_dependencies.get_sub_from_access_token),
    ],
    db: Annotated[Session, Depends(core_database.get_db)],
) -> google_health_schema.GoogleHealthConfigResponse:
    """Return OAuth configuration details needed by the frontend Connect dialog."""
    user_integrations = user_integrations_crud.get_user_integrations_by_user_id(token_user_id, db)
    has_user_client = bool(
        user_integrations
        and user_integrations.google_health_client_id
        and user_integrations.google_health_client_secret
    )
    missing_scopes = google_health_utils.get_missing_scope_keys(user_integrations)
    return google_health_schema.GoogleHealthConfigResponse(
        has_server_client=google_health_utils.has_server_client_credentials(),
        has_user_client=has_user_client,
        redirect_uri=google_health_utils.get_redirect_uri(),
        scopes=list(google_health_utils.OAUTH_SCOPES),
        missing_sleep_scope="sleep" in missing_scopes,
        missing_scopes=missing_scopes,
        sync_activities=(
            user_integrations.google_health_sync_activities if user_integrations is not None else True
        ),
        sync_health=(
            user_integrations.google_health_sync_health if user_integrations is not None else True
        ),
    )


@router.put(
    "/sync-settings",
    response_model=google_health_schema.GoogleHealthSyncSettings,
)
def google_health_update_sync_settings(
    payload: google_health_schema.GoogleHealthSyncSettings,
    _validate_access_token: Annotated[
        Callable,
        Depends(auth_dependencies.validate_access_token),
    ],
    _check_scopes: Annotated[
        Callable,
        Security(auth_dependencies.check_scopes, scopes=["profile"]),
    ],
    token_user_id: Annotated[
        int,
        Depends(auth_dependencies.get_sub_from_access_token),
    ],
    db: Annotated[Session, Depends(core_database.get_db)],
) -> google_health_schema.GoogleHealthSyncSettings:
    """Update automatic background sync preferences for Google Health."""
    updated = user_integrations_crud.set_user_google_health_sync_settings(
        token_user_id,
        sync_activities=payload.sync_activities,
        sync_health=payload.sync_health,
        db=db,
    )
    return google_health_schema.GoogleHealthSyncSettings(
        sync_activities=updated.google_health_sync_activities,
        sync_health=updated.google_health_sync_health,
    )


@router.put("/client")
def google_health_set_user_client(
    client: google_health_schema.GoogleHealthClient,
    _validate_access_token: Annotated[
        Callable,
        Depends(auth_dependencies.validate_access_token),
    ],
    _check_scopes: Annotated[
        Callable,
        Security(auth_dependencies.check_scopes, scopes=["profile"]),
    ],
    token_user_id: Annotated[
        int,
        Depends(auth_dependencies.get_sub_from_access_token),
    ],
    db: Annotated[Session, Depends(core_database.get_db)],
) -> dict[str, str]:
    """Store or clear per-user encrypted Google Health OAuth client credentials."""
    client_id = (client.client_id or "").strip() or None
    client_secret = (client.client_secret or "").strip() or None
    if bool(client_id) != bool(client_secret):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Both client_id and client_secret must be provided together",
        )
    user_integrations_crud.set_user_google_health_client(token_user_id, client_id, client_secret, db)
    return {"detail": f"Google Health client for user {token_user_id} updated successfully"}


@router.post(
    "/authorize",
    response_model=google_health_schema.GoogleHealthAuthorizeResponse,
)
def google_health_authorize(
    _validate_access_token: Annotated[
        Callable,
        Depends(auth_dependencies.validate_access_token),
    ],
    _check_scopes: Annotated[
        Callable,
        Security(auth_dependencies.check_scopes, scopes=["profile"]),
    ],
    token_user_id: Annotated[
        int,
        Depends(auth_dependencies.get_sub_from_access_token),
    ],
    db: Annotated[Session, Depends(core_database.get_db)],
) -> google_health_schema.GoogleHealthAuthorizeResponse:
    """Generate a CSRF state and return the Google OAuth2 authorization URL."""
    user_integrations = user_integrations_crud.get_user_integrations_by_user_id(token_user_id, db)
    try:
        client_id, _ = google_health_utils.resolve_client_credentials(user_integrations)
    except google_health_utils.GoogleHealthConfigError as err:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(err),
        ) from err

    state = google_health_utils.generate_oauth_state()
    user_integrations_crud.set_user_google_health_state(token_user_id, state, db)
    authorization_url = google_health_utils.build_authorization_url(client_id, state)
    return google_health_schema.GoogleHealthAuthorizeResponse(
        authorization_url=authorization_url,
        state=state,
    )


@router.put("/link")
def google_health_link(
    state: str,
    code: str,
    _validate_access_token: Annotated[
        Callable,
        Depends(auth_dependencies.validate_access_token),
    ],
    _check_scopes: Annotated[
        Callable,
        Security(auth_dependencies.check_scopes, scopes=["profile"]),
    ],
    token_user_id: Annotated[
        int,
        Depends(auth_dependencies.get_sub_from_access_token),
    ],
    db: Annotated[Session, Depends(core_database.get_db)],
) -> dict[str, str]:
    """Validate CSRF state and exchange the Google OAuth2 authorization code for tokens."""
    user_integrations = user_integrations_crud.get_user_integrations_by_google_health_state(state, db)
    if user_integrations is None or user_integrations.user_id != token_user_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invalid or expired Google Health OAuth state",
        )

    try:
        client_id, client_secret = google_health_utils.resolve_client_credentials(user_integrations)
    except google_health_utils.GoogleHealthConfigError as err:
        user_integrations_crud.set_user_google_health_state(token_user_id, None, db)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(err),
        ) from err

    try:
        payload = google_health_utils.exchange_code_for_tokens(client_id, client_secret, code)
        access_token, refresh_token, expires_at, scopes = google_health_utils.parse_token_response(payload)
        user_integrations_crud.link_google_health_account(
            token_user_id,
            access_token=access_token,
            refresh_token=refresh_token,
            expires_at=expires_at,
            scopes=scopes,
            db=db,
        )
        return {"detail": f"Google Health linked successfully for user {token_user_id}"}
    except Exception as err:
        logger.error(f"Unable to link Google Health account for user {token_user_id}: {err}", exc_info=err)
        user_integrations_crud.set_user_google_health_state(token_user_id, None, db)
        raise HTTPException(
            status_code=status.HTTP_424_FAILED_DEPENDENCY,
            detail="Unable to link Google Health account",
        ) from err


@router.get(
    "/activities",
    status_code=202,
    response_model=activity_ingestion_schema.ActivityIngestionJobRead,
)
@core_rate_limit.limiter.limit(core_rate_limit.PROVIDER_SYNC)
def google_health_retrieve_activities_days(
    request: Request,
    start_date: date,
    end_date: date,
    _validate_access_token: Annotated[
        Callable,
        Depends(auth_dependencies.validate_access_token),
    ],
    _check_scopes: Annotated[
        Callable,
        Security(auth_dependencies.check_scopes, scopes=["profile"]),
    ],
    token_user_id: Annotated[
        int,
        Depends(auth_dependencies.get_sub_from_access_token),
    ],
    db: Annotated[Session, Depends(core_database.get_db)],
    storage: Annotated[
        platform_providers.StorageProvider,
        Depends(core_dependencies.get_storage),
    ],
) -> activity_ingestion_schema.ActivityIngestionJobRead:
    """Queue a Google Health activity sync over an explicit date range."""
    _validate_sync_date_range(start_date, end_date)

    job = activity_ingestion_integration.request_provider_sync(
        token_user_id,
        google_health_provider_registry.PROVIDER_NAME,
        datetime.combine(start_date, datetime.min.time(), tzinfo=UTC),
        datetime.combine(end_date, datetime.max.time(), tzinfo=UTC),
        storage,
        db,
    )
    logger.info(f"Google Health activities queued for user {token_user_id}")
    return job


@router.get("/health", status_code=202)
@core_rate_limit.limiter.limit(core_rate_limit.PROVIDER_SYNC)
def google_health_retrieve_health_days(
    request: Request,
    start_date: date,
    end_date: date,
    _validate_access_token: Annotated[
        Callable,
        Depends(auth_dependencies.validate_access_token),
    ],
    _check_scopes: Annotated[
        Callable,
        Security(auth_dependencies.check_scopes, scopes=["profile"]),
    ],
    token_user_id: Annotated[
        int,
        Depends(auth_dependencies.get_sub_from_access_token),
    ],
    background_tasks: BackgroundTasks,
) -> dict[str, str]:
    """Queue a background Google Health daily health metrics sync over a date range."""
    _validate_sync_date_range(start_date, end_date)

    start_datetime = datetime.combine(start_date, datetime.min.time(), tzinfo=UTC)
    end_datetime = datetime.combine(end_date, datetime.max.time(), tzinfo=UTC)
    background_tasks.add_task(
        google_health_health_utils.get_user_google_health_health_by_dates,
        start_datetime,
        end_datetime,
        token_user_id,
    )
    logger.info(f"Google Health health data will be processed in the background for user {token_user_id}")
    return {"detail": f"Google Health health data will be processed in the background for {token_user_id}"}


@router.delete("/unlink")
def google_health_unlink(
    _validate_access_token: Annotated[
        Callable,
        Depends(auth_dependencies.validate_access_token),
    ],
    _check_scopes: Annotated[
        Callable,
        Security(auth_dependencies.check_scopes, scopes=["profile"]),
    ],
    token_user_id: Annotated[
        int,
        Depends(auth_dependencies.get_sub_from_access_token),
    ],
    db: Annotated[Session, Depends(core_database.get_db)],
) -> dict[str, str]:
    """Revoke stored Google Health OAuth tokens (best-effort) and unlink the account."""
    user_integrations = user_integrations_crud.get_user_integrations_by_user_id(token_user_id, db)
    if user_integrations is not None:
        token_to_revoke = None
        if user_integrations.google_health_refresh_token:
            token_to_revoke = core_cryptography.decrypt_token_fernet(user_integrations.google_health_refresh_token)
        elif user_integrations.google_health_token:
            token_to_revoke = core_cryptography.decrypt_token_fernet(user_integrations.google_health_token)
        google_health_utils.revoke_token_best_effort(token_to_revoke)

    user_integrations_crud.unlink_google_health_account(token_user_id, db)
    return {"detail": f"Google Health unlinked for user {token_user_id} successfully"}
