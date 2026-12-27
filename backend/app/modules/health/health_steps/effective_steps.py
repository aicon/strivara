"""Shared effective daily step calculation with time-windowed Google Health merging.

Provides a single source of truth used by goals progress, the Health Dashboard
card, and the Health Steps history/chart endpoints so every surface displays the
exact same step count regardless of sync arrival order.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.orm import Session

import modules.activities.activity.constants as activity_constants
import modules.activities.activity.integration_service as activity_integration
import modules.health.health_steps.models as health_steps_models
import modules.users.users.utils as users_utils

_FOOT_STEP_TYPES_LIST: list[int] = sorted(activity_constants.FOOT_STEP_ACTIVITY_TYPES)


def resolve_user_zone(user_id: int, db: Session) -> ZoneInfo:
    """Resolve the user's configured timezone with safe UTC fallback."""
    try:
        zone_name = users_utils.resolve_user_timezone(user_id, db)
    except Exception:
        return ZoneInfo("UTC")
    try:
        return ZoneInfo(zone_name)
    except (TypeError, ValueError, ZoneInfoNotFoundError):
        return ZoneInfo("UTC")


def activity_local_date(activity: Any, fallback_zone: ZoneInfo) -> date | None:
    """Return an activity's local calendar date in its own or the user's timezone."""
    start = getattr(activity, "start_time", None)
    if not isinstance(start, datetime):
        return None
    if start.tzinfo is None:
        start = start.replace(tzinfo=UTC)
    zone_name = getattr(activity, "timezone", None)
    zone = fallback_zone
    if isinstance(zone_name, str) and zone_name.strip():
        try:
            zone = ZoneInfo(zone_name)
        except (TypeError, ValueError, ZoneInfoNotFoundError):
            zone = fallback_zone
    return start.astimezone(zone).date()


def is_google_health_activity(activity: Any) -> bool:
    """Return True when an activity originated from Google Health."""
    gh_id = getattr(activity, "google_health_activity_id", None)
    if isinstance(gh_id, str) and gh_id.strip():
        return True
    import_info = getattr(activity, "import_info", None)
    if isinstance(import_info, dict):
        src = import_info.get("import_source")
        if isinstance(src, str) and src.strip().lower() == "google_health":
            return True
    return False


def extract_activity_steps(activity: Any) -> int:
    """Extract positive foot-sport step count from ``total_cycles`` or ``import_info['steps']``."""
    raw = getattr(activity, "total_cycles", None)
    if raw is not None and not isinstance(raw, bool):
        try:
            val = int(raw)
            if val > 0:
                return val
        except (TypeError, ValueError):
            pass

    import_info = getattr(activity, "import_info", None)
    if isinstance(import_info, dict):
        fallback = import_info.get("steps")
        if fallback is not None and not isinstance(fallback, bool):
            try:
                val = round(float(fallback))
                if val > 0:
                    return val
            except (TypeError, ValueError):
                pass
    return 0


def _activity_time_window(activity: Any) -> tuple[float, float] | None:
    """Return ``(start_epoch_s, end_epoch_s)`` in UTC for an activity, or ``None`` if unusable."""
    start = getattr(activity, "start_time", None)
    if not isinstance(start, datetime):
        return None
    if start.tzinfo is None:
        start = start.replace(tzinfo=UTC)

    end = getattr(activity, "end_time", None)
    if isinstance(end, datetime):
        if end.tzinfo is None:
            end = end.replace(tzinfo=UTC)
    else:
        end = None

    if end is None or end <= start:
        elapsed = getattr(activity, "total_elapsed_time", None)
        timer = getattr(activity, "total_timer_time", None)
        dur = 0.0
        for candidate in (elapsed, timer):
            if candidate is not None and not isinstance(candidate, bool):
                try:
                    num = float(candidate)
                    if num > 0:
                        dur = num
                        break
                except (TypeError, ValueError):
                    continue
        if dur <= 0:
            return None
        end = start + timedelta(seconds=dur)

    if end <= start:
        return None
    return start.timestamp(), end.timestamp()


