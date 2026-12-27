"""Pure activity metric computations, published by the activities module.

Turn raw waypoint streams into activity metrics (speed, elevation, pace,
averages, normalized power). Side-effect-free: no network, database or
filesystem I/O, and no import of any other module.

Module-level rather than inside a sub-package because three different consumers
need them — the file parsers, the Strava adapter, and the data migrations — and
the Strava one is outside this module. Living in ``activity_file_import`` made
that a reach into a package whose whole contract is "parsers only"; living here
says the activities namespace publishes its metric maths alongside its explicit
composition and contributor surfaces.
"""

import statistics
from dataclasses import dataclass
from datetime import UTC, datetime
from math import isfinite
from statistics import mean

from geopy.distance import geodesic


def _elapsed_seconds(start: datetime, end: datetime) -> float:
    """Return real elapsed seconds between two timestamps.

    Both bounds are converted to UTC first. Subtracting them as-is is not enough:
    when two aware datetimes share a ``tzinfo`` **object**, Python documents that
    the offsets are ignored and the result is a plain wall-clock difference — so
    an activity spanning a DST transition reported an hour more (or less) than it
    actually took. Naive inputs are assumed UTC, which is the convention every
    parser writes timestamps in.

    Args:
        start: Start timestamp.
        end: End timestamp.

    Returns:
        Elapsed seconds.
    """
    if start.tzinfo is None:
        start = start.replace(tzinfo=UTC)
    if end.tzinfo is None:
        end = end.replace(tzinfo=UTC)
    return (end.astimezone(UTC) - start.astimezone(UTC)).total_seconds()


def append_if_not_none(
    waypoint_list: list[dict],
    waypoint_time,
    value,
    key: str,
) -> None:
    """Append ``{time, key: value}`` to ``waypoint_list`` if value is set.

    Args:
        waypoint_list: List to mutate in place.
        waypoint_time: Timestamp associated with the value.
        value: The value to record; ignored when ``None``.
        key: Dict key under which ``value`` is stored.
    """
    if value is not None:
        waypoint_list.append({"time": waypoint_time, key: value})


def calculate_instant_speed(
    prev_time,
    waypoint_time,
    latitude: float,
    longitude: float,
    prev_latitude: float | None,
    prev_longitude: float | None,
) -> float:
    """Compute m/s speed between two GPS waypoints.

    Args:
        prev_time: Previous waypoint timestamp; ``None`` returns 0.
        waypoint_time: Current waypoint timestamp.
        latitude: Current latitude (decimal degrees).
        longitude: Current longitude (decimal degrees).
        prev_latitude: Previous latitude (decimal degrees).
        prev_longitude: Previous longitude (decimal degrees).

    Returns:
        Instantaneous speed in m/s, or 0 when the time delta is
        non-positive or ``prev_time`` is missing. Deltas shorter than one
        second count as one second so near-simultaneous fixes cannot inflate
        the speed.
    """
    if prev_time is None or prev_latitude is None or prev_longitude is None:
        return 0

    time_difference = (waypoint_time - prev_time).total_seconds()

    if time_difference <= 0:
        return 0

    distance = geodesic(
        (prev_latitude, prev_longitude),
        (latitude, longitude),
    ).meters
    return distance / max(time_difference, 1)


ELEVATION_MEDIAN_WINDOW = 9
ELEVATION_AVG_WINDOW = 21
# Book ascent or descent only after the altitude has moved this far in one
# direction from the last counted point. A shore can ripple by less than this
# without adding to the total. A real hill still counts: the gate is from the
# last counted altitude, not from each one-second sample.
ELEVATION_THRESHOLD = 1.5

# Phone GPS altitude often jumps several metres in one second. Rates at or
# above this threshold are treated as spikes (see detect_elevation_noise).
ELEVATION_SPIKE_SPEED_M_S = 5.0
# A stream is "noisy" when enough intervals are spikes (phone GPS), so
# callers can sanitize before gain/loss and (later) prefer DEM fill.
ELEVATION_NOISY_MIN_SPIKES = 3
ELEVATION_NOISY_MIN_SPIKE_FRACTION = 0.02

