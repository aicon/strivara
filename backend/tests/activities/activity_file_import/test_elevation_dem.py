"""DEM replacement for recorded GPS altitude."""

import array
import sys
from pathlib import Path

import pytest

from modules.activities.activity_file_import.elevation_dem import (
    _anchor_indexes,
    _cut_anchor_spikes,
    _gaussian_smooth,
    _interpolate_elevations,
    _select_coordinates,
    prefer_dem_for_wander,
)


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


def test_a_track_with_a_tile_follows_the_anchor(monkeypatch, tmp_path: Path):
    _write_tile(tmp_path)
    monkeypatch.setenv("DEM_TILE_DIR", str(tmp_path))
    waypoints = [
        {"time": "t", "ele": 100.0, "lat": 46.2, "lon": 17.4},
        {"time": "t", "ele": 100.4, "lat": 46.20001, "lon": 17.4},
        {"time": "t", "ele": 112.0, "lat": 46.20002, "lon": 17.4},
        {"time": "t", "ele": 100.6, "lat": 46.20003, "lon": 17.4},
    ]
    refined = prefer_dem_for_wander(waypoints)
    assert [point["ele"] for point in refined] == pytest.approx([104.0, 104.0, 104.0, 104.0])
    assert "lat" not in refined[0]


def test_a_short_jump_without_a_tile_holds_the_previous_sample(monkeypatch):
    monkeypatch.delenv("DEM_TILE_DIR", raising=False)
    waypoints = [
        {"time": "t", "ele": 150.0, "lat": 46.2, "lon": 17.4},
        {"time": "t", "ele": 160.0, "lat": 46.20001, "lon": 17.4},
    ]
    refined = prefer_dem_for_wander(waypoints)
    assert refined[1]["ele"] == 150.0


def test_a_real_rise_over_distance_follows_the_tile(monkeypatch, tmp_path: Path):
    _write_tile(tmp_path)
    monkeypatch.setenv("DEM_TILE_DIR", str(tmp_path))
    waypoints = [
        {"time": "t", "ele": 150.0, "lat": 46.2, "lon": 17.4},
        {"time": "t", "ele": 160.0, "lat": 46.202, "lon": 17.4},
    ]
    refined = prefer_dem_for_wander(waypoints)
    assert refined[0]["ele"] == 104.0
    assert refined[1]["ele"] == 104.0


def test_a_real_rise_without_a_tile_stays_recorded(monkeypatch):
    monkeypatch.delenv("DEM_TILE_DIR", raising=False)
    waypoints = [
        {"time": "t", "ele": 150.0, "lat": 46.2, "lon": 17.4},
        {"time": "t", "ele": 160.0, "lat": 46.202, "lon": 17.4},
    ]
    refined = prefer_dem_for_wander(waypoints)
    assert refined[0]["ele"] == 150.0
    assert refined[1]["ele"] == 160.0


def test_a_climb_on_one_coordinate_follows_the_tile(monkeypatch, tmp_path: Path):
    _write_tile(tmp_path)
    monkeypatch.setenv("DEM_TILE_DIR", str(tmp_path))
    waypoints = [{"time": "t", "ele": 100.0 + i * 0.2, "lat": 46.2, "lon": 17.4} for i in range(400)]
    refined = prefer_dem_for_wander(waypoints)
    assert refined[0]["ele"] == 104.0
    assert refined[-1]["ele"] == 104.0
    assert "lat" not in refined[0]


def test_anchors_skip_points_closer_than_fifteen_metres_and_keep_the_finish():
    assert _anchor_indexes([0, 10, 14.9, 15, 40, 50], 15) == [0, 3, 4, 5]


def test_points_between_anchors_are_a_straight_line():
    filled = _interpolate_elevations([0, 10, 30], [0, 2], [100, 130])
    assert filled == pytest.approx([100, 110, 130])


def test_a_shore_bump_flattens_and_a_long_climb_stays():
    distances: list[float] = []
    elevations: list[float] = []
    for step in range(111):
        distance = step * 10.0
        distances.append(distance)
        if 160.0 <= distance <= 240.0:
            elevations.append(104.0 + 3.0 * (1.0 - abs(distance - 200.0) / 40.0))
        elif distance <= 400.0:
            elevations.append(104.0)
        else:
            elevations.append(104.0 + 16.0 * (distance - 400.0) / 700.0)
    smoothed = _gaussian_smooth(distances, elevations, 35.0)
    shore = [value for distance, value in zip(distances, smoothed, strict=True) if distance <= 300.0]
    assert max(shore) - 104.0 < 1.5
    assert smoothed[-1] - smoothed[0] > 14.0


def test_a_stop_holds_elevation_until_the_track_moves():
    filled = _interpolate_elevations([0, 0, 0, 30], [0, 3], [100, 130])
    assert filled == pytest.approx([100, 100, 100, 130])


def test_one_anchor_spike_is_pulled_back_onto_the_line():
    cleaned = _cut_anchor_spikes([0, 20, 40], [0, 1, 2], [100, 130, 100])
    assert cleaned == pytest.approx([100, 100, 100])


def test_a_sustained_grade_is_kept():
    cleaned = _cut_anchor_spikes([0, 20, 40], [0, 1, 2], [100, 106, 112])
    assert cleaned == [100, 106, 112]


def test_an_impossible_jump_is_not_a_sample():
    kept, skipped = _select_coordinates(
        [
            {"time": "2024-06-01T10:00:00Z", "lat": 46.2, "lon": 17.4, "ele": 1},
            {"time": "2024-06-01T10:00:01Z", "lat": 46.202, "lon": 17.4, "ele": 1},
            {"time": "2024-06-01T10:00:02Z", "lat": 46.20001, "lon": 17.4, "ele": 1},
        ]
    )
    assert skipped == {1}
    assert [item[0] for item in kept] == [0, 2]


def test_a_quiet_barometric_fit_keeps_the_recorded_climb(monkeypatch, tmp_path: Path):
    _write_tile(tmp_path)
    monkeypatch.setenv("DEM_TILE_DIR", str(tmp_path))
    waypoints = [
        {"time": "t", "ele": 150.0, "lat": 46.2, "lon": 17.4},
        {"time": "t", "ele": 160.0, "lat": 46.202, "lon": 17.4},
    ]
    refined = prefer_dem_for_wander(waypoints, recorded_is_barometric=True)
    assert refined[0]["ele"] == 150.0
    assert refined[1]["ele"] == 160.0
    assert "lat" not in refined[0]


def test_a_noisy_barometric_series_still_uses_the_tile(monkeypatch, tmp_path: Path):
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
    refined = prefer_dem_for_wander(waypoints, recorded_is_barometric=True)
    assert refined[0]["ele"] == 104.0
    assert refined[-1]["ele"] == 104.0


def test_bilinear_centre_is_the_mean_of_the_four_posts(monkeypatch, tmp_path: Path):
    grid = array.array("h", [100, 110, 120, 130])
    if sys.byteorder == "little":
        grid.byteswap()
    (tmp_path / "N46E017.hgt").write_bytes(grid.tobytes())
    monkeypatch.setenv("DEM_TILE_DIR", str(tmp_path))
    refined = prefer_dem_for_wander([{"time": "t", "ele": 0.0, "lat": 46.5, "lon": 17.5}])
    assert refined[0]["ele"] == pytest.approx(115.0)
