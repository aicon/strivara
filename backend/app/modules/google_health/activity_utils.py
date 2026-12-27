"""Activity sync orchestration for Google Health API v4."""

from __future__ import annotations

import re
import tempfile
from datetime import UTC, datetime, timedelta
from typing import Any

import core.cryptography as core_cryptography
import core.file_uploads as file_uploads
import core.logger as core_logger
import core.timezone as core_timezone
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_ingestion.integration_service as activity_ingestion_integration
import modules.activities.activity_streams.constants as activity_streams_constants
import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.google_health.api_client as google_health_api_client
import modules.google_health.tcx_merge as tcx_merge
import modules.google_health.utils as google_health_utils
import modules.users.users.utils as users_utils
import modules.users.users_integrations.crud as user_integrations_crud
import modules.users.users_integrations.schema as user_integrations_schema
from core.database import SessionLocal

logger = core_logger.get_logger(__name__)

DEFAULT_LOOKBACK_DAYS = 7
GPS_GRACE_WINDOW = timedelta(hours=2)

# Outdoor sports where Fitbit / Google Health may publish the exercise summary
# before GPS TCX processing finishes; defer GPS-less imports within GPS_GRACE_WINDOW.
_OUTDOOR_GPS_EXERCISE_TYPES: frozenset[str] = frozenset(
    {
        "RUNNING",
        "TRAIL_RUNNING",
        "WALKING",
        "HIKING",
        "BIKING",
        "CYCLING",
        "MOUNTAIN_BIKING",
        "GRAVEL_CYCLING",
        "SWIMMING_OPEN_WATER",
        "SKIING",
        "SNOWBOARDING",
        "SNOWSHOEING",
        "KAYAKING",
        "PADDLING",
        "SURFING",
        "SKATING",
        "GOLF",
    }
)

_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9_.-]+")

# Default fallback activity type when Google Health exerciseType is absent (Workout)
_DEFAULT_FALLBACK_ACTIVITY_TYPE = 10


def _extract_exercise_metadata(point: dict[str, Any]) -> google_health_api_client.ExerciseMetadata:
    """Extract normalized exercise fields from a Google Health dataPoint."""
    return google_health_api_client.extract_exercise_metadata(point)


def _normalize_exercise_type(exercise_type: str | None) -> str:
    """Normalize a Google Health ``exerciseType`` string for set membership checks."""
    return (exercise_type or "").strip().upper().replace(" ", "_").replace("-", "_")


def _default_activity_name(exercise_type: str | None) -> str:
    """Build a human-readable activity name when Google Health omits ``displayName``."""
    norm = _normalize_exercise_type(exercise_type)
    if not norm:
        return "Google Health Workout"
    return norm.replace("_", " ").title()


def _should_defer_for_gps(
    exercise_type: str | None,
    end_time: datetime | None,
    *,
    location_forbidden: bool,
    now_utc: datetime | None = None,
) -> bool:
    """Return True when a fresh outdoor exercise without GPS should wait for a later sync.

    When ``location_forbidden`` is True (``LOCATION_SCOPE`` missing or 403), GPS
    will never arrive so we import immediately on the GPS-less path.
    """
    if location_forbidden or end_time is None:
        return False
    if _normalize_exercise_type(exercise_type) not in _OUTDOOR_GPS_EXERCISE_TYPES:
        return False
    now = now_utc if now_utc is not None else datetime.now(UTC)
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    end_aware = end_time.replace(tzinfo=UTC) if end_time.tzinfo is None else end_time.astimezone(UTC)
    return (now - end_aware) < GPS_GRACE_WINDOW


