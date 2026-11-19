"""Startup download of SRTM tiles: skip a file that is already on disk."""

import gzip
import urllib.error
from pathlib import Path

from modules.activities.activity_file_import.dem_bootstrap import (
    ensure_dem_tiles,
    resolve_tile_names,
    tile_names_for_box,
)

_SMALL = 1201 * 1201 * 2


def test_hungary_includes_the_balaton_square():
    names = tile_names_for_box(45.74, 16.11, 48.58, 22.90)
    assert names[0] == "N45E016"
    assert "N46E017" in names
    assert len(names) == 28


def test_a_present_tile_is_not_downloaded(tmp_path: Path):
    (tmp_path / "N46E017.hgt").write_bytes(b"\x00" * _SMALL)
    calls: list[str] = []

    def fetch(url: str) -> bytes:
        calls.append(url)
        return b""

    ensure_dem_tiles(tmp_path, regions="none", extra_tiles="N46E017", fetch=fetch)
    assert calls == []


def test_a_missing_tile_is_saved_and_then_skipped(tmp_path: Path):
    grid = b"\x00\x01" * (_SMALL // 2)
    calls: list[str] = []

    def fetch(url: str) -> bytes:
        calls.append(url)
        return gzip.compress(grid)

    ensure_dem_tiles(tmp_path, regions="none", extra_tiles="N46E017", fetch=fetch)
    assert (tmp_path / "N46E017.hgt").read_bytes() == grid
    assert not (tmp_path / "N46E017.hgt.partial").exists()
    ensure_dem_tiles(tmp_path, regions="none", extra_tiles="N46E017", fetch=fetch)
    assert len(calls) == 1


def test_a_network_failure_stops_the_remaining_tiles(tmp_path: Path):
    def fetch(url: str) -> bytes:
        raise urllib.error.URLError("offline")

    ensure_dem_tiles(tmp_path, regions="none", extra_tiles="N46E017,N46E018", fetch=fetch)
    assert not (tmp_path / "N46E017.hgt").exists()
    assert not (tmp_path / "N46E018.hgt").exists()


def test_an_unknown_region_downloads_nothing(tmp_path: Path):
    calls: list[str] = []
    ensure_dem_tiles(tmp_path, regions="atlantis", extra_tiles="", fetch=lambda url: calls.append(url) or b"")
    assert calls == []


def test_a_selection_over_the_tile_cap_downloads_nothing():
    assert resolve_tile_names("france,spain,italy,germany,ukraine", "") == []


def test_central_europe_stays_within_the_cap_and_covers_balaton():
    names = resolve_tile_names("central-europe", "")
    assert "N46E017" in names
    assert len(names) <= 400
