"""Daily health metrics sync orchestration for Google Health API v4 (Phase 2).

Synchronizes daily steps, sleep + nightly physiology (RHR, HRV RMSSD, SpO2,
respiration, skin temperature deviation), and weight / body fat / BMI with
strict non-destructive source priority.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from enum import Enum
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.orm import Session

import core.exceptions as core_exceptions
import core.logger as core_logger
import modules.google_health.activity_utils as google_health_activity_utils
import modules.google_health.api_client as google_health_api_client
import modules.google_health.utils as google_health_utils
import modules.health.health_sleep.crud as health_sleep_crud
import modules.health.health_sleep.schema as health_sleep_schema
import modules.health.health_steps.crud as health_steps_crud
import modules.health.health_steps.schema as health_steps_schema
import modules.health.health_weight.crud as health_weight_crud
import modules.health.health_weight.schema as health_weight_schema
import modules.users.users.utils as users_utils
import modules.users.users_integrations.crud as user_integrations_crud
from core.database import SessionLocal

logger = core_logger.get_logger(__name__)

_GOOGLE_HEALTH_SOURCE = "google_health"
_ACTIVITY_SOURCE = health_steps_schema.Source.ACTIVITY.value
_DAY_PERSIST_ERRORS = (ValidationError, ValueError, HTTPException, core_exceptions.DomainError)


def _source_str(source: Any) -> str | None:
    """Normalize an enum or string source value to a lowercase string or ``None``."""
    if source is None:
        return None
    val = str(source.value).strip().lower() if isinstance(source, Enum) else str(source).strip().lower()
    return val or None


def _compute_safe_bmi(weight_kg: float | None, height_m: float | None) -> float | None:
    """Compute BMI in ``(0, 100]`` or return ``None`` when height is missing or BMI is out of bounds."""
    if weight_kg is None or height_m is None or height_m <= 0:
        return None
    bmi = round(float(weight_kg) / (height_m**2), 2)
    if bmi <= 0 or bmi > 100:
        logger.warning(f"Ignoring out-of-range computed BMI {bmi} (weight={weight_kg}, height_m={height_m})")
        return None
    return bmi


def _resolve_user_zone(user_id: int, db: Session | None = None) -> ZoneInfo:
    """Resolve the user's configured timezone with safe UTC fallback."""
    try:
        if db is not None:
            zone_name = users_utils.resolve_user_timezone(user_id, db)
        else:
            with SessionLocal() as session:
                zone_name = users_utils.resolve_user_timezone(user_id, session)
    except Exception:
        return ZoneInfo("UTC")
    try:
        return ZoneInfo(zone_name)
    except (TypeError, ValueError, ZoneInfoNotFoundError):
        return ZoneInfo("UTC")


def _to_local_date(dt: datetime, user_zone: ZoneInfo) -> date:
    """Convert an aware datetime to the user's local date; preserve naive civil dates as-is."""
    if dt.tzinfo is not None:
        return dt.astimezone(user_zone).date()
    return dt.date()


def _process_steps_records(
    daily_steps: dict[date, int],
    user_id: int,
    db: Session,
    intervals_by_day: dict[date, list[dict[str, int]]] | None = None,
) -> int:
    """Persist fetched daily steps with non-destructive source priority and per-day isolation."""
    processed = 0
    for day, steps_count in sorted(daily_steps.items()):
        try:
            try:
                existing = health_steps_crud.get_health_steps_by_date_and_user_id(user_id, day.isoformat(), db)
            except ValidationError:
                logger.debug(
                    f"User {user_id}: Keeping existing legacy/non-google_health steps for {day.isoformat()} "
                    "(row did not match current read schema)"
                )
                continue

            google_health_owned = False
            if existing is not None:
                existing_src = _source_str(existing.source)
                if existing_src in (_GOOGLE_HEALTH_SOURCE, _ACTIVITY_SOURCE):
                    update_payload = health_steps_schema.HealthStepsUpdate(
                        id=existing.id,
                        user_id=user_id,
                        date=day,
                        steps=steps_count,
                        source=health_steps_schema.Source.GOOGLE_HEALTH,
                    )
                    health_steps_crud.edit_health_steps(user_id, update_payload, db)
                    processed += 1
                    google_health_owned = True
                else:
                    logger.debug(
                        f"User {user_id}: Keeping existing {existing_src or 'manual'} steps for {day.isoformat()}"
                    )
            else:
                create_payload = health_steps_schema.HealthStepsCreate(
                    date=day,
                    steps=steps_count,
                    source=health_steps_schema.Source.GOOGLE_HEALTH,
                )
                health_steps_crud.create_health_steps(user_id, create_payload, db)
                processed += 1
                google_health_owned = True

            if google_health_owned and intervals_by_day is not None:
                health_steps_crud.set_health_steps_intervals(user_id, day, intervals_by_day.get(day, []), db)
        except _DAY_PERSIST_ERRORS as err:
            logger.warning(f"User {user_id}: Skipping Google Health steps for {day.isoformat()}: {err}")
    return processed


