"""Replace GPS altitude with DEM samples when a tile is installed.

Tiles are 1° ``.hgt`` files in ``DEM_TILE_DIR``. The container entrypoint fills
that directory from the configured region pack and skips files that are already
there, so a corrected ``.hgt`` pack can be dropped in without a code change. A
coordinate with no tile keeps the recorded altitude. The original FIT or GPX
file is never rewritten; only the stored elevation stream changes.

Phone GPX altitude is replaced from anchors about 15 m apart, including the
last point. The points between anchors follow ground distance, not time, and a
distance blur then flattens a shore bump that is only one DEM cell wide. A
clean barometric FIT series is left as recorded. When no tile covers the
track, a jump of several metres inside a few metres of ground is still held
flat.
"""

import math
import os
import sys
from array import array
from datetime import UTC, datetime
from pathlib import Path

import modules.activities.computation as activities_computation

_TILES: dict[Path, tuple[int, array]] = {}

# A street does not rise 8 m inside 20 m. That step is a glitch, not terrain.
_SHORT_JUMP_M = 8.0
_SHORT_JUMP_DISTANCE_M = 20.0
# A tile far from the barometer would drag the rest of the street onto the DEM.
_DEM_AGREEMENT_M = 15.0
# Sample the terrain only after the track has moved this far. Closer GPS fixes
# are a straight line between those anchors. The last point is always sampled.
_ANCHOR_SPACING_M = 15.0
# One anchor that leaps off the line and straight back is a bridge or a tree,
# not a hill. 0.40 is a 40% grade on both sides of that single anchor.
_ANCHOR_SPIKE_GRADE = 0.40
# A fix that covers this much ground in one second is not a position.
_MAX_GROUND_SPEED_M_S = 100.0
# Shore trees and an embankment sit in one DEM cell and read as a bump a few
# metres high and under a hundred metres wide. This distance blur flattens
# that bump and leaves a climb that lasts several hundred metres.
_DEM_SMOOTH_SIGMA_M = 35.0


def _tile_dir() -> Path | None:
    """Return the configured tile folder, or None when it is unset or missing."""
    configured = os.environ.get("DEM_TILE_DIR")
    if not configured:
        return None
    folder = Path(configured)
    if not folder.is_dir():
        return None
    return folder


def _tile_name(latitude: float, longitude: float) -> str:
    """SRTM file name for the 1° square that contains the coordinate."""
    lat_base = math.floor(latitude)
    lon_base = math.floor(longitude)
    north = "N" if lat_base >= 0 else "S"
    east = "E" if lon_base >= 0 else "W"
    return f"{north}{abs(lat_base):02d}{east}{abs(lon_base):03d}.hgt"


def _load_tile(folder: Path, name: str) -> tuple[int, array] | None:
    """Load one square into a signed big-endian sample array.

    Args:
        folder: Directory that holds the tiles.
        name: File name such as ``N46E017.hgt``.

    Returns:
        The grid size and samples, or None when the file is missing or not a
        square grid.
    """
    path = folder / name
    if not path.is_file():
        for candidate in folder.rglob(name):
            path = candidate
            break
        else:
            return None
    cached = _TILES.get(path)
    if cached is not None:
        return cached
    raw = path.read_bytes()
    samples = len(raw) // 2
    size = math.isqrt(samples)
    if size < 2 or size * size != samples:
        return None
    grid = array("h")
    grid.frombytes(raw)
    if grid.itemsize != 2:
        return None
    if sys.byteorder == "little":
        grid.byteswap()
    loaded = (size, grid)
    _TILES[path] = loaded
    return loaded


