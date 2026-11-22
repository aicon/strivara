"""Replace recorded altitude with DEM samples when a tile is installed.

Tiles are 1° ``.hgt`` files in ``DEM_TILE_DIR``. The container entrypoint fills
that directory from the configured region pack and skips files that are already
there, so a corrected pack can be dropped in without a code change. A coordinate
with no tile keeps the recorded altitude.

The recorded height is not smoothed. Anchors about 15 m apart are sampled with
bilinear interpolation, and the points between them are a straight line. That
stops a wandering GPS fix from walking across neighbouring DEM cells. When no
tile covers the track, a jump of several metres inside a few metres of ground
is still held flat.
"""

import math
import os
import sys
from array import array
from pathlib import Path

_TILES: dict[Path, tuple[int, array]] = {}

# A street does not rise 8 m inside 20 m. That step is a glitch, not terrain.
_SHORT_JUMP_M = 8.0
_SHORT_JUMP_DISTANCE_M = 20.0
# A tile far from the barometer would drag the rest of the street onto the DEM.
_DEM_AGREEMENT_M = 15.0
# Sample the terrain only after the track has moved this far. Closer GPS fixes
# are a straight line between those anchors.
_ANCHOR_SPACING_M = 15.0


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

    The first distance is always an anchor. ``distances`` must be cumulative
    and non-decreasing.
    """
    if not distances:
        return []
    chosen = [0]
    last = distances[0]
    for index, distance in enumerate(distances[1:], start=1):
        if distance - last >= spacing:
            chosen.append(index)
            last = distance
    return chosen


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


def _resample_from_dem(waypoints: list[dict]) -> list[dict] | None:
    """Replace heights from anchors when a tile covers the track.

    Returns None when there is no tile directory, no coordinate, or fewer than
    80% of the anchors have a sample. The caller then keeps the recorded series.
    """
    folder = _tile_dir()
    if folder is None:
        return None
    located: list[tuple[int, float, float, float]] = []
    cumulative = 0.0
    previous: tuple[float, float] | None = None
    for index, waypoint in enumerate(waypoints):
        latitude = waypoint.get("lat")
        longitude = waypoint.get("lon")
        if not isinstance(latitude, int | float) or not isinstance(longitude, int | float):
            continue
        lat = float(latitude)
        lon = float(longitude)
        if previous is not None:
            cumulative += _distance_m(previous[0], previous[1], lat, lon)
        located.append((index, lat, lon, cumulative))
        previous = (lat, lon)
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
    filled = _interpolate_elevations(
        distances,
        [position for position, _elevation in sampled_anchors],
        [elevation for _position, elevation in sampled_anchors],
    )
    by_index = {located[offset][0]: elevation for offset, elevation in enumerate(filled)}
    stripped = _strip(waypoints)
    return [
        waypoint | {"ele": by_index[index]} if index in by_index else waypoint
        for index, waypoint in enumerate(stripped)
    ]


def prefer_dem_for_wander(waypoints: list[dict]) -> list[dict]:
    """Use DEM heights when a tile is installed, and drop temporary coordinates.

    Coordinates may ride on the elevation dicts only until this function runs.
    They are removed either way, so the stored stream stays time and elevation.
    With a tile, height comes from anchors about 15 m apart. Without one, the
    recorded series stays, except a short steep jump, which is held flat.

    Args:
        waypoints: Elevation dicts. ``lat`` and ``lon`` are optional.

    Returns:
        New dicts without ``lat`` and ``lon``.
    """
    resampled = _resample_from_dem(waypoints)
    if resampled is not None:
        return resampled
    return _correct_short_jumps(waypoints)
