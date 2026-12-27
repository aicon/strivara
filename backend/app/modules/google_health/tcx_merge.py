"""Pure TCX heart-rate merge, sport normalization, and creator cleanup helpers."""

from __future__ import annotations

import bisect
import contextlib
import re
from datetime import UTC, datetime, timedelta
from xml.etree import ElementTree as ET

import defusedxml.ElementTree as DefusedET  # type: ignore[import-untyped]

import core.logger as core_logger
import modules.activities.activity.constants as activity_constants

logger = core_logger.get_logger(__name__)

NS = "http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2"
XSI = "http://www.w3.org/2001/XMLSchema-instance"
ET.register_namespace("", NS)
ET.register_namespace("xsi", XSI)

# Fitbit / Google Health often samples HR every 5-15s, not every GPS second.
HR_MATCH_TOLERANCE_SECONDS = 180

DEFAULT_DEVICE_NAME = "Fitbit Versa 4"

# Google Health exerciseType -> TCX Activity Sport attribute
_EXERCISE_TO_TCX_SPORT: dict[str, str] = {
    "WALKING": "Walking",
    "WALK": "Walking",
    "RUNNING": "Running",
    "RUN": "Running",
    "RUNNING_TREADMILL": "Running",
    "TREADMILL": "Running",
    "BIKING": "Biking",
    "BIKING_STATIONARY": "Biking",
    "CYCLING": "Biking",
    "RIDE": "Biking",
    "SPINNING": "Biking",
    "SWIMMING_OPEN_WATER": "Swimming",
    "SWIMMING_POOL": "Swimming",
    "SWIMMING": "Swimming",
    "HIKING": "Hiking",
    "HIKE": "Hiking",
}

# Google Health exerciseType -> Strivara activity_constants.define_activity_type input
_EXERCISE_TO_STRIVARA_SPORT: dict[str, str] = {
    "RUNNING": "Run",
    "RUN": "Run",
    "RUNNING_TREADMILL": "Treadmill",
    "TREADMILL": "Treadmill",
    "TRAIL_RUNNING": "TrailRun",
    "WALKING": "Walk",
    "WALK": "Walk",
    "HIKING": "Hike",
    "HIKE": "Hike",
    "BIKING": "Ride",
    "CYCLING": "Ride",
    "RIDE": "Ride",
    "MOUNTAIN_BIKING": "MountainBikeRide",
    "GRAVEL_CYCLING": "GravelRide",
    "BIKING_STATIONARY": "IndoorRide",
    "SPINNING": "IndoorRide",
    "SWIMMING": "Swim",
    "SWIMMING_POOL": "Lap Swimming",
    "SWIMMING_OPEN_WATER": "Open Water Swimming",
    "ROWING": "Rowing",
    "ROWING_MACHINE": "Rowing",
    "ELLIPTICAL": "Elliptical",
    "STRENGTH_TRAINING": "WeightTraining",
    "WEIGHTLIFTING": "WeightTraining",
    "YOGA": "Yoga",
    "PILATES": "Pilates",
    "SKIING": "AlpineSki",
    "ALPINE_SKIING": "AlpineSki",
    "CROSS_COUNTRY_SKIING": "NordicSki",
    "SNOWBOARDING": "Snowboard",
    "SNOWSHOEING": "Snowshoe",
    "SKATING": "InlineSkate",
    "ICE_SKATING": "IceSkate",
    "KAYAKING": "Kayaking",
    "PADDLING": "StandUpPaddling",
    "SURFING": "Surfing",
    "TENNIS": "Tennis",
    "BADMINTON": "Badminton",
    "SOCCER": "Soccer",
    "BASKETBALL": "Basketball",
    "GOLF": "Golf",
    "WORKOUT": "Workout",
    "HIIT": "HIIT",
    "STAIR_CLIMBING": "StairStepper",
}

_CREATOR_BLOCK = re.compile(
    r"(<Creator\b[^>]*>)(.*?)(</Creator>)",
    re.IGNORECASE | re.DOTALL,
)
_NAME_IN_CREATOR = re.compile(
    r"(<Name>)([^<]*)(</Name>)",
    re.IGNORECASE,
)
_ACTIVITY_SPORT = re.compile(
    r'(<Activity\b[^>]*\bSport=")([^"]*)(")',
    re.IGNORECASE,
)


