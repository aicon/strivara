"""Tests for TCX outlier filtering (Versa 4 / Polar GPS glitches, orphan fragments, seg indexing)."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import modules.activities.activity.constants as activity_constants
import modules.activities.activity_file_import.tcx_utils as tcx_utils


def _walk_tp(t0: datetime, sec: int, lat: float, lon: float) -> dict:
    return {
        "time": t0 + timedelta(seconds=sec),
        "latitude": lat,
        "longitude": lon,
        "hr_value": 120,
        "cadence": None,
        "elevation": 100.0,
    }


class TestTcxOutlierFiltering:
    """Verify track_outlier_filter integration inside tcx_utils._extract_waypoints."""

    def test_clean_tcx_track_is_preserved(self):
        t0 = datetime(2026, 12, 1, 8, 0, 0, tzinfo=UTC)
        # Steady ~1.5 m/s walk (0.000135 deg lat per 10s ≈ 15 m / 10 s)
        trackpoints = [_walk_tp(t0, i * 10, 47.5000 + i * 0.000135, 19.0500) for i in range(6)]
        tcx_file = SimpleNamespace(trackpoints=[])

        wp = tcx_utils._extract_waypoints(
            trackpoints,
            tcx_file,
            activity_type=activity_constants.define_activity_type("Walk"),
        )

        assert len(wp["lat_lon_waypoints"]) == 6
        assert len(wp["lat_lon_segments"]) == 1
        assert all(p["seg"] == 0 for p in wp["lat_lon_waypoints"])
        assert wp["moving_time"] == 50.0

    def test_versa4_cold_start_and_multipath_spikes_are_removed(self):
        t0 = datetime(2026, 12, 1, 8, 0, 0, tzinfo=UTC)
        trackpoints = [
            # Cold-start glitch ~1.1 km away from real start
            _walk_tp(t0, 0, 47.5100, 19.0500),
            # Real steady walk
            _walk_tp(t0, 10, 47.5000, 19.0500),
            _walk_tp(t0, 20, 47.5001, 19.0500),
            # Mid-track multipath spike ~2.2 km away for 1 fix
            _walk_tp(t0, 30, 47.5200, 19.0500),
            # Back on real trajectory
            _walk_tp(t0, 40, 47.5003, 19.0500),
            _walk_tp(t0, 50, 47.5004, 19.0500),
        ]
        tcx_file = SimpleNamespace(trackpoints=[])

        wp = tcx_utils._extract_waypoints(
            trackpoints,
            tcx_file,
            activity_type=activity_constants.define_activity_type("Walk"),
        )

        lats = [p["lat"] for p in wp["lat_lon_waypoints"]]
        assert 47.5100 not in lats
        assert 47.5200 not in lats
        assert lats == [47.5000, 47.5001, 47.5003, 47.5004]
        assert len(wp["lat_lon_segments"]) == 1
        assert all(p["seg"] == 0 for p in wp["lat_lon_waypoints"])

    def test_orphan_one_point_fragment_is_excluded_and_seg_indices_stay_continuous(self):
        t0 = datetime(2026, 12, 1, 8, 0, 0, tzinfo=UTC)
        # Segment A (3 points) -> long pause -> 1 orphan point -> long pause -> Segment B (3 points)
        trackpoints = [
            _walk_tp(t0, 0, 47.5000, 19.0500),
            _walk_tp(t0, 5, 47.50005, 19.0500),
            _walk_tp(t0, 10, 47.50010, 19.0500),
            # Long pause (600s) -> single orphan point
            _walk_tp(t0, 610, 47.50100, 19.0500),
            # Another long pause (600s) -> Segment B
            _walk_tp(t0, 1210, 47.50200, 19.0500),
            _walk_tp(t0, 1215, 47.50205, 19.0500),
            _walk_tp(t0, 1220, 47.50210, 19.0500),
        ]
        tcx_file = SimpleNamespace(trackpoints=[])

        wp = tcx_utils._extract_waypoints(
            trackpoints,
            tcx_file,
            activity_type=activity_constants.define_activity_type("Walk"),
        )

        # Orphan point at 47.50100 must be excluded from GPS waypoints and segments
        lats = [p["lat"] for p in wp["lat_lon_waypoints"]]
        assert 47.50100 not in lats
        assert len(wp["lat_lon_segments"]) == 2
        # Continuous seg indices: 0 and 1 (no gap from the excluded orphan fragment)
        segs = sorted({p["seg"] for p in wp["lat_lon_waypoints"]})
        assert segs == [0, 1]

    def test_duplicate_and_backwards_timestamps_are_guarded(self):
        t0 = datetime(2026, 12, 1, 8, 0, 0, tzinfo=UTC)
        trackpoints = [
            _walk_tp(t0, 0, 47.5000, 19.0500),
            _walk_tp(t0, 10, 47.5001, 19.0500),
            _walk_tp(t0, 10, 47.50015, 19.0500),  # dt == 0
            _walk_tp(t0, 5, 47.50018, 19.0500),  # dt < 0
            _walk_tp(t0, 20, 47.5002, 19.0500),
        ]
        tcx_file = SimpleNamespace(trackpoints=[])

        wp = tcx_utils._extract_waypoints(
            trackpoints,
            tcx_file,
            activity_type=activity_constants.define_activity_type("Walk"),
        )

        assert len(wp["lat_lon_waypoints"]) == 3
        assert wp["moving_time"] == 20.0

    def test_mixed_gps_and_positionless_hr_points_preserve_hr_without_polluting_gps_or_vel(self, tmp_path):
        """Mixed TCX files keep position-less HR samples in hr_waypoints only."""
        tcx_path = tmp_path / "mixed_tunnel.tcx"
        tcx_path.write_text(
            """<?xml version="1.0" encoding="UTF-8"?>
