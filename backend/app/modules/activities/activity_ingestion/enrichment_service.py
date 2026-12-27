"""Re-attach owner-scoped domain context to a freshly-parsed activity.

The file parsers (:mod:`modules.activities.activity_file_import`) are **pure** —
they derive only what the file bytes contain and never touch the DB, privacy
settings or gear. This adapter seam re-attaches the domain context the file
cannot carry:

* the owner's **privacy defaults** (visibility + ``hide_*`` flags),
* the **gear id** — whatever the source already resolved, else the user's
  default gear for the activity type,
* the **provider ids** on a provider sync.

It resolves no *provider* gear itself: the provider knows it is a provider, so
it resolves its own gear and hands ingestion the id. This seam only answers
"and if not, what is the default?".
"""

from sqlalchemy.orm import Session

import core.logger as core_logger
import modules.activities.activity.contracts as activity_contracts
import modules.activities.computation as activities_computation
import modules.users.users.integration_service as users_integration
import modules.users.users_privacy_settings.schema as users_privacy_settings_schema

logger = core_logger.get_logger(__name__)


def build_activity_privacy_kwargs(
    user_privacy_settings: users_privacy_settings_schema.UsersPrivacySettingsRead,
) -> dict[str, bool | int]:
    """Build privacy field kwargs for an Activity from the owner's privacy settings.

    Args:
        user_privacy_settings: The activity owner's privacy-settings DTO.

    Returns:
        A dict of the ``visibility`` + ``hide_*`` fields ready to apply to an
        Activity.
    """
    ups = user_privacy_settings
    return {
        "visibility": users_integration.default_visibility_to_int(ups.default_activity_visibility),
        "hide_start_time": ups.hide_activity_start_time or False,
        "hide_location": ups.hide_activity_location or False,
        "hide_map": ups.hide_activity_map or False,
        "hide_hr": ups.hide_activity_hr or False,
        "hide_power": ups.hide_activity_power or False,
        "hide_cadence": ups.hide_activity_cadence or False,
        "hide_elevation": ups.hide_activity_elevation or False,
        "hide_speed": ups.hide_activity_speed or False,
        "hide_pace": ups.hide_activity_pace or False,
        "hide_laps": ups.hide_activity_laps or False,
        "hide_workout_sets_steps": (ups.hide_activity_workout_sets_steps or False),
        "hide_gear": ups.hide_activity_gear or False,
    }


def resolve_gear_id(
    activity_type: int | None,
    user_id: int,
    db: Session,
    *,
    provider_gear_id: int | None = None,
) -> int | None:
    """Resolve the gear id to associate with a parsed activity.

    Prefers the gear the source already resolved (a provider sync matching its
    own synced gear), otherwise falls back to the user's default gear for the
    activity type.

    Args:
        activity_type: The parsed activity's sport-type code (may be ``None``).
        user_id: Owner user id.
        db: Database session.
        provider_gear_id: Gear id the source resolved, when it had one.

    Returns:
        The resolved gear id, or ``None`` when no gear applies.
    """
    gear_id = provider_gear_id
    if gear_id is None and activity_type is not None:
        gear_id = users_integration.get_default_gear_for_activity_type(user_id, activity_type, db)
    logger.debug(
        "Resolved gear for a parsed activity",
        extra=core_logger.context(
            user_id=user_id,
            activity_type=activity_type,
            gear_id=gear_id,
            from_provider=provider_gear_id is not None,
        ),
    )
    return gear_id


