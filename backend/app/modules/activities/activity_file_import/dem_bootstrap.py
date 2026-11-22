"""Download missing FABDEM tiles into the mounted DEM directory.

The container entrypoint calls :func:`ensure_dem_tiles` once, before the API
listens. Each selected square is fetched from FABDEM V1-2 and stored as a
1-arc-second ``.hgt`` grid. A tile that is already a complete file is left on
the host volume. The default pack is Hungary, which includes the Balaton
square ``N46E017``. Further countries are a comma-separated ``DEM_REGIONS``
list. ``DEM_REGIONS=none`` creates the directory and downloads nothing.
"""

from __future__ import annotations

import logging
import math
import os
import re
import shutil
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

import numpy as np
import tifffile

logger = logging.getLogger("dem_tiles")
if not logger.handlers:
    _handler = logging.StreamHandler(sys.stdout)
    _handler.setFormatter(logging.Formatter("%(levelname)s:     %(message)s"))
    logger.addHandler(_handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False

# South, west, north, east. The square list is every 1° cell the box touches.
REGION_BOXES: dict[str, tuple[float, float, float, float]] = {
    "hungary": (45.74, 16.11, 48.58, 22.90),
    "austria": (46.37, 9.53, 49.02, 17.16),
    "slovakia": (47.73, 16.83, 49.61, 22.57),
    "slovenia": (45.42, 13.38, 46.88, 16.61),
    "croatia": (42.39, 13.49, 46.55, 19.43),
    "czechia": (48.55, 12.09, 51.06, 18.86),
    "switzerland": (45.82, 5.96, 47.81, 10.49),
    "romania": (43.62, 20.26, 48.27, 29.69),
    "serbia": (42.23, 18.81, 46.19, 23.01),
    "germany": (47.27, 5.87, 55.06, 15.04),
    "poland": (49.00, 14.12, 54.84, 24.15),
    "italy": (36.62, 6.63, 47.09, 18.52),
    "france": (41.33, -5.14, 51.09, 9.56),
    "spain": (36.00, -9.30, 43.79, 3.33),
    "ukraine": (44.38, 22.14, 52.38, 40.23),
}

# One name for the countries around Hungary, still a few hundred megabytes.
REGION_GROUPS: dict[str, tuple[str, ...]] = {
    "central-europe": (
        "hungary",
        "austria",
        "slovakia",
        "slovenia",
        "croatia",
        "czechia",
        "switzerland",
    ),
}

_TILE_NAME = re.compile(r"^[NS]\d{2}[EW]\d{3}$")
_HGT_BYTES = 3601 * 3601 * 2
_RASTER_EDGE = 3600
_MAX_TILES = 400
_FABDEM_URL = "https://huggingface.co/buckets/links-ads/fabdem/resolve/tiles/{block}/{name}_FABDEM_V1-2.tif"
_DEFAULT_REGIONS = "hungary"
_DOWNLOAD_TIMEOUT_S = 180


class DEMTileNotPublishedError(Exception):
    """FABDEM does not publish this 1° square."""

    def __init__(self, name: str) -> None:
        """Remember the unpublished tile name."""
        self.name = name
        super().__init__(name)


def tile_names_for_box(south: float, west: float, north: float, east: float) -> list[str]:
    """List the 1° SRTM names touched by a bounding box.

    Args:
        south: Southern edge, decimal degrees.
        west: Western edge, decimal degrees.
        north: Northern edge, decimal degrees.
        east: Eastern edge, decimal degrees.

    Returns:
        Names such as ``N46E017``, without the ``.hgt`` suffix.
    """
    names: list[str] = []
    lat = math.floor(south)
    while lat <= math.floor(north):
        lon = math.floor(west)
        while lon <= math.floor(east):
            names.append(_format_tile(lat, lon))
            lon += 1
        lat += 1
    return names


def _format_tile(lat_base: int, lon_base: int) -> str:
    """Format one square the same way the sampler looks it up."""
    north = "N" if lat_base >= 0 else "S"
    east = "E" if lon_base >= 0 else "W"
    return f"{north}{abs(lat_base):02d}{east}{abs(lon_base):03d}"


def resolve_tile_names(regions: str, extra_tiles: str) -> list[str]:
    """Expand region names and explicit tile names into one unique list.

    Args:
        regions: Comma-separated region names. ``none`` and ``off`` select nothing.
        extra_tiles: Comma-separated ``N46E017`` names. Anything else is ignored.

    Returns:
        Tile names in first-seen order. Empty when the selection is over the
        tile cap, so a typo cannot fill the disk.
    """
    selected = regions.strip().lower()
    if selected in {"", "none", "off"}:
        region_names: list[str] = []
    else:
        region_names = [part.strip().lower() for part in selected.split(",") if part.strip()]

    names: list[str] = []
    seen: set[str] = set()

    def add(name: str) -> None:
        if name not in seen:
            seen.add(name)
            names.append(name)

    for region in region_names:
        group = REGION_GROUPS.get(region)
        boxes = [REGION_BOXES[member] for member in group] if group is not None else []
        box = REGION_BOXES.get(region)
        if box is not None:
            boxes.append(box)
        if not boxes and group is None:
            logger.error("Unknown DEM region '%s'", region)
            continue
        for south, west, north, east in boxes:
            for name in tile_names_for_box(south, west, north, east):
                add(name)

    for raw in extra_tiles.split(","):
        name = raw.strip().upper()
        if not name:
            continue
        if _TILE_NAME.fullmatch(name) is None:
            logger.error("Ignoring DEM tile name '%s'", raw.strip())
            continue
        add(name)

    if len(names) > _MAX_TILES:
        logger.error("DEM selection is %s tiles, over the limit of %s. Nothing downloaded.", len(names), _MAX_TILES)
        return []
    return names


def fabdem_tile_url(name: str) -> str:
    """Return the FABDEM V1-2 GeoTIFF URL for one 1° square.

    Args:
        name: Tile name such as ``N46E017``.

    Returns:
        The HTTPS URL of that square's raster.
    """
    lat, lon = _parse_tile(name)
    lat0 = (lat // 10) * 10
    lon0 = (lon // 10) * 10
    block = f"{_format_tile(lat0, lon0)}-{_format_tile(lat0 + 10, lon0 + 10)}_FABDEM_V1-2"
    return _FABDEM_URL.format(block=block, name=name)


def _complete(path: Path) -> bool:
    """Whether ``path`` is a finished 1-arc-second grid, not a partial download."""
    if not path.is_file():
        return False
    return path.stat().st_size == _HGT_BYTES


def _parse_tile(name: str) -> tuple[int, int]:
    """Return the south-west corner of a tile name."""
    lat = int(name[1:3]) * (1 if name[0] == "N" else -1)
    lon = int(name[4:7]) * (1 if name[3] == "E" else -1)
    return lat, lon


def _offset_tile(name: str, lat_delta: int, lon_delta: int) -> str:
    """Name the square ``lat_delta`` / ``lon_delta`` degrees from ``name``."""
    lat, lon = _parse_tile(name)
    return _format_tile(lat + lat_delta, lon + lon_delta)


def _assemble_hgt(
    body: np.ndarray,
    east: np.ndarray | None,
    south: np.ndarray | None,
    corner: np.ndarray | None,
) -> bytes:
    """Pack one FABDEM square and its shared edges into a big-endian ``.hgt``.

    Args:
        body: The square's 3600x3600 elevations, north-west origin.
        east: The square to the east, or None when that raster is unpublished.
        south: The square to the south, or None when that raster is unpublished.
        corner: The south-east square, or None when that raster is unpublished.

    Returns:
        The 3601x3601 int16 grid, including the shared north and east posts.

    Raises:
        ValueError: A raster is not the FABDEM 3600x3600 grid.
    """
    if body.shape != (_RASTER_EDGE, _RASTER_EDGE):
        raise ValueError(f"FABDEM raster is {body.shape}, expected 3600x3600")
    posts = np.empty((_RASTER_EDGE + 1, _RASTER_EDGE + 1), dtype=np.float32)
    posts[:_RASTER_EDGE, :_RASTER_EDGE] = body
    posts[:_RASTER_EDGE, _RASTER_EDGE] = body[:, -1] if east is None else east[:, 0]
    posts[_RASTER_EDGE, :_RASTER_EDGE] = body[-1, :] if south is None else south[0, :]
    if corner is not None:
        posts[_RASTER_EDGE, _RASTER_EDGE] = corner[0, 0]
    elif east is not None:
        posts[_RASTER_EDGE, _RASTER_EDGE] = east[-1, 0]
    elif south is not None:
        posts[_RASTER_EDGE, _RASTER_EDGE] = south[0, -1]
    else:
        posts[_RASTER_EDGE, _RASTER_EDGE] = body[-1, -1]
    nodata = ~np.isfinite(posts) | (posts <= -1000)
    rounded = np.rint(np.clip(posts, -32767, 32767))
    rounded[nodata] = -32768
    return np.ascontiguousarray(rounded.astype(np.int16).astype(">i2")).tobytes()


def _read_raster(path: Path, name: str) -> np.ndarray:
    """Read one FABDEM GeoTIFF into a 3600x3600 float array.

    Args:
        path: Downloaded raster.
        name: Tile name the file claims to be.

    Returns:
        Elevations in metres, north-west origin.

    Raises:
        ValueError: The file is not the expected FABDEM grid.
    """
    lat, lon = _parse_tile(name)
    with tifffile.TiffFile(path) as tiff:
        page = tiff.pages[0]
        scale = page.tags["ModelPixelScaleTag"].value
        tie = page.tags["ModelTiepointTag"].value
        raster_type = page.tags["GeoKeyDirectoryTag"].value[11]
        nodata = float(page.tags["GDAL_NODATA"].value)
        grid = page.asarray()
    if raster_type != 2 or nodata != -9999:
        raise ValueError(f"{name} is not a FABDEM point raster")
    if abs(scale[0] - 1 / 3600) > 1e-12 or abs(scale[1] - 1 / 3600) > 1e-12:
        raise ValueError(f"{name} has an unexpected pixel scale")
    if abs(float(tie[3]) - lon) > 1e-6 or abs(float(tie[4]) - (lat + 1)) > 1e-6:
        raise ValueError(f"{name} is georeferenced at {tie[3]}, {tie[4]}")
    if grid.shape != (_RASTER_EDGE, _RASTER_EDGE):
        raise ValueError(f"{name} is {grid.shape}, expected 3600x3600")
    return np.asarray(grid, dtype=np.float32)


def _download_raster(cache: Path, name: str) -> np.ndarray:
    """Download one FABDEM raster into ``cache`` and decode it.

    Args:
        cache: Directory for the temporary GeoTIFF files.
        name: Tile name.

    Returns:
        The decoded elevations.

    Raises:
        DEMTileNotPublishedError: The square is not in the FABDEM set.
        urllib.error.HTTPError: The host rejected the download.
        urllib.error.URLError: The host could not be reached.
        ValueError: The file is not a FABDEM grid.
    """
    destination = cache / f"{name}.tif"
    if not (destination.is_file() and destination.stat().st_size > 1_000_000):
        cache.mkdir(parents=True, exist_ok=True)
        url = fabdem_tile_url(name)
        if not url.startswith("https://"):
            raise ValueError("DEM tile URL must use https")
        partial = destination.with_suffix(".partial")
        request = urllib.request.Request(url, headers={"User-Agent": "Strivara"})  # noqa: S310
        try:
            with urllib.request.urlopen(request, timeout=_DOWNLOAD_TIMEOUT_S) as response, partial.open("wb") as handle:  # noqa: S310
                shutil.copyfileobj(response, handle)
        except urllib.error.HTTPError as error:
            partial.unlink(missing_ok=True)
            if error.code == 404:
                raise DEMTileNotPublishedError(name) from error
            raise
        except Exception:
            partial.unlink(missing_ok=True)
            raise
        partial.replace(destination)
    try:
        return _read_raster(destination, name)
    except (OSError, ValueError, tifffile.TiffFileError):
        destination.unlink(missing_ok=True)
        raise


def ensure_dem_tiles(
    directory: Path | None = None,
    regions: str | None = None,
    extra_tiles: str | None = None,
    read_raster: Callable[[str], np.ndarray] | None = None,
) -> None:
    """Create the tile directory and download every selected tile that is missing.

    Args:
        directory: Tile folder. Defaults to ``DEM_TILE_DIR``.
        regions: Region list. Defaults to ``DEM_REGIONS``, or Hungary when unset.
        extra_tiles: Explicit names. Defaults to ``DEM_TILES``.
        read_raster: Raster loader, replaced in tests. The default downloads FABDEM.
    """
    folder = directory if directory is not None else _directory_from_env()
    if folder is None:
        logger.info("DEM_TILE_DIR is unset; no elevation tiles downloaded")
        return
    folder.mkdir(parents=True, exist_ok=True)
    region_value = os.environ.get("DEM_REGIONS", _DEFAULT_REGIONS) if regions is None else regions
    extra_value = extra_tiles if extra_tiles is not None else os.environ.get("DEM_TILES", "")
    cache = folder / ".fabdem"
    reader = read_raster if read_raster is not None else lambda name: _download_raster(cache, name)
    finished = False
    try:
        finished = _locked(folder, lambda: _fill_missing(folder, region_value, extra_value, reader))
    finally:
        if read_raster is None and finished:
            shutil.rmtree(cache, ignore_errors=True)


def _fill_missing(
    folder: Path,
    regions: str,
    extra_tiles: str,
    read_raster: Callable[[str], np.ndarray],
) -> bool:
    """Download the selected tiles that are not already complete files.

    Returns:
        False when a network failure stopped the batch before it finished.
    """
    names = resolve_tile_names(regions, extra_tiles)
    if not names:
        logger.info("DEM tile directory ready, no tiles selected: %s", folder)
        return True
    missing = [name for name in names if not _complete(folder / f"{name}.hgt")]
    if not missing:
        logger.info("DEM tiles present (%s) in %s", len(names), folder)
        return True
    logger.info(
        "DEM tiles: %s present, %s to download in %s",
        len(names) - len(missing),
        len(missing),
        folder,
    )
    return _download_missing(folder, missing, read_raster)


def _directory_from_env() -> Path | None:
    """Return ``DEM_TILE_DIR`` when the entrypoint set it."""
    configured = os.environ.get("DEM_TILE_DIR", "").strip()
    if not configured:
        return None
    return Path(configured)


def _load_raster(
    read_raster: Callable[[str], np.ndarray],
    name: str,
) -> tuple[np.ndarray | None, bool]:
    """Load one source square.

    Returns:
        The raster, or None when FABDEM does not publish it, and whether the
        batch has to stop.
    """
    try:
        return read_raster(name), False
    except DEMTileNotPublishedError:
        return None, False
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None, False
        logger.error("DEM download stopped at %s: HTTP %s", name, error.code)
        return None, True
    except urllib.error.URLError as error:
        logger.error("DEM download stopped at %s: %s", name, error.reason)
        return None, True


def _download_missing(folder: Path, names: list[str], read_raster: Callable[[str], np.ndarray]) -> bool:
    """Build ``names`` into ``folder``. A network failure stops the rest.

    Returns:
        False when the batch stopped early.
    """
    for name in names:
        sources = (
            name,
            _offset_tile(name, 0, 1),
            _offset_tile(name, -1, 0),
            _offset_tile(name, -1, 1),
        )
        loaded: list[np.ndarray | None] = []
        for source in sources:
            raster, stop = _load_raster(read_raster, source)
            if stop:
                return False
            loaded.append(raster)
        body, east, south, corner = loaded
        if body is None:
            logger.info("DEM tile %s.hgt is not published; skipping", name)
            continue
        copied = [source for source, raster in zip(sources[1:], loaded[1:], strict=True) if raster is None]
        if copied:
            logger.info("DEM tile %s.hgt copies its outer edge; %s is not published", name, ", ".join(copied))
        destination = folder / f"{name}.hgt"
        partial = folder / f"{name}.hgt.partial"
        try:
            grid = _assemble_hgt(body, east, south, corner)
        except (OSError, ValueError, tifffile.TiffFileError) as error:
            logger.error("DEM tile %s.hgt could not be built: %s", name, error)
            continue
        if len(grid) != _HGT_BYTES:
            logger.error("DEM tile %s.hgt has an unexpected size (%s bytes); not kept", name, len(grid))
            continue
        partial.write_bytes(grid)
        partial.replace(destination)
        logger.info("DEM tile %s.hgt saved", name)
    return True


def _locked[T](folder: Path, action: Callable[[], T]) -> T:
    """Hold an exclusive lock when the platform has ``fcntl``."""
    try:
        import fcntl
    except ImportError:
        return action()
    lock_path = folder / ".download.lock"
    with lock_path.open("a", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            return action()
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