def _q(tag: str) -> str:
    """Return a Clark-notated TCX v2 XML element tag."""
    return f"{{{NS}}}{tag}"


def parse_rfc3339(value: str) -> datetime | None:
    """Parse an RFC 3339 timestamp string into a timezone-aware datetime.

    Args:
        value: Timestamp string (e.g. ``2026-06-20T08:00:00Z``).

    Returns:
        Timezone-aware datetime, or ``None`` if parsing fails.
    """
    raw = (value or "").strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt


def to_rfc3339_z(dt: datetime) -> str:
    """Format a datetime as UTC RFC 3339 with trailing ``Z``."""
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def to_civil_clock(dt: datetime) -> str:
    """Format a datetime's wall-clock without converting timezone."""
    return dt.strftime("%Y-%m-%dT%H:%M:%S")


def has_gps_trackpoints(tcx: str) -> bool:
    """Return True when the TCX contains at least two valid non-zero GPS trackpoints.

    Args:
        tcx: Raw TCX XML string.

    Returns:
        Whether the TCX has a usable GPS route.
    """
    if not tcx or "<Trackpoint" not in tcx:
        return False
    try:
        root = DefusedET.fromstring(tcx)
    except ET.ParseError:
        return False
    count = 0
    for tp in root.iter(_q("Trackpoint")):
        pos = tp.find(_q("Position"))
        if pos is None:
            continue
        lat_el = pos.find(_q("LatitudeDegrees"))
        lon_el = pos.find(_q("LongitudeDegrees"))
        if lat_el is None or lon_el is None:
            continue
        try:
            lat = float((lat_el.text or "").strip())
            lon = float((lon_el.text or "").strip())
        except ValueError:
            continue
        if abs(lat) <= 90.0 and abs(lon) <= 180.0 and not (lat == 0.0 and lon == 0.0):
            count += 1
            if count >= 2:
                return True
    return False


def tcx_time_window(tcx: str) -> tuple[datetime | None, datetime | None]:
    """Extract the earliest and latest trackpoint timestamps from a TCX XML string.

    Args:
        tcx: Raw TCX XML string.

    Returns:
        Tuple of ``(first_time, last_time)``, or ``(None, None)`` when unavailable.
    """
    try:
        root = DefusedET.fromstring(tcx)
    except ET.ParseError:
        return None, None
    first: datetime | None = None
    last: datetime | None = None
    for tp in root.iter(_q("Trackpoint")):
        time_el = tp.find(_q("Time"))
        if time_el is None or not time_el.text:
            continue
        t = parse_rfc3339(time_el.text)
        if t is None:
            continue
        if first is None or t < first:
            first = t
        if last is None or t > last:
            last = t
    return first, last


def pad_window(
    start: datetime | None,
    end: datetime | None,
    pad: timedelta = timedelta(seconds=60),
) -> tuple[datetime | None, datetime | None]:
    """Pad a start/end datetime window for heart-rate queries."""
    if start is None:
        return None, None
    if end is None or end <= start:
        end = start + timedelta(hours=1)
    return start - pad, end + pad


def interpolate_bpm(
    track_time: datetime,
    samples: list[tuple[datetime, int]],
    tolerance_seconds: int = HR_MATCH_TOLERANCE_SECONDS,
    *,
    sample_times: list[datetime] | None = None,
) -> int | None:
    """Linearly interpolate heart rate (BPM) at ``track_time`` from sorted samples.

    Args:
        track_time: Timestamp of the GPS trackpoint.
        samples: Sorted ``(timestamp, bpm)`` pairs.
        tolerance_seconds: Maximum allowed distance in seconds to the nearest sample.
        sample_times: Optional precomputed ``[t for t, _ in samples]`` list to avoid
            rebuilding it in tight loops (achieving ``O(N + M)`` instead of ``O(N * M)``).

    Returns:
        Interpolated BPM rounded to int, or ``None`` if outside tolerance.
    """
    if not samples:
        return None
    times = sample_times if sample_times is not None else [item[0] for item in samples]
    idx = bisect.bisect_left(times, track_time)
    if idx == 0:
        delta = abs((track_time - times[0]).total_seconds())
        return samples[0][1] if delta <= tolerance_seconds else None
    if idx >= len(samples):
        delta = abs((track_time - times[-1]).total_seconds())
        return samples[-1][1] if delta <= tolerance_seconds else None
    t0, b0 = samples[idx - 1]
    t1, b1 = samples[idx]
    d0 = (track_time - t0).total_seconds()
    d1 = (t1 - track_time).total_seconds()
    if d0 > tolerance_seconds and d1 > tolerance_seconds:
        return None
    span = (t1 - t0).total_seconds()
    if span <= 0:
        return b0
    return round(b0 + (b1 - b0) * (d0 / span))


