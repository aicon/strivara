"""Activity sync orchestration for Google Health API v4."""

from __future__ import annotations

import re
import tempfile
from datetime import datetime, timedelta
from typing import Any

import core.cryptography as core_cryptography
import core.file_uploads as file_uploads
import core.logger as core_logger
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_ingestion.integration_service as activity_ingestion_integration
import modules.google_health.api_client as google_health_api_client
import modules.google_health.tcx_merge as tcx_merge
import modules.google_health.utils as google_health_utils
import modules.users.users_integrations.crud as user_integrations_crud
import modules.users.users_integrations.schema as user_integrations_schema
from core.database import SessionLocal

logger = core_logger.get_logger(__name__)

DEFAULT_LOOKBACK_DAYS = 7

_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9_.-]+")


def _extract_exercise_metadata(
    point: dict[str, Any],
) -> tuple[str, str, str | None, str | None, str | None, str | None, int | None]:
    """Extract normalized exercise fields from a Google Health dataPoint."""
    resource_name = str(point.get("name") or "")
    exercise_id = google_health_api_client.point_id(point)
    exercise = point.get("exercise") or {}
    exercise_type = exercise.get("exerciseType") or exercise.get("exercise_type")
    display_name = exercise.get("displayName") or exercise.get("display_name")

    interval = exercise.get("interval") or {}
    start_time = interval.get("startTime") or interval.get("start_time")
    end_time = interval.get("endTime") or interval.get("end_time")

    metrics = exercise.get("metricsSummary") or exercise.get("metrics_summary") or {}
    avg_hr_raw = metrics.get("averageHeartRateBeatsPerMinute") or metrics.get("average_heart_rate_beats_per_minute")
    avg_hr: int | None = None
    if avg_hr_raw is not None:
        try:
            avg_hr = round(float(avg_hr_raw))
        except (TypeError, ValueError):
            avg_hr = None

    return (
        resource_name,
        exercise_id,
        str(exercise_type) if exercise_type else None,
        str(display_name) if display_name else None,
        str(start_time) if start_time else None,
        str(end_time) if end_time else None,
        avg_hr,
    )


def _refresh_and_persist_token(
    user_id: int,
    user_integrations: user_integrations_schema.UsersIntegrationsRead,
) -> str:
    """Refresh a user's Google Health access token and persist it in a short DB session."""
    if not user_integrations.google_health_refresh_token:
        raise google_health_utils.GoogleHealthAuthError("No Google Health refresh token stored")
    client_id, client_secret = google_health_utils.resolve_client_credentials(user_integrations)
    refresh_token = core_cryptography.decrypt_token_fernet(user_integrations.google_health_refresh_token)
    if not refresh_token:
        raise google_health_utils.GoogleHealthAuthError("Stored Google Health refresh token could not be decrypted")

    payload = google_health_utils.refresh_access_token(client_id, client_secret, refresh_token)
    access_token, new_refresh_token, expires_at, scopes = google_health_utils.parse_token_response(payload)
    with SessionLocal() as db:
        user_integrations_crud.link_google_health_account(
            user_id,
            access_token=access_token,
            refresh_token=new_refresh_token,
            expires_at=expires_at,
            scopes=scopes,
            db=db,
        )
    return access_token


def build_client_for_user(
    user_id: int,
    user_integrations: user_integrations_schema.UsersIntegrationsRead,
) -> google_health_api_client.GoogleHealthApiClient | None:
    """Create an authenticated API client for the user, refreshing the token if needed."""
    if not user_integrations.google_health_token:
        return None

    if google_health_utils.token_needs_refresh(user_integrations.google_health_token_expires_at):
        access_token = _refresh_and_persist_token(user_id, user_integrations)
    else:
        decrypted = core_cryptography.decrypt_token_fernet(user_integrations.google_health_token)
        if not decrypted:
            raise google_health_utils.GoogleHealthAuthError("Stored Google Health access token could not be decrypted")
        access_token = decrypted

    return google_health_api_client.GoogleHealthApiClient(
        access_token=access_token,
        refresh_callback=lambda: _refresh_and_persist_token(user_id, user_integrations),
        scopes=user_integrations.google_health_scopes,
    )


_build_client_for_user = build_client_for_user