# A phone GPS altitude can wander several metres for minutes on flat ground.
# That is far slower than the 5 m/s spike gate, so the short smoother leaves
# the sawtooth in the chart. A long median is used only when that wiggle is
# large and the underlying line is almost level. A barometric series, and a
# real climb, stay on the short filter.
ELEVATION_WANDER_MIN_SAMPLES = 120
ELEVATION_WANDER_RESIDUAL_M = 4.0
ELEVATION_WANDER_TERRAIN_RATIO = 0.75


@dataclass(frozen=True)
class ElevationNoiseReport:
    """Result of scanning an elevation stream for unrealistic vertical jumps.

    Attributes:
        spike_count: Intervals whose |Δele|/Δt exceeds the spike speed.
        interval_count: Consecutive pairs with a positive time delta.
        max_vertical_speed_m_s: Largest |Δele|/Δt observed (m/s).
        is_noisy: Whether the stream should be treated as GPS-noisy.
    """

    spike_count: int
    interval_count: int
    max_vertical_speed_m_s: float
    is_noisy: bool


def _median_filter(values: list[float], window_size: int) -> list[float]:
    """Smooth a series with a centred sliding median.

    Args:
        values: Samples to smooth.
        window_size: Window width; below 2 returns a copy.

    Returns:
        The filtered series, the same length as the input.
    """
    if window_size < 2:
        return values[:]
    half = window_size // 2
    n = len(values)
    return [statistics.median(values[max(0, i - half) : min(n, i + half + 1)]) for i in range(n)]


def _moving_average(values: list[float], window_size: int) -> list[float]:
    """Smooth a series with a centred sliding mean.

    Args:
        values: Samples to smooth.
        window_size: Window width; below 2 returns a copy.

    Returns:
        The smoothed series, the same length as the input.
    """
    if window_size < 2:
        return values[:]
    half = window_size // 2
    n = len(values)
    return [statistics.mean(values[max(0, i - half) : min(n, i + half + 1)]) for i in range(n)]


def _rolling_mean(values: list[float], window_size: int) -> list[float]:
    """Centred rolling mean.

    A mean, not a median: a median stays on one extreme of a sawtooth that
    spends equal time above and below the real height, so it cannot flatten
    the chart.

    Args:
        values: Samples to smooth.
        window_size: Window width. Even widths are reduced by one.

    Returns:
        A series of the same length. A window shorter than 2 returns a copy.
    """
    if window_size < 2 or len(values) < 2:
        return values[:]
    if window_size % 2 == 0:
        window_size -= 1
    half = window_size // 2
    prefix = [0.0]
    for value in values:
        prefix.append(prefix[-1] + value)
    length = len(values)
    return [
        (prefix[min(length, index + half + 1)] - prefix[max(0, index - half)])
        / (min(length, index + half + 1) - max(0, index - half))
        for index in range(length)
    ]


