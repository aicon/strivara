"""Unit tests for Google Health TCX heart-rate merge, sport normalization, and creator cleanup."""

from datetime import UTC, datetime, timedelta

import modules.activities.activity.constants as activity_constants
import modules.google_health.tcx_merge as tcx_merge

_SAMPLE_TCX = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<TrainingCenterDatabase xmlns="http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2">
  <Activities>
    <Activity Sport="Other">
      <Id>2026-12-01T08:00:00Z</Id>
      <Lap StartTime="2026-12-01T08:00:00Z">
        <TotalTimeSeconds>120</TotalTimeSeconds>
        <DistanceMeters>500</DistanceMeters>
        <Calories>45</Calories>
        <Track>
          <Trackpoint>
            <Time>2026-12-01T08:00:00Z</Time>
            <Position>
              <LatitudeDegrees>47.5000</LatitudeDegrees>
              <LongitudeDegrees>19.0500</LongitudeDegrees>
            </Position>
          </Trackpoint>
          <Trackpoint>
            <Time>2026-12-01T08:00:30Z</Time>
            <Position>
              <LatitudeDegrees>47.5005</LatitudeDegrees>
              <LongitudeDegrees>19.0500</LongitudeDegrees>
            </Position>
          </Trackpoint>
          <Trackpoint>
            <Time>2026-12-01T08:05:00Z</Time>
            <Position>
              <LatitudeDegrees>47.5010</LatitudeDegrees>
              <LongitudeDegrees>19.0500</LongitudeDegrees>
            </Position>
          </Trackpoint>
        </Track>
      </Lap>
      <Creator>
        <Name>Versa 4</Name>
      </Creator>
    </Activity>
  </Activities>
</TrainingCenterDatabase>
"""


class TestTcxMerge:
    """Tests for linear HR interpolation and TCX sport/creator normalization."""

    def test_interpolate_bpm_midpoint_and_tolerance(self):
        t0 = datetime(2026, 12, 1, 8, 0, 0, tzinfo=UTC)
        samples = [
            (t0, 120),
            (t0 + timedelta(seconds=60), 150),
        ]

        assert tcx_merge.interpolate_bpm(t0, samples) == 120
        assert tcx_merge.interpolate_bpm(t0 + timedelta(seconds=30), samples) == 135
        assert tcx_merge.interpolate_bpm(t0 + timedelta(seconds=60), samples) == 150
        # Within ±180s of edge sample
        assert tcx_merge.interpolate_bpm(t0 + timedelta(seconds=240), samples) == 150
        # Beyond ±180s -> None
        assert tcx_merge.interpolate_bpm(t0 + timedelta(seconds=241), samples) is None
        assert tcx_merge.interpolate_bpm(t0 - timedelta(seconds=181), samples) is None

    def test_merge_heart_rate_into_tcx_populates_trackpoints_and_lap_summary(self):
        t0 = datetime(2026, 12, 1, 8, 0, 0, tzinfo=UTC)
        samples = [
            (t0, 120),
            (t0 + timedelta(seconds=60), 150),
        ]

        merged = tcx_merge.merge_heart_rate_into_tcx(_SAMPLE_TCX, samples)

        assert "<AverageHeartRateBpm><Value>135</Value></AverageHeartRateBpm>" in merged
        assert "<MaximumHeartRateBpm><Value>150</Value></MaximumHeartRateBpm>" in merged
        # 08:00:00 -> 120, 08:00:30 -> 135, 08:05:00 (240s after 08:01:00 -> >180s -> omitted)
        assert "<HeartRateBpm><Value>120</Value></HeartRateBpm>" in merged
        assert "<HeartRateBpm><Value>135</Value></HeartRateBpm>" in merged
        assert merged.count("<HeartRateBpm>") == 2

    def test_fix_tcx_replaces_other_sport_and_normalizes_versa4_creator(self):
        fixed = tcx_merge.fix_tcx(_SAMPLE_TCX, exercise_type="RUNNING")

        assert 'Sport="Running"' in fixed
        assert "<Name>Fitbit Versa 4</Name>" in fixed

    def test_activity_type_from_exercise_type_maps_real_sports(self):
        assert tcx_merge.activity_type_from_exercise_type("RUNNING") == activity_constants.define_activity_type("Run")
        assert tcx_merge.activity_type_from_exercise_type("WALKING") == activity_constants.define_activity_type("Walk")
        assert tcx_merge.activity_type_from_exercise_type("BIKING") == activity_constants.define_activity_type("Ride")
        assert tcx_merge.activity_type_from_exercise_type("HIKING") == activity_constants.define_activity_type("Hike")
        assert tcx_merge.activity_type_from_exercise_type(None) is None

    def test_merge_heart_rate_computes_per_lap_summaries_and_skips_empty_laps(self):
        multi_lap_tcx = """<?xml version="1.0" encoding="UTF-8"?>
<TrainingCenterDatabase xmlns="http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2">
  <Activities>
    <Activity Sport="Running">
      <Id>2026-12-01T08:00:00Z</Id>
      <Lap StartTime="2026-12-01T08:00:00Z">
        <Calories>10</Calories>
        <Track>
          <Trackpoint><Time>2026-12-01T08:00:00Z</Time></Trackpoint>
          <Trackpoint><Time>2026-12-01T08:01:00Z</Time></Trackpoint>
        </Track>
      </Lap>
      <Lap StartTime="2026-12-01T08:02:00Z">
        <Calories>0</Calories>
        <Track />
      </Lap>
      <Lap StartTime="2026-12-01T08:05:00Z">
        <Calories>20</Calories>
        <Track>
          <Trackpoint><Time>2026-12-01T08:05:00Z</Time></Trackpoint>
          <Trackpoint><Time>2026-12-01T08:06:00Z</Time></Trackpoint>
        </Track>
      </Lap>
    </Activity>
  </Activities>
</TrainingCenterDatabase>
"""
        t0 = datetime(2026, 12, 1, 8, 0, 0, tzinfo=UTC)
        samples = [
            (t0, 110),
            (t0 + timedelta(minutes=1), 130),
            (t0 + timedelta(minutes=5), 160),
            (t0 + timedelta(minutes=6), 180),
        ]

        merged = tcx_merge.merge_heart_rate_into_tcx(multi_lap_tcx, samples)

        # Lap 1: avg 120, max 130; Lap 2 (empty): no HR summary; Lap 3: avg 170, max 180
        assert "<AverageHeartRateBpm><Value>120</Value></AverageHeartRateBpm>" in merged
        assert "<MaximumHeartRateBpm><Value>130</Value></MaximumHeartRateBpm>" in merged
        assert "<AverageHeartRateBpm><Value>170</Value></AverageHeartRateBpm>" in merged
        assert "<MaximumHeartRateBpm><Value>180</Value></MaximumHeartRateBpm>" in merged
        assert merged.count("<AverageHeartRateBpm>") == 2
        assert merged.count("<MaximumHeartRateBpm>") == 2

    def test_fix_tcx_sport_updates_all_other_activities(self):
        multi_activity_tcx = """<TrainingCenterDatabase xmlns="http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2">
  <Activities>
    <Activity Sport="Other"><Id>1</Id></Activity>
    <Activity Sport="Other"><Id>2</Id></Activity>
  </Activities>
</TrainingCenterDatabase>"""

        fixed = tcx_merge.fix_tcx_sport(multi_activity_tcx, "RUNNING")

        assert fixed.count('Sport="Running"') == 2
        assert 'Sport="Other"' not in fixed