def _hr_element(tag: str, bpm: int) -> ET.Element:
    parent = ET.Element(_q(tag))
    value = ET.SubElement(parent, _q("Value"))
    value.text = str(int(bpm))
    return parent


def _insert_after(parent: ET.Element, after_tag: str | None, child: ET.Element) -> None:
    if after_tag is None:
        parent.insert(0, child)
        return
    qn = _q(after_tag)
    for idx, existing in enumerate(parent):
        if existing.tag == qn:
            parent.insert(idx + 1, child)
            return
    parent.append(child)


def merge_heart_rate_into_tcx(
    tcx: str,
    samples: list[tuple[datetime, int]],
    lap_avg_bpm: int | None = None,
    *,
    tolerance_seconds: int = HR_MATCH_TOLERANCE_SECONDS,
) -> str:
    """Merge intraday heart-rate samples into a Google Health TCX export.

    Google's ``exportExerciseTcx`` often omits heart rate; this stitches
    interpolated ``<HeartRateBpm>`` elements onto trackpoints and populates
    missing lap average/maximum heart-rate summaries.

    Args:
        tcx: Raw TCX XML string.
        samples: Heart-rate ``(timestamp, bpm)`` pairs.
        lap_avg_bpm: Optional exercise-level average BPM fallback.
        tolerance_seconds: Interpolation tolerance in seconds (default 180s).

    Returns:
        Updated TCX XML string.
    """
    if not samples and not lap_avg_bpm:
        return tcx
    try:
        root = DefusedET.fromstring(tcx)
    except ET.ParseError as err:
        logger.warning(f"TCX parse failed during HR merge: {type(err).__name__}")
        return tcx

    sorted_samples = sorted(samples, key=lambda item: item[0])
    sample_times = [item[0] for item in sorted_samples]

    matched = 0
    trackpoints = 0
    for lap in root.iter(_q("Lap")):
        lap_tps = list(lap.iter(_q("Trackpoint")))
        if not lap_tps:
            continue

        lap_first_time: datetime | None = None
        lap_last_time: datetime | None = None
        lap_tp_bpms: list[int] = []

        for tp in lap_tps:
            trackpoints += 1
            time_el = tp.find(_q("Time"))
            tp_time = parse_rfc3339(time_el.text) if time_el is not None and time_el.text else None
            if tp_time is not None:
                if lap_first_time is None or tp_time < lap_first_time:
                    lap_first_time = tp_time
                if lap_last_time is None or tp_time > lap_last_time:
                    lap_last_time = tp_time

            existing_hr = tp.find(_q("HeartRateBpm"))
            if existing_hr is not None:
                matched += 1
                val_el = existing_hr.find(_q("Value"))
                if val_el is not None and val_el.text:
                    with contextlib.suppress(ValueError):
                        lap_tp_bpms.append(round(float(val_el.text.strip())))
                continue

            bpm: int | None = None
            if tp_time is not None:
                bpm = interpolate_bpm(
                    tp_time,
                    sorted_samples,
                    tolerance_seconds=tolerance_seconds,
                    sample_times=sample_times,
                )
            if bpm is None:
                continue
            after_tag: str | None = None
            for candidate in ("DistanceMeters", "AltitudeMeters", "Position", "Time"):
                if tp.find(_q(candidate)) is not None:
                    after_tag = candidate
                    break
            _insert_after(tp, after_tag, _hr_element("HeartRateBpm", bpm))
            lap_tp_bpms.append(bpm)
            matched += 1

        # Compute per-lap HR summary from raw samples inside this lap's time window,
        # falling back to matched trackpoint BPMs and finally the exercise-level avg.
        lap_window_bpms: list[int] = []
        if lap_first_time is not None and lap_last_time is not None and sample_times:
            lo = bisect.bisect_left(sample_times, lap_first_time)
            hi = bisect.bisect_right(sample_times, lap_last_time)
            lap_window_bpms = [sorted_samples[i][1] for i in range(lo, hi)]
        summary_bpms = lap_window_bpms or lap_tp_bpms
        per_lap_avg = round(sum(summary_bpms) / len(summary_bpms)) if summary_bpms else lap_avg_bpm
        per_lap_max = max(summary_bpms) if summary_bpms else lap_avg_bpm

        if lap.find(_q("AverageHeartRateBpm")) is None and per_lap_avg:
            _insert_after(lap, "Calories", _hr_element("AverageHeartRateBpm", per_lap_avg))
        if lap.find(_q("MaximumHeartRateBpm")) is None and per_lap_max:
            after = "AverageHeartRateBpm" if lap.find(_q("AverageHeartRateBpm")) is not None else "Calories"
            _insert_after(lap, after, _hr_element("MaximumHeartRateBpm", per_lap_max))

    logger.debug(f"Google Health HR merge: {len(sorted_samples)} samples, {matched}/{trackpoints} trackpoints")
    xml = ET.tostring(root, encoding="unicode", xml_declaration=False)
    if tcx.lstrip().startswith("<?xml"):
        return '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n' + xml
    return xml


