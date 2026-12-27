"""Sport-aware GPS coordinate outlier filter for activity track imports.

Removes GPS fixes that imply a speed the sport cannot reach (cold-start
glitches, multipath spikes, and duplicate/out-of-order timestamps) while
preserving genuine relocations as separate track segments.

Kept as a pure, standalone module so GPX, TCX, and future provider importers
(e.g. Google Health, Fitbit, Polar) can reuse the exact same filtering logic.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from math import isfinite

from geopy.distance import geodesic

import modules.activities.activity.constants as activity_constants

# Sport-specific maximum plausible speeds (m/s), matching Strivara_Mobile's
# ActivityTrackOutlierFilter with headroom above elite performance.
_WALK_MAX_SPEED_MPS: float = 5.0
_HIKE_MAX_SPEED_MPS: float = 6.0
_RUN_MAX_SPEED_MPS: float = 12.5
_WATER_AND_SKATE_MAX_SPEED_MPS: float = 20.0
_BIKE_MAX_SPEED_MPS: float = 28.0
_ALPINE_SNOW_MAX_SPEED_MPS: float = 40.0
_DEFAULT_MAX_SPEED_MPS: float = 90.0

_WALK_TYPE_IDS: frozenset[int] = frozenset(activity_constants.ACTIVITY_TYPES_BY_SPORT["walk"])
_HIKE_TYPE_IDS: frozenset[int] = frozenset(
    activity_constants.ACTIVITY_TYPES_BY_SPORT["hike"] + activity_constants.ACTIVITY_TYPES_BY_SPORT["snowshoeing"]
)
_RUN_TYPE_IDS: frozenset[int] = frozenset(activity_constants.ACTIVITY_TYPES_BY_SPORT["run"])
_BIKE_TYPE_IDS: frozenset[int] = frozenset(activity_constants.ACTIVITY_TYPES_BY_SPORT["bike"])
_ALPINE_SNOW_TYPE_IDS: frozenset[int] = frozenset({15, 17})  # Alpine ski, Snowboard
_WATER_AND_SKATE_TYPE_IDS: frozenset[int] = frozenset(
    activity_constants.ACTIVITY_TYPES_BY_SPORT["swim"]
    + activity_constants.ACTIVITY_TYPES_BY_SPORT["rowing"]
    + activity_constants.ACTIVITY_TYPES_BY_SPORT["windsurf"]
    + activity_constants.ACTIVITY_TYPES_BY_SPORT["stand_up_paddleboarding"]
    + activity_constants.ACTIVITY_TYPES_BY_SPORT["surfing"]
    + activity_constants.ACTIVITY_TYPES_BY_SPORT["kayaking"]
    + activity_constants.ACTIVITY_TYPES_BY_SPORT["sailing"]
    + activity_constants.ACTIVITY_TYPES_BY_SPORT["inline_skating"]
    + (16, 37)  # Nordic ski, Ice skate
)


def max_speed_mps_for_activity_type(activity_type: int | str | None) -> float:
    """Return the maximum plausible ground speed (m/s) for an activity type.

    Args:
        activity_type: Numeric activity type id, provider sport name, or None.

    Returns:
        Speed ceiling in metres per second.
    """
    if activity_type is None:
        return _DEFAULT_MAX_SPEED_MPS

    type_id = (
        activity_type if isinstance(activity_type, int) else activity_constants.define_activity_type(activity_type)
    )

    if type_id in _WALK_TYPE_IDS:
        return _WALK_MAX_SPEED_MPS
    if type_id in _HIKE_TYPE_IDS:
        return _HIKE_MAX_SPEED_MPS
    if type_id in _RUN_TYPE_IDS:
        return _RUN_MAX_SPEED_MPS
    if type_id in _BIKE_TYPE_IDS:
        return _BIKE_MAX_SPEED_MPS
    if type_id in _ALPINE_SNOW_TYPE_IDS:
        return _ALPINE_SNOW_MAX_SPEED_MPS
    if type_id in _WATER_AND_SKATE_TYPE_IDS:
        return _WATER_AND_SKATE_MAX_SPEED_MPS
    return _DEFAULT_MAX_SPEED_MPS


def _time_delta_seconds(earlier: datetime, later: datetime) -> float:
    """Return ``later - earlier`` in seconds, handling mixed naive/aware stamps.

    Args:
        earlier: Baseline timestamp.
        later: Candidate timestamp.

    Returns:
        Signed difference in seconds.
    """
    if (earlier.tzinfo is None) != (later.tzinfo is None):
        earlier = earlier.replace(tzinfo=UTC) if earlier.tzinfo is None else earlier.astimezone(UTC)
        later = later.replace(tzinfo=UTC) if later.tzinfo is None else later.astimezone(UTC)
    return (later - earlier).total_seconds()


def _has_valid_coords(lat: float | None, lon: float | None) -> bool:
    """Return whether latitude and longitude are finite WGS-84 coordinates.

    Args:
        lat: Latitude in decimal degrees.
        lon: Longitude in decimal degrees.

    Returns:
        ``True`` when both coordinates are finite and within valid ranges.
    """
    return (
        lat is not None
        and lon is not None
        and isfinite(lat)
        and isfinite(lon)
        and -90.0 <= lat <= 90.0
        and -180.0 <= lon <= 180.0
    )


def filter_track_points[T](
    points: Sequence[T],
    *,
    get_lat: Callable[[T], float | None],
    get_lon: Callable[[T], float | None],
    get_time: Callable[[T], datetime | None],
    activity_type: int | str | None = None,
    max_speed_mps: float | None = None,
    minimum_interval_seconds: float = 1.0,
    max_consecutive_drops: int = 3,
) -> list[list[T]]:
    """Filter implausible GPS fixes from one track segment.

    Drops points with missing/invalid coordinates or timestamps, drops
    duplicate or backwards timestamps (``dt <= 0``), handles one or more
    corrupt cold-start fixes without discarding a valid trajectory that
    follows, ignores chaotic multipath jump chains, and splits the segment
    only when a consistent relocation persists beyond ``max_consecutive_drops``
    fixes.

    Args:
        points: Ordered track points belonging to a single segment.
        get_lat: Extracts latitude from a point.
        get_lon: Extracts longitude from a point.
        get_time: Extracts timestamp from a point.
        activity_type: Numeric activity type id or sport name used to look up
            the speed ceiling when ``max_speed_mps`` is not supplied.
        max_speed_mps: Explicit speed ceiling in m/s (overrides
            ``activity_type`` when provided).
        minimum_interval_seconds: Lower bound for ``dt`` in speed division so
            sub-second sampling jitter does not inflate speed.
        max_consecutive_drops: Number of consecutive mutually-consistent
            rejected fixes before the next consistent fix starts a new segment.

    Returns:
        List of cleaned sub-segments (each a non-empty list of points). Returns
        an empty list when no valid timed GPS points exist.
    """
    cap = max_speed_mps if max_speed_mps is not None else max_speed_mps_for_activity_type(activity_type)

    # Extract coordinates and timestamps once per valid point.
    valid: list[tuple[T, float, float, datetime]] = []
    for point in points:
        lat = get_lat(point)
        lon = get_lon(point)
        timestamp = get_time(point)
        if timestamp is None or lat is None or lon is None or not _has_valid_coords(lat, lon):
            continue
        valid.append((point, lat, lon, timestamp))

    if not valid:
        return []
    if len(valid) == 1:
        return [[valid[0][0]]]

    def _is_forward_step_valid(
        prev_entry: tuple[T, float, float, datetime],
        next_entry: tuple[T, float, float, datetime],
    ) -> bool:
        seconds = _time_delta_seconds(prev_entry[3], next_entry[3])
        if seconds <= 0:
            return False
        meters = geodesic((prev_entry[1], prev_entry[2]), (next_entry[1], next_entry[2])).meters
        effective_seconds = max(seconds, minimum_interval_seconds)
        return (meters / effective_seconds) <= cap

    # With only two points there is no third point to establish a trajectory
    # and identify which one is the outlier; only drop non-advancing stamps.
    if len(valid) == 2:
        if _time_delta_seconds(valid[0][3], valid[1][3]) <= 0:
            return [[valid[0][0]]]
        return [[valid[0][0], valid[1][0]]]

    start = 0
    if not _is_forward_step_valid(valid[0], valid[1]):
        last_valid_pair_start = -1
        for i in range(len(valid) - 2, 0, -1):
            if _is_forward_step_valid(valid[i], valid[i + 1]):
                last_valid_pair_start = i
                break

        while len(valid) - start >= 3 and not _is_forward_step_valid(valid[start], valid[start + 1]):
            if last_valid_pair_start < start + 1:
                break
            next_is_monotonic = _time_delta_seconds(valid[start][3], valid[start + 1][3]) > 0
            next_step_valid = next_is_monotonic and _is_forward_step_valid(valid[start + 1], valid[start + 2])
            if not next_step_valid:
                lookahead_end = min(start + max_consecutive_drops + 1, len(valid) - 1)
                start_connects_later = any(
                    _is_forward_step_valid(valid[start], valid[k]) for k in range(start + 2, lookahead_end + 1)
                )
                if start_connects_later:
                    break
            start += 1

    filtered: list[list[T]] = []
    kept: list[tuple[T, float, float, datetime]] = [valid[start]]
    rejected_candidates: list[tuple[T, float, float, datetime]] = []

    for candidate in valid[start + 1 :]:
        if _time_delta_seconds(kept[-1][3], candidate[3]) <= 0:
            continue
        if _is_forward_step_valid(kept[-1], candidate):
            kept.append(candidate)
            rejected_candidates.clear()
            continue
        if rejected_candidates and not _is_forward_step_valid(rejected_candidates[-1], candidate):
            rejected_candidates = [candidate]
        elif len(rejected_candidates) >= max_consecutive_drops:
            filtered.append([entry[0] for entry in kept])
            kept = [candidate]
            rejected_candidates = []
        else:
            rejected_candidates.append(candidate)

    filtered.append([entry[0] for entry in kept])
    return filtered