def fetch_and_process_steps_by_dates(
    client: google_health_api_client.GoogleHealthApiClient,
    start_date: date,
    end_date: date,
    user_id: int,
    db: Session | None = None,
) -> int:
    """Fetch daily steps and reconciled intervals from Google Health and upsert safely.

    Never overwrites ``manual`` (``source is None`` / ``""`` / ``"manual"``) or
    ``garmin`` rows. Always promotes ``activity`` rows to ``google_health`` so
    ``dailyRollUp`` and ``step_intervals`` are cached for time-windowed merging
    (effective steps still guarantee a ``max(daily_rollup, non_gh_total, merged)``
    floor), and updates existing ``google_health`` rows.
    If ``list_step_intervals`` fails (returns ``None`` or raises), previously cached
    ``step_intervals`` on existing rows are preserved.

    When ``db`` is ``None``, HTTP calls complete before a short-lived DB session
    is opened for persistence.

    Args:
        client: Authenticated Google Health API client.
        start_date: Inclusive start date.
        end_date: Inclusive end date.
        user_id: Target user ID.
        db: Optional database session (opened on demand after HTTP fetch if omitted).

    Returns:
        Number of step records created or updated.
    """
    daily_steps = client.list_daily_steps(start_date, end_date)
    if not daily_steps:
        return 0

    user_zone = _resolve_user_zone(user_id, db)
    intervals_by_day: dict[date, list[dict[str, int]]] | None = None
    try:
        intervals_by_day = client.list_step_intervals(start_date, end_date, user_zone=user_zone)
    except Exception as err:
        logger.warning(
            f"User {user_id}: Google Health step intervals reconcile failed; keeping cached intervals: {err}"
        )
        intervals_by_day = None

    if db is not None:
        return _process_steps_records(daily_steps, user_id, db, intervals_by_day=intervals_by_day)
    with SessionLocal() as session:
        return _process_steps_records(daily_steps, user_id, session, intervals_by_day=intervals_by_day)