def enrich_parsed_activity(
    activity: activity_contracts.ActivityCore,
    *,
    user_id: int,
    user_privacy_settings: users_privacy_settings_schema.UsersPrivacySettingsRead,
    db: Session,
    from_garmin: bool = False,
    provider_gear_id: int | None = None,
    garminconnect_gear_id: str | None = None,
    garmin_connect_activity_id: int | None = None,
    google_health_activity_id: str | None = None,
    activity_type_override: int | None = None,
) -> None:
    """Populate owner privacy defaults, gear, and Garmin ids on a parsed activity in place.

    The parser produced a domain-free ``Activity`` (no privacy flags, gear, or
    provider ids); this fills those from the owner's context before persistence.

    Args:
        activity: The parsed activity to enrich (mutated in place).
        user_id: Owner user id.
        user_privacy_settings: The owner's privacy-settings DTO.
        db: Database session.
        from_garmin: Whether the activity originates from a Garmin Connect sync.
        provider_gear_id: Gear id the source resolved, when it had one.
        garminconnect_gear_id: The Garmin Connect gear UUID recorded on the
            activity, for a Garmin sync.
        garmin_connect_activity_id: The Garmin Connect activity id, for a Garmin
            sync.
        google_health_activity_id: The Google Health exercise id, for a Google
            Health sync.
        activity_type_override: Optional explicit activity type code overriding
            the parsed value.
    """
    for key, value in build_activity_privacy_kwargs(user_privacy_settings).items():
        setattr(activity, key, value)

    if activity_type_override is not None:
        activity.activity_type = activity_type_override

    activity.gear_id = resolve_gear_id(
        activity.activity_type,
        user_id,
        db,
        provider_gear_id=provider_gear_id,
    )

    if from_garmin:
        activity.garminconnect_activity_id = garmin_connect_activity_id
        activity.garminconnect_gear_id = garminconnect_gear_id
        logger.debug(
            "Attached Garmin provider ids to a parsed activity",
            extra=core_logger.context(
                user_id=user_id,
                garminconnect_activity_id=garmin_connect_activity_id,
            ),
        )

    if google_health_activity_id is not None:
        activity.google_health_activity_id = google_health_activity_id
        logger.debug(
            "Attached Google Health provider id to a parsed activity",
            extra=core_logger.context(
                user_id=user_id,
                google_health_activity_id=google_health_activity_id,
            ),
        )

    # ── Calorie verification and resolution (Strivara 3-tier hierarchy) ──
    user = users_integration.get_user(user_id, db)
    weight_kg = 75.0
    try:
        import modules.health.health_weight.crud as health_weight_crud

        latest_weight = health_weight_crud.get_latest_weight_by_user_id(user_id, db)
        if latest_weight is not None and getattr(latest_weight, "weight", None) is not None and latest_weight.weight > 0:
            weight_kg = float(latest_weight.weight)
    except Exception:
        pass

    age_years = 30
    gender = None
    height_cm = 175.0
    if user is not None:
        if isinstance(getattr(user, "gender", None), str):
            gender = user.gender
        u_height = getattr(user, "height", None)
        if isinstance(u_height, (int, float)) and u_height > 0:
            height_cm = float(u_height)
        u_birthdate = getattr(user, "birthdate", None)
        start_time = getattr(activity, "start_time", None)
        if u_birthdate is not None and start_time is not None and hasattr(u_birthdate, "year"):
            act_date = start_time.date() if hasattr(start_time, "date") else start_time
            if act_date is not None and hasattr(act_date, "year"):
                age_years = act_date.year - u_birthdate.year - (
                    (act_date.month, act_date.day) < (u_birthdate.month, u_birthdate.day)
                )

    raw_cal = getattr(activity, "calories", None)
    raw_cal_num = float(raw_cal) if isinstance(raw_cal, (int, float)) else None
    act_type = getattr(activity, "activity_type", None)
    act_type_int = int(act_type) if isinstance(act_type, int) and not isinstance(act_type, bool) else None

    dist = getattr(activity, "distance", 0.0)
    dist_num = float(dist) if isinstance(dist, (int, float)) else 0.0

    # ActivityCore uses total_timer_time (active/moving seconds), not moving_time
    moving_t = getattr(activity, "total_timer_time", None)
    if moving_t is None or not isinstance(moving_t, (int, float)):
        # Fallback to total_elapsed_time if timer time is not set
        moving_t = getattr(activity, "total_elapsed_time", 0.0)
    moving_t_num = float(moving_t) if isinstance(moving_t, (int, float)) else 0.0

    # ActivityCore uses elevation_gain, not total_elevation_gain
    ele_gain = getattr(activity, "elevation_gain", 0.0)
    ele_gain_num = float(ele_gain) if isinstance(ele_gain, (int, float)) else 0.0

    # ActivityCore uses average_hr (and fallback avg_hr)
    hr = getattr(activity, "average_hr", None)
    if hr is None:
        hr = getattr(activity, "avg_hr", None)
    hr_num = float(hr) if isinstance(hr, (int, float)) else None

    # ActivityCore uses average_power (and fallback avg_power)
    pwr = getattr(activity, "average_power", None)
    if pwr is None:
        pwr = getattr(activity, "avg_power", None)
    pwr_num = float(pwr) if isinstance(pwr, (int, float)) else None

    manuf = getattr(activity, "tracker_manufacturer", None)
    manuf_str = str(manuf) if isinstance(manuf, str) else None

    cal_res = activities_computation.verify_and_resolve_calories(
        raw_cal_num,
        activity_type=act_type_int,
        distance_m=dist_num,
        moving_seconds=moving_t_num,
        elevation_gain_m=ele_gain_num,
        weight_kg=weight_kg,
        age_years=age_years,
        height_cm=height_cm,
        gender=gender,
        avg_hr=hr_num,
        avg_power=pwr_num,
        tracker_manufacturer=manuf_str,
    )

    # Safety guard: NEVER overwrite a positive raw calorie value with 0 or negative.
    # If the estimator could not compute a valid estimate (e.g. missing metrics),
    # keep the original file value rather than zeroing it out.
    if cal_res.calories is not None and cal_res.calories > 0:
        activity.calories = cal_res.calories
    elif raw_cal_num is not None and raw_cal_num > 0:
        # Estimation failed or returned 0 — preserve the original file value
        activity.calories = round(raw_cal_num)
    else:
        activity.calories = cal_res.calories
    import_info = dict(getattr(activity, "import_info", None) or {})
    import_info["raw_calories"] = cal_res.raw_calories
    import_info["calorie_status"] = cal_res.status
    import_info["estimated_calories"] = cal_res.estimated_calories
    activity.import_info = import_info

    logger.debug(
        "Enriched a parsed activity with owner context",
        extra=core_logger.context(
            user_id=user_id,
            visibility=activity.visibility,
            gear_id=activity.gear_id,
            calorie_status=cal_res.status,
            calories=activity.calories,
        ),
    )
