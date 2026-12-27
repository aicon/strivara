"""Unit tests for GPX rebuilt from activity streams."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch

import modules.activities.activity.gpx_export as gpx_export
from modules.activities.activity.schema import ActivityRead


def _activity(**kw) -> ActivityRead:
    data = dict(
        id=1,
        user_id=1,
        distance=1000,
        name="Afternoon Walk",
        activity_type=11,
        calories=723,
        tracker_manufacturer="Fitbit",
        tracker_model="Fitbit Versa 4",
    )
    data.update(kw)
    return ActivityRead(**data)


def _stream(waypoints: list[dict]):
    return SimpleNamespace(stream_waypoints=waypoints)


def test_gpx_includes_track_points_hr_and_calories():
    gps = _stream(
        [
            {"time": "2026-11-05T13:20:00Z", "lat": 46.8, "lon": 17.4},
            {"time": "2026-11-05T13:20:05Z", "lat": 46.81, "lon": 17.41},
        ]
    )
    ele = _stream(
        [
            {"time": "2026-11-05T13:20:00Z", "ele": 170.2},
            {"time": "2026-11-05T13:20:05Z", "ele": 171.0},
        ]
    )
    hr = _stream(
        [
            {"time": "2026-11-05T13:20:00Z", "hr": 100},
            {"time": "2026-11-05T13:20:05Z", "hr": 113},
        ]
    )

    def _by_type(_activity_id, stream_type, _db):
        return {7: gps, 4: ele, 1: hr}.get(stream_type)

    with patch.object(gpx_export.activity_streams_integration, "get_stream_for_derivation", side_effect=_by_type):
        payload = gpx_export.gpx_bytes_from_streams(_activity(), db=None)

    assert payload is not None
    text = payload.decode("utf-8")
    assert "Afternoon Walk" in text
    assert 'lat="46.8"' in text
    assert "<ele>170.2</ele>" in text
    assert "<gpxtpx:hr>100</gpxtpx:hr>" in text or ">100</" in text
    assert "723" in text
    assert "Fitbit Versa 4" in text


def test_gpx_creator_keeps_the_recording_device_name():
    gps = _stream([{"time": "2026-11-05T13:20:00Z", "lat": 46.8, "lon": 17.4}])

    def _by_type(_activity_id, stream_type, _db):
        return gps if stream_type == 7 else None

    activity = _activity(tracker_manufacturer="Strivara", tracker_model="mobile app")
    with patch.object(gpx_export.activity_streams_integration, "get_stream_for_derivation", side_effect=_by_type):
        payload = gpx_export.gpx_bytes_from_streams(activity, db=None)

    assert payload is not None
    assert 'creator="Strivara mobile app"' in payload.decode("utf-8")


def test_gpx_keeps_the_stored_distance_moving_time_and_steps():
    gps = _stream(
        [
            {"time": "2026-11-24T16:47:00", "lat": 47.0, "lon": 19.0},
            {"time": "2026-11-24T17:55:37", "lat": 47.01, "lon": 19.01},
        ]
    )

    def _by_type(_activity_id, stream_type, _db):
        return gps if stream_type == 7 else None

    activity = _activity(
        distance=3740,
        total_timer_time=3523,
        total_cycles=4792,
        calories=232,
        activity_type=11,
    )
    with patch.object(gpx_export.activity_streams_integration, "get_stream_for_derivation", side_effect=_by_type):
        payload = gpx_export.gpx_bytes_from_streams(activity, db=None)

    text = payload.decode("utf-8")
    assert "<gpxtpx:Steps>4792</gpxtpx:Steps>" in text
    assert "<strivara:Distance>3740</strivara:Distance>" in text
    assert "<strivara:MovingTime>3523</strivara:MovingTime>" in text


def test_a_downloaded_file_matches_the_stored_outing_until_the_date_changes(tmp_path, monkeypatch):
    """The Nov 19 duplicate filter drops an unmodified download and keeps a date edit."""
    import modules.activities.activity.ingestion_service as ingestion_service
    import modules.activities.activity_file_import.gpx_utils as gpx_utils

    monkeypatch.setattr(
        gpx_utils.activity_file_import_parser_utils,
        "resolve_timezone_from_lat_lon",
        lambda _lat, _lon, fallback: fallback,
    )
    gps = _stream(
        [
            {"time": "2026-11-24T15:47:00", "lat": 47.0, "lon": 19.0},
            {"time": "2026-11-24T15:47:10", "lat": 47.05, "lon": 19.05},
        ]
    )
    activity = _activity(
        distance=3740,
        total_elapsed_time=4117,
        total_timer_time=3523,
        total_cycles=4792,
        activity_type=11,
        calories=232,
        start_time=datetime(2026, 11, 24, 15, 47, tzinfo=UTC),
        end_time=datetime(2026, 11, 24, 16, 55, 37, tzinfo=UTC),
    )

    def _by_type(_activity_id, stream_type, _db):
        return gps if stream_type == 7 else None

    with patch.object(gpx_export.activity_streams_integration, "get_stream_for_derivation", side_effect=_by_type):
        payload = gpx_export.gpx_bytes_from_streams(activity, db=None)

    path = tmp_path / "activity.gpx"
    path.write_bytes(payload)
    same = gpx_utils.parse_gpx_file(str(path), user_id=1, default_timezone="UTC")
    assert ingestion_service.recorded_activity_matches(same["activity"], activity)

    path.write_text(payload.decode("utf-8").replace("2026-11-24", "2026-11-23"), encoding="utf-8")
    shifted = gpx_utils.parse_gpx_file(str(path), user_id=1, default_timezone="UTC")
    assert shifted["activity"].is_hidden is False
    assert shifted["activity"].distance == 3740
    assert shifted["activity"].total_timer_time == 3523
    assert not ingestion_service.recorded_activity_matches(shifted["activity"], activity)


def test_gpx_returns_none_without_gps():
    with patch.object(gpx_export.activity_streams_integration, "get_stream_for_derivation", return_value=None):
        assert gpx_export.gpx_bytes_from_streams(_activity(), db=None) is None


def test_gpx_splits_trkseg_on_seg_transitions_and_keeps_legacy_single_segment():
    from defusedxml import ElementTree

    multi_gps = _stream(
        [
            {"time": "2026-11-05T13:20:00Z", "lat": 46.8, "lon": 17.4, "seg": 0},
            {"time": "2026-11-05T13:20:05Z", "lat": 46.81, "lon": 17.41, "seg": 0},
            {"time": "2026-11-05T13:30:00Z", "lat": 46.9, "lon": 17.5, "seg": 1},
            {"time": "2026-11-05T13:30:05Z", "lat": 46.91, "lon": 17.51, "seg": 1},
        ]
    )
    with patch.object(
        gpx_export.activity_streams_integration,
        "get_stream_for_derivation",
        side_effect=lambda _aid, st, _db: multi_gps if st == 7 else None,
    ):
        payload = gpx_export.gpx_bytes_from_streams(_activity(), db=None)

    assert payload is not None
    root = ElementTree.fromstring(payload)
    ns = {"gpx": gpx_export.GPX_NS}
    trksegs = root.findall(".//gpx:trkseg", ns)
    assert len(trksegs) == 2
    assert len(trksegs[0].findall("gpx:trkpt", ns)) == 2
    assert len(trksegs[1].findall("gpx:trkpt", ns)) == 2

    # Legacy waypoints without "seg" produce one <trkseg>
    legacy_gps = _stream(
        [
            {"time": "2026-11-05T13:20:00Z", "lat": 46.8, "lon": 17.4},
            {"time": "2026-11-05T13:20:05Z", "lat": 46.81, "lon": 17.41},
        ]
    )
    with patch.object(
        gpx_export.activity_streams_integration,
        "get_stream_for_derivation",
        side_effect=lambda _aid, st, _db: legacy_gps if st == 7 else None,
    ):
        legacy_payload = gpx_export.gpx_bytes_from_streams(_activity(), db=None)

    assert legacy_payload is not None
    legacy_root = ElementTree.fromstring(legacy_payload)
    assert len(legacy_root.findall(".//gpx:trkseg", ns)) == 1


def test_gpx_keeps_previous_seg_across_none_so_next_seg_opens_new_trkseg():
    from defusedxml import ElementTree

    mixed_gps = _stream(
        [
            {"time": "2026-11-05T13:20:00Z", "lat": 46.8, "lon": 17.4, "seg": 0},
            {"time": "2026-11-05T13:20:05Z", "lat": 46.81, "lon": 17.41},
            {"time": "2026-11-05T13:30:00Z", "lat": 46.9, "lon": 17.5, "seg": 1},
            {"time": "2026-11-05T13:30:05Z", "lat": 46.91, "lon": 17.51, "seg": 1},
        ]
    )
    with patch.object(
        gpx_export.activity_streams_integration,
        "get_stream_for_derivation",
        side_effect=lambda _aid, st, _db: mixed_gps if st == 7 else None,
    ):
        payload = gpx_export.gpx_bytes_from_streams(_activity(), db=None)

    assert payload is not None
    root = ElementTree.fromstring(payload)
    ns = {"gpx": gpx_export.GPX_NS}
    trksegs = root.findall(".//gpx:trkseg", ns)
    assert len(trksegs) == 2
    assert len(trksegs[0].findall("gpx:trkpt", ns)) == 2
    assert len(trksegs[1].findall("gpx:trkpt", ns)) == 2