<TrainingCenterDatabase xmlns="http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2">
  <Activities>
    <Activity Sport="Running">
      <Id>2026-12-01T08:00:00Z</Id>
      <Lap StartTime="2026-12-01T08:00:00Z">
        <TotalTimeSeconds>40</TotalTimeSeconds>
        <DistanceMeters>100</DistanceMeters>
        <Track>
          <Trackpoint>
            <Time>2026-12-01T08:00:00Z</Time>
            <Position>
              <LatitudeDegrees>47.5000</LatitudeDegrees>
              <LongitudeDegrees>19.0500</LongitudeDegrees>
            </Position>
            <HeartRateBpm><Value>140</Value></HeartRateBpm>
          </Trackpoint>
          <Trackpoint>
            <Time>2026-12-01T08:00:10Z</Time>
            <HeartRateBpm><Value>145</Value></HeartRateBpm>
          </Trackpoint>
          <Trackpoint>
            <Time>2026-12-01T08:00:20Z</Time>
            <Position>
              <LatitudeDegrees>47.5002</LatitudeDegrees>
              <LongitudeDegrees>19.0500</LongitudeDegrees>
            </Position>
            <HeartRateBpm><Value>150</Value></HeartRateBpm>
          </Trackpoint>
        </Track>
      </Lap>
    </Activity>
  </Activities>
</TrainingCenterDatabase>
""",
            encoding="utf-8",
        )

        result = tcx_utils.parse_tcx_file(str(tcx_path), user_id=1, default_timezone="UTC")

        assert len(result["lat_lon_waypoints"]) == 2
        assert [p["hr"] for p in result["hr_waypoints"]] == [140, 145, 150]
        assert result["vel_waypoints"][2]["vel"] > 0

    def test_parse_tcx_file_updates_start_and_end_time_when_edge_outliers_are_dropped(self, tmp_path):
        """Dropped cold-start / trailing GPS outliers must not skew activity start/end times."""
        tcx_path = tmp_path / "edge_outliers.tcx"
        tcx_path.write_text(
            """<?xml version="1.0" encoding="UTF-8"?>
<TrainingCenterDatabase xmlns="http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2">
  <Activities>
    <Activity Sport="Walking">
      <Id>2026-12-01T08:00:00Z</Id>
      <Lap StartTime="2026-12-01T08:00:00Z">
        <TotalTimeSeconds>40</TotalTimeSeconds>
        <DistanceMeters>50</DistanceMeters>
        <Track>
          <Trackpoint>
            <Time>2026-12-01T08:00:00Z</Time>
            <Position>
              <LatitudeDegrees>47.5200</LatitudeDegrees>
              <LongitudeDegrees>19.0500</LongitudeDegrees>
            </Position>
          </Trackpoint>
          <Trackpoint>
            <Time>2026-12-01T08:00:10Z</Time>
            <Position>
              <LatitudeDegrees>47.5000</LatitudeDegrees>
              <LongitudeDegrees>19.0500</LongitudeDegrees>
            </Position>
          </Trackpoint>
          <Trackpoint>
            <Time>2026-12-01T08:00:20Z</Time>
            <Position>
              <LatitudeDegrees>47.5001</LatitudeDegrees>
              <LongitudeDegrees>19.0500</LongitudeDegrees>
            </Position>
          </Trackpoint>
          <Trackpoint>
            <Time>2026-12-01T08:00:30Z</Time>
            <Position>
              <LatitudeDegrees>47.5002</LatitudeDegrees>
              <LongitudeDegrees>19.0500</LongitudeDegrees>
            </Position>
          </Trackpoint>
          <Trackpoint>
            <Time>2026-12-01T08:00:40Z</Time>
            <Position>
              <LatitudeDegrees>47.5500</LatitudeDegrees>
              <LongitudeDegrees>19.0500</LongitudeDegrees>
            </Position>
          </Trackpoint>
        </Track>
      </Lap>
    </Activity>
  </Activities>
</TrainingCenterDatabase>
""",
            encoding="utf-8",
        )

        result = tcx_utils.parse_tcx_file(str(tcx_path), user_id=1, default_timezone="UTC")
        activity = result["activity"]

        assert activity.start_time == datetime(2026, 12, 1, 8, 0, 10, tzinfo=UTC)
        assert activity.end_time == datetime(2026, 12, 1, 8, 0, 30, tzinfo=UTC)
        assert activity.total_elapsed_time == 20.0
