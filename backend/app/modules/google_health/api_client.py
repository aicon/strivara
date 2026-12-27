"""Google Health API v4 HTTP client with retry, token refresh, and echo filtering."""

from __future__ import annotations

import math
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from datetime import time as dt_time
from typing import Any
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import requests

import core.logger as core_logger
import modules.google_health.tcx_merge as tcx_merge
import modules.google_health.utils as google_health_utils

logger = core_logger.get_logger(__name__)

API_BASE = "https://health.googleapis.com/v4"
IDENTITY_URL = f"{API_BASE}/users/me/identity"

_REQUEST_TIMEOUT_SECONDS = 120
_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
_MAX_BACKOFF_SECONDS = 60.0
_MAX_DAILY_ROLLUP_DAYS = 90
_MIN_UTC_DATETIME = datetime.min.replace(tzinfo=UTC)

_SLEEP_STAGE_MAP: dict[str, int] = {
    "DEEP": 0,
    "LIGHT": 1,
    "REM": 2,
    "AWAKE": 3,
}

# Package / origin substrings that identify exercises written by Strivara Mobile
# into Health Connect so we never echo-import our own recordings back.
_STRIVARA_ORIGIN_MARKERS: tuple[str, ...] = (
    "com.aicon.strivara",
    "strivara",
)


class GoogleHealthApiError(RuntimeError):
    """Raised when a Google Health API v4 call fails with a non-retryable error."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class GoogleHealthAccountNotLinkedError(GoogleHealthApiError):
    """Raised when the authenticated Google account is not linked to Google Health / Fitbit."""


@dataclass(frozen=True)
class ExerciseMetadata:
    """Normalized metadata extracted from a Google Health ``exercise/dataPoints`` item."""

    resource_name: str
    exercise_id: str
    exercise_type: str | None = None
    display_name: str | None = None
    start_time: str | None = None
    end_time: str | None = None
    calories_kcal: int | None = None
    distance_mm: float | None = None
    active_duration_seconds: float | None = None
    steps: int | None = None
    average_hr_bpm: int | None = None
    average_speed_mm_s: float | None = None
    average_pace_s_m: float | None = None
    elevation_gain_mm: float | None = None
    tracker_manufacturer: str | None = None
    tracker_model: str | None = None


def lookback_civil_dates(days: int, today: date) -> tuple[str, str]:
    """Return ``(start_inclusive, end_exclusive)`` YYYY-MM-DD civil dates.

    Args:
        days: Number of days to look back (clamped to at least 1).
        today: Reference civil date.

    Returns:
        Tuple of ISO date strings ``(start_date, end_date_exclusive)``.
    """
    start = today - timedelta(days=max(1, days))
    end_exclusive = today + timedelta(days=1)
    return start.isoformat(), end_exclusive.isoformat()


def point_id(point: dict[str, Any]) -> str:
    """Extract the stable exercise data point ID from a Google Health dataPoint."""
    name = str(point.get("name") or "")
    if "/" in name:
        return name.rsplit("/", maxsplit=1)[-1]
    return name


def _iter_origin_strings(obj: Any) -> list[str]:
    """Collect string values from a ``dataOrigin`` field (string or nested dict)."""
    values: list[str] = []
    if isinstance(obj, str):
        values.append(obj)
    elif isinstance(obj, dict):
        for val in obj.values():
            values.extend(_iter_origin_strings(val))
    elif isinstance(obj, list):
        for item in obj:
            values.extend(_iter_origin_strings(item))
    return values


def is_strivara_echo_exercise(point: dict[str, Any]) -> bool:
    """Return True when an exercise data point originated from Strivara itself.

    Checks ``dataOrigin`` / ``data_origin`` at top-level, under ``metadata``,
    and under ``exercise`` so exercises written by Strivara Mobile to Health
    Connect are never echo-imported back into Strivara Server.

    Args:
        point: Raw exercise data point dict from Google Health API v4.

    Returns:
        ``True`` if the origin matches Strivara, ``False`` otherwise.
    """
    candidates: list[Any] = []
    for key in ("dataOrigin", "data_origin", "dataSource", "data_source"):
        if key in point:
            candidates.append(point[key])
    for container_key in ("metadata", "exercise"):
        container = point.get(container_key)
        if isinstance(container, dict):
            for key in ("dataOrigin", "data_origin", "dataSource", "data_source"):
                if key in container:
                    candidates.append(container[key])

    for raw in _iter_origin_strings(candidates):
        lowered = raw.strip().lower()
        if any(marker in lowered for marker in _STRIVARA_ORIGIN_MARKERS):
            return True
    return False


def _parse_retry_after(header_value: str | None) -> float | None:
    """Parse an integer/float ``Retry-After`` header value in seconds."""
    if not header_value:
        return None
    try:
        seconds = float(header_value.strip())
    except ValueError:
        return None
    if seconds < 0:
        return None
    return min(seconds, _MAX_BACKOFF_SECONDS)


def _first_present(mapping: dict[str, Any], *keys: str) -> Any:
    """Return the first value in ``mapping`` for ``keys`` that is not ``None``."""
    for key in keys:
        value = mapping.get(key)
        if value is not None:
            return value
    return None


def _to_int(value: Any) -> int | None:
    """Convert Discovery v4 int64/numeric fields (often JSON strings) to ``int``."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    try:
        return round(float(str(value).strip()))
    except (TypeError, ValueError):
        return None