def _ingest_tcx_for_exercise(
    user_id: int,
    exercise_id: str,
    tcx_text: str,
    *,
    activity_name: str | None,
    activity_type: int | None,
) -> list[activity_schema.ActivityRead]:
    """Validate and ingest a single exported TCX payload through the activity pipeline."""
    safe_id = _SAFE_FILENAME_RE.sub("_", exercise_id)[:80] or "exercise"
    with tempfile.TemporaryDirectory(prefix="ghealth-activity-") as work_dir:
        try:
            tcx_path = file_uploads.save_validated_bytes_sync(
                tcx_text.encode("utf-8"),
                kind=file_uploads.UploadKind.ACTIVITY,
                upload_dir=work_dir,
                filename=f"{safe_id}.tcx",
            )
        except Exception as err:
            logger.warning(
                f"User {user_id}: Google Health TCX for exercise {exercise_id} failed validation: {type(err).__name__}"
            )
            return []

        with SessionLocal() as db:
            parsed = activity_ingestion_integration.ingest_activity_file(
                user_id=user_id,
                file_path=str(tcx_path),
                db=db,
                source=activity_ingestion_integration.GoogleHealthSource(
                    google_health_activity_id=exercise_id,
                    activity_name=activity_name,
                    activity_type=activity_type,
                ),
            )
        return parsed or []


def get_user_google_health_activities_by_dates(
    start_date: datetime,
    end_date: datetime,
    user_id: int,
) -> list[activity_schema.ActivityRead] | None:
    """Fetch and ingest a user's Google Health GPS activities within ``[start_date, end_date]``.

    Runs on a worker thread. Network calls run with no DB session open; each
    dedup check and activity ingestion opens its own short session. Permanent
    authentication failures unlink the account and notify the user.

    Args:
        start_date: Inclusive start of the sync window.
        end_date: Inclusive end of the sync window.
        user_id: Owning user ID.

    Returns:
        List of stored activities, or ``None`` when Google Health is not linked
        or an account-level error aborted the sync.
    """
    with SessionLocal() as db:
        user_integrations = user_integrations_crud.get_user_integrations_by_user_id(user_id, db)

    if user_integrations is None or not user_integrations.google_health_token:
        return None

    try:
        client = _build_client_for_user(user_id, user_integrations)
        if client is None:
            return None

        client.verify_identity()

        civil_start = start_date.date().isoformat()
        civil_end_exclusive = (end_date.date() + timedelta(days=1)).isoformat()
        exercises = client.list_exercises(civil_start, civil_end_exclusive)
    except google_health_utils.GoogleHealthAuthError as err:
        logger.error(f"User {user_id}: Google Health auth failed; unlinking account: {err}")
        google_health_utils.unlink_expired_account(user_id)
        return None
    except google_health_api_client.GoogleHealthAccountNotLinkedError as err:
        logger.warning(f"User {user_id}: {err}")
        return None
    except Exception as err:
        logger.error(f"User {user_id}: Google Health sync failed: {err}", exc_info=err)
        return None

    stored: list[activity_schema.ActivityRead] = []
    for point in exercises:
        (
            resource_name,
            exercise_id,
            exercise_type,
            display_name,
            ex_start,
            ex_end,
            avg_hr,
        ) = _extract_exercise_metadata(point)

        if not resource_name or not exercise_id:
            continue

        with SessionLocal() as db:
            existing = activity_integration.get_activity_by_google_health_id(exercise_id, user_id, db)
        if existing is not None:
            logger.debug(f"User {user_id}: Google Health exercise {exercise_id} already stored; skipping")
            continue

        try:
            tcx_text, hr_count = client.export_exercise_tcx(
                resource_name,
                exercise_type=exercise_type,
                start_time=ex_start,
                end_time=ex_end,
                average_hr_bpm=avg_hr,
            )
        except google_health_utils.GoogleHealthAuthError as err:
            logger.error(f"User {user_id}: Google Health auth failed during TCX export; unlinking account: {err}")
            google_health_utils.unlink_expired_account(user_id)
            return stored or None
        except Exception as err:
            logger.warning(f"User {user_id}: Failed to export TCX for Google Health exercise {exercise_id}: {err}")
            continue

        # Phase 1 imports GPS workouts only; skip GPS-less indoor exercises cleanly
        # so they neither fail nor block future TCX availability / Phase 3 indoor sync.
        if not tcx_merge.has_gps_trackpoints(tcx_text):
            logger.info(
                f"User {user_id}: Skipping Google Health exercise {exercise_id} (no GPS trackpoints in TCX yet)"
            )
            continue

        activity_type_id = tcx_merge.activity_type_from_exercise_type(exercise_type)
        created = _ingest_tcx_for_exercise(
            user_id,
            exercise_id,
            tcx_text,
            activity_name=display_name,
            activity_type=activity_type_id,
        )
        if created:
            logger.info(
                f"User {user_id}: Imported Google Health exercise {exercise_id} "
                f"(type={exercise_type}, hr_samples={hr_count})"
            )
            stored.extend(created)

    return stored