def _sample(folder: Path, latitude: float, longitude: float) -> float | None:
    """Bilinear elevation in metres, or None when the square is not installed.

    The four surrounding posts are weighted by how far the coordinate sits
    between them. A void post (``-32768``) makes the sample unusable.
    """
    loaded = _load_tile(folder, _tile_name(latitude, longitude))
    if loaded is None:
        return None
    size, grid = loaded
    lat_base = math.floor(latitude)
    lon_base = math.floor(longitude)
    span = size - 1
    row_f = min(span, max(0.0, (lat_base + 1 - latitude) * span))
    column_f = min(span, max(0.0, (longitude - lon_base) * span))
    row0 = math.floor(row_f)
    column0 = math.floor(column_f)
    row1 = min(span, row0 + 1)
    column1 = min(span, column0 + 1)
    row_weight = row_f - row0
    column_weight = column_f - column0

    def cell(row: int, column: int) -> float | None:
        elevation = grid[row * size + column]
        if elevation <= -32768:
            return None
        return float(elevation)

    northwest = cell(row0, column0)
    northeast = cell(row0, column1)
    southwest = cell(row1, column0)
    southeast = cell(row1, column1)
    if None in {northwest, northeast, southwest, southeast}:
        return None
    return (
        (1.0 - row_weight) * (1.0 - column_weight) * northwest
        + (1.0 - row_weight) * column_weight * northeast
        + row_weight * (1.0 - column_weight) * southwest
        + row_weight * column_weight * southeast
    )


def _anchor_indexes(distances: list[float], spacing: float) -> list[int]:
    """Indexes at least ``spacing`` metres of ground beyond the previous one.

    The first distance is always an anchor, and so is the last, even when the
    finish is closer than ``spacing``. ``distances`` must be cumulative and
    non-decreasing.
    """
    if not distances:
        return []
    chosen = [0]
    last = distances[0]
    for index, distance in enumerate(distances[1:], start=1):
        if distance - last >= spacing:
            chosen.append(index)
            last = distance
    if chosen[-1] != len(distances) - 1:
        chosen.append(len(distances) - 1)
    return chosen


def _cut_anchor_spikes(
    distances: list[float],
    anchor_indexes: list[int],
    anchor_elevations: list[float],
) -> list[float]:
    """Replace one anchor that spikes up or down and returns on the next.

    A sustained grade is kept. Only a single anchor steeper than
    ``_ANCHOR_SPIKE_GRADE`` on both sides is pulled back onto the line between
    its neighbours.
    """
    cleaned = list(anchor_elevations)
    if len(anchor_indexes) < 3:
        return cleaned
    for index in range(1, len(anchor_indexes) - 1):
        before = distances[anchor_indexes[index]] - distances[anchor_indexes[index - 1]]
        after = distances[anchor_indexes[index + 1]] - distances[anchor_indexes[index]]
        if before <= 0 or after <= 0:
            continue
        rise = cleaned[index] - cleaned[index - 1]
        fall = cleaned[index] - cleaned[index + 1]
        spiked = (rise > _ANCHOR_SPIKE_GRADE * before and fall > _ANCHOR_SPIKE_GRADE * after) or (
            rise < -_ANCHOR_SPIKE_GRADE * before and fall < -_ANCHOR_SPIKE_GRADE * after
        )
        if not spiked:
            continue
        span = before + after
        weight = before / span
        cleaned[index] = cleaned[index - 1] + weight * (cleaned[index + 1] - cleaned[index - 1])
    return cleaned


def _interpolate_elevations(
    distances: list[float],
    anchor_indexes: list[int],
    anchor_elevations: list[float],
) -> list[float]:
    """Straight elevation between anchors, held flat outside them.

    ``anchor_indexes`` refer into ``distances``. Both sequences are in order.
    """
    if not anchor_indexes or len(anchor_indexes) != len(anchor_elevations):
        raise ValueError("anchor indexes and elevations must be a non-empty pair")
    anchors = list(zip(anchor_indexes, anchor_elevations, strict=True))
    filled: list[float] = []
    for distance in distances:
        if distance <= distances[anchors[0][0]]:
            filled.append(anchors[0][1])
            continue
        if distance >= distances[anchors[-1][0]]:
            filled.append(anchors[-1][1])
            continue
        previous = anchors[0]
        following = anchors[-1]
        for anchor in anchors:
            if distances[anchor[0]] <= distance:
                previous = anchor
                continue
            following = anchor
            break
        span = distances[following[0]] - distances[previous[0]]
        if span <= 0:
            filled.append(previous[1])
            continue
        weight = (distance - distances[previous[0]]) / span
        filled.append(previous[1] + weight * (following[1] - previous[1]))
    return filled