def _wander_sample_step(length: int) -> int:
    """Step used so the wander check stays cheap on a long recording."""
    return max(1, length // 800)


def elevation_is_gps_wander(values: list[float]) -> bool:
    """Whether a series is a slow GPS sawtooth on nearly level ground.

    A short mean and a several-minute mean are compared. The series is
    wandering when the short line still swings by at least four metres and
    the long line barely moves. A climb, and a quiet barometric trace, return
    false so their samples are left alone.

    Args:
        values: Elevation samples in meters, in time order.

    Returns:
        True when the series should follow a longer baseline.
    """
    length = len(values)
    if length < ELEVATION_WANDER_MIN_SAMPLES:
        return False
    step = _wander_sample_step(length)
    sampled = values[::step]
    if len(sampled) < 40:
        return False
    long_window = min(121, len(sampled) if len(sampled) % 2 else len(sampled) - 1)
    if long_window < 21:
        return False
    short = _rolling_mean(sampled, 7)
    long = _rolling_mean(sampled, long_window)
    residuals = [sample - baseline for sample, baseline in zip(short, long, strict=True)]
    residual_span = max(residuals) - min(residuals)
    long_span = max(long) - min(long)
    if residual_span < ELEVATION_WANDER_RESIDUAL_M:
        return False
    return long_span <= residual_span * ELEVATION_WANDER_TERRAIN_RATIO


def _settle_gps_wander(values: list[float]) -> list[float]:
    """Replace a flat GPS sawtooth with its long mean.

    Args:
        values: Elevation samples in meters.

    Returns:
        The long mean when the series is wandering, otherwise the input.
    """
    if not elevation_is_gps_wander(values):
        return values
    step = _wander_sample_step(len(values))
    window = step * 121
    if window % 2 == 0:
        window += 1
    window = min(window, len(values) if len(values) % 2 else len(values) - 1)
    return _rolling_mean(values, window)


def _smooth_elevations(
    values: list[float],
    median_window: int,
    avg_window: int,
) -> list[float]:
    """Settle a flat GPS sawtooth, then apply the short median and average.

    Args:
        values: Elevation samples in meters.
        median_window: Window size for the median pre-filter.
        avg_window: Window size for the moving-average smoother.

    Returns:
        The smoothed series, the same length as the input.
    """
    settled = _settle_gps_wander(values)
    return _moving_average(_median_filter(settled, median_window), avg_window)


def _parse_elevation_waypoint_time(value) -> datetime | None:
    """Parse an elevation waypoint ``time`` (datetime or ISO string) to UTC.

    Args:
        value: Waypoint time field.

    Returns:
        Aware UTC datetime, or None when unparseable.
    """
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def detect_elevation_noise(
    elevations: list[dict],
    *,
    spike_speed_m_s: float = ELEVATION_SPIKE_SPEED_M_S,
    min_spikes: int = ELEVATION_NOISY_MIN_SPIKES,
    min_spike_fraction: float = ELEVATION_NOISY_MIN_SPIKE_FRACTION,
) -> ElevationNoiseReport:
    """Flag phone-GPS-style elevation streams with unrealistic vertical jumps.

    An interval is a spike when ``|Δele| / Δt >= spike_speed_m_s`` (default
    5 m/s — several metres in one second). The stream is noisy when enough
    spikes accumulate (count and fraction gates).

    Args:
        elevations: Waypoints with ``time`` and ``ele`` keys.
        spike_speed_m_s: Vertical speed gate in metres per second.
        min_spikes: Minimum spike count to mark the stream noisy.
        min_spike_fraction: Minimum spike/interval ratio to mark noisy.

    Returns:
        ElevationNoiseReport (never raises on malformed rows — they are skipped).
    """
    if len(elevations) < 2:
        return ElevationNoiseReport(0, 0, 0.0, False)

    spike_count = 0
    interval_count = 0
    max_speed = 0.0
    prev_time: datetime | None = None
    prev_ele: float | None = None

    for waypoint in elevations:
        try:
            ele = float(waypoint["ele"])
        except (KeyError, TypeError, ValueError):
            continue
        if not isfinite(ele):
            continue
        time = _parse_elevation_waypoint_time(waypoint.get("time"))
        if time is None:
            continue
        if prev_time is not None and prev_ele is not None:
            dt = (time - prev_time).total_seconds()
            if dt > 0:
                speed = abs(ele - prev_ele) / dt
                interval_count += 1
                if speed > max_speed:
                    max_speed = speed
                if speed >= spike_speed_m_s:
                    spike_count += 1
        prev_time = time
        prev_ele = ele

    if interval_count == 0:
        return ElevationNoiseReport(0, 0, 0.0, False)

    fraction = spike_count / interval_count
    is_noisy = spike_count >= min_spikes and fraction >= min_spike_fraction
    return ElevationNoiseReport(
        spike_count=spike_count,
        interval_count=interval_count,
        max_vertical_speed_m_s=max_speed,
        is_noisy=is_noisy,
    )


def sanitize_elevation_spikes(
    elevations: list[dict],
    *,
    spike_speed_m_s: float = ELEVATION_SPIKE_SPEED_M_S,
) -> list[dict]:
    """Hold the previous elevation when a sample jumps faster than ``spike_speed_m_s``.

    Does not invent DEM heights — only removes impossible GPS spikes so gain
    and charts are not dominated by metre-per-second noise. Safe for streams
    that already passed :func:`detect_elevation_noise`.

    Args:
        elevations: Waypoints with ``time`` and ``ele`` keys.
        spike_speed_m_s: Vertical speed gate in metres per second.

    Returns:
        New list (same length); input unchanged when empty or unusable.
    """
    if len(elevations) < 2:
        return elevations

    result: list[dict] = []
    prev_time: datetime | None = None
    prev_ele: float | None = None

    for waypoint in elevations:
        try:
            ele = float(waypoint["ele"])
        except (KeyError, TypeError, ValueError):
            result.append(waypoint)
            continue
        if not isfinite(ele):
            result.append(waypoint)
            continue
        time = _parse_elevation_waypoint_time(waypoint.get("time"))
        cleaned = ele
        if time is not None and prev_time is not None and prev_ele is not None:
            dt = (time - prev_time).total_seconds()
            if dt > 0 and abs(ele - prev_ele) / dt >= spike_speed_m_s:
                cleaned = prev_ele
        result.append({**waypoint, "ele": cleaned})
        if time is not None:
            prev_time = time
            prev_ele = cleaned
        else:
            prev_ele = cleaned

    return result


def prepare_elevation_stream(
    elevations: list[dict],
) -> tuple[list[dict], ElevationNoiseReport]:
    """Detect GPS elevation noise and sanitize when the stream is noisy.

    Args:
        elevations: Raw elevation waypoints from a file import.

    Returns:
        ``(possibly_sanitized_stream, noise_report)``.
    """
    report = detect_elevation_noise(elevations)
    if not report.is_noisy:
        return elevations, report
    return sanitize_elevation_spikes(elevations), report


def smooth_elevation_stream(
    elevations: list[dict],
    median_window: int = ELEVATION_MEDIAN_WINDOW,
    avg_window: int = ELEVATION_AVG_WINDOW,
) -> list[dict]:
    """Return an elevation stream with ``ele`` smoothed and other keys unchanged.

    Uses the same series that :func:`compute_elevation_gain_and_loss` sums, so the
    stored stream and the gain/loss agree. The whole stream is filtered at once.

    Args:
        elevations: List of dicts with ``time`` and ``ele`` keys (meters).
        median_window: Window size for the median pre-filter.
        avg_window: Window size for the moving-average smoother.

    Returns:
        New list of dicts with smoothed ``ele``; the input unchanged if any
        ``ele`` value is missing or not numeric.
    """
    try:
        values = [float(waypoint["ele"]) for waypoint in elevations]
    except (ValueError, KeyError, TypeError):
        return elevations
    smoothed = _smooth_elevations(values, median_window, avg_window)
    return [
        {key: value for key, value in waypoint.items() if key not in {"lat", "lon"}} | {"ele": ele}
        for waypoint, ele in zip(elevations, smoothed, strict=True)
    ]


def sum_elevation_deltas(
    elevations: list[dict],
    threshold: float = ELEVATION_THRESHOLD,
) -> tuple[float, float]:
    """Sum elevation deltas above ``threshold`` since the last counted point.

    Expects an already-smoothed series and applies no smoothing itself. Laps
    slice the stream smoothed once by :func:`smooth_elevation_stream`:
    re-smoothing each slice clips gain at every lap boundary through filter
    edge effects, so per-lap sums would no longer partition the activity total.

    The gate is not per adjacent sample: a one-second track climbs less than
    ``threshold`` per sample after smoothing, and a per-sample gate dropped
    the whole hill.

    Args:
        elevations: List of dicts with an ``ele`` key (meters).
        threshold: Minimum climb or drop (m) since the last counted point.

    Returns:
        Tuple of (gain_m, loss_m); (0.0, 0.0) for empty input.
    """
    if not elevations:
        return 0.0, 0.0
    total_gain = 0.0
    total_loss = 0.0
    anchor = elevations[0]["ele"]
    for waypoint in elevations[1:]:
        elevation = waypoint["ele"]
        diff = elevation - anchor
        if diff > threshold:
            total_gain += diff
            anchor = elevation
        elif diff < -threshold:
            total_loss -= diff
            anchor = elevation
    return total_gain, total_loss


def compute_elevation_gain_and_loss(
    elevations: list[dict],
    median_window: int = ELEVATION_MEDIAN_WINDOW,
    avg_window: int = ELEVATION_AVG_WINDOW,
    threshold: float = ELEVATION_THRESHOLD,
) -> tuple[float, float] | tuple[None, None]:
    """Compute total elevation gain/loss in meters from waypoints.

    Applies a median filter then a moving-average smoother. The threshold is
    measured from the last counted altitude, not from the previous sample: a
    one-second track climbs less than ``threshold`` per sample after smoothing,
    and a per-sample gate dropped the whole hill.

    Args:
        elevations: List of dicts with an ``ele`` key (meters).
        median_window: Window size for the median pre-filter.
        avg_window: Window size for the moving-average smoother.
        threshold: Minimum climb or drop (m) since the last counted point.

    Returns:
        Tuple of (gain_m, loss_m); (0.0, 0.0) for a flat stream, and
        (None, None) when the stream is empty or holds no valid values.
    """
    try:
        values = [float(waypoint["ele"]) for waypoint in elevations]
    except (ValueError, KeyError, TypeError):
        return None, None
    if not values:
        return None, None

    filtered = _smooth_elevations(values, median_window, avg_window)
    return sum_elevation_deltas([{"ele": ele} for ele in filtered], threshold)


def calculate_pace(
    distance: float,
    first_waypoint_time,
    last_waypoint_time,
) -> float:
    """Compute average pace (seconds per meter).

    Args:
        distance: Total distance in meters.
        first_waypoint_time: Datetime of the first waypoint.
        last_waypoint_time: Datetime of the last waypoint.

    Returns:
        Pace in s/m, or 0 when ``distance`` is 0.
    """
    # If the distance is 0, return 0
    if distance == 0:
        return 0

    total_time_in_seconds = _elapsed_seconds(first_waypoint_time, last_waypoint_time)

    # Calculate pace in seconds per meter
    pace_seconds_per_meter = total_time_in_seconds / distance

    # Return the pace
    return pace_seconds_per_meter


def calculate_pace_from_duration(
    distance: float,
    duration_seconds: float,
) -> float:
    """Compute average pace (seconds per meter) from an active duration.

    Mirrors the FIT importer semantics (pace = timer time / distance) so
    GPX/TCX imports exclude recording pauses from pace (issue #571).

    Args:
        distance: Total distance in meters.
        duration_seconds: Active (timer) time in seconds.

    Returns:
        Pace in s/m, or 0 when ``distance`` is 0 or the duration is not
        positive.
    """
    if distance == 0 or duration_seconds <= 0:
        return 0

    return duration_seconds / distance


def calculate_avg_and_max(data: list[dict], stream_type: str, exclude_zeros: bool = False) -> tuple[float, float]:
    """Compute the mean and max of ``stream_type`` across waypoints.

    Zero values are always excluded when ``stream_type`` is ``"hr"`` because
    zero is not a physiologically valid heart rate — it is a sentinel emitted
    by sensors when they lose signal. Callers may also set ``exclude_zeros``
    explicitly for other stream types.

    Args:
        data: List of waypoint dicts.
        stream_type: Key to read from each waypoint.
        exclude_zeros: When ``True``, values equal to zero are excluded.
            Automatically ``True`` when ``stream_type`` is ``"hr"``.

    Returns:
        Tuple of (avg, max), or (0, 0) when no values are present.
    """
    try:
        # Get the values from the data
        values = [float(waypoint[stream_type]) for waypoint in data if waypoint.get(stream_type) is not None]
    except (ValueError, KeyError, TypeError):
        # If there are no valid values, return 0
        return 0, 0

    if exclude_zeros or stream_type == "hr":
        values = [v for v in values if v != 0]

    if not values:
        return 0, 0

    # Calculate the average and max values
    avg_value = mean(values)
    max_value = max(values)

    return avg_value, max_value


def calculate_robust_max(values: list[float], window: int = 5) -> float:
    """Return the maximum of the sliding-window medians of ``values``.

    A single GPS glitch never becomes the maximum because every candidate is the
    median of ``window`` consecutive samples. Only full windows are considered;
    the algorithm mirrors the mobile app so both report the same value.

    Args:
        values: Samples in chronological order.
        window: Number of consecutive samples per median.

    Returns:
        The robust maximum, the plain maximum when fewer than ``window``
        samples exist, or 0 when ``values`` is empty.
    """
    if not values:
        return 0
    if len(values) < window:
        return max(values)
    return max(statistics.median(values[i : i + window]) for i in range(len(values) - window + 1))


def calculate_np(data: list[dict]) -> float:
    """Compute Normalized Power (NP) from power waypoints.

    Args:
        data: List of waypoint dicts with a ``power`` key.

    Returns:
        Normalized Power in watts, or 0 when no values are present.
    """
    try:
        # Get the power values from the data
        values = [float(waypoint["power"]) for waypoint in data if waypoint["power"] is not None]
    except (ValueError, KeyError, TypeError):
        # If there are no valid values, return 0
        return 0

    if not values:
        return 0

    # Calculate the fourth power of each power value
    fourth_powers = [p**4 for p in values]

    # Calculate the average of the fourth powers
    avg_fourth_power = sum(fourth_powers) / len(fourth_powers)

    # Take the fourth root of the average of the fourth powers to get Normalized Power
    normalized_power = avg_fourth_power ** (1 / 4)

    return normalized_power


# ── Calorie & Heart Rate Zone Verification Logic ────────────────────────────


@dataclass(frozen=True)
class CalorieResolution:
    """The outcome of verifying and resolving an activity's calories."""

    calories: int
    status: str  # "trusted", "accepted", "recalculated", "generated"
    raw_calories: int | None
    estimated_calories: int


TRUSTED_MANUFACTURERS: frozenset[str] = frozenset(
    {
        "garmin",
        "polar",
        "suunto",
        "coros",
        "wahoo",
        "apple",
        "hammerhead",
        "bryton",
        "sigma",
        "stages",
        "srm",
        "favero",
        "quarq",
        "4iiii",
    }
)

_WALK_ACTIVITY_TYPES: frozenset[int] = frozenset({11, 12, 31})  # Walk, Hike, Indoor walking
_RUN_ACTIVITY_TYPES: frozenset[int] = frozenset({1, 2, 3, 34, 40})  # Run, Trail run, Virtual run, Track run, Treadmill
_RIDE_ACTIVITY_TYPES: frozenset[int] = frozenset({4, 5, 6, 7, 27, 28, 29, 35, 36})  # Rides

_DEFAULT_SPORT_MET: dict[int, float] = {
    1: 9.8,
    2: 10.5,
    3: 9.8,
    4: 7.5,
    5: 8.0,
    6: 8.5,
    7: 7.0,
    8: 8.0,
    9: 9.0,
    10: 6.0,
    11: 3.8,
    12: 5.3,
    13: 7.0,
    14: 3.0,
    15: 6.0,
    16: 9.0,
    17: 5.5,
    19: 5.0,
    20: 8.0,
    21: 7.3,
    28: 6.8,
    31: 3.5,
    34: 9.8,
    40: 9.0,
    41: 6.5,
    42: 5.0,
    46: 8.5,
}


def calculate_mifflin_bmr(
    weight_kg: float,
    height_cm: float,
    age_years: int,
    is_female: bool = False,
) -> float:
    """Calculate Basal Metabolic Rate (BMR in kcal/day) using Mifflin-St Jeor.

    Clamps age to [15, 85], weight to [30, 250], and height to [100, 240].
    """
    w = max(30.0, min(250.0, float(weight_kg)))
    h = max(100.0, min(240.0, float(height_cm)))
    a = max(15, min(85, int(age_years)))
    if is_female:
        return 10.0 * w + 6.25 * h - 5.0 * a - 161.0
    return 10.0 * w + 6.25 * h - 5.0 * a + 5.0


def estimate_gross_calories(
    activity_type: int | None,
    distance_m: float,
    moving_seconds: float,
    elevation_gain_m: float = 0.0,
    *,
    weight_kg: float = 75.0,
    age_years: int = 30,
    height_cm: float = 175.0,
    gender: str | None = None,
    avg_hr: float | None = None,
    avg_power: float | None = None,
) -> float:
    """Calculate gross reference calories (kcal) for an activity.

    Gross includes active energy expenditure plus the basal metabolic rate (BMR)
    during moving time, following the Google Fit reference approach.
    """
    if moving_seconds <= 0:
        return 0.0

    moving_min = moving_seconds / 60.0
    w = max(30.0, min(250.0, float(weight_kg if weight_kg is not None and weight_kg > 0 else 75.0)))
    h = max(100.0, min(240.0, float(height_cm if height_cm is not None and height_cm > 0 else 175.0)))
    a = max(15, min(85, int(age_years if age_years is not None and age_years > 0 else 30)))
    is_female = bool(gender and gender.strip().lower() in ("female", "f", "woman", "nő"))

    bmr_daily = calculate_mifflin_bmr(w, h, a, is_female=is_female)
    bmr_per_min = bmr_daily / 1440.0

    # Max HR from Tanaka formula: 208 - 0.7 * age
    max_hr = round(208.0 - 0.7 * a)

    # 1. Walking / Hiking (ACSM gross formula when distance is meaningful;
    #    GPS-less / indoor walks with distance < 50m fall through to HR/MET below)
    if activity_type in _WALK_ACTIVITY_TYPES and distance_m >= 50.0:
        v_m_min = (distance_m / moving_min) if moving_min > 0 else 0.0
        grade = (elevation_gain_m / distance_m) if distance_m > 0 else 0.0
        grade = max(0.0, grade)
        vo2_gross = 0.1 * v_m_min + 1.8 * v_m_min * grade + 3.5
        kcal_base = (vo2_gross * w / 200.0) * moving_min

        # Optional gentle HR intensity multiplier (1.00 - 1.20) if avg_hr is recorded
        if avg_hr is not None and avg_hr > 60.0 and max_hr > 60.0:
            hrr = (avg_hr - 60.0) / (max_hr - 60.0)
            hr_mult = min(1.20, max(1.0, 1.0 + (hrr - 0.25) * 0.8))
            kcal_base *= hr_mult
        return max(0.0, kcal_base)

    # 2. Running / Trail Running (ACSM gross formula when distance is meaningful;
    #    GPS-less / treadmill runs with distance < 50m fall through to HR/MET below)
    if activity_type in _RUN_ACTIVITY_TYPES and distance_m >= 50.0:
        v_m_min = (distance_m / moving_min) if moving_min > 0 else 0.0
        grade = (elevation_gain_m / distance_m) if distance_m > 0 else 0.0
        grade = max(0.0, grade)
        vo2_gross = 0.2 * v_m_min + 0.9 * v_m_min * grade + 3.5
        kcal_base = (vo2_gross * w / 200.0) * moving_min
        if avg_hr is not None and avg_hr > 60.0 and max_hr > 60.0:
            hrr = (avg_hr - 60.0) / (max_hr - 60.0)
            hr_mult = min(1.20, max(1.0, 1.0 + (hrr - 0.50) * 0.5))
            kcal_base *= hr_mult
        return max(0.0, kcal_base)

    # 3. Cycling
    if activity_type in _RIDE_ACTIVITY_TYPES:
        if avg_power is not None and avg_power > 0:
            # 1 kJ of mechanical work ≈ 1 kcal muscular energy expenditure + BMR during moving time
            return max(0.0, (avg_power * moving_seconds / 1000.0) + bmr_per_min * moving_min)
        # Without power meter: speed- and grade-based MET
        speed_kmh = (distance_m / moving_seconds) * 3.6 if moving_seconds > 0 else 0.0
        if speed_kmh < 15.0:
            met = 4.0
        elif speed_kmh < 19.0:
            met = 6.0
        elif speed_kmh < 22.0:
            met = 8.0
        elif speed_kmh < 26.0:
            met = 10.0
        else:
            met = 12.0
        if distance_m > 0 and elevation_gain_m > 0:
            grade = elevation_gain_m / distance_m
            if grade > 0.01:
                met += min(4.0, grade * 50.0)
        vo2_gross = met * 3.5
        return max(0.0, (vo2_gross * w / 200.0) * moving_min)

    # 4. Other sports / general
    default_met = _DEFAULT_SPORT_MET.get(activity_type or 10, 5.0)
    if avg_hr is not None and avg_hr > 60.0 and max_hr > 60.0:
        hrr = max(0.0, min(1.0, (avg_hr - 60.0) / (max_hr - 60.0)))
        met = max(1.5, min(15.0, 1.0 + hrr * (default_met - 1.0) * 1.5))
    else:
        met = default_met
    vo2_gross = met * 3.5
    return max(0.0, (vo2_gross * w / 200.0) * moving_min)


def verify_and_resolve_calories(
    file_kcal: float | int | None,
    *,
    activity_type: int | None,
    distance_m: float,
    moving_seconds: float,
    elevation_gain_m: float = 0.0,
    weight_kg: float = 75.0,
    age_years: int = 30,
    height_cm: float = 175.0,
    gender: str | None = None,
    avg_hr: float | None = None,
    avg_power: float | None = None,
    tracker_manufacturer: str | None = None,
    has_power_sensor: bool = False,
) -> CalorieResolution:
    """Apply the Strivara 3-category verification and repair hierarchy to activity calories.

    Category 1: Trusted sports devices (Garmin, Polar, Suunto, Apple, etc.) or power meters.
                Accepted unconditionally unless <= 0 or > 2500 kcal/h.
    Category 2: Missing calories (None or <= 0).
                Automatically generated from athlete profile & activity metrics.
    Category 3: To be checked (phone GPX, Strivara app, unknown devices).
                Checked against plausibility tolerance gate (0.50x - 1.75x with +-120 kcal buffer
                for foot sports, 0.40x - 2.00x for cycling). Recalculated if out of tolerance.
    """
    est_kcal = estimate_gross_calories(
        activity_type=activity_type,
        distance_m=distance_m,
        moving_seconds=moving_seconds,
        elevation_gain_m=elevation_gain_m,
        weight_kg=weight_kg,
        age_years=age_years,
        height_cm=height_cm,
        gender=gender,
        avg_hr=avg_hr,
        avg_power=avg_power,
    )
    est_int = round(est_kcal)
    raw_int = round(file_kcal) if (file_kcal is not None and isfinite(file_kcal)) else None

    manuf = (tracker_manufacturer or "").lower()
    is_trusted_manuf = any(trusted in manuf for trusted in TRUSTED_MANUFACTURERS)
    has_power = has_power_sensor or (avg_power is not None and avg_power > 0)

    # Category 1: Trusted device or power meter
    if (is_trusted_manuf or has_power) and (raw_int is not None and raw_int > 0):
        moving_hours = max(1.0 / 60.0, moving_seconds / 3600.0)
        burn_rate = raw_int / moving_hours
        if burn_rate <= 2500.0:
            return CalorieResolution(
                calories=raw_int,
                status="trusted",
                raw_calories=raw_int,
                estimated_calories=est_int,
            )

    # Category 2: Missing or non-positive calories
    if raw_int is None or raw_int <= 0:
        return CalorieResolution(
            calories=max(0, est_int),
            status="generated",
            raw_calories=raw_int,
            estimated_calories=max(0, est_int),
        )

    # Safety guard: If the server cannot compute a positive calorie estimate (est_int <= 0),
    # NEVER overwrite incoming positive calories with 0! Accept the incoming file calories.
    if est_int <= 0:
        return CalorieResolution(
            calories=raw_int,
            status="accepted",
            raw_calories=raw_int,
            estimated_calories=0,
        )

    # Category 3: To be checked
    # If no GPS distance (indoor/manual, including treadmill / indoor walking / virtual run),
    # accept the device's measured calories instead of overriding from zero-distance speed,
    # unless the implied burn rate exceeds the 2500 kcal/h plausibility ceiling.
    if distance_m < 50.0 and moving_seconds > 0:
        moving_hours = max(1.0 / 60.0, moving_seconds / 3600.0)
        if (raw_int / moving_hours) <= 2500.0:
            return CalorieResolution(
                calories=raw_int,
                status="accepted",
                raw_calories=raw_int,
                estimated_calories=est_int,
            )

    if activity_type in _RIDE_ACTIVITY_TYPES:
        lower_bound = max(0.0, 0.40 * est_kcal)
        upper_bound = 2.00 * est_kcal
    else:
        lower_bound = max(0.0, min(0.65 * est_kcal, est_kcal - 70.0))
        upper_bound = max(1.75 * est_kcal, est_kcal + 70.0)

    if lower_bound <= raw_int <= upper_bound:
        return CalorieResolution(
            calories=raw_int,
            status="accepted",
            raw_calories=raw_int,
            estimated_calories=est_int,
        )

    return CalorieResolution(
        calories=est_int,
        status="recalculated",
        raw_calories=raw_int,
        estimated_calories=est_int,
    )


def double_running_cadence(cadence: float | None, fractional: float | None = 0.0) -> int | None:
    """Convert a single-leg running cadence (rpm) to steps per minute.

    Args:
        cadence: Single-leg cadence, or ``None``.
        fractional: FIT ``fractional_cadence`` folded in before doubling.

    Returns:
        ``round((cadence + fractional) * 2)``, or ``None`` when ``cadence`` is ``None``.
    """
    if cadence is None:
        return None
    return round((float(cadence) + float(fractional or 0.0)) * 2)


def double_cadence_waypoints(waypoints: list[dict]) -> list[dict]:
    """Return cadence waypoints with every ``cad`` converted from rpm to spm.

    Args:
        waypoints: Cadence waypoints.

    Returns:
        New waypoint dicts with ``cad`` doubled. Missing ``cad`` is kept.
    """
    return [
        {**wp, "cad": double_running_cadence(wp.get("cad"))} if wp.get("cad") is not None else wp for wp in waypoints
    ]