def _parse_gh_intervals(intervals: list[dict[str, Any]] | None) -> list[tuple[float, float, float]]:
    """Parse cached compact ``{"s", "e", "n"}`` intervals into valid ``(start_s, end_s, steps)`` tuples."""
    if not intervals or not isinstance(intervals, list):
        return []
    parsed: list[tuple[float, float, float]] = []
    for item in intervals:
        if not isinstance(item, dict):
            continue
        raw_s = item.get("s")
        raw_e = item.get("e")
        raw_n = item.get("n")
        if raw_s is None or raw_e is None or raw_n is None:
            continue
        if isinstance(raw_s, bool) or isinstance(raw_e, bool) or isinstance(raw_n, bool):
            continue
        try:
            s = float(raw_s)
            e = float(raw_e)
            n = float(raw_n)
        except (TypeError, ValueError):
            continue
        if e > s and n > 0:
            parsed.append((s, e, n))
    return parsed


def merge_google_health_intervals_with_activities(
    daily_rollup: int,
    intervals: list[dict[str, Any]] | None,
    non_gh_activities: list[Any],
) -> int:
    """Merge Google Health step intervals with non-GH foot-sport workouts without double counting.

    - Inside each merged non-GH workout time window: ``max(workout_steps, gh_steps_in_window)``.
    - Outside workout windows: all Google Health interval steps are preserved.
    - Final safety floor: ``max(daily_rollup, non_gh_total, merged_total)`` so neither
      a higher ``dailyRollUp`` nor a workout can ever be hidden.
    - Falls back to ``max(daily_rollup, non_gh_total)`` when no cached intervals exist.
    """
    non_gh_total = sum(extract_activity_steps(act) for act in non_gh_activities)
    gh_intervals = _parse_gh_intervals(intervals)
    if not gh_intervals:
        return max(daily_rollup, non_gh_total)

    raw_windows: list[tuple[float, float, int]] = []
    unwindowed_steps = 0
    for act in non_gh_activities:
        steps = extract_activity_steps(act)
        if steps <= 0:
            continue
        win = _activity_time_window(act)
        if win is None:
            unwindowed_steps += steps
        else:
            raw_windows.append((win[0], win[1], steps))

    if not raw_windows:
        return max(daily_rollup, non_gh_total)

    # Merge overlapping or touching workout windows into disjoint windows.
    raw_windows.sort(key=lambda w: w[0])
    merged_windows: list[list[float | int]] = [[raw_windows[0][0], raw_windows[0][1], raw_windows[0][2]]]
    for ws, we, w_steps in raw_windows[1:]:
        prev = merged_windows[-1]
        if ws <= prev[1]:
            if we > prev[1]:
                prev[1] = we
            prev[2] = int(prev[2]) + w_steps
        else:
            merged_windows.append([ws, we, w_steps])

    window_gh_steps: list[float] = [0.0] * len(merged_windows)
    outside_gh_steps = 0.0

    for iv_start, iv_end, iv_steps in gh_intervals:
        duration = iv_end - iv_start
        total_overlap = 0.0
        for idx, win in enumerate(merged_windows):
            ws = float(win[0])
            we = float(win[1])
            ov_start = max(iv_start, ws)
            ov_end = min(iv_end, we)
            if ov_end > ov_start:
                ov = ov_end - ov_start
                window_gh_steps[idx] += iv_steps * (ov / duration)
                total_overlap += ov
        outside_frac = max(0.0, (duration - total_overlap) / duration)
        outside_gh_steps += iv_steps * outside_frac

    windowed_total = sum(max(int(win[2]), round(window_gh_steps[idx])) for idx, win in enumerate(merged_windows))
    merged_total = round(outside_gh_steps) + windowed_total + unwindowed_steps
    return max(daily_rollup, non_gh_total, merged_total)


