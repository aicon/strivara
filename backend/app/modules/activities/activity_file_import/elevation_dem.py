"""Replace a wandering GPS altitude with a DEM sample when a tile is installed.

Tiles are 1° SRTM ``.hgt`` files in ``DEM_TILE_DIR``. The container entrypoint
fills that directory from the configured region pack and skips files that are
already there. A coordinate with no tile keeps the recorded altitude. A quiet
barometric series is not a wander and is not replaced as a whole. A jump of
several metres across a few metres of ground is corrected: the DEM cell is
used only when it stays near the previous sample, otherwise that sample is held.
"""

import math
import os
import sys
from array import array
from pathlib import Path

import modules.activities.computation as activities_computation

_TILES: dict[Path, tuple[int, array]] = {}

# A street does not rise 8 m inside 20 m. That step is a glitch, not terrain.
_SHORT_JUMP_M = 8.0
_SHORT_JUMP_DISTANCE_M = 20.0
# A tile far from the barometer would drag the rest of the street onto the DEM.
_DEM_AGREEMENT_M = 15.0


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
    """Nearest-cell elevation in metres, or None when the square is not installed."""
    loaded = _load_tile(folder, _tile_name(latitude, longitude))
    if loaded is None:
        return None
    size, grid = loaded
    lat_base = math.floor(latitude)
    lon_base = math.floor(longitude)
    row = min(size - 1, max(0, round((lat_base + 1 - latitude) * (size - 1))))
    column = min(size - 1, max(0, round((longitude - lon_base) * (size - 1))))
    elevation = grid[row * size + column]
    if elevation <= -32768:
        return None
    return float(elevation)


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


def prefer_dem_for_wander(waypoints: list[dict]) -> list[dict]:
    """Use DEM heights for a flat GPS sawtooth, and drop temporary coordinates.

    Coordinates may ride on the elevation dicts only until this function runs.
    They are removed either way, so the stored stream stays time and elevation.
    When the series is not wandering, recorded elevations are kept except for
    a short steep jump, which is replaced from the tile or held flat.

    Args:
        waypoints: Elevation dicts. ``lat`` and ``lon`` are optional.

    Returns:
        New dicts without ``lat`` and ``lon``.
    """
    stripped = _strip(waypoints)
    try:
        values = [float(waypoint["ele"]) for waypoint in waypoints]
    except (TypeError, ValueError, KeyError):
        return stripped
    if not activities_computation.elevation_is_gps_wander(values):
        return _correct_short_jumps(waypoints)
    folder = _tile_dir()
    if folder is None:
        return stripped
    sampled: list[float] = []
    hits = 0
    for waypoint in waypoints:
        latitude = waypoint.get("lat")
        longitude = waypoint.get("lon")
        elevation = None
        if isinstance(latitude, int | float) and isinstance(longitude, int | float):
            elevation = _sample(folder, float(latitude), float(longitude))
        if elevation is None:
            sampled.append(float(waypoint["ele"]))
        else:
            sampled.append(elevation)
            hits += 1
    if hits < len(waypoints) * 0.8:
        return stripped
    return [waypoint | {"ele": elevation} for waypoint, elevation in zip(stripped, sampled, strict=True)]
