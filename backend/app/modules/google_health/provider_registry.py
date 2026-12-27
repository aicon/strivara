"""Registers Google Health as an activity provider ingestion can pull from."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import core.logger as core_logger
import modules.activities.activity_ingestion.integration_service as activity_ingestion_integration
import modules.google_health.activity_utils as google_health_activity_utils
import modules.google_health.health_utils as google_health_health_utils
import modules.users.users.utils as users_utils
import modules.users.users_integrations.crud as user_integrations_crud
from core.database import SessionLocal

logger = core_logger.get_logger(__name__)

PROVIDER_NAME = "google_health"
_DAILY_STEPS_REFRESH_DAYS = 2


def _sync_recent_daily_steps_best_effort(user_id: int, window_end: datetime) -> None:
    """Refresh Google Health daily steps for the last 2 days without failing activity sync."""
    try:
        with SessionLocal() as db:
            user_integrations = user_integrations_crud.get_user_integrations_by_user_id(user_id, db)
            try:
                zone_name = users_utils.resolve_user_timezone(user_id, db)
            except Exception:
                zone_name = "UTC"
        if user_integrations is None or not user_integrations.google_health_token:
            return
        client = google_health_activity_utils.build_client_for_user(user_id, user_integrations)
        if client is None:
            return
        if window_end.tzinfo is not None:
            try:
                user_zone = ZoneInfo(zone_name)
            except (TypeError, ValueError, ZoneInfoNotFoundError):
                user_zone = ZoneInfo("UTC")
            end_day = window_end.astimezone(user_zone).date()
        else:
            # Naive datetimes from manual date-range refreshes already represent a civil date.
            end_day = window_end.date()
        start_day = end_day - timedelta(days=_DAILY_STEPS_REFRESH_DAYS - 1)
        google_health_health_utils.fetch_and_process_steps_by_dates(client, start_day, end_day, user_id)
    except Exception as err:
        logger.warning(f"User {user_id}: Best-effort Google Health daily steps sync failed during refresh: {err}")


def _fetch_window(
    user_id: int,
    window_start: datetime,
    window_end: datetime,
) -> activity_ingestion_integration.ProviderRefreshSummary | None:
    """Fetch and store a user's Google Health activities in the given window.

    Automatic hourly refreshes from ``activity_ingestion`` pass a 1-day rolling
    window (non-midnight timestamps). For Google Health, widen that automatic
    window to the 7-day default lookback so delayed Fitbit/cloud TCX exports are
    picked up automatically while explicit manual date ranges stay exact and
    allow re-importing previously deleted exercises (``include_deleted=True``).

    Args:
        user_id: The user whose Google Health account to pull from.
        window_start: Inclusive start of the window.
        window_end: Inclusive end of the window.

    Returns:
        A :class:`ProviderRefreshSummary`, or ``None`` when Google Health is not linked.
    """
    is_auto_refresh = (
        window_end - window_start <= timedelta(days=1, minutes=5) and window_start.time() != datetime.min.time()
    )
    effective_start = (
        window_end - timedelta(days=google_health_activity_utils.DEFAULT_LOOKBACK_DAYS)
        if is_auto_refresh
        else window_start
    )
    summary = google_health_activity_utils.get_user_google_health_activities_by_dates_summary(
        effective_start,
        window_end,
        user_id,
        include_deleted=not is_auto_refresh,
    )
    if summary is not None:
        _sync_recent_daily_steps_best_effort(user_id, window_end)
    return summary


def _linked_user_ids(after_id: int, limit: int) -> list[int]:
    """Page through the users who have linked Google Health.

    Args:
        after_id: Return only users with an id greater than this.
        limit: Maximum number of user ids to return.

    Returns:
        The linked user ids, ascending.
    """
    with SessionLocal() as db:
        return user_integrations_crud.list_user_ids_with_google_health_linked(after_id, limit, db)


def register_activity_provider() -> None:
    """Register Google Health on the activities provider registry."""
    activity_ingestion_integration.register_activity_provider(PROVIDER_NAME, _fetch_window, _linked_user_ids)