def _build_indoor_parsed_activity(
    user_id: int,
    meta: google_health_api_client.ExerciseMetadata,
    hr_samples: list[tuple[datetime, int]],
    *,
    timezone_name: str | None = None,
) -> activity_contracts.ParsedActivity | None:
    """Build a canonical :class:`ParsedActivity` from Google Health metadata + HR samples."""
    start_dt = tcx_merge.parse_rfc3339(meta.start_time or "")
    end_dt = tcx_merge.parse_rfc3339(meta.end_time or "")
    if start_dt is None:
        logger.warning(f"User {user_id}: Google Health exercise {meta.exercise_id} missing start_time; skipping")
        return None
    start_dt = core_timezone.to_utc_second(start_dt)
    if end_dt is not None:
        end_dt = core_timezone.to_utc_second(end_dt)
    if end_dt is None or end_dt < start_dt:
        if meta.active_duration_seconds is not None and meta.active_duration_seconds > 0:
            end_dt = core_timezone.to_utc_second(start_dt + timedelta(seconds=meta.active_duration_seconds))
        else:
            end_dt = start_dt

    elapsed_seconds = max(0.0, (end_dt - start_dt).total_seconds())
    timer_seconds = (
        meta.active_duration_seconds
        if (meta.active_duration_seconds is not None and meta.active_duration_seconds > 0)
        else elapsed_seconds
    )

    distance_m = round(meta.distance_mm / 1000.0) if (meta.distance_mm is not None and meta.distance_mm > 0) else 0
    elevation_gain_m = (
        round(meta.elevation_gain_mm / 1000.0)
        if (meta.elevation_gain_mm is not None and meta.elevation_gain_mm > 0)
        else None
    )

    average_speed: float | None = None
    pace: float | None = None
    if distance_m > 0 and timer_seconds > 0:
        if meta.average_speed_mm_s is not None and meta.average_speed_mm_s > 0:
            average_speed = meta.average_speed_mm_s / 1000.0
        else:
            average_speed = distance_m / timer_seconds
        if meta.average_pace_s_m is not None and meta.average_pace_s_m > 0:
            pace = meta.average_pace_s_m
        else:
            pace = timer_seconds / distance_m

    hr_waypoints: list[dict[str, Any]] = []
    valid_bpms: list[int] = []
    for sample_ts, bpm in hr_samples:
        if bpm > 0:
            hr_waypoints.append({"time": core_timezone.format_utc(sample_ts), "hr": int(bpm)})
            valid_bpms.append(int(bpm))

    average_hr: int | None
    max_hr: int | None
    if valid_bpms:
        average_hr = round(sum(valid_bpms) / len(valid_bpms))
        max_hr = max(valid_bpms)
    else:
        average_hr = meta.average_hr_bpm
        max_hr = None

    activity_type_id = tcx_merge.activity_type_from_exercise_type(meta.exercise_type) or _DEFAULT_FALLBACK_ACTIVITY_TYPE
    activity_name = (meta.display_name or _default_activity_name(meta.exercise_type))[:250]
    total_cycles = (
        meta.steps
        if meta.steps is not None and meta.steps > 0 and activity_type_id in activity_constants.FOOT_STEP_ACTIVITY_TYPES
        else None
    )

    import_info: dict[str, Any] = {
        "imported": True,
        "import_source": "google_health",
        "import_ISO_time": datetime.now(UTC).isoformat(),
    }
    if meta.steps is not None:
        import_info["steps"] = meta.steps

    activity_core = activity_contracts.ActivityCore(
        user_id=user_id,
        name=activity_name,
        activity_type=activity_type_id,
        distance=distance_m,
        start_time=start_dt,
        end_time=end_dt,
        timezone=timezone_name,
        total_elapsed_time=elapsed_seconds,
        total_timer_time=timer_seconds,
        elevation_gain=elevation_gain_m,
        average_speed=average_speed,
        pace=pace,
        average_hr=average_hr,
        max_hr=max_hr,
        calories=meta.calories_kcal,
        total_cycles=total_cycles,
        tracker_manufacturer=meta.tracker_manufacturer,
        tracker_model=meta.tracker_model,
        google_health_activity_id=meta.exercise_id,
        import_info=import_info,
    )

    components: dict[str, Any] = {}
    if hr_waypoints:
        components["streams"] = [
            activity_streams_contracts.ParsedStream(
                stream_type=activity_streams_constants.STREAM_TYPE_HR,
                stream_waypoints=hr_waypoints,
            )
        ]

    return activity_contracts.ParsedActivity(activity=activity_core, components=components)