def normalize_creator_name(raw: str) -> str:
    """Normalize shorthand Fitbit device names in TCX ``<Creator><Name>``."""
    name = (raw or "").strip()
    if not name or name.lower() == "versa 4":
        return DEFAULT_DEVICE_NAME
    return name


def tcx_sport_from_exercise_type(exercise_type: str | None) -> str | None:
    """Map a Google Health ``exerciseType`` enum string to a TCX ``Sport`` attribute."""
    if not exercise_type:
        return None
    key = exercise_type.strip().upper().replace(" ", "_").replace("-", "_")
    return _EXERCISE_TO_TCX_SPORT.get(key)


def activity_type_from_exercise_type(exercise_type: str | None) -> int | None:
    """Map a Google Health ``exerciseType`` enum string to a Strivara numeric activity type.

    Args:
        exercise_type: Value from Google Health ``exercise.exerciseType``.

    Returns:
        Numeric Strivara activity type ID, or ``None`` when ``exercise_type`` is empty.
    """
    if not exercise_type:
        return None
    key = exercise_type.strip().upper().replace(" ", "_").replace("-", "_")
    mapped = _EXERCISE_TO_STRIVARA_SPORT.get(key)
    if mapped is not None:
        return activity_constants.define_activity_type(mapped)
    return activity_constants.define_activity_type(exercise_type.strip())


def fix_tcx_creator(tcx: str) -> str:
    """Normalize ``<Creator><Name>`` inside a TCX XML string."""

    def fix_block(match: re.Match[str]) -> str:
        open_tag, body, close_tag = match.group(1), match.group(2), match.group(3)

        def repl_name(m: re.Match[str]) -> str:
            return f"{m.group(1)}{normalize_creator_name(m.group(2))}{m.group(3)}"

        return open_tag + _NAME_IN_CREATOR.sub(repl_name, body) + close_tag

    return _CREATOR_BLOCK.sub(fix_block, tcx)


def fix_tcx_sport(tcx: str, exercise_type: str | None) -> str:
    """Replace generic ``Sport="Other"`` or empty Sport with the real Google Health sport."""
    sport = tcx_sport_from_exercise_type(exercise_type)
    if not sport:
        return tcx

    def repl(match: re.Match[str]) -> str:
        current = (match.group(2) or "").strip()
        if current and current.lower() not in {"other", ""}:
            return match.group(0)
        return f"{match.group(1)}{sport}{match.group(3)}"

    return _ACTIVITY_SPORT.sub(repl, tcx)


def fix_tcx(tcx: str, exercise_type: str | None = None) -> str:
    """Apply creator and sport normalizations to a Google Health TCX export."""
    return fix_tcx_sport(fix_tcx_creator(tcx), exercise_type)