def _process_sleep_records(
    sleep_by_day: dict[date, dict[str, Any]],
    rhr_by_day: dict[date, int],
    hrv_by_day: dict[date, float],
    spo2_by_day: dict[date, dict[str, int | None]],
    resp_by_day: dict[date, int],
    skin_temp_by_day: dict[date, float],
    user_id: int,
    db: Session,
) -> int:
    """Persist fetched sleep and nightly physiology records with per-day isolation."""
    all_days = sorted(
        set(sleep_by_day)
        | set(rhr_by_day)
        | set(hrv_by_day)
        | set(spo2_by_day)
        | set(resp_by_day)
        | set(skin_temp_by_day)
    )

    processed = 0
    for day in all_days:
        try:
            try:
                existing = health_sleep_crud.get_health_sleep_by_date_and_user_id(user_id, day.isoformat(), db)
            except ValidationError:
                logger.debug(
                    f"User {user_id}: Keeping existing legacy/non-google_health sleep row for {day.isoformat()} "
                    "(row did not match current read schema)"
                )
                continue

            if existing is not None:
                existing_src = _source_str(existing.source)
                is_google_health_row = existing_src == _GOOGLE_HEALTH_SOURCE or bool(existing.google_health_sleep_id)
                if not is_google_health_row or existing.garminconnect_sleep_id is not None:
                    logger.debug(
                        f"User {user_id}: Keeping existing {existing_src or 'manual'} sleep row for {day.isoformat()}"
                    )
                    continue

            sleep_rec = sleep_by_day.get(day) or {}
            spo2_rec = spo2_by_day.get(day) or {}

            stages_models: list[health_sleep_schema.HealthSleepStage] | None = None
            raw_stages = sleep_rec.get("sleep_stages")
            if raw_stages:
                stages_models = [
                    health_sleep_schema.HealthSleepStage(
                        stage_type=health_sleep_schema.SleepStageType(st["stage_type"]),
                        start_time_gmt=st.get("start_time_gmt"),
                        end_time_gmt=st.get("end_time_gmt"),
                        duration_seconds=st.get("duration_seconds"),
                    )
                    for st in raw_stages
                ]

            fields: dict[str, Any] = {
                "date": day,
                "source": health_sleep_schema.Source.GOOGLE_HEALTH,
            }

            if sleep_rec:
                start_local = sleep_rec.get("sleep_start_time_local")
                end_local = sleep_rec.get("sleep_end_time_local")
                if start_local is not None and end_local is not None and start_local >= end_local:
                    logger.warning(
                        f"User {user_id}: Dropping inverted local sleep timestamps on {day.isoformat()} "
                        "(e.g. DST fall-back overlap)"
                    )
                    start_local = None
                    end_local = None
                fields.update(
                    {
                        "google_health_sleep_id": sleep_rec.get("google_health_sleep_id"),
                        "sleep_start_time_gmt": sleep_rec.get("sleep_start_time_gmt"),
                        "sleep_end_time_gmt": sleep_rec.get("sleep_end_time_gmt"),
                        "sleep_start_time_local": start_local,
                        "sleep_end_time_local": end_local,
                        "total_sleep_seconds": sleep_rec.get("total_sleep_seconds"),
                        "nap_time_seconds": sleep_rec.get("nap_time_seconds"),
                        "deep_sleep_seconds": sleep_rec.get("deep_sleep_seconds"),
                        "light_sleep_seconds": sleep_rec.get("light_sleep_seconds"),
                        "rem_sleep_seconds": sleep_rec.get("rem_sleep_seconds"),
                        "awake_sleep_seconds": sleep_rec.get("awake_sleep_seconds"),
                        "awake_count": sleep_rec.get("awake_count"),
                        "sleep_stages": stages_models,
                    }
                )

            if day in rhr_by_day:
                fields["resting_heart_rate"] = rhr_by_day[day]
            if day in hrv_by_day:
                fields["hrv_rmssd"] = hrv_by_day[day]
            if spo2_rec:
                if spo2_rec.get("avg_spo2") is not None:
                    fields["avg_spo2"] = spo2_rec["avg_spo2"]
                if spo2_rec.get("lowest_spo2") is not None:
                    fields["lowest_spo2"] = spo2_rec["lowest_spo2"]
                if spo2_rec.get("highest_spo2") is not None:
                    fields["highest_spo2"] = spo2_rec["highest_spo2"]
            if day in resp_by_day:
                fields["avg_respiration"] = resp_by_day[day]
            if day in skin_temp_by_day:
                fields["avg_skin_temp_deviation"] = skin_temp_by_day[day]

            if existing is not None:
                # Only pass explicitly updated fields so a metrics-only sync does not
                # clear previously stored sleep session fields on the same google_health row.
                update_payload = health_sleep_schema.HealthSleepUpdate(
                    id=existing.id,
                    user_id=user_id,
                    **fields,
                )
                health_sleep_crud.edit_health_sleep(user_id, update_payload, db)
            else:
                create_payload = health_sleep_schema.HealthSleepCreate(**fields)
                health_sleep_crud.create_health_sleep(user_id, create_payload, db)

            processed += 1
        except _DAY_PERSIST_ERRORS as err:
            logger.warning(f"User {user_id}: Skipping Google Health sleep/nightly data for {day.isoformat()}: {err}")
    return processed


def fetch_and_process_sleep_by_dates(
    client: google_health_api_client.GoogleHealthApiClient,
    start_date: date,
    end_date: date,
    user_id: int,
    db: Session | None = None,
) -> int:
    """Fetch sleep and nightly physiology metrics and upsert with strict source priority.

    Combines ``sleep``, ``daily-resting-heart-rate``, ``daily-heart-rate-variability``,
    ``daily-oxygen-saturation``, ``daily-respiratory-rate``, and
    ``daily-sleep-temperature-derivations`` per calendar day. If the user lacks the
    sleep scope (or Google returns 403), sleep sessions are skipped gracefully while
    all other available nightly metrics still sync.

    Never overwrites ``manual`` or ``garmin`` sleep rows. When ``db`` is ``None``,
    HTTP calls complete before a short-lived DB session is opened for persistence.

    Args:
        client: Authenticated Google Health API client.
        start_date: Inclusive start date.
        end_date: Inclusive end date.
        user_id: Target user ID.
        db: Optional database session (opened on demand after HTTP fetch if omitted).

    Returns:
        Number of sleep/nightly records created or updated.
    """
    sleep_by_day = client.list_sleep_sessions(start_date, end_date)
    rhr_by_day = client.list_daily_resting_heart_rate(start_date, end_date)
    hrv_by_day = client.list_daily_hrv(start_date, end_date)
    spo2_by_day = client.list_daily_spo2(start_date, end_date)
    resp_by_day = client.list_daily_respiratory_rate(start_date, end_date)
    skin_temp_by_day = client.list_daily_skin_temp_deviation(start_date, end_date)

    if not (sleep_by_day or rhr_by_day or hrv_by_day or spo2_by_day or resp_by_day or skin_temp_by_day):
        return 0

    if db is not None:
        return _process_sleep_records(
            sleep_by_day,
            rhr_by_day,
            hrv_by_day,
            spo2_by_day,
            resp_by_day,
            skin_temp_by_day,
            user_id,
            db,
        )
    with SessionLocal() as session:
        return _process_sleep_records(
            sleep_by_day,
            rhr_by_day,
            hrv_by_day,
            spo2_by_day,
            resp_by_day,
            skin_temp_by_day,
            user_id,
            session,
        )