def _ingest_indoor_exercise(
    user_id: int,
    meta: google_health_api_client.ExerciseMetadata,
    client: google_health_api_client.GoogleHealthApiClient,
) -> activity_ingestion_integration.FileImportResult | None:
    """Import a GPS-less Google Health exercise directly via ``ingest_parsed_activity_result``."""
    start_dt = tcx_merge.parse_rfc3339(meta.start_time or "")
    end_dt = tcx_merge.parse_rfc3339(meta.end_time or "")
    hr_samples = client.list_heart_rates_for_interval(start_dt, end_dt)

    with SessionLocal() as db:
        try:
            timezone_name: str | None = users_utils.resolve_user_timezone(user_id, db)
        except Exception:
            timezone_name = None

    parsed = _build_indoor_parsed_activity(user_id, meta, hr_samples, timezone_name=timezone_name)
    if parsed is None:
        return None

    activity_type_id = tcx_merge.activity_type_from_exercise_type(meta.exercise_type)
    with SessionLocal() as db:
        result = activity_ingestion_integration.ingest_parsed_activity_result(
            user_id=user_id,
            parsed=parsed,
            db=db,
            source=activity_ingestion_integration.GoogleHealthSource(
                google_health_activity_id=meta.exercise_id,
                activity_name=meta.display_name,
                activity_type=activity_type_id,
            ),
        )
    if result is not None and result.created:
        logger.info(
            f"User {user_id}: Imported GPS-less Google Health exercise {meta.exercise_id} "
            f"(type={meta.exercise_type}, hr_samples={len(hr_samples)})"
        )
    return result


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
    steps: int | None = None,
) -> activity_ingestion_integration.FileImportResult | None:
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
            return None

        with SessionLocal() as db:
            result = activity_ingestion_integration.ingest_activity_file_result(
                user_id=user_id,
                file_path=str(tcx_path),
                db=db,
                source=activity_ingestion_integration.GoogleHealthSource(
                    google_health_activity_id=exercise_id,
                    activity_name=activity_name,
                    activity_type=activity_type,
                ),
            )
            if (
                result is not None
                and result.created
                and steps is not None
                and steps > 0
                and activity_type in activity_constants.FOOT_STEP_ACTIVITY_TYPES
            ):
                updated_created: list[activity_schema.ActivityRead] = []
                any_updated = False
                for created_activity in result.created:
                    if not created_activity.total_cycles:
                        updated = activity_integration.set_activity_total_cycles_if_missing(
                            created_activity.id, steps, db
                        )
                        if updated:
                            any_updated = True
                            updated_created.append(created_activity.model_copy(update={"total_cycles": steps}))
                            continue
                    updated_created.append(created_activity)
                if any_updated:
                    db.commit()
                    result = activity_ingestion_integration.FileImportResult(
                        created=updated_created,
                        already_stored=result.already_stored,
                    )
            return result


def _clear_tombstone_if_needed(user_id: int, exercise_id: str, deleted_ids: set[str]) -> None:
    """Remove a Google Health tombstone once the user manually re-imported or matched it."""
    if exercise_id not in deleted_ids:
        return
    with SessionLocal() as db:
        activity_integration.clear_deleted_provider_external_id(user_id, "google_health", exercise_id, db)
        db.commit()
    deleted_ids.discard(exercise_id)
    logger.info(f"User {user_id}: Cleared Google Health tombstone for exercise {exercise_id}")


