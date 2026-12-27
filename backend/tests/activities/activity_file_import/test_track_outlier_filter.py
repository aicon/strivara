"""Tests for the reusable sport-aware GPS coordinate outlier filter."""

from datetime import UTC, datetime, timedelta

import pytest

import modules.activities.activity_file_import.track_outlier_filter as outlier_filter


def _pt(lat: float, lon: float, offset_s: float) -> dict:
    """Create a timestamped coordinate dict for filter tests."""
    return {
        "lat": lat,
        "lon": lon,
        "time": datetime(2026, 1, 1, 8, 0, 0, tzinfo=UTC) + timedelta(seconds=offset_s),
    }


def _run_filter(points: list[dict], *, activity_type: int | str | None = "Run", **kwargs) -> list[list[dict]]:
    """Invoke ``filter_track_points`` on dict points."""
    return outlier_filter.filter_track_points(
        points,
        get_lat=lambda p: p["lat"],
        get_lon=lambda p: p["lon"],
        get_time=lambda p: p["time"],
        activity_type=activity_type,
        **kwargs,
    )


class TestMaxSpeedForActivityType:
    """Sport-specific speed ceilings match Strivara_Mobile."""

    @pytest.mark.parametrize(
        ("activity_type", "expected"),
        [
            ("Walk", 5.0),
            (11, 5.0),
            ("Hike", 6.0),
            (12, 6.0),
            ("Run", 12.5),
            (1, 12.5),
            ("Ride", 28.0),
            (4, 28.0),
            ("Alpine ski", 40.0),
            (15, 40.0),
            ("Rowing", 20.0),
            ("Workout", 90.0),
            (None, 90.0),
        ],
    )
    def test_sport_ceilings(self, activity_type, expected):
        assert outlier_filter.max_speed_mps_for_activity_type(activity_type) == expected


class TestFilterTrackPoints:
    """Core filtering behavior for spikes, cold starts, multipath, and relocations."""

    def test_clean_track_passes_through_untouched(self):
        # ~3 m/s run (0.000027 deg/s at equator)
        pts = [_pt(0.0, i * 0.000027, i) for i in range(10)]
        result = _run_filter(pts, activity_type="Run")
        assert len(result) == 1
        assert result[0] == pts

    def test_drops_versa_or_polar_200m_spike_in_walk_and_run(self):
        # 1.4 m/s walk (~0.0000125 deg/s) with a 200 m spike (~0.0018 deg) at index 5
        pts = [_pt(0.0, i * 0.0000125, i) for i in range(10)]
        pts[5] = _pt(0.0, 5 * 0.0000125 + 0.0018, 5)

        result = _run_filter(pts, activity_type="Walk")
        assert len(result) == 1
        assert len(result[0]) == 9
        assert pts[5] not in result[0]

    def test_drops_corrupt_cold_start_points_without_discarding_valid_trajectory(self):
        # P0 and P1 are corrupt cold-start fixes; P2 -> P3 -> P4 -> P5 is a valid 3 m/s run
        pts = [
            _pt(0.0, 0.010, 0),  # ~1.1 km off
            _pt(0.0, -0.008, 1),  # ~900 m off
            _pt(0.0, 0.00000, 2),
            _pt(0.0, 0.000027, 3),
            _pt(0.0, 0.000054, 4),
            _pt(0.0, 0.000081, 5),
        ]
        result = _run_filter(pts, activity_type="Run")
        assert len(result) == 1
        assert result[0] == pts[2:]

    def test_rescues_valid_p0_followed_by_single_spike_p1(self):
        pts = [
            _pt(0.0, 0.00000, 0),
            _pt(0.0, 0.00500, 1),  # single spike
            _pt(0.0, 0.000054, 2),
            _pt(0.0, 0.000081, 3),
        ]
        result = _run_filter(pts, activity_type="Run")
        assert len(result) == 1
        assert result[0] == [pts[0], pts[2], pts[3]]

    def test_chaotic_multipath_chain_resets_and_does_not_split_segment(self):
        # Valid start, 5 chaotic jumps that do NOT agree with each other, then back on track
        pts = [
            _pt(0.0, 0.00000, 0),
            _pt(0.0, 0.000027, 1),
            _pt(0.0, 0.0030, 2),  # +330 m
            _pt(0.0, -0.0030, 3),  # -660 m from previous
            _pt(0.0, 0.0040, 4),  # +770 m from previous
            _pt(0.0, -0.0040, 5),  # -880 m from previous
            _pt(0.0, 0.0050, 6),  # +990 m from previous
            _pt(0.0, 0.000189, 7),  # valid continuation from index 1 (6 s later, ~18 m)
            _pt(0.0, 0.000216, 8),
        ]
        result = _run_filter(pts, activity_type="Run")
        assert len(result) == 1
        assert result[0] == [pts[0], pts[1], pts[7], pts[8]]

    def test_consistent_relocation_opens_new_segment(self):
        # Valid segment 1, then consistent trajectory ~1 km away across 5 fixes
        seg1 = [_pt(0.0, i * 0.000027, i) for i in range(4)]
        seg2 = [_pt(0.0, 0.01 + i * 0.000027, 4 + i) for i in range(6)]
        result = _run_filter(seg1 + seg2, activity_type="Run")
        assert len(result) == 2
        assert result[0] == seg1
        # After 3 consecutive consistent drops (indices 0,1,2 of seg2), index 3 starts the new segment.
        assert result[1] == seg2[3:]

    def test_drops_duplicate_and_backwards_timestamps(self):
        pts = [
            _pt(0.0, 0.00000, 0),
            _pt(0.0, 0.000027, 1),
            _pt(0.0, 0.000050, 1),  # duplicate dt == 0
            _pt(0.0, 0.000040, 0.5),  # backwards dt < 0
            _pt(0.0, 0.000054, 2),
        ]
        result = _run_filter(pts, activity_type="Run")
        assert len(result) == 1
        assert result[0] == [pts[0], pts[1], pts[4]]