def _process_weight_records(
    weights_by_day: dict[date, float],
    body_fat_by_day: dict[date, float],
    height_m: float | None,
    user_id: int,
    db: Session,
) -> int:
    """Persist fetched weight and body-fat records with per-day isolation and safe BMI bounds."""
    all_days = sorted(set(weights_by_day) | set(body_fat_by_day))
    processed = 0
    for day in all_days:
        try:
            weight_kg = weights_by_day.get(day)
            body_fat_pct = body_fat_by_day.get(day)
            try:
                existing = health_weight_crud.get_health_weight_by_date_and_user_id(user_id, day.isoformat(), db)
            except ValidationError:
                logger.debug(
                    f"User {user_id}: Keeping existing legacy/non-google_health weight row for {day.isoformat()} "
                    "(row did not match current read schema)"
                )
                continue

            if existing is not None:
                existing_src = _source_str(existing.source)
                if existing_src != _GOOGLE_HEALTH_SOURCE:
                    logger.debug(
                        f"User {user_id}: Keeping existing {existing_src or 'manual'} weight row for {day.isoformat()}"
                    )
                    continue

                effective_weight = weight_kg if weight_kg is not None else existing.weight
                bmi = _compute_safe_bmi(effective_weight, height_m)
                update_fields: dict[str, Any] = {
                    "id": existing.id,
                    "user_id": user_id,
                    "date": day,
                    "source": health_weight_schema.Source.GOOGLE_HEALTH,
                }
                if weight_kg is not None:
                    update_fields["weight"] = weight_kg
                if body_fat_pct is not None:
                    update_fields["body_fat"] = body_fat_pct
                if bmi is not None:
                    update_fields["bmi"] = bmi

                update_payload = health_weight_schema.HealthWeightUpdate(**update_fields)
                health_weight_crud.edit_health_weight(user_id, update_payload, db)
                processed += 1
            else:
                if weight_kg is None:
                    continue
                bmi = _compute_safe_bmi(weight_kg, height_m)
                create_payload = health_weight_schema.HealthWeightCreate(
                    date=day,
                    weight=weight_kg,
                    bmi=bmi,
                    body_fat=body_fat_pct,
                    source=health_weight_schema.Source.GOOGLE_HEALTH,
                )
                health_weight_crud.create_health_weight(user_id, create_payload, db)
                processed += 1
        except _DAY_PERSIST_ERRORS as err:
            logger.warning(f"User {user_id}: Skipping Google Health weight for {day.isoformat()}: {err}")

    return processed


def fetch_and_process_weight_by_dates(
    client: google_health_api_client.GoogleHealthApiClient,
    start_date: date,
    end_date: date,
    user_id: int,
    db: Session | None = None,
) -> int:
    """Fetch weight, body fat, and height from Google Health and upsert safely.

    Never overwrites ``manual`` (``source is None`` / ``""`` / ``"manual"``),
    ``omrolog``, or ``garmin`` weight rows. Computes BMI from Google Health
    ``height`` when available (clamped to valid schema bounds), falling back to
    the user's profile height via CRUD.

    When ``db`` is ``None``, HTTP calls complete before a short-lived DB session
    is opened for persistence.

    Args:
        client: Authenticated Google Health API client.
        start_date: Inclusive start date.
        end_date: Inclusive end date.
        user_id: Target user ID.
        db: Optional database session (opened on demand after HTTP fetch if omitted).

    Returns:
        Number of weight records created or updated.
    """
    weights_by_day = client.list_weights(start_date, end_date)
    body_fat_by_day = client.list_body_fat(start_date, end_date)
    if not (weights_by_day or body_fat_by_day):
        return 0

    height_m = client.get_latest_height_meters()
    if db is not None:
        return _process_weight_records(weights_by_day, body_fat_by_day, height_m, user_id, db)
    with SessionLocal() as session:
        return _process_weight_records(weights_by_day, body_fat_by_day, height_m, user_id, session)


