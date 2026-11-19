"""Download missing SRTM tiles into the mounted DEM directory.

The container entrypoint calls :func:`ensure_dem_tiles` once, before the API
listens. A tile that is already a complete ``.hgt`` file is left on the host
volume. The default pack is Hungary, which includes the Balaton square
``N46E017``. Further countries are a comma-separated ``DEM_REGIONS`` list.
``DEM_REGIONS=none`` creates the directory and downloads nothing.
"""

from __future__ import annotations

import gzip
import logging
import math
import os
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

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
_HGT_SIZES = {1201 * 1201 * 2, 3601 * 3601 * 2}
_MAX_TILES = 400
_TILE_URL = "https://elevation-tiles-prod.s3.amazonaws.com/skadi/{folder}/{name}.hgt.gz"
_DEFAULT_REGIONS = "hungary"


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


def _complete(path: Path) -> bool:
    """Whether ``path`` is a square SRTM grid, not a partial download."""
    if not path.is_file():
        return False
    return path.stat().st_size in _HGT_SIZES


def _fetch_gzip(url: str) -> bytes:
    """Download one gzip body from the fixed SRTM host.

    Args:
        url: An ``https`` URL built from a validated tile name.

    Returns:
        The gzip bytes.
    """
    if not url.startswith("https://"):
        raise ValueError("DEM tile URL must use https")
    request = urllib.request.Request(url, headers={"User-Agent": "Strivara"})  # noqa: S310
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
        return response.read()


def ensure_dem_tiles(
    directory: Path | None = None,
    regions: str | None = None,
    extra_tiles: str | None = None,
    fetch: Callable[[str], bytes] | None = None,
) -> None:
    """Create the tile directory and download every selected tile that is missing.

    Args:
        directory: Tile folder. Defaults to ``DEM_TILE_DIR``.
        regions: Region list. Defaults to ``DEM_REGIONS``, or Hungary when unset.
        extra_tiles: Explicit names. Defaults to ``DEM_TILES``.
        fetch: Gzip downloader, replaced in tests.
    """
    folder = directory if directory is not None else _directory_from_env()
    if folder is None:
        logger.info("DEM_TILE_DIR is unset; no elevation tiles downloaded")
        return
    folder.mkdir(parents=True, exist_ok=True)
    region_value = os.environ.get("DEM_REGIONS", _DEFAULT_REGIONS) if regions is None else regions
    extra_value = extra_tiles if extra_tiles is not None else os.environ.get("DEM_TILES", "")
    downloader = fetch if fetch is not None else _fetch_gzip
    _locked(folder, lambda: _fill_missing(folder, region_value, extra_value, downloader))


def _fill_missing(folder: Path, regions: str, extra_tiles: str, fetch: Callable[[str], bytes]) -> None:
    """Download the selected tiles that are not already complete files."""
    names = resolve_tile_names(regions, extra_tiles)
    if not names:
        logger.info("DEM tile directory ready, no tiles selected: %s", folder)
        return
    missing = [name for name in names if not _complete(folder / f"{name}.hgt")]
    if not missing:
        logger.info("DEM tiles present (%s) in %s", len(names), folder)
        return
    logger.info(
        "DEM tiles: %s present, %s to download in %s",
        len(names) - len(missing),
        len(missing),
        folder,
    )
    _download_missing(folder, missing, fetch)


def _directory_from_env() -> Path | None:
    """Return ``DEM_TILE_DIR`` when the entrypoint set it."""
    configured = os.environ.get("DEM_TILE_DIR", "").strip()
    if not configured:
        return None
    return Path(configured)


def _download_missing(folder: Path, names: list[str], fetch: Callable[[str], bytes]) -> None:
    """Download ``names`` into ``folder``. A network failure stops the rest."""
    for name in names:
        url = _TILE_URL.format(folder=name[:3], name=name)
        destination = folder / f"{name}.hgt"
        partial = folder / f"{name}.hgt.partial"
        try:
            payload = fetch(url)
            grid = gzip.decompress(payload)
        except urllib.error.HTTPError as error:
            if error.code == 404:
                logger.info("DEM tile %s.hgt is not published; skipping", name)
                continue
            logger.error("DEM download stopped at %s.hgt: HTTP %s", name, error.code)
            return
        except urllib.error.URLError as error:
            logger.error("DEM download stopped at %s.hgt: %s", name, error.reason)
            return
        except (OSError, EOFError, gzip.BadGzipFile) as error:
            logger.error("DEM tile %s.hgt could not be unpacked: %s", name, error)
            continue
        if len(grid) not in _HGT_SIZES:
            logger.error("DEM tile %s.hgt has an unexpected size (%s bytes); not kept", name, len(grid))
            continue
        partial.write_bytes(grid)
        partial.replace(destination)
        logger.info("DEM tile %s.hgt saved", name)


def _locked(folder: Path, action: Callable[[], None]) -> None:
    """Hold an exclusive lock when the platform has ``fcntl``."""
    try:
        import fcntl
    except ImportError:
        action()
        return
    lock_path = folder / ".download.lock"
    with lock_path.open("a", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            action()
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
