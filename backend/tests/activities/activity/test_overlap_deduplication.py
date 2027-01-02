"""Unit tests for time-overlap deduplication and GPS precedence."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from tests._helpers.db import create_sqlite_session

import module_registry
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.crud as activity_crud
import modules.activities.activity.ingestion_service as ingestion_service
import modules.activities.activity_streams.constants as activity_streams_constants
import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.activities.activity_streams.integration_service as activity_streams_integration

_PRIVACY_FLAGS = {
    "hide_start_time": False,
    "hide_location": False,
    "hide_map": False,
    "hide_hr": False,
    "hide_power": False,
    "hide_cadence": False,
    "hide_elevation": False,
    "hide_speed": False,
    "hide_pace": False,
    "hide_laps": False,
    "hide_workout_sets_steps": False,
    "hide_gear": False,
}


@pytest.fixture
def db():
    module_registry.configure_activity_contributors()
    session = create_sqlite_session()
    yield session
    session.close()
    session.bind.dispose()


def _make_parsed(
    *,
    user_id: int = 1,
    name: str = "Walk",
    activity_type: int = 11,
    start_hhmm: tuple[int, int] = (17, 6),
    duration_seconds: float = 5344.0,
    distance: int = 3970,
    with_gps: bool = False,
    hr_waypoints: list[dict] | None = None,
    average_hr: int | None = None,
    google_health_activity_id: str | None = None,
    source_kind: str = "upload",
    content_hash: str | None = None,
) -> activity_contracts.ParsedActivity:
    start = datetime(2026, 12, 27, start_hhmm[0], start_hhmm[1], 0, tzinfo=UTC)
    end = start + timedelta(seconds=duration_seconds)
    import_info = {"imported": True, "import_source": source_kind}
    core = activity_contracts.ActivityCore(
        user_id=user_id,
        name=name,
        activity_type=activity_type,
        distance=distance,
        start_time=start,
        end_time=end,
        timezone="Europe/Budapest",
        total_elapsed_time=duration_seconds,
        total_timer_time=duration_seconds,
        average_hr=average_hr,
        google_health_activity_id=google_health_activity_id,
        import_info=import_info,
        visibility=2,
        **_PRIVACY_FLAGS,
    )
    streams = []
    if with_gps:
        streams.append(
            activity_streams_contracts.ParsedStream(
                stream_type=activity_streams_constants.STREAM_TYPE_MAP,
                stream_waypoints=[
                    {"lat": 47.4979, "lon": 19.0402},
                    {"lat": 47.4985, "lon": 19.0410},
                ],
            )
        )
    if hr_waypoints:
        streams.append(
            activity_streams_contracts.ParsedStream(
                stream_type=activity_streams_constants.STREAM_TYPE_HR,
                stream_waypoints=hr_waypoints,
            )
        )
    components = {"streams": streams} if streams else {}
    return activity_contracts.ParsedActivity(
        activity=core,
        components=components,
        source=activity_contracts.ImportSource(kind=source_kind, content_hash=content_hash),
    )


def _all_user_activities(db, user_id: int = 1):
    return activity_crud.get_user_activities(user_id, db, user_is_owner=True)


class TestOverlapDeduplicationAndGpsPriority:
    @patch("modules.activities.activity.ingestion_service.activity_event_publishers")
    def test_gps_first_blocks_both_shorter_and_longer_hc_without_hr_merge(self, _pub, db):
        # GPS: 17:06, 1:29:04 (5344s), 3.97 km
        gps = _make_parsed(
            name="Mobile GPS Walk",
            start_hhmm=(17, 6),
            duration_seconds=5344.0,
            distance=3970,
            with_gps=True,
            average_hr=None,
            source_kind="upload",
            content_hash="gps-hash-1",
        )
        res_gps = ingestion_service.store_parsed_activity_result(gps, db)
        assert res_gps.already_stored is False
        db.commit()

        # HC 1: 17:09, 1:08:42 (4122s), 3.40 km, with HR
        hc1 = _make_parsed(
            name="HC Walk 1",
            start_hhmm=(17, 9),
            duration_seconds=4122.0,
            distance=3400,
            with_gps=False,
            average_hr=112,
            hr_waypoints=[{"time": "2026-12-27T17:10:00Z", "hr": 112}],
            google_health_activity_id="hc-ex-1",
            source_kind="google_health",
        )
        res_hc1 = ingestion_service.store_parsed_activity_result(hc1, db)
        assert res_hc1.already_stored is True
        assert res_hc1.activity.id == res_gps.activity.id

        # HC 2: 17:09, 1:21:48 (4908s), 3.82 km, with HR
        hc2 = _make_parsed(
            name="HC Walk 2",
            start_hhmm=(17, 9),
            duration_seconds=4908.0,
            distance=3820,
            with_gps=False,
            average_hr=118,
            hr_waypoints=[{"time": "2026-12-27T17:15:00Z", "hr": 118}],
            google_health_activity_id="hc-ex-2",
            source_kind="google_health",
        )
        res_hc2 = ingestion_service.store_parsed_activity_result(hc2, db)
        assert res_hc2.already_stored is True
        assert res_hc2.activity.id == res_gps.activity.id

        rows = _all_user_activities(db)
        assert len(rows) == 1
        kept = rows[0]
        assert kept.id == res_gps.activity.id
        assert kept.name == "Mobile GPS Walk"
        assert kept.distance == 3970
        assert kept.google_health_activity_id is None
        assert kept.average_hr is None  # NO HR merge!
        assert (
            activity_streams_integration.get_stream_for_derivation(
                kept.id, activity_streams_constants.STREAM_TYPE_HR, db
            )
            is None
        )

    @patch("modules.activities.activity.ingestion_service.activity_event_publishers")
    def test_hc_upgraded_by_longer_hc_then_replaced_by_gps(self, _pub, db):
        # HC 1: 17:09, 1:08:42 (4122s), 3.40 km
        hc1 = _make_parsed(
            name="HC Walk Short",
            start_hhmm=(17, 9),
            duration_seconds=4122.0,
            distance=3400,
            with_gps=False,
            google_health_activity_id="hc-short",
            source_kind="google_health",
        )
        res1 = ingestion_service.store_parsed_activity_result(hc1, db)
        assert res1.already_stored is False
        db.commit()

        # HC 2: 17:09, 1:21:48 (4908s), 3.82 km -> replaces HC 1
        hc2 = _make_parsed(
            name="HC Walk Long",
            start_hhmm=(17, 9),
            duration_seconds=4908.0,
            distance=3820,
            with_gps=False,
            google_health_activity_id="hc-long",
            source_kind="google_health",
        )
        res2 = ingestion_service.store_parsed_activity_result(hc2, db)
        assert res2.already_stored is False
        db.commit()

        rows_after_hc = _all_user_activities(db)
        assert len(rows_after_hc) == 1
        assert rows_after_hc[0].google_health_activity_id == "hc-long"
        assert float(rows_after_hc[0].total_elapsed_time) == 4908.0

        # GPS: 17:06, 1:29:04 (5344s), 3.97 km -> replaces HC 2, keeps original source
        gps = _make_parsed(
            name="Mobile GPS Walk",
            start_hhmm=(17, 6),
            duration_seconds=5344.0,
            distance=3970,
            with_gps=True,
            source_kind="upload",
            content_hash="gps-hash-2",
        )
        res_gps = ingestion_service.store_parsed_activity_result(gps, db)
        assert res_gps.already_stored is False
        db.commit()

        rows_final = _all_user_activities(db)
        assert len(rows_final) == 1
        final = rows_final[0]
        assert final.name == "Mobile GPS Walk"
        assert final.distance == 3970
        assert final.google_health_activity_id is None
        assert final.import_info == {"imported": True, "import_source": "upload"}
        # Replacement must NOT create a Google Health tombstone
        assert activity_crud.list_deleted_provider_external_ids(1, "google_health", db) == set()

    @patch("modules.activities.activity.ingestion_service.activity_event_publishers")
    def test_longer_hc_kept_when_shorter_hc_arrives_later(self, _pub, db):
        # HC long: 17:09, 1:21:48 (4908s)
        hc_long = _make_parsed(
            name="HC Walk Long",
            start_hhmm=(17, 9),
            duration_seconds=4908.0,
            distance=3820,
            with_gps=False,
            google_health_activity_id="hc-long",
            source_kind="google_health",
        )
        res_long = ingestion_service.store_parsed_activity_result(hc_long, db)
        assert res_long.already_stored is False
        db.commit()

        # HC short: 17:09, 1:08:42 (4122s)
        hc_short = _make_parsed(
            name="HC Walk Short",
            start_hhmm=(17, 9),
            duration_seconds=4122.0,
            distance=3400,
            with_gps=False,
            google_health_activity_id="hc-short",
            source_kind="google_health",
        )
        res_short = ingestion_service.store_parsed_activity_result(hc_short, db)
        assert res_short.already_stored is True
        assert res_short.activity.id == res_long.activity.id

        rows = _all_user_activities(db)
        assert len(rows) == 1
        assert rows[0].google_health_activity_id == "hc-long"
        assert float(rows[0].total_elapsed_time) == 4908.0

    @patch("modules.activities.activity.ingestion_service.activity_event_publishers")
    def test_two_non_overlapping_walks_same_day_both_kept(self, _pub, db):
        walk1 = _make_parsed(
            name="Afternoon Walk",
            start_hhmm=(13, 23),
            duration_seconds=1800.0,
            distance=1500,
            with_gps=True,
            content_hash="walk-1323",
        )
        walk2 = _make_parsed(
            name="Evening Walk",
            start_hhmm=(17, 28),
            duration_seconds=3600.0,
            distance=3200,
            with_gps=True,
            content_hash="walk-1728",
        )
        r1 = ingestion_service.store_parsed_activity_result(walk1, db)
        r2 = ingestion_service.store_parsed_activity_result(walk2, db)
        db.commit()

        assert r1.already_stored is False
        assert r2.already_stored is False
        rows = _all_user_activities(db)
        assert len(rows) == 2
        assert {r.name for r in rows} == {"Afternoon Walk", "Evening Walk"}

    @patch("modules.activities.activity.ingestion_service.activity_event_publishers")
    def test_overlapping_different_activity_types_do_not_conflict(self, _pub, db):
        walk = _make_parsed(
            name="Walk",
            activity_type=11,
            start_hhmm=(17, 6),
            duration_seconds=3600.0,
            distance=3500,
            with_gps=False,
            google_health_activity_id="hc-walk",
            source_kind="google_health",
        )
        run = _make_parsed(
            name="Run",
            activity_type=1,
            start_hhmm=(17, 6),
            duration_seconds=3600.0,
            distance=8000,
            with_gps=True,
            source_kind="upload",
            content_hash="run-gps",
        )
        r_walk = ingestion_service.store_parsed_activity_result(walk, db)
        r_run = ingestion_service.store_parsed_activity_result(run, db)
        db.commit()

        assert r_walk.already_stored is False
        assert r_run.already_stored is False
        rows = _all_user_activities(db)
        assert len(rows) == 2
        assert {r.activity_type for r in rows} == {1, 11}

    @patch("modules.activities.activity.ingestion_service.activity_event_publishers")
    def test_hidden_activity_does_not_block_new_visible_import(self, _pub, db):
        hidden = _make_parsed(
            name="Hidden Walk",
            start_hhmm=(17, 6),
            duration_seconds=3600.0,
            distance=3500,
            with_gps=True,
            source_kind="upload",
            content_hash="hidden-gps",
        )
        hidden.activity.is_hidden = True
        r_hidden = ingestion_service.store_parsed_activity_result(hidden, db)
        assert r_hidden.already_stored is False
        db.commit()

        incoming = _make_parsed(
            name="Visible Walk",
            start_hhmm=(17, 6),
            duration_seconds=3600.0,
            distance=3500,
            with_gps=False,
            google_health_activity_id="hc-visible",
            source_kind="google_health",
        )
        r_new = ingestion_service.store_parsed_activity_result(incoming, db)
        db.commit()

        assert r_new.already_stored is False
        assert r_new.activity.id != r_hidden.activity.id

    def test_invalid_or_empty_gps_waypoints_do_not_count_as_gps(self, db):
        assert activity_streams_integration.has_valid_gps_waypoints([]) is False
        assert activity_streams_integration.has_valid_gps_waypoints(None) is False
        assert activity_streams_integration.has_valid_gps_waypoints([{"lat": None, "lon": None}]) is False
        assert activity_streams_integration.has_valid_gps_waypoints([{"lat": True, "lon": 19.0}]) is False
        assert activity_streams_integration.has_valid_gps_waypoints([{"lat": 91.0, "lon": 19.0}]) is False
        assert activity_streams_integration.has_valid_gps_waypoints([{"lat": 47.0, "lon": 181.0}]) is False
        assert activity_streams_integration.has_valid_gps_waypoints([{"lat": float("nan"), "lon": 19.0}]) is False
        assert activity_streams_integration.has_valid_gps_waypoints([{"lat": 47.4979, "lon": 19.0402}]) is True

        empty_gps = _make_parsed(
            name="Empty GPS Walk",
            start_hhmm=(17, 6),
            duration_seconds=3600.0,
            distance=3500,
            with_gps=False,
            source_kind="upload",
            content_hash="empty-gps",
        )
        empty_gps.components["streams"] = [
            activity_streams_contracts.ParsedStream(
                stream_type=activity_streams_constants.STREAM_TYPE_MAP,
                stream_waypoints=[{"lat": None, "lon": None}],
            )
        ]
        assert ingestion_service._parsed_activity_has_gps(empty_gps) is False

    @patch("modules.activities.activity.ingestion_service.activity_event_publishers")
    def test_replacement_publishes_activity_deleted_and_cleans_sqlite_streams(self, mock_pub, db):
        hc = _make_parsed(
            name="HC Walk With HR",
            start_hhmm=(17, 9),
            duration_seconds=3600.0,
            distance=3500,
            with_gps=False,
            hr_waypoints=[{"time": "2026-12-27T17:10:00Z", "hr": 115}],
            google_health_activity_id="hc-del-test",
            source_kind="google_health",
        )
        r_hc = ingestion_service.store_parsed_activity_result(hc, db)
        db.commit()
        old_id = r_hc.activity.id
        assert (
            activity_streams_integration.get_stream_for_derivation(
                old_id, activity_streams_constants.STREAM_TYPE_HR, db
            )
            is not None
        )

        gps = _make_parsed(
            name="GPS Replacement",
            start_hhmm=(17, 6),
            duration_seconds=3900.0,
            distance=3900,
            with_gps=True,
            source_kind="upload",
            content_hash="gps-replace-1",
        )
        r_gps = ingestion_service.store_parsed_activity_result(gps, db)
        db.commit()

        assert r_gps.already_stored is False
        mock_pub.publish_activity_deleted.assert_called_once_with(old_id, 1, db)
        assert activity_crud.list_deleted_provider_external_ids(1, "google_health", db) == set()
        assert (
            activity_streams_integration.get_stream_for_derivation(
                old_id, activity_streams_constants.STREAM_TYPE_HR, db
            )
            is None
        )

    @patch("modules.activities.activity.ingestion_service.activity_event_publishers")
    def test_unexpected_exception_during_replacement_rolls_back(self, _pub, db):
        hc = _make_parsed(
            name="HC Walk Kept",
            start_hhmm=(17, 9),
            duration_seconds=3600.0,
            distance=3500,
            with_gps=False,
            google_health_activity_id="hc-rollback",
            source_kind="google_health",
        )
        r_hc = ingestion_service.store_parsed_activity_result(hc, db)
        db.commit()

        gps = _make_parsed(
            name="GPS Crash",
            start_hhmm=(17, 6),
            duration_seconds=3900.0,
            distance=3900,
            with_gps=True,
            source_kind="upload",
            content_hash="gps-crash",
        )
        with (
            patch.object(activity_crud, "create_activity", side_effect=RuntimeError("boom")),
            pytest.raises(RuntimeError, match="boom"),
        ):
            ingestion_service.store_parsed_activity_result(gps, db)

        rows = _all_user_activities(db)
        assert len(rows) == 1
        assert rows[0].id == r_hc.activity.id

    @patch("modules.activities.activity.ingestion_service.activity_event_publishers")
    def test_multiple_overlapping_gps_and_non_gps_rejects_incoming_without_mutations(self, mock_pub, db):
        # Insert a legacy GPS-less record directly first, then a GPS record directly
        legacy = _make_parsed(
            name="Legacy Non-GPS",
            start_hhmm=(17, 6),
            duration_seconds=3600.0,
            distance=3500,
            with_gps=False,
            google_health_activity_id="legacy-hc",
            source_kind="google_health",
        )
        gps = _make_parsed(
            name="Existing GPS",
            start_hhmm=(17, 6),
            duration_seconds=3600.0,
            distance=3600,
            with_gps=True,
            source_kind="upload",
            content_hash="existing-gps",
        )
        created_legacy = activity_crud.create_activity(legacy.activity, db)
        created_gps = activity_crud.create_activity(gps.activity, db)
        for contributor_stream in gps.components["streams"]:
            activity_streams_integration._store_streams(
                [
                    activity_streams_contracts.ActivityStreamsCreate(
                        activity_id=created_gps.id,
                        stream_type=contributor_stream.stream_type,
                        stream_waypoints=contributor_stream.stream_waypoints,
                        strava_activity_stream_id=None,
                    )
                ],
                created_gps,
                db,
            )
        db.commit()

        incoming = _make_parsed(
            name="Incoming Third",
            start_hhmm=(17, 7),
            duration_seconds=3700.0,
            distance=3700,
            with_gps=True,
            source_kind="upload",
            content_hash="incoming-third",
        )
        res = ingestion_service.store_parsed_activity_result(incoming, db)
        assert res.already_stored is True
        assert res.activity.id == created_gps.id
        mock_pub.publish_activity_deleted.assert_not_called()

        rows = _all_user_activities(db)
        assert {r.id for r in rows} == {created_legacy.id, created_gps.id}