def get_user_google_health_health_by_dates(
    start_date: datetime,
    end_date: datetime,
    user_id: int,
) -> dict[str, int] | None:
    """Sync daily steps, sleep/nightly metrics, and weight for a user over ``[start_date, end_date]``.

    Runs in a background task or scheduler thread. Network HTTP calls execute
    without holding a DB pool connection open; each metric opens its own short
    session only when persisting results. Permanent authentication failures
    unlink the account and notify the user; missing-scope 403 errors and
    per-metric / per-day errors are isolated so remaining metrics continue.

    Args:
        start_date: Inclusive start of the sync window.
        end_date: Inclusive end of the sync window.
        user_id: Owning user ID.

    Returns:
        Summary counts dict ``{"steps": ..., "sleep": ..., "weight": ...}`` or
        ``None`` when Google Health is not linked or aborted on auth failure.
    """
    with SessionLocal() as db:
        user_integrations = user_integrations_crud.get_user_integrations_by_user_id(user_id, db)

    if user_integrations is None or not user_integrations.google_health_token:
        return None

    try:
        client = google_health_activity_utils.build_client_for_user(user_id, user_integrations)
        if client is None:
            return None
        client.verify_identity()
    except google_health_utils.GoogleHealthAuthError as err:
        logger.error(f"User {user_id}: Google Health auth failed during health sync; unlinking account: {err}")
        google_health_utils.unlink_expired_account(user_id)
        return None
    except google_health_api_client.GoogleHealthAccountNotLinkedError as err:
        logger.warning(f"User {user_id}: {err}")
        return None
    except Exception as err:
        logger.error(f"User {user_id}: Google Health health sync init failed: {err}", exc_info=err)
        return None

    user_zone = _resolve_user_zone(user_id)
    start_d = _to_local_date(start_date, user_zone)
    end_d = _to_local_date(end_date, user_zone)
    logger.info(f"User {user_id}: Started Google Health daily health sync for {start_d} to {end_d}")

    counts: dict[str, int] = {"steps": 0, "sleep": 0, "weight": 0}
    metric_runners = (
        ("steps", fetch_and_process_steps_by_dates),
        ("sleep", fetch_and_process_sleep_by_dates),
        ("weight", fetch_and_process_weight_by_dates),
    )

    for metric_name, runner in metric_runners:
        try:
            counts[metric_name] = runner(client, start_d, end_d, user_id)
        except google_health_utils.GoogleHealthAuthError as err:
            logger.error(
                f"User {user_id}: Google Health auth failed during {metric_name} sync; unlinking account: {err}"
            )
            google_health_utils.unlink_expired_account(user_id)
            return None
        except Exception as err:
            logger.warning(
                f"User {user_id}: Google Health {metric_name} sync failed; continuing remaining metrics: {err}",
                exc_info=err,
            )

    logger.info(
        f"User {user_id}: Google Health daily health sync finished "
        f"(steps={counts['steps']}, sleep={counts['sleep']}, weight={counts['weight']})"
    )
    return counts


_HEALTH_SYNC_BATCH_SIZE = 200


def retrieve_google_health_users_health_for_days(days: int) -> None:
    """Sync recent Google Health daily health data for all linked users with health sync enabled.

    Invoked by the 4-hourly scheduler job. Queries eligible user IDs directly in
    batches (avoiding an N+1 scan over all users) and resolves each user's local
    calendar date so users east of UTC (e.g. ``Europe/Budapest`` at 00:30 CET)
    still sync their current local day instead of stopping at yesterday's UTC date.

    Args:
        days: Number of trailing days to synchronize.
    """
    user_windows: list[tuple[int, date, date]] = []
    lookback = max(1, days)
    with SessionLocal() as db:
        after_id = 0
        while True:
            user_ids = user_integrations_crud.list_user_ids_with_google_health_health_sync_enabled(
                after_id, _HEALTH_SYNC_BATCH_SIZE, db
            )
            if not user_ids:
                break
            after_id = user_ids[-1]
            for user_id in user_ids:
                end_day = users_utils.user_local_today(user_id, db)
                start_day = end_day - timedelta(days=lookback - 1)
                user_windows.append((user_id, start_day, end_day))

    for user_id, start_day, end_day in user_windows:
        try:
            get_user_google_health_health_by_dates(
                datetime.combine(start_day, time.min),
                datetime.combine(end_day, time(23, 59, 59)),
                user_id,
            )
        except Exception as err:
            logger.error(
                f"Error processing Google Health daily data for user {user_id}: {err}",
                exc_info=err,
            )