def _to_float(value: Any) -> float | None:
    """Convert Discovery v4 numeric/string fields to ``float``."""
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def parse_protobuf_duration_seconds(value: Any) -> float | None:
    """Parse a Google Protobuf Duration (e.g. ``"2700s"``, ``"12.5s"``, or dict) into seconds."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        num = float(value)
        return num if math.isfinite(num) and num >= 0 else None
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        if raw.endswith(("s", "S")):
            raw = raw[:-1].strip()
        try:
            num = float(raw)
        except ValueError:
            return None
        return num if math.isfinite(num) and num >= 0 else None
    if isinstance(value, dict):
        secs = _to_float(value.get("seconds"))
        nanos = _to_float(value.get("nanos"))
        if secs is None and nanos is None:
            return None
        total = (secs or 0.0) + (nanos or 0.0) / 1e9
        return total if math.isfinite(total) and total >= 0 else None
    return None


_FITBIT_MODEL_MARKERS: tuple[str, ...] = (
    "versa",
    "charge",
    "sense",
    "inspire",
    "luxe",
    "ionic",
    "alta",
    "blaze",
    "ace",
)


def _resolve_tracker_info(
    device_display_name: str | None,
    device_manufacturer: str | None,
    platform: str | None,
) -> tuple[str | None, str | None]:
    """Normalize Google Health ``dataSource.device`` / ``platform`` into ``(manufacturer, model)``."""
    model = (
        device_display_name.strip() if isinstance(device_display_name, str) and device_display_name.strip() else None
    )
    manuf = (
        device_manufacturer.strip() if isinstance(device_manufacturer, str) and device_manufacturer.strip() else None
    )
    plat = platform.strip() if isinstance(platform, str) and platform.strip() else None

    if model:
        lower_model = model.lower()
        if lower_model.startswith("fitbit "):
            stripped = model[7:].strip()
            return ("Fitbit", stripped or model)
        if any(marker in lower_model for marker in _FITBIT_MODEL_MARKERS):
            return (manuf or "Fitbit", model)
        if "pixel watch" in lower_model:
            return (manuf or "Google", model)
        if manuf:
            return (manuf, model)
        if plat:
            plat_upper = plat.upper()
            if "FITBIT" in plat_upper:
                return ("Fitbit", model)
            if "GOOGLE" in plat_upper or "ANDROID" in plat_upper:
                return ("Google Health", model)
            return (plat, model)
        return ("Google Health", model)

    if manuf:
        return (manuf, None)
    if plat:
        plat_upper = plat.upper()
        if "FITBIT" in plat_upper:
            return ("Fitbit", None)
        if "GOOGLE" in plat_upper or "ANDROID" in plat_upper:
            return ("Google Health", None)
        return (plat, None)
    return (None, None)


def _parse_civil_datetime(value: Any, zone: ZoneInfo) -> datetime | None:
    """Parse a Google Health civil datetime (dict or ISO string) into an aware UTC datetime."""
    if isinstance(value, dict):
        try:
            year = int(value["year"])
            month = int(value["month"])
            day = int(value["day"])
            hour = int(value.get("hours", 0))
            minute = int(value.get("minutes", 0))
            second = int(value.get("seconds", 0))
            return datetime(year, month, day, hour, minute, second, tzinfo=zone).astimezone(UTC)
        except (KeyError, TypeError, ValueError):
            return None
    if isinstance(value, str) and value.strip():
        raw = value.strip()
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=zone)
        return dt.astimezone(UTC)
    return None


def _parse_step_interval_bounds(
    interval: dict[str, Any],
    zone: ZoneInfo,
) -> tuple[datetime | None, datetime | None]:
    """Extract UTC ``(start_dt, end_dt)`` from a Google Health ``steps.interval`` dict."""
    phys_start = _first_present(interval, "physicalStartTime", "physical_start_time", "startTime", "start_time")
    phys_end = _first_present(interval, "physicalEndTime", "physical_end_time", "endTime", "end_time")
    start_dt = tcx_merge.parse_rfc3339(str(phys_start)) if isinstance(phys_start, str) and phys_start else None
    end_dt = tcx_merge.parse_rfc3339(str(phys_end)) if isinstance(phys_end, str) and phys_end else None

    if start_dt is None:
        civil_start = _first_present(interval, "civilStartTime", "civil_start_time")
        start_dt = _parse_civil_datetime(civil_start, zone)
    if end_dt is None:
        civil_end = _first_present(interval, "civilEndTime", "civil_end_time")
        end_dt = _parse_civil_datetime(civil_end, zone)

    return start_dt, end_dt


def _split_interval_by_local_midnight(
    start_dt: datetime,
    end_dt: datetime,
    count: int,
    zone: ZoneInfo,
    start_date: date,
    end_date: date,
    by_day: dict[date, list[dict[str, int]]],
) -> None:
    """Split a step interval across local midnight boundaries and bucket into ``by_day``.

    Comparisons and clamping run strictly in UTC so autumn DST fold-back intervals
    (where wall-clock time moves backward within the same ``ZoneInfo``) are never
    dropped.
    """
    cur_start_utc = start_dt.astimezone(UTC)
    end_utc = end_dt.astimezone(UTC)
    total_seconds = (end_utc - cur_start_utc).total_seconds()
    if total_seconds <= 0:
        return

    segments: list[tuple[date, datetime, datetime, float]] = []
    while cur_start_utc < end_utc:
        cur_day = cur_start_utc.astimezone(zone).date()
        next_midnight_utc = datetime.combine(cur_day + timedelta(days=1), dt_time.min, tzinfo=zone).astimezone(UTC)
        if next_midnight_utc <= cur_start_utc:
            next_midnight_utc = datetime.combine(cur_day + timedelta(days=2), dt_time.min, tzinfo=zone).astimezone(UTC)
        seg_end_utc = min(end_utc, next_midnight_utc)
        seg_seconds = (seg_end_utc - cur_start_utc).total_seconds()
        if seg_seconds > 0:
            segments.append((cur_day, cur_start_utc, seg_end_utc, seg_seconds))
        cur_start_utc = next_midnight_utc

    if not segments:
        return

    remaining = count
    for idx, (seg_day, seg_start_utc, seg_end_utc, seg_seconds) in enumerate(segments):
        if idx == len(segments) - 1:
            seg_steps = remaining
        else:
            seg_steps = round(count * (seg_seconds / total_seconds))
            seg_steps = max(0, min(remaining, seg_steps))
            remaining -= seg_steps
        if seg_steps > 0 and start_date <= seg_day <= end_date:
            by_day.setdefault(seg_day, []).append(
                {
                    "s": int(seg_start_utc.timestamp()),
                    "e": int(seg_end_utc.timestamp()),
                    "n": int(seg_steps),
                }
            )


def extract_exercise_metadata(point: dict[str, Any]) -> ExerciseMetadata:
    """Extract normalized exercise fields from a Google Health ``exercise/dataPoints`` item."""
    resource_name = str(point.get("name") or "")
    exercise_id = point_id(point)
    exercise = point.get("exercise") or {}
    if not isinstance(exercise, dict):
        exercise = {}

    exercise_type = _first_present(exercise, "exerciseType", "exercise_type")
    display_name = _first_present(exercise, "displayName", "display_name")

    interval = _first_present(exercise, "interval") or {}
    if not isinstance(interval, dict):
        interval = {}
    start_time = _first_present(interval, "startTime", "start_time")
    end_time = _first_present(interval, "endTime", "end_time")

    metrics = _first_present(exercise, "metricsSummary", "metrics_summary") or {}
    if not isinstance(metrics, dict):
        metrics = {}

    calories_raw = _first_present(metrics, "caloriesKcal", "calories_kcal", "calories")
    if calories_raw is None:
        calories_raw = _first_present(exercise, "caloriesKcal", "calories_kcal")
    calories_kcal = _to_int(calories_raw)

    distance_raw = _first_present(metrics, "distanceMillimeters", "distance_millimeters")
    if distance_raw is None:
        distance_raw = _first_present(exercise, "distanceMillimeters", "distance_millimeters")
    distance_mm = _to_float(distance_raw)

    active_dur_raw = _first_present(exercise, "activeDuration", "active_duration")
    if active_dur_raw is None:
        active_dur_raw = _first_present(metrics, "activeDuration", "active_duration")
    active_duration_seconds = parse_protobuf_duration_seconds(active_dur_raw)

    steps = _to_int(_first_present(metrics, "steps", "stepCount", "step_count"))
    average_hr_bpm = _to_int(
        _first_present(metrics, "averageHeartRateBeatsPerMinute", "average_heart_rate_beats_per_minute")
    )
    average_speed_mm_s = _to_float(
        _first_present(metrics, "averageSpeedMillimetersPerSecond", "average_speed_millimeters_per_second")
    )
    average_pace_s_m = _to_float(
        _first_present(metrics, "averagePaceSecondsPerMeter", "average_pace_seconds_per_meter")
    )
    elevation_gain_mm = _to_float(_first_present(metrics, "elevationGainMillimeters", "elevation_gain_millimeters"))

    data_source = _first_present(point, "dataSource", "data_source")
    if not isinstance(data_source, dict):
        data_source = _first_present(exercise, "dataSource", "data_source")
    if not isinstance(data_source, dict):
        data_source = {}
    raw_device = data_source.get("device")
    device: dict[str, Any] = raw_device if isinstance(raw_device, dict) else {}
    device_display_name = _first_present(device, "displayName", "display_name", "model")
    device_manufacturer = _first_present(device, "manufacturer")
    platform = _first_present(data_source, "platform")
    tracker_manufacturer, tracker_model = _resolve_tracker_info(
        str(device_display_name) if device_display_name is not None else None,
        str(device_manufacturer) if device_manufacturer is not None else None,
        str(platform) if platform is not None else None,
    )

    return ExerciseMetadata(
        resource_name=resource_name,
        exercise_id=exercise_id,
        exercise_type=str(exercise_type) if exercise_type else None,
        display_name=str(display_name) if display_name else None,
        start_time=str(start_time) if start_time else None,
        end_time=str(end_time) if end_time else None,
        calories_kcal=calories_kcal,
        distance_mm=distance_mm,
        active_duration_seconds=active_duration_seconds,
        steps=steps,
        average_hr_bpm=average_hr_bpm,
        average_speed_mm_s=average_speed_mm_s,
        average_pace_s_m=average_pace_s_m,
        elevation_gain_mm=elevation_gain_mm,
        tracker_manufacturer=tracker_manufacturer,
        tracker_model=tracker_model,
    )


def _civil_datetime_dict(day: date) -> dict[str, dict[str, int]]:
    """Build a nested Google Health ``CivilDateTime`` (``date`` + midnight ``time``) for ``day``."""
    return {
        "date": {"year": day.year, "month": day.month, "day": day.day},
        "time": {"hours": 0, "minutes": 0, "seconds": 0},
    }


_ERROR_EXCERPT_MAX_CHARS = 500
_SECRET_PATTERN = re.compile(
    r"(?i)(bearer\s+|authorization[\"':=\s]+|access_token[\"':=\s]+|refresh_token[\"':=\s]+)[^\s\"',}]+"
)


def _safe_error_excerpt(resp: Any) -> str:
    """Return a short, whitespace-normalized, secret-redacted excerpt of an error response body."""
    try:
        raw = resp.text
    except Exception:
        return ""
    if not isinstance(raw, str) or not raw:
        return ""
    text = _SECRET_PATTERN.sub(r"\1[REDACTED]", " ".join(raw.split()))
    if len(text) > _ERROR_EXCERPT_MAX_CHARS:
        text = text[:_ERROR_EXCERPT_MAX_CHARS] + "..."
    return text


def _http_error_detail(resp: Any) -> str:
    """Format ``HTTP <status>`` plus a safe body excerpt when available."""
    excerpt = _safe_error_excerpt(resp)
    return f"HTTP {resp.status_code}: {excerpt}" if excerpt else f"HTTP {resp.status_code}"


def _parse_civil_date(value: Any) -> date | None:
    """Parse a Google Health date / civilDateTime (dict or ISO string) into a ``date``."""
    if value is None:
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, dict):
        if isinstance(value.get("date"), dict):
            value = value["date"]
        year = _to_int(value.get("year"))
        month = _to_int(value.get("month"))
        day = _to_int(value.get("day"))
        if year and month and day:
            try:
                return date(year, month, day)
            except ValueError:
                return None
        return None
    if isinstance(value, str):
        raw = value.strip()
        if len(raw) >= 10:
            try:
                return date.fromisoformat(raw[:10])
            except ValueError:
                return None
    return None


def _parse_civil_datetime_as_utc(value: Any) -> datetime | None:
    """Parse a civil wall-clock timestamp into a UTC-labelled ``datetime``.

    Matches Garmin's ``sleep_*_time_local`` convention where the stored UTC
    components represent the sleeper's wall clock.
    """
    if value is None:
        return None
    if isinstance(value, dict):
        raw_time = value.get("time")
        time_part: dict[str, Any] = raw_time if isinstance(raw_time, dict) else value
        if isinstance(value.get("date"), dict):
            value = value["date"]
        year = _to_int(value.get("year"))
        month = _to_int(value.get("month"))
        day = _to_int(value.get("day"))
        if not (year and month and day):
            return None
        hours = _to_int(time_part.get("hours")) or 0
        minutes = _to_int(time_part.get("minutes")) or 0
        seconds = _to_int(time_part.get("seconds")) or 0
        try:
            return datetime(year, month, day, hours, minutes, seconds, tzinfo=UTC)
        except ValueError:
            return None
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        # Strip any trailing Z or offset so wall-clock components are preserved.
        dt = tcx_merge.parse_rfc3339(raw)
        if dt is not None:
            return dt.replace(tzinfo=UTC)
        try:
            return datetime.fromisoformat(raw).replace(tzinfo=UTC)
        except ValueError:
            return None
    return None


def _parse_iso_to_utc(value: Any) -> datetime | None:
    """Parse an ISO-8601 / RFC3339 timestamp string into a UTC-normalized ``datetime``."""
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _extract_sample_time_key(sample: dict[str, Any]) -> tuple[date | None, datetime]:
    """Extract ``(local_date, utc_timestamp)`` from a ``sampleTime`` object."""
    civil = sample.get("civilTime") or sample.get("civil_time")
    physical = sample.get("physicalTime") or sample.get("physical_time")
    day = _parse_civil_date(civil) or _parse_civil_date(physical)
    sort_dt = _parse_iso_to_utc(physical)
    if sort_dt is None:
        sort_dt = _parse_iso_to_utc(civil)
    if sort_dt is None:
        sort_dt = _parse_civil_datetime_as_utc(civil)
    if sort_dt is None and day is not None:
        sort_dt = datetime(day.year, day.month, day.day, tzinfo=UTC)
    return day, (sort_dt if sort_dt is not None else _MIN_UTC_DATETIME)


def _parse_sleep_point(point: dict[str, Any]) -> tuple[date, dict[str, Any], bool, bool] | None:
    """Parse one Google Health sleep dataPoint into normalized fields.

    Returns:
        ``(calendar_date, parsed_dict, is_main_sleep, is_nap)`` or ``None`` if unusable.
    """
    sleep = point.get("sleep") or {}
    if not isinstance(sleep, dict):
        return None
    interval = sleep.get("interval") or {}
    civil_end = interval.get("civilEndTime") or interval.get("civil_end_time")
    end_time_raw = interval.get("endTime") or interval.get("end_time")
    civil_start = interval.get("civilStartTime") or interval.get("civil_start_time")
    start_time_raw = interval.get("startTime") or interval.get("start_time")

    cal_date = _parse_civil_date(civil_end) or _parse_civil_date(end_time_raw)
    if cal_date is None:
        return None

    sleep_type = str(sleep.get("type") or sleep.get("sleepType") or "").strip().upper()
    raw_metadata = sleep.get("metadata")
    metadata: dict[str, Any] = raw_metadata if isinstance(raw_metadata, dict) else {}
    is_nap = sleep_type == "NAP" or bool(sleep.get("isNap")) or bool(metadata.get("isNap"))
    main_flag = _first_present(sleep, "mainSleep", "main_sleep")
    if main_flag is None:
        main_flag = _first_present(metadata, "mainSleep", "main_sleep")
    is_main_sleep = bool(main_flag)

    summary = sleep.get("summary") or {}
    minutes_asleep = _to_int(_first_present(summary, "minutesAsleep", "minutes_asleep"))
    minutes_awake = _to_int(_first_present(summary, "minutesAwake", "minutes_awake"))
    total_sleep_seconds = minutes_asleep * 60 if minutes_asleep is not None else None
    awake_sleep_seconds = minutes_awake * 60 if minutes_awake is not None else None

    deep_seconds: int | None = None
    light_seconds: int | None = None
    rem_seconds: int | None = None
    awake_from_summary: int | None = None
    awake_count: int | None = None

    stages_summary = summary.get("stagesSummary") or summary.get("stages_summary")
    if isinstance(stages_summary, list):
        for entry in stages_summary:
            if not isinstance(entry, dict):
                continue
            stage_key = str(entry.get("type") or entry.get("stageType") or "").strip().upper()
            mins = _to_int(entry.get("minutes"))
            secs = mins * 60 if mins is not None else None
            if stage_key == "DEEP":
                deep_seconds = secs
            elif stage_key == "LIGHT":
                light_seconds = secs
            elif stage_key == "REM":
                rem_seconds = secs
            elif stage_key == "AWAKE":
                awake_from_summary = secs
                awake_count = _to_int(entry.get("count"))
    elif isinstance(stages_summary, dict):
        for raw_key, entry in stages_summary.items():
            stage_key = str(raw_key).strip().upper()
            mins = _to_int(entry.get("minutes")) if isinstance(entry, dict) else _to_int(entry)
            secs = mins * 60 if mins is not None else None
            if stage_key == "DEEP":
                deep_seconds = secs
            elif stage_key == "LIGHT":
                light_seconds = secs
            elif stage_key == "REM":
                rem_seconds = secs
            elif stage_key == "AWAKE":
                awake_from_summary = secs
                if isinstance(entry, dict):
                    awake_count = _to_int(entry.get("count"))

    if awake_sleep_seconds is None and awake_from_summary is not None:
        awake_sleep_seconds = awake_from_summary

    parsed_stages: list[dict[str, Any]] = []
    for stage in sleep.get("stages") or []:
        if not isinstance(stage, dict):
            continue
        stage_name = str(stage.get("type") or stage.get("stageType") or "").strip().upper()
        stage_type = _SLEEP_STAGE_MAP.get(stage_name)
        if stage_type is None:
            continue
        st_gmt = tcx_merge.parse_rfc3339(str(stage.get("startTime") or stage.get("start_time") or ""))
        en_gmt = tcx_merge.parse_rfc3339(str(stage.get("endTime") or stage.get("end_time") or ""))
        duration = int((en_gmt - st_gmt).total_seconds()) if (st_gmt and en_gmt and en_gmt >= st_gmt) else None
        parsed_stages.append(
            {
                "stage_type": stage_type,
                "start_time_gmt": st_gmt,
                "end_time_gmt": en_gmt,
                "duration_seconds": duration,
            }
        )

    start_gmt = tcx_merge.parse_rfc3339(str(start_time_raw or ""))
    end_gmt = tcx_merge.parse_rfc3339(str(end_time_raw or ""))
    start_local = _parse_civil_datetime_as_utc(civil_start)
    end_local = _parse_civil_datetime_as_utc(civil_end)
    if start_local is not None and end_local is not None and start_local >= end_local:
        start_local = None
        end_local = None

    if total_sleep_seconds is None and start_gmt and end_gmt and end_gmt > start_gmt:
        total_sleep_seconds = int((end_gmt - start_gmt).total_seconds())

    record = {
        "google_health_sleep_id": point_id(point) or None,
        "sleep_start_time_gmt": start_gmt,
        "sleep_end_time_gmt": end_gmt,
        "sleep_start_time_local": start_local,
        "sleep_end_time_local": end_local,
        "total_sleep_seconds": total_sleep_seconds,
        "deep_sleep_seconds": deep_seconds,
        "light_sleep_seconds": light_seconds,
        "rem_sleep_seconds": rem_seconds,
        "awake_sleep_seconds": awake_sleep_seconds,
        "awake_count": awake_count,
        "sleep_stages": parsed_stages or None,
    }
    return cal_date, record, is_main_sleep, is_nap


class GoogleHealthApiClient:
    """HTTP client for Google Health API v4 (activities, TCX, HR, and daily health metrics)."""

    def __init__(
        self,
        access_token: str,
        *,
        refresh_callback: Callable[[], str] | None = None,
        scopes: str | None = None,
        session: requests.Session | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        max_retries: int = 3,
        base_backoff_seconds: float = 1.0,
    ) -> None:
        self._access_token = access_token
        self._refresh_callback = refresh_callback
        self._scopes = scopes or ""
        self._session = session or requests.Session()
        self._sleep = sleep_fn
        self._max_retries = max(0, max_retries)
        self._base_backoff = max(0.0, base_backoff_seconds)
        self._hr_forbidden = False
        self._sleep_forbidden = False

    def has_location_scope(self) -> bool:
        """Return True if stored scopes include location (or scopes are unknown)."""
        if not self._scopes:
            return True
        return google_health_utils.LOCATION_SCOPE in self._scopes.split()

    def has_metrics_scope(self) -> bool:
        """Return True if stored scopes include health metrics (or scopes are unknown)."""
        if not self._scopes:
            return True
        return google_health_utils.METRICS_SCOPE in self._scopes.split()

    def has_sleep_scope(self) -> bool:
        """Return True if stored scopes include sleep (or scopes are unknown)."""
        if not self._scopes:
            return True
        return google_health_utils.SLEEP_SCOPE in self._scopes.split()

    def _headers(self, accept: str | None = None, *, content_type: str | None = None) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self._access_token}",
            "Accept": accept or "application/json",
        }
        if content_type:
            headers["Content-Type"] = content_type
        return headers

    def _request(
        self,
        method: str,
        url: str,
        *,
        json_body: dict[str, Any] | None = None,
        accept: str | None = None,
    ) -> requests.Response:
        """Perform an HTTP request with single 401 refresh-retry and 429/5xx backoff.

        Args:
            method: HTTP method (``GET`` or ``POST``).
            url: Absolute Google Health API URL.
            json_body: Optional JSON body for POST requests.
            accept: Optional ``Accept`` header override.

        Returns:
            The HTTP response.

        Raises:
            GoogleHealthAuthError: On unrecoverable 401 authentication failure.
        """
        refreshed = False
        attempt = 0
        while True:
            if method == "POST":
                resp = self._session.post(
                    url,
                    headers=self._headers(accept, content_type="application/json"),
                    json=json_body,
                    timeout=_REQUEST_TIMEOUT_SECONDS,
                )
            else:
                resp = self._session.get(
                    url,
                    headers=self._headers(accept),
                    timeout=_REQUEST_TIMEOUT_SECONDS,
                )

            if resp.status_code == 401:
                if not refreshed and self._refresh_callback is not None:
                    self._access_token = self._refresh_callback()
                    refreshed = True
                    continue
                raise google_health_utils.GoogleHealthAuthError("Google Health API returned HTTP 401 Unauthorized")

            if resp.status_code in _RETRYABLE_STATUS_CODES and attempt < self._max_retries:
                retry_after = _parse_retry_after(resp.headers.get("Retry-After"))
                delay = (
                    retry_after
                    if retry_after is not None
                    else min(self._base_backoff * (2**attempt), _MAX_BACKOFF_SECONDS)
                )
                logger.warning(
                    f"Google Health API HTTP {resp.status_code}; retrying in {delay:.1f}s "
                    f"(attempt {attempt + 1}/{self._max_retries})"
                )
                self._sleep(delay)
                attempt += 1
                continue

            return resp

    def _get(self, url: str, *, accept: str | None = None) -> requests.Response:
        """Perform a GET request with 401 refresh-retry and 429/5xx backoff."""
        return self._request("GET", url, accept=accept)

    def _post(self, url: str, json_body: dict[str, Any]) -> requests.Response:
        """Perform a POST request with 401 refresh-retry and 429/5xx backoff."""
        return self._request("POST", url, json_body=json_body)

    def verify_identity(self) -> dict[str, Any]:
        """Verify that the Google account is linked to Google Health / Fitbit.

        Returns:
            Parsed JSON identity payload.

        Raises:
            GoogleHealthAccountNotLinkedError: When ``ACCOUNT_NOT_LINKED`` is returned.
            GoogleHealthApiError: For any other HTTP error.
        """
        resp = self._get(IDENTITY_URL)
        if resp.status_code == 400 and "ACCOUNT_NOT_LINKED" in resp.text:
            raise GoogleHealthAccountNotLinkedError(
                "Google account is not linked to Google Health / Fitbit. "
                "Open the Google Health / Fitbit app, link your account, and try again."
            )
        if resp.status_code >= 400:
            raise GoogleHealthApiError(
                f"Google Health identity check failed: {_http_error_detail(resp)}",
                status_code=resp.status_code,
            )
        return resp.json()

    def list_exercises(self, start_date: str, end_date_exclusive: str) -> list[dict[str, Any]]:
        """List non-echo exercise data points in ``[start_date, end_date_exclusive)``.

        Google Health v4 only supports ``civil_start_time`` filtering on exercise
        data points.

        Args:
            start_date: Inclusive civil start date (``YYYY-MM-DD``).
            end_date_exclusive: Exclusive civil end date (``YYYY-MM-DD``).

        Returns:
            List of exercise data point dicts with Strivara echo exercises removed.

        Raises:
            GoogleHealthApiError: When the API returns an error response.
        """
        points: list[dict[str, Any]] = []
        page_token: str | None = None
        filt = (
            f'exercise.interval.civil_start_time >= "{start_date}" AND '
            f'exercise.interval.civil_start_time < "{end_date_exclusive}"'
        )
        while True:
            params: dict[str, str] = {
                "pageSize": "25",
                "filter": filt,
            }
            if page_token:
                params["pageToken"] = page_token
            url = f"{API_BASE}/users/me/dataTypes/exercise/dataPoints?{urlencode(params)}"
            resp = self._get(url)
            if resp.status_code >= 400:
                raise GoogleHealthApiError(
                    f"Google Health exercise list failed: {_http_error_detail(resp)}",
                    status_code=resp.status_code,
                )
            data = resp.json()
            for item in data.get("dataPoints") or []:
                if is_strivara_echo_exercise(item):
                    logger.info(f"Skipping Strivara echo exercise {point_id(item)}")
                    continue
                points.append(item)
            page_token = data.get("nextPageToken") or None
            if not page_token:
                break
        return points

    def list_heart_rates(
        self,
        start_time: str,
        end_time: str,
        *,
        field: str = "physical_time",
    ) -> list[tuple[datetime, int]]:
        """Fetch intraday heart-rate samples in ``[start_time, end_time)``.

        Gracefully degrades to an empty list when HTTP 403 is returned (e.g. the
        user did not grant the health-metrics scope).

        Args:
            start_time: Inclusive start timestamp (RFC3339 Z or civil clock).
            end_time: Exclusive end timestamp (RFC3339 Z or civil clock).
            field: Google Health filter field (``physical_time`` or ``civil_time``).

        Returns:
            Sorted list of ``(timestamp, bpm)`` tuples.
        """
        if self._hr_forbidden or not self.has_metrics_scope():
            return []

        filt = f'heart_rate.sample_time.{field} >= "{start_time}" AND heart_rate.sample_time.{field} < "{end_time}"'
        points: list[dict[str, Any]] = []
        page_token: str | None = None
        while True:
            params: dict[str, str] = {
                "pageSize": "5000",
                "filter": filt,
            }
            if page_token:
                params["pageToken"] = page_token
            url = f"{API_BASE}/users/me/dataTypes/heart-rate/dataPoints?{urlencode(params)}"
            resp = self._get(url)
            if resp.status_code == 403:
                self._hr_forbidden = True
                logger.warning(
                    "Google Health heart-rate endpoint returned 403 (missing metrics scope); "
                    "continuing sync without heart-rate merge"
                )
                return []
            if resp.status_code >= 400:
                logger.warning(f"Google Health heart-rate list failed: {_http_error_detail(resp)}")
                return []
            data = resp.json()
            points.extend(data.get("dataPoints") or [])
            page_token = data.get("nextPageToken") or None
            if not page_token:
                break

        samples: list[tuple[datetime, int]] = []
        for point in points:
            hr = point.get("heartRate") or point.get("heart_rate") or {}
            bpm_raw = _first_present(hr, "beatsPerMinute", "beats_per_minute")
            sample = hr.get("sampleTime") or hr.get("sample_time") or {}
            sample_time = sample.get("physicalTime") or sample.get("physical_time")
            if bpm_raw is None or not sample_time:
                continue
            dt = tcx_merge.parse_rfc3339(str(sample_time))
            try:
                bpm = round(float(bpm_raw))
            except (TypeError, ValueError):
                continue
            if dt is None or not (1 <= bpm <= 300):
                continue
            samples.append((dt, bpm))
        samples.sort(key=lambda item: item[0])
        return samples

    def _heart_rates_for_export(
        self,
        tcx: str,
        start_time: str | None,
        end_time: str | None,
    ) -> list[tuple[datetime, int]]:
        """Query heart-rate samples matching a TCX window (physical_time, then civil_time)."""
        start = tcx_merge.parse_rfc3339(start_time or "")
        end = tcx_merge.parse_rfc3339(end_time or "")
        tcx_start, tcx_end = tcx_merge.tcx_time_window(tcx)
        if start is None:
            start = tcx_start
        if end is None:
            end = tcx_end
        start, end = tcx_merge.pad_window(start, end)
        if start is None or end is None:
            return []
        if self._hr_forbidden or not self.has_metrics_scope():
            return []

        physical = self.list_heart_rates(
            tcx_merge.to_rfc3339_z(start),
            tcx_merge.to_rfc3339_z(end),
            field="physical_time",
        )
        if physical:
            return physical

        civil_start, civil_end = tcx_merge.pad_window(tcx_start, tcx_end)
        if civil_start is None or civil_end is None:
            civil_start, civil_end = start, end
        return self.list_heart_rates(
            tcx_merge.to_civil_clock(civil_start),
            tcx_merge.to_civil_clock(civil_end),
            field="civil_time",
        )

    def list_heart_rates_for_interval(
        self,
        start_time: datetime | None,
        end_time: datetime | None,
    ) -> list[tuple[datetime, int]]:
        """Query intraday heart-rate samples for an exercise interval (physical_time, then civil_time).

        Gracefully returns an empty list on HTTP 403 or missing metrics scope.
        """
        if start_time is None or end_time is None or self._hr_forbidden or not self.has_metrics_scope():
            return []
        padded_start, padded_end = tcx_merge.pad_window(start_time, end_time)
        if padded_start is None or padded_end is None:
            return []
        samples = self.list_heart_rates(
            tcx_merge.to_rfc3339_z(padded_start),
            tcx_merge.to_rfc3339_z(padded_end),
            field="physical_time",
        )
        if not samples and not self._hr_forbidden:
            samples = self.list_heart_rates(
                tcx_merge.to_civil_clock(padded_start),
                tcx_merge.to_civil_clock(padded_end),
                field="civil_time",
            )
        # Filter tightly to [start_time, end_time] so padded edge samples from
        # outside the exercise do not skew average/max HR or the stream bounds.
        return [(ts, bpm) for ts, bpm in samples if start_time <= ts <= end_time]

    def export_exercise_tcx(
        self,
        resource_name: str,
        *,
        exercise_type: str | None = None,
        start_time: str | None = None,
        end_time: str | None = None,
        average_hr_bpm: int | None = None,
    ) -> tuple[str, int]:
        """Export an exercise as TCX, normalize sport/creator, and merge intraday HR.

        Args:
            resource_name: Google Health exercise resource name.
            exercise_type: Exercise type enum string from ``exercise/dataPoints``.
            start_time: Optional exercise start timestamp (RFC3339).
            end_time: Optional exercise end timestamp (RFC3339).
            average_hr_bpm: Optional summary average HR fallback.

        Returns:
            Tuple of ``(tcx_xml_text, merged_hr_sample_count)``.

        Raises:
            GoogleHealthApiError: When the TCX export fails or is not valid TCX XML.
        """
        name = resource_name.lstrip("/")
        params = {"alt": "media", "partialData": "false"}
        url = f"{API_BASE}/{name}:exportExerciseTcx?{urlencode(params)}"
        resp = self._get(url, accept="application/tcx+xml, application/xml, text/xml, */*")
        if resp.status_code >= 400:
            raise GoogleHealthApiError(
                f"exportExerciseTcx failed for {resource_name}: {_http_error_detail(resp)}",
                status_code=resp.status_code,
            )

        text = resp.text
        if "<TrainingCenterDatabase" not in text and "<Activity" not in text:
            raise GoogleHealthApiError(f"TCX export response is not XML-like for {resource_name}")

        text = tcx_merge.fix_tcx(text, exercise_type=exercise_type)
        if not tcx_merge.has_gps_trackpoints(text):
            return text, 0

        samples = self._heart_rates_for_export(text, start_time, end_time)
        text = tcx_merge.merge_heart_rate_into_tcx(text, samples, lap_avg_bpm=average_hr_bpm)
        return text, len(samples)

    # ------------------------------------------------------------------
    # Phase 2: Daily health & body metrics
    # ------------------------------------------------------------------

    def _reconcile_data_points(
        self,
        data_type: str,
        *,
        filter_expr: str | None = None,
        page_size: int = 25,
        on_forbidden: Callable[[], None] | None = None,
    ) -> list[dict[str, Any]]:
        """Paginate a Google Health v4 ``:reconcile`` endpoint with 403 graceful fallback.

        Args:
            data_type: Google Health dataType segment (e.g. ``sleep``).
            filter_expr: Optional filter query parameter.
            page_size: Page size per request.
            on_forbidden: Optional callback invoked when HTTP 403 is received.

        Returns:
            Collected list of raw dataPoint dicts (empty on 403 or non-auth error).
        """
        points: list[dict[str, Any]] = []
        page_token: str | None = None
        while True:
            params: dict[str, str] = {"pageSize": str(page_size)}
            if filter_expr:
                params["filter"] = filter_expr
            if page_token:
                params["pageToken"] = page_token
            url = f"{API_BASE}/users/me/dataTypes/{data_type}/dataPoints:reconcile?{urlencode(params)}"
            resp = self._get(url)
            if resp.status_code == 403:
                if on_forbidden is not None:
                    on_forbidden()
                logger.warning(
                    f"Google Health {data_type}:reconcile returned 403 (missing scope); skipping {data_type}"
                )
                return []
            if resp.status_code >= 400:
                logger.warning(f"Google Health {data_type}:reconcile failed: {_http_error_detail(resp)}")
                return []
            data = resp.json()
            points.extend(data.get("dataPoints") or [])
            page_token = data.get("nextPageToken") or None
            if not page_token:
                break
        return points

    def list_daily_steps(self, start_date: date, end_date: date) -> dict[date, int]:
        """Fetch daily step totals over ``[start_date, end_date]`` via ``:dailyRollUp``.

        Automatically chunks requests exceeding 90 days into ``<= 90``-day windows.

        Args:
            start_date: Inclusive civil start date.
            end_date: Inclusive civil end date.

        Returns:
            Mapping of local calendar date to integer step count.
        """
        if start_date > end_date:
            return {}

        url = f"{API_BASE}/users/me/dataTypes/steps/dataPoints:dailyRollUp"
        totals: dict[date, int] = {}
        chunk_start = start_date
        while chunk_start <= end_date:
            chunk_end = min(end_date, chunk_start + timedelta(days=_MAX_DAILY_ROLLUP_DAYS - 1))
            chunk_end_exclusive = chunk_end + timedelta(days=1)
            page_token: str | None = None
            while True:
                body: dict[str, Any] = {
                    "range": {
                        "start": _civil_datetime_dict(chunk_start),
                        "end": _civil_datetime_dict(chunk_end_exclusive),
                    },
                    "windowSizeDays": 1,
                }
                if page_token:
                    body["pageToken"] = page_token
                resp = self._post(url, body)
                if resp.status_code == 403:
                    logger.warning("Google Health steps:dailyRollUp returned 403; skipping steps")
                    return totals
                if resp.status_code >= 400:
                    logger.warning(f"Google Health steps:dailyRollUp failed: {_http_error_detail(resp)}")
                    break
                data = resp.json()
                items = data.get("rollupDataPoints") or data.get("dataPoints") or []
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    day = _parse_civil_date(item.get("civilStartTime") or item.get("civil_start_time"))
                    steps_obj = item.get("steps") or {}
                    count = _to_int(_first_present(steps_obj, "countSum", "count_sum"))
                    if day is not None and count is not None and count >= 0:
                        totals[day] = count
                page_token = data.get("nextPageToken") or None
                if not page_token:
                    break
            chunk_start = chunk_end_exclusive
        return totals

    def list_step_intervals(
        self,
        start_date: date,
        end_date: date,
        *,
        user_zone: ZoneInfo | None = None,
    ) -> dict[date, list[dict[str, int]]] | None:
        """Fetch reconciled step intervals over ``[start_date, end_date]`` split by local midnight.

        Uses ``dataTypes/steps/dataPoints:reconcile`` (same ``activity_and_fitness.readonly``
        scope as ``:dailyRollUp``). Intervals spanning a local midnight boundary are split
        proportionally so each calendar day receives only its own segment.

        Returns ``None`` on HTTP 403 or API/network errors so callers can distinguish a
        failed fetch from a successful empty response (``{}``) and avoid overwriting
        previously cached intervals.

        Args:
            start_date: Inclusive civil start date.
            end_date: Inclusive civil end date.
            user_zone: User's local timezone for midnight splitting (defaults to UTC).

        Returns:
            Mapping of local calendar date to sorted ``[{"s", "e", "n"}, ...]`` intervals,
            or ``None`` if the reconcile request failed.
        """
        if start_date > end_date:
            return {}

        zone = user_zone if user_zone is not None else ZoneInfo("UTC")
        query_start = start_date - timedelta(days=1)
        end_exclusive = (end_date + timedelta(days=1)).isoformat()
        filt = (
            f'steps.interval.civil_start_time >= "{query_start.isoformat()}" AND '
            f'steps.interval.civil_start_time < "{end_exclusive}"'
        )
        points: list[dict[str, Any]] = []
        page_token: str | None = None
        while True:
            params: dict[str, str] = {"pageSize": "5000", "filter": filt}
            if page_token:
                params["pageToken"] = page_token
            url = f"{API_BASE}/users/me/dataTypes/steps/dataPoints:reconcile?{urlencode(params)}"
            resp = self._get(url)
            if resp.status_code == 403:
                logger.warning("Google Health steps:reconcile returned 403; skipping step intervals")
                return None
            if resp.status_code >= 400:
                logger.warning(f"Google Health steps:reconcile failed: {_http_error_detail(resp)}")
                return None
            data = resp.json()
            points.extend(data.get("dataPoints") or [])
            page_token = data.get("nextPageToken") or None
            if not page_token:
                break

        by_day: dict[date, list[dict[str, int]]] = {}
        for point in points:
            if not isinstance(point, dict):
                continue
            steps_obj = point.get("steps") or {}
            if not isinstance(steps_obj, dict):
                continue
            count = _to_int(_first_present(steps_obj, "count", "countSum", "count_sum"))
            if count is None or count <= 0:
                continue
            interval = steps_obj.get("interval") or {}
            if not isinstance(interval, dict):
                continue
            start_dt, end_dt = _parse_step_interval_bounds(interval, zone)
            if start_dt is None or end_dt is None or end_dt <= start_dt:
                continue
            _split_interval_by_local_midnight(
                start_dt,
                end_dt,
                count,
                zone,
                start_date,
                end_date,
                by_day,
            )

        for day_intervals in by_day.values():
            day_intervals.sort(key=lambda iv: (iv["s"], iv["e"]))
        return by_day

    def list_sleep_sessions(self, start_date: date, end_date: date) -> dict[date, dict[str, Any]]:
        """Fetch and select the main sleep session per calendar day in ``[start_date, end_date]``.

        Gracefully returns an empty dict if the user's token lacks the sleep scope
        or Google returns HTTP 403 (never unlinks the account).

        Args:
            start_date: Inclusive civil start date.
            end_date: Inclusive civil end date.

        Returns:
            Mapping of calendar date to normalized sleep field dict.
        """
        if start_date > end_date or self._sleep_forbidden or not self.has_sleep_scope():
            return {}

        end_exclusive = (end_date + timedelta(days=1)).isoformat()
        filt = (
            f'sleep.interval.civil_end_time >= "{start_date.isoformat()}" AND '
            f'sleep.interval.civil_end_time < "{end_exclusive}"'
        )

        def _mark_sleep_forbidden() -> None:
            self._sleep_forbidden = True

        points = self._reconcile_data_points(
            "sleep",
            filter_expr=filt,
            page_size=25,
            on_forbidden=_mark_sleep_forbidden,
        )

        by_date: dict[date, list[tuple[dict[str, Any], bool, bool]]] = {}
        for point in points:
            parsed = _parse_sleep_point(point)
            if parsed is None:
                continue
            cal_date, record, is_main, is_nap = parsed
            by_date.setdefault(cal_date, []).append((record, is_main, is_nap))

        selected: dict[date, dict[str, Any]] = {}
        for cal_date, sessions in by_date.items():
            main_candidates = [rec for rec, is_main, _ in sessions if is_main]
            if main_candidates:
                chosen = max(main_candidates, key=lambda r: r.get("total_sleep_seconds") or 0)
            else:
                non_nap = [rec for rec, _, is_nap in sessions if not is_nap]
                if not non_nap:
                    continue
                chosen = max(non_nap, key=lambda r: r.get("total_sleep_seconds") or 0)

            nap_seconds = sum((rec.get("total_sleep_seconds") or 0) for rec, _, is_nap in sessions if is_nap)
            if nap_seconds > 0:
                chosen = {**chosen, "nap_time_seconds": nap_seconds}
            selected[cal_date] = chosen
        return selected

    def list_daily_resting_heart_rate(self, start_date: date, end_date: date) -> dict[date, int]:
        """Fetch daily resting heart rate (bpm) over ``[start_date, end_date]``."""
        if start_date > end_date or not self.has_metrics_scope():
            return {}
        end_exclusive = (end_date + timedelta(days=1)).isoformat()
        filt = (
            f'daily_resting_heart_rate.date >= "{start_date.isoformat()}" AND '
            f'daily_resting_heart_rate.date < "{end_exclusive}"'
        )
        points = self._reconcile_data_points("daily-resting-heart-rate", filter_expr=filt, page_size=100)
        result: dict[date, int] = {}
        for point in points:
            obj = point.get("dailyRestingHeartRate") or point.get("daily_resting_heart_rate") or {}
            day = _parse_civil_date(obj.get("date"))
            bpm = _to_int(_first_present(obj, "beatsPerMinute", "beats_per_minute"))
            if day is not None and bpm is not None and 20 <= bpm <= 220:
                result[day] = bpm
        return result

    def list_daily_hrv(self, start_date: date, end_date: date) -> dict[date, float]:
        """Fetch daily HRV RMSSD (milliseconds) over ``[start_date, end_date]``."""
        if start_date > end_date or not self.has_metrics_scope():
            return {}
        end_exclusive = (end_date + timedelta(days=1)).isoformat()
        filt = (
            f'daily_heart_rate_variability.date >= "{start_date.isoformat()}" AND '
            f'daily_heart_rate_variability.date < "{end_exclusive}"'
        )
        points = self._reconcile_data_points("daily-heart-rate-variability", filter_expr=filt, page_size=100)
        result: dict[date, float] = {}
        for point in points:
            obj = point.get("dailyHeartRateVariability") or point.get("daily_heart_rate_variability") or {}
            day = _parse_civil_date(obj.get("date"))
            rmssd = _to_float(
                _first_present(
                    obj,
                    "averageHeartRateVariabilityMilliseconds",
                    "average_heart_rate_variability_milliseconds",
                )
            )
            if day is not None and rmssd is not None and rmssd >= 0:
                result[day] = round(rmssd, 2)
        return result

    def list_daily_spo2(self, start_date: date, end_date: date) -> dict[date, dict[str, int | None]]:
        """Fetch daily SpO2 average/min/max percentages over ``[start_date, end_date]``."""
        if start_date > end_date or not self.has_metrics_scope():
            return {}
        end_exclusive = (end_date + timedelta(days=1)).isoformat()
        filt = (
            f'daily_oxygen_saturation.date >= "{start_date.isoformat()}" AND '
            f'daily_oxygen_saturation.date < "{end_exclusive}"'
        )
        points = self._reconcile_data_points("daily-oxygen-saturation", filter_expr=filt, page_size=100)
        result: dict[date, dict[str, int | None]] = {}
        for point in points:
            obj = point.get("dailyOxygenSaturation") or point.get("daily_oxygen_saturation") or {}
            day = _parse_civil_date(obj.get("date"))
            if day is None:
                continue
            avg_v = _to_int(_first_present(obj, "averagePercentage", "average_percentage"))
            low_v = _to_int(_first_present(obj, "lowerBoundPercentage", "lower_bound_percentage"))
            high_v = _to_int(_first_present(obj, "upperBoundPercentage", "upper_bound_percentage"))
            entry = {
                "avg_spo2": avg_v if avg_v is not None and 70 <= avg_v <= 100 else None,
                "lowest_spo2": low_v if low_v is not None and 70 <= low_v <= 100 else None,
                "highest_spo2": high_v if high_v is not None and 70 <= high_v <= 100 else None,
            }
            if any(v is not None for v in entry.values()):
                result[day] = entry
        return result

    def list_daily_respiratory_rate(self, start_date: date, end_date: date) -> dict[date, int]:
        """Fetch daily respiratory rate (breaths/min) over ``[start_date, end_date]``."""
        if start_date > end_date or not self.has_metrics_scope():
            return {}
        end_exclusive = (end_date + timedelta(days=1)).isoformat()
        filt = (
            f'daily_respiratory_rate.date >= "{start_date.isoformat()}" AND '
            f'daily_respiratory_rate.date < "{end_exclusive}"'
        )
        points = self._reconcile_data_points("daily-respiratory-rate", filter_expr=filt, page_size=100)
        result: dict[date, int] = {}
        for point in points:
            obj = point.get("dailyRespiratoryRate") or point.get("daily_respiratory_rate") or {}
            day = _parse_civil_date(obj.get("date"))
            bpm = _to_int(_first_present(obj, "breathsPerMinute", "breaths_per_minute"))
            if day is not None and bpm is not None and bpm >= 0:
                result[day] = bpm
        return result

    def list_daily_skin_temp_deviation(self, start_date: date, end_date: date) -> dict[date, float]:
        """Fetch nightly skin temperature deviation (nightly - baseline, in Celsius)."""
        if start_date > end_date or not self.has_metrics_scope():
            return {}
        end_exclusive = (end_date + timedelta(days=1)).isoformat()
        filt = (
            f'daily_sleep_temperature_derivations.date >= "{start_date.isoformat()}" AND '
            f'daily_sleep_temperature_derivations.date < "{end_exclusive}"'
        )
        points = self._reconcile_data_points("daily-sleep-temperature-derivations", filter_expr=filt, page_size=100)
        result: dict[date, float] = {}
        for point in points:
            obj = (
                point.get("dailySleepTemperatureDerivations")
                or point.get("daily_sleep_temperature_derivations")
                or point.get("dailySleepTemperatureDerivation")
                or point.get("daily_sleep_temperature_derivation")
                or {}
            )
            day = _parse_civil_date(obj.get("date"))
            nightly = _to_float(_first_present(obj, "nightlyTemperatureCelsius", "nightly_temperature_celsius"))
            baseline = _to_float(_first_present(obj, "baselineTemperatureCelsius", "baseline_temperature_celsius"))
            if day is not None and nightly is not None and baseline is not None:
                result[day] = round(nightly - baseline, 2)
        return result

    def list_weights(self, start_date: date, end_date: date) -> dict[date, float]:
        """Fetch body weight measurements in kilograms (converted from ``weightGrams``)."""
        if start_date > end_date or not self.has_metrics_scope():
            return {}
        end_exclusive = (end_date + timedelta(days=1)).isoformat()
        filt = (
            f'weight.sample_time.civil_time >= "{start_date.isoformat()}" AND '
            f'weight.sample_time.civil_time < "{end_exclusive}"'
        )
        points = self._reconcile_data_points("weight", filter_expr=filt, page_size=100)
        latest_by_day: dict[date, tuple[datetime, float]] = {}
        for point in points:
            obj = point.get("weight") or {}
            sample = obj.get("sampleTime") or obj.get("sample_time") or {}
            day, sort_key = _extract_sample_time_key(sample)
            grams = _to_float(_first_present(obj, "weightGrams", "weight_grams"))
            if day is None or grams is None or grams <= 0:
                continue
            kg = round(grams / 1000.0, 2)
            if kg > 500:
                continue
            prev = latest_by_day.get(day)
            if prev is None or sort_key >= prev[0]:
                latest_by_day[day] = (sort_key, kg)
        return {day: kg for day, (_, kg) in latest_by_day.items()}

    def list_body_fat(self, start_date: date, end_date: date) -> dict[date, float]:
        """Fetch body fat percentage measurements over ``[start_date, end_date]``."""
        if start_date > end_date or not self.has_metrics_scope():
            return {}
        end_exclusive = (end_date + timedelta(days=1)).isoformat()
        filt = (
            f'body_fat.sample_time.civil_time >= "{start_date.isoformat()}" AND '
            f'body_fat.sample_time.civil_time < "{end_exclusive}"'
        )
        points = self._reconcile_data_points("body-fat", filter_expr=filt, page_size=100)
        latest_by_day: dict[date, tuple[datetime, float]] = {}
        for point in points:
            obj = point.get("bodyFat") or point.get("body_fat") or {}
            sample = obj.get("sampleTime") or obj.get("sample_time") or {}
            day, sort_key = _extract_sample_time_key(sample)
            pct = _to_float(obj.get("percentage"))
            if day is None or pct is None or not (0 <= pct <= 100):
                continue
            prev = latest_by_day.get(day)
            if prev is None or sort_key >= prev[0]:
                latest_by_day[day] = (sort_key, round(pct, 2))
        return {day: pct for day, (_, pct) in latest_by_day.items()}

    def get_latest_height_meters(self) -> float | None:
        """Fetch the latest recorded height in meters (converted from ``heightMillimeters``)."""
        if not self.has_metrics_scope():
            return None
        points = self._reconcile_data_points("height", page_size=25)
        best: tuple[datetime, float] | None = None
        for point in points:
            obj = point.get("height") or {}
            sample = obj.get("sampleTime") or obj.get("sample_time") or {}
            _, sort_key = _extract_sample_time_key(sample)
            mm = _to_float(_first_present(obj, "heightMillimeters", "height_millimeters"))
            if mm is None or mm <= 0:
                continue
            meters = mm / 1000.0
            if not (0.3 <= meters <= 3.0):
                continue
            if best is None or sort_key >= best[0]:
                best = (sort_key, meters)
        return best[1] if best is not None else None
