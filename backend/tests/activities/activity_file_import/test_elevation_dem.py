"""DEM replacement for a wandering GPS altitude."""

import array
import sys
from pathlib import Path

from modules.activities.activity_file_import.elevation_dem import prefer_dem_for_wander


def _write_tile(folder: Path) -> None:
    size = 5
    grid = array.array("h", [104] * (size * size))
    if sys.byteorder == "little":
        grid.byteswap()
    (folder / "N46E017.hgt").write_bytes(grid.tobytes())


def test_a_flat_sawtooth_uses_the_installed_tile(monkeypatch, tmp_path: Path):
    _write_tile(tmp_path)
    monkeypatch.setenv("DEM_TILE_DIR", str(tmp_path))
    waypoints = [
        {
            "time": f"2024-06-01T10:00:{i:02d}Z" if i < 60 else f"2024-06-01T10:{i // 60:02d}:{i % 60:02d}Z",
            "ele": 150.0 + (6.0 if (i // 20) % 2 else -6.0),
            "lat": 46.2,
            "lon": 17.4,
        }
        for i in range(400)
    ]
    refined = prefer_dem_for_wander(waypoints)
    assert "lat" not in refined[0]
    assert refined[0]["ele"] == 104.0
    assert refined[-1]["ele"] == 104.0


def test_a_short_jump_uses_the_tile_and_leaves_the_street(monkeypatch, tmp_path: Path):
    _write_tile(tmp_path)
    monkeypatch.setenv("DEM_TILE_DIR", str(tmp_path))
    waypoints = [
        {"time": "t", "ele": 100.0, "lat": 46.2, "lon": 17.4},
        {"time": "t", "ele": 100.4, "lat": 46.20001, "lon": 17.4},
        {"time": "t", "ele": 112.0, "lat": 46.20002, "lon": 17.4},
        {"time": "t", "ele": 100.6, "lat": 46.20003, "lon": 17.4},
    ]
    refined = prefer_dem_for_wander(waypoints)
    assert refined[0]["ele"] == 100.0
    assert refined[1]["ele"] == 100.4
    assert refined[2]["ele"] == 104.0
    assert refined[3]["ele"] == 100.6
    assert "lat" not in refined[0]


def test_a_short_jump_without_a_tile_holds_the_previous_sample(monkeypatch):
    monkeypatch.delenv("DEM_TILE_DIR", raising=False)
    waypoints = [
        {"time": "t", "ele": 150.0, "lat": 46.2, "lon": 17.4},
        {"time": "t", "ele": 160.0, "lat": 46.20001, "lon": 17.4},
    ]
    refined = prefer_dem_for_wander(waypoints)
    assert refined[1]["ele"] == 150.0


def test_a_real_rise_over_distance_stays_recorded(monkeypatch, tmp_path: Path):
    _write_tile(tmp_path)
    monkeypatch.setenv("DEM_TILE_DIR", str(tmp_path))
    waypoints = [
        {"time": "t", "ele": 150.0, "lat": 46.2, "lon": 17.4},
        {"time": "t", "ele": 160.0, "lat": 46.202, "lon": 17.4},
    ]
    refined = prefer_dem_for_wander(waypoints)
    assert refined[0]["ele"] == 150.0
    assert refined[1]["ele"] == 160.0


def test_a_climb_keeps_the_recorded_altitude(monkeypatch, tmp_path: Path):
    _write_tile(tmp_path)
    monkeypatch.setenv("DEM_TILE_DIR", str(tmp_path))
    waypoints = [{"time": "t", "ele": 100.0 + i * 0.2, "lat": 46.2, "lon": 17.4} for i in range(400)]
    refined = prefer_dem_for_wander(waypoints)
    assert refined[0]["ele"] == 100.0
    assert "lat" not in refined[0]
