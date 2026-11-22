"""Startup download of FABDEM tiles: skip a file that is already on disk."""

import urllib.error
from pathlib import Path

import numpy as np

from modules.activities.activity_file_import.dem_bootstrap import (
    DEMTileNotPublishedError,
    _assemble_hgt,
    ensure_dem_tiles,
    fabdem_tile_url,
    resolve_tile_names,
    tile_names_for_box,
)

_HGT = 3601 * 3601 * 2


def _full(path: Path) -> None:
    with path.open("wb") as handle:
        handle.truncate(_HGT)


def _flat(name: str, calls: list[str]) -> np.ndarray:
    calls.append(name)
    return np.full((3600, 3600), 104.2, dtype=np.float32)


def test_hungary_includes_the_balaton_square():
    names = tile_names_for_box(45.74, 16.11, 48.58, 22.90)
    assert names[0] == "N45E016"
    assert "N46E017" in names
    assert len(names) == 28


def test_fabdem_urls_follow_the_ten_degree_blocks():
    assert fabdem_tile_url("N46E017").endswith("/N40E010-N50E020_FABDEM_V1-2/N46E017_FABDEM_V1-2.tif")
    assert fabdem_tile_url("N47E009").endswith("/N40E000-N50E010_FABDEM_V1-2/N47E009_FABDEM_V1-2.tif")
    assert fabdem_tile_url("N43E028").endswith("/N40E020-N50E030_FABDEM_V1-2/N43E028_FABDEM_V1-2.tif")
    assert fabdem_tile_url("N51E010").endswith("/N50E010-N60E020_FABDEM_V1-2/N51E010_FABDEM_V1-2.tif")
    assert fabdem_tile_url("N41W005").endswith("/N40W010-N50E000_FABDEM_V1-2/N41W005_FABDEM_V1-2.tif")


def test_a_present_tile_is_not_downloaded(tmp_path: Path):
    _full(tmp_path / "N46E017.hgt")
    calls: list[str] = []

    ensure_dem_tiles(tmp_path, regions="none", extra_tiles="N46E017", read_raster=lambda name: _flat(name, calls))
    assert calls == []


def test_a_short_file_is_replaced(tmp_path: Path):
    (tmp_path / "N46E017.hgt").write_bytes(b"\x00" * 100)
    calls: list[str] = []

    ensure_dem_tiles(tmp_path, regions="none", extra_tiles="N46E017", read_raster=lambda name: _flat(name, calls))
    assert len(calls) == 4
    assert (tmp_path / "N46E017.hgt").stat().st_size == _HGT


def test_a_missing_tile_is_saved_and_then_skipped(tmp_path: Path):
    calls: list[str] = []

    ensure_dem_tiles(tmp_path, regions="none", extra_tiles="N46E017", read_raster=lambda name: _flat(name, calls))
    saved = (tmp_path / "N46E017.hgt").read_bytes()
    assert len(saved) == _HGT
    assert int.from_bytes(saved[:2], "big", signed=True) == 104
    assert not (tmp_path / "N46E017.hgt.partial").exists()
    ensure_dem_tiles(tmp_path, regions="none", extra_tiles="N46E017", read_raster=lambda name: _flat(name, calls))
    assert len(calls) == 4


def test_a_missing_outer_edge_is_copied_and_an_unpublished_square_is_skipped(tmp_path: Path):
    def read(name: str) -> np.ndarray:
        if name in {"N46E018", "N46E019"}:
            raise DEMTileNotPublishedError(name)
        return np.full((3600, 3600), 3, dtype=np.float32)

    ensure_dem_tiles(tmp_path, regions="none", extra_tiles="N46E017,N46E018", read_raster=read)
    assert (tmp_path / "N46E017.hgt").stat().st_size == _HGT
    assert not (tmp_path / "N46E018.hgt").exists()


def test_a_network_failure_stops_the_remaining_tiles(tmp_path: Path):
    def read(name: str) -> np.ndarray:
        raise urllib.error.URLError("offline")

    ensure_dem_tiles(tmp_path, regions="none", extra_tiles="N46E017,N46E018", read_raster=read)
    assert not (tmp_path / "N46E017.hgt").exists()
    assert not (tmp_path / "N46E018.hgt").exists()


def test_assemble_keeps_the_shared_east_and_south_posts():
    body = np.zeros((3600, 3600), dtype=np.float32)
    east = np.zeros((3600, 3600), dtype=np.float32)
    south = np.zeros((3600, 3600), dtype=np.float32)
    corner = np.zeros((3600, 3600), dtype=np.float32)
    east[:, 0] = 10
    south[0, :] = 20
    corner[0, 0] = 30
    grid = np.frombuffer(_assemble_hgt(body, east, south, corner), dtype=">i2")
    assert grid[0] == 0
    assert grid[3600] == 10
    assert grid[3600 * 3601] == 20
    assert grid[-1] == 30


def test_an_unknown_region_downloads_nothing(tmp_path: Path):
    calls: list[str] = []
    ensure_dem_tiles(
        tmp_path,
        regions="atlantis",
        extra_tiles="",
        read_raster=lambda name: _flat(name, calls),
    )
    assert calls == []


def test_a_selection_over_the_tile_cap_downloads_nothing():
    assert resolve_tile_names("france,spain,italy,germany,ukraine", "") == []


def test_central_europe_stays_within_the_cap_and_covers_balaton():
    names = resolve_tile_names("central-europe", "")
    assert "N46E017" in names
    assert len(names) <= 400