def get_daily_step_rows_with_intervals(
    user_id: int,
    start_day: date,
    end_day: date,
    db: Session,
) -> dict[date, tuple[int, str | None, list[dict[str, Any]] | None]]:
    """Load ``(steps, source, step_intervals)`` per calendar day in ``[start_day, end_day]``."""
    stmt = (
        select(
            health_steps_models.HealthSteps.date,
            health_steps_models.HealthSteps.steps,
            health_steps_models.HealthSteps.source,
            health_steps_models.HealthSteps.step_intervals,
        )
        .where(
            health_steps_models.HealthSteps.user_id == user_id,
            health_steps_models.HealthSteps.date >= start_day,
            health_steps_models.HealthSteps.date <= end_day,
        )
        .order_by(health_steps_models.HealthSteps.date.asc())
    )
    rows = db.execute(stmt).all()
    result: dict[date, tuple[int, str | None, list[dict[str, Any]] | None]] = {}
    for row_date, row_steps, row_source, row_intervals in rows:
        if row_date is None or row_steps is None:
            continue
        result[row_date] = (int(row_steps), row_source, row_intervals)
    return result


def calculate_effective_steps_by_day(
    user_id: int,
    start_day: date,
    end_day: date,
    db: Session,
    *,
    activities: list[Any] | None = None,
    daily_rows: dict[date, tuple[int, str | None, list[dict[str, Any]] | None]] | None = None,
    user_zone: ZoneInfo | None = None,
) -> dict[date, int]:
    """Calculate effective daily step totals for every day with data in ``[start_day, end_day]``.

    Rules per calendar day ``d``:
    - ``garmin`` or manual (``None`` / ``""`` / ``"manual"``) row: strictly authoritative.
    - ``google_health`` row: time-windowed merge with non-GH foot-sport workouts
      (falling back to ``max(gh_steps, sum(non_gh_steps))`` when intervals are absent).
    - ``activity`` row or no row: sum of visible foot-sport activities' steps on day ``d``.
    """
    if start_day > end_day:
        return {}

    zone = user_zone if user_zone is not None else resolve_user_zone(user_id, db)
    rows = daily_rows if daily_rows is not None else get_daily_step_rows_with_intervals(user_id, start_day, end_day, db)

    if activities is None:
        start_dt = datetime.combine(start_day, time.min)
        end_dt = datetime.combine(end_day, time(23, 59, 59))
        activities = activity_integration.list_user_activities_in_timeframe_by_types(
            user_id,
            _FOOT_STEP_TYPES_LIST,
            start_dt,
            end_dt,
            db,
            exclude_hidden=True,
            fallback_timezone=zone.key,
        )

    strict_authoritative_days: dict[date, int] = {}
    google_health_days: dict[date, tuple[int, list[dict[str, Any]] | None]] = {}
    for day, (steps, source, intervals) in rows.items():
        if not (start_day <= day <= end_day) or steps is None:
            continue
        src = (source or "").strip().lower()
        if src == "activity":
            continue
        if src == "google_health":
            google_health_days[day] = (steps, intervals)
        else:
            strict_authoritative_days[day] = steps

    activities_by_day: dict[date, list[Any]] = {}
    for act in activities:
        if extract_activity_steps(act) <= 0:
            continue
        act_day = activity_local_date(act, zone)
        if act_day is None or not (start_day <= act_day <= end_day):
            continue
        activities_by_day.setdefault(act_day, []).append(act)

    effective: dict[date, int] = dict(strict_authoritative_days)

    for day, (gh_steps, intervals) in google_health_days.items():
        non_gh = [act for act in activities_by_day.get(day, []) if not is_google_health_activity(act)]
        effective[day] = merge_google_health_intervals_with_activities(gh_steps, intervals, non_gh)

    for day, day_acts in activities_by_day.items():
        if day in strict_authoritative_days or day in google_health_days:
            continue
        non_gh_total = sum(extract_activity_steps(act) for act in day_acts if not is_google_health_activity(act))
        gh_total = sum(extract_activity_steps(act) for act in day_acts if is_google_health_activity(act))
        total = max(non_gh_total, gh_total) if (non_gh_total > 0 and gh_total > 0) else (non_gh_total or gh_total)
        if total > 0:
            effective[day] = total

    return effective