def _gaussian_smooth(distances: list[float], elevations: list[float], sigma: float) -> list[float]:
    """Blur elevation by metres travelled, not by sample count or time.

    Weight falls off with ground distance. Samples further than three standard
    deviations do not contribute. A stop, where distance does not advance,
    does not stretch the blur.
    """
    if sigma <= 0 or len(elevations) < 2:
        return list(elevations)
    radius = 3.0 * sigma
    smoothed: list[float] = []
    start = 0
    for index, distance in enumerate(distances):
        while distances[start] < distance - radius:
            start += 1
        end = index
        last = len(distances) - 1
        while end < last and distances[end + 1] <= distance + radius:
            end += 1
        weight_sum = 0.0
        value_sum = 0.0
        for cursor in range(start, end + 1):
            delta = (distances[cursor] - distance) / sigma
            weight = math.exp(-0.5 * delta * delta)
            weight_sum += weight
            value_sum += weight * elevations[cursor]
        smoothed.append(value_sum / weight_sum if weight_sum else elevations[index])
    return smoothed


def _distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in metres."""
    radius = 6_371_000.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lon = math.radians(lon2 - lon1)
    chord = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lon / 2) ** 2
    return 2 * radius * math.asin(min(1.0, math.sqrt(chord)))


def _strip(waypoints: list[dict]) -> list[dict]:
    """Drop the temporary coordinates so the stored stream is time and elevation."""
    return [{key: value for key, value in waypoint.items() if key not in {"lat", "lon"}} for waypoint in waypoints]


def _correct_short_jumps(waypoints: list[dict]) -> list[dict]:
    """Replace a multi-metre jump that happens inside a few metres of ground.

    A quiet barometric street stays as recorded. Only the samples that leap
    ``_SHORT_JUMP_M`` within ``_SHORT_JUMP_DISTANCE_M`` change. A tile sample
    is used when it is within ``_DEM_AGREEMENT_M`` of the previous sample;
    otherwise the previous elevation is held. Holding, rather than a distant
    tile, keeps the following samples from being pulled onto the DEM.

    Args:
        waypoints: Elevation dicts that may still carry ``lat`` and ``lon``.

    Returns:
        New dicts without ``lat`` and ``lon``.
    """
    folder = _tile_dir()
    corrected = [dict(waypoint) for waypoint in waypoints]
    for index in range(1, len(corrected)):
        current = corrected[index]
        previous = corrected[index - 1]
        try:
            current_ele = float(current["ele"])
            previous_ele = float(previous["ele"])
        except (TypeError, ValueError, KeyError):
            continue
        lat1, lon1 = previous.get("lat"), previous.get("lon")
        lat2, lon2 = current.get("lat"), current.get("lon")
        if not all(isinstance(value, int | float) for value in (lat1, lon1, lat2, lon2)):
            continue
        if _distance_m(float(lat1), float(lon1), float(lat2), float(lon2)) > _SHORT_JUMP_DISTANCE_M:
            continue
        if abs(current_ele - previous_ele) < _SHORT_JUMP_M:
            continue
        replacement = None
        if folder is not None:
            replacement = _sample(folder, float(lat2), float(lon2))
        if replacement is None or abs(replacement - previous_ele) > _DEM_AGREEMENT_M:
            current["ele"] = previous_ele
        else:
            current["ele"] = replacement
    return _strip(corrected)


def _waypoint_time(value: object) -> datetime | None:
    """Parse a waypoint time, or None when it is not an instant."""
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


def _select_coordinates(
    waypoints: list[dict],
) -> tuple[list[tuple[int, float, float, float]], set[int]]:
    """Cumulative ground track, without fixes that jump faster than a vehicle.

    Returns:
        The kept coordinates as ``(waypoint index, lat, lon, cumulative metres)``
        and the waypoint indexes that were dropped as impossible jumps.
    """
    located: list[tuple[int, float, float, float]] = []
    skipped: set[int] = set()
    cumulative = 0.0
    previous: tuple[float, float, datetime | None] | None = None
    for index, waypoint in enumerate(waypoints):
        latitude = waypoint.get("lat")
        longitude = waypoint.get("lon")
        if not isinstance(latitude, int | float) or not isinstance(longitude, int | float):
            continue
        lat = float(latitude)
        lon = float(longitude)
        instant = _waypoint_time(waypoint.get("time"))
        if previous is not None:
            step = _distance_m(previous[0], previous[1], lat, lon)
            elapsed = None if instant is None or previous[2] is None else (instant - previous[2]).total_seconds()
            if elapsed is not None and elapsed > 0 and step / elapsed > _MAX_GROUND_SPEED_M_S:
                skipped.add(index)
                continue
            cumulative += step
        located.append((index, lat, lon, cumulative))
        previous = (lat, lon, instant)
    return located, skipped


def _series_is_gps_altitude(waypoints: list[dict]) -> bool:
    """Whether the recorded heights look like GPS noise rather than a barometer."""
    try:
        values = [float(waypoint["ele"]) for waypoint in waypoints]
    except (TypeError, ValueError, KeyError):
        return False
    if activities_computation.elevation_is_gps_wander(values):
        return True
    return activities_computation.detect_elevation_noise(waypoints).is_noisy


def _resample_from_dem(waypoints: list[dict]) -> list[dict] | None:
    """Replace heights from anchors when a tile covers the track.

    Returns None when there is no tile directory, no coordinate, or fewer than
    80% of the anchors have a sample. The caller then keeps the recorded series.
    """
    folder = _tile_dir()
    if folder is None:
        return None
    located, skipped = _select_coordinates(waypoints)
    if not located:
        return None
    distances = [item[3] for item in located]
    positions = _anchor_indexes(distances, _ANCHOR_SPACING_M)
    sampled_anchors: list[tuple[int, float]] = []
    for position in positions:
        _, latitude, longitude, _ = located[position]
        elevation = _sample(folder, latitude, longitude)
        if elevation is None:
            continue
        sampled_anchors.append((position, elevation))
    if not sampled_anchors or len(sampled_anchors) < len(positions) * 0.8:
        return None
    anchor_elevations = _cut_anchor_spikes(
        distances,
        [position for position, _elevation in sampled_anchors],
        [elevation for _position, elevation in sampled_anchors],
    )
    filled = _gaussian_smooth(
        distances,
        _interpolate_elevations(
            distances,
            [position for position, _elevation in sampled_anchors],
            anchor_elevations,
        ),
        _DEM_SMOOTH_SIGMA_M,
    )
    by_index = {located[offset][0]: elevation for offset, elevation in enumerate(filled)}
    held: float | None = None
    for index in range(len(waypoints)):
        if index in by_index:
            held = by_index[index]
        elif held is not None and index in skipped:
            by_index[index] = held
    if skipped:
        held = None
        for index in range(len(waypoints) - 1, -1, -1):
            if index in by_index:
                held = by_index[index]
            elif held is not None and index in skipped:
                by_index[index] = held
    stripped = _strip(waypoints)
    return [
        waypoint | {"ele": by_index[index]} if index in by_index else waypoint
        for index, waypoint in enumerate(stripped)
    ]


def prefer_dem_for_wander(
    waypoints: list[dict],
    *,
    recorded_is_barometric: bool = False,
) -> list[dict]:
    """Use DEM heights for GPS altitude, and drop temporary coordinates.

    Coordinates may ride on the elevation dicts only until this function runs.
    They are removed either way, so the stored stream stays time and elevation.
    The source file is left untouched. With a tile, GPS altitude comes from
    anchors about 15 m apart plus the finish. A barometric series is kept
    unless it still looks like GPS noise. Without a tile, the recorded series
    stays, except a short steep jump, which is held flat.

    Args:
        waypoints: Elevation dicts. ``lat`` and ``lon`` are optional.
        recorded_is_barometric: True for a FIT altitude that came from a
            barometer. Phone GPX stays false and is replaced when a tile exists.

    Returns:
        New dicts without ``lat`` and ``lon``.
    """
    if recorded_is_barometric and not _series_is_gps_altitude(waypoints):
        return _correct_short_jumps(waypoints)
    resampled = _resample_from_dem(waypoints)
    if resampled is not None:
        return resampled
    return _correct_short_jumps(waypoints)