def get_user_google_health_activities_by_dates_summary(
    start_date: datetime,
    end_date: datetime,
    user_id: int,
    *,
    include_deleted: bool = False,
) -> activity_ingestion_integration.ProviderRefreshSummary | None:
    """Fetch and ingest Google Health activities, returning created rows vs skipped duplicates.

    Args:
        start_date: Inclusive start of the sync window.
        end_date: Inclusive end of the sync window.
        user_id: Owning user ID.
        include_deleted: When ``False`` (auto/quick refresh), tombstoned exercises
            are skipped. When ``True`` (manual settings fetch), tombstoned
            exercises may be re-imported and their tombstone cleared.

    Returns:
        :class:`ProviderRefreshSummary`, or ``None`` when Google Health is not
        linked or an account-level error aborted the sync.
    """
    with SessionLocal() as db:
        user_integrations = user_integrations_crud.get_user_integrations_by_user_id(user_id, db)
        deleted_ids = activity_integration.list_deleted_provider_external_ids(user_id, "google_health", db)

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
    skipped_duplicates: list[activity_schema.ActivityRead] = []
    location_forbidden = not client.has_location_scope()
    for point in exercises:
        meta = _extract_exercise_metadata(point)

        if not meta.resource_name or not meta.exercise_id:
            continue

        if not include_deleted and meta.exercise_id in deleted_ids:
            logger.info(f"User {user_id}: Skipping deleted Google Health exercise {meta.exercise_id} (tombstoned)")
            continue

        with SessionLocal() as db:
            existing = activity_integration.get_activity_by_google_health_id(meta.exercise_id, user_id, db)
        if existing is not None:
            logger.debug(f"User {user_id}: Google Health exercise {meta.exercise_id} already stored; skipping")
            if include_deleted:
                _clear_tombstone_if_needed(user_id, meta.exercise_id, deleted_ids)
            continue

        tcx_text: str | None = None
        hr_count = 0
        if not location_forbidden:
            try:
                tcx_text, hr_count = client.export_exercise_tcx(
                    meta.resource_name,
                    exercise_type=meta.exercise_type,
                    start_time=meta.start_time,
                    end_time=meta.end_time,
                    average_hr_bpm=meta.average_hr_bpm,
                )
            except google_health_utils.GoogleHealthAuthError as err:
                logger.error(f"User {user_id}: Google Health auth failed during TCX export; unlinking account: {err}")
                google_health_utils.unlink_expired_account(user_id)
                if stored or skipped_duplicates:
                    return activity_ingestion_integration.ProviderRefreshSummary(
                        created=stored,
                        skipped_duplicates=skipped_duplicates,
                    )
                return None
            except google_health_api_client.GoogleHealthApiError as err:
                if err.status_code == 403:
                    location_forbidden = True
                    logger.warning(
                        f"User {user_id}: Google Health TCX export returned 403 (missing location scope); "
                        f"falling back to GPS-less import for exercise {meta.exercise_id}"
                    )
                elif err.status_code == 404:
                    logger.info(f"User {user_id}: No TCX export (404) for Google Health exercise {meta.exercise_id}")
                else:
                    logger.warning(
                        f"User {user_id}: Failed to export TCX for Google Health exercise {meta.exercise_id}: {err}"
                    )
                    continue
            except Exception as err:
                logger.warning(
                    f"User {user_id}: Failed to export TCX for Google Health exercise {meta.exercise_id}: {err}"
                )
                continue

        if tcx_text is not None and tcx_merge.has_gps_trackpoints(tcx_text):
            activity_type_id = tcx_merge.activity_type_from_exercise_type(meta.exercise_type)
            result = _ingest_tcx_for_exercise(
                user_id,
                meta.exercise_id,
                tcx_text,
                activity_name=meta.display_name,
                activity_type=activity_type_id,
                steps=meta.steps,
            )
            if result is not None:
                if result.created:
                    logger.info(
                        f"User {user_id}: Imported Google Health exercise {meta.exercise_id} "
                        f"(type={meta.exercise_type}, hr_samples={hr_count})"
                    )
                    stored.extend(result.created)
                if result.already_stored:
                    skipped_duplicates.extend(result.already_stored)
                if include_deleted and (result.created or result.already_stored):
                    _clear_tombstone_if_needed(user_id, meta.exercise_id, deleted_ids)
            continue

        if tcx_text is not None:
            logger.info(
                f"User {user_id}: Google Health exportExerciseTcx returned 200 without GPS trackpoints "
                f"(exercise_id={meta.exercise_id}, type={meta.exercise_type}, tcx_len={len(tcx_text)}, has_gps=False)"
            )

        # No GPS trackpoints (or 404 / missing location scope):
        # Defer fresh outdoor workouts inside GPS_GRACE_WINDOW so the next sync
        # can still pick up the GPS TCX once Fitbit/Google finishes processing it.
        end_dt = tcx_merge.parse_rfc3339(meta.end_time or "")
        if _should_defer_for_gps(
            meta.exercise_type,
            end_dt,
            location_forbidden=location_forbidden,
        ):
            logger.info(
                f"User {user_id}: Deferring outdoor Google Health exercise {meta.exercise_id} "
                f"(type={meta.exercise_type}) without GPS inside {GPS_GRACE_WINDOW} grace window"
            )
            continue

        indoor_result = _ingest_indoor_exercise(user_id, meta, client)
        if indoor_result is not None:
            if indoor_result.created:
                stored.extend(indoor_result.created)
            if indoor_result.already_stored:
                skipped_duplicates.extend(indoor_result.already_stored)
            if include_deleted and (indoor_result.created or indoor_result.already_stored):
                _clear_tombstone_if_needed(user_id, meta.exercise_id, deleted_ids)

    return activity_ingestion_integration.ProviderRefreshSummary(
        created=stored,
        skipped_duplicates=skipped_duplicates,
    )


def get_user_google_health_activities_by_dates(
    start_date: datetime,
    end_date: datetime,
    user_id: int,
    *,
    include_deleted: bool = False,
) -> list[activity_schema.ActivityRead] | None:
    """Fetch and ingest a user's Google Health activities within ``[start_date, end_date]``."""
    summary = get_user_google_health_activities_by_dates_summary(
        start_date,
        end_date,
        user_id,
        include_deleted=include_deleted,
    )
    if summary is None:
        return None
    return summary.created
