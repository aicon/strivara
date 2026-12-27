"""Phase 3 tests: indoor / GPS-less activity ingestion, calorie guard, GPS grace window, and missing OAuth scopes."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

import core.cryptography as core_cryptography
import core.database as core_database
import model_registry as orm_model_registry
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity_streams.constants as activity_streams_constants
import modules.activities.activity_streams.integration_service as activity_streams_integration
import modules.activities.computation as activities_computation
import modules.google_health.activity_utils as gh_activity_utils
import modules.google_health.api_client as gh_api_client
import modules.google_health.schema as gh_schema
import modules.google_health.utils as gh_utils
import modules.users.users.models as users_models
import modules.users.users.schema as users_schema
import modules.users.users_integrations.crud as user_integrations_crud
import modules.users.users_integrations.schema as user_integrations_schema
import modules.users.users_privacy_settings.models as users_privacy_models


@pytest.fixture
def sqlite_session_factory():
    """In-memory SQLite database with all ORM tables and a seeded user + privacy + integrations."""
    orm_model_registry.import_all_models()
    engine = create_engine("sqlite:///:memory:")
    core_database.Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)

    with factory() as db:
        user = users_models.Users(
            id=1,
            email="athlete@example.com",
            username="athlete",
            name="Test Athlete",
            access_type="regular",
            active=True,
            preferred_language="en",
            gender="male",
            units="metric",
            height=178,
            max_heart_rate=188,
            first_day_of_week="monday",
            currency="euro",
            timezone="Europe/Budapest",
        )
        db.add(user)
        db.add(
            users_privacy_models.UsersPrivacySettings(
                user_id=1,
                default_activity_visibility="public",
            )
        )
        db.commit()
        user_integrations_crud.create_user_integrations(1, db)
        user_integrations_crud.link_google_health_account(
            1,
            access_token="access-tok",
            refresh_token="refresh-tok",
            expires_at=datetime.now(UTC) + timedelta(hours=1),
            scopes=" ".join(gh_utils.OAUTH_SCOPES),
            db=db,
        )

    @contextmanager
    def _session_local():
        session: Session = factory()
        try:
            yield session
        finally:
            session.close()

    return factory, _session_local


class TestProtobufDurationAndMetadataExtraction:
    """Verify protobuf duration parsing and camelCase/snake_case exercise metadata extraction."""

    def test_parse_protobuf_duration_seconds(self):
        assert gh_api_client.parse_protobuf_duration_seconds("2700s") == 2700.0
        assert gh_api_client.parse_protobuf_duration_seconds("1845.5s") == 1845.5
        assert gh_api_client.parse_protobuf_duration_seconds({"seconds": 2700, "nanos": 500_000_000}) == 2700.5
        assert gh_api_client.parse_protobuf_duration_seconds(1200) == 1200.0
        assert gh_api_client.parse_protobuf_duration_seconds("-5s") is None
        assert gh_api_client.parse_protobuf_duration_seconds("not-a-duration") is None
        assert gh_api_client.parse_protobuf_duration_seconds(None) is None

    def test_extract_exercise_metadata_camel_case_and_versa4_tracker(self):
        point = {
            "name": "users/me/dataTypes/exercise/dataPoints/ex-strength-1",
            "dataSource": {
                "platform": "FITBIT",
                "device": {"displayName": "Versa 4"},
            },
            "exercise": {
                "exerciseType": "STRENGTH_TRAINING",
                "displayName": "Upper Body Weights",
                "activeDuration": "2700s",
                "interval": {
                    "startTime": "2026-12-20T09:00:00Z",
                    "endTime": "2026-12-20T09:50:00Z",
                },
                "metricsSummary": {
                    "caloriesKcal": 385,
                    "distanceMillimeters": "0",
                    "steps": "1420",
                    "averageHeartRateBeatsPerMinute": 124.6,
                    "averageSpeedMillimetersPerSecond": 0,
                    "averagePaceSecondsPerMeter": 0,
                    "elevationGainMillimeters": 0,
                },
            },
        }

        meta = gh_api_client.extract_exercise_metadata(point)

        assert meta.exercise_id == "ex-strength-1"
        assert meta.exercise_type == "STRENGTH_TRAINING"
        assert meta.display_name == "Upper Body Weights"
        assert meta.calories_kcal == 385
        assert meta.distance_mm == 0.0
        assert meta.active_duration_seconds == 2700.0
        assert meta.steps == 1420
        assert meta.average_hr_bpm == 125
        assert meta.tracker_manufacturer == "Fitbit"
        assert meta.tracker_model == "Versa 4"

    def test_extract_exercise_metadata_snake_case_fallback(self):
        point = {
            "name": "users/me/dataTypes/exercise/dataPoints/ex-tread-1",
            "data_source": {
                "device": {"display_name": "Fitbit Charge 6"},
            },
            "exercise": {
                "exercise_type": "RUNNING_TREADMILL",
                "display_name": "Treadmill Run",
                "active_duration": "1800s",
                "interval": {
                    "start_time": "2026-12-20T10:00:00Z",
                    "end_time": "2026-12-20T10:30:00Z",
                },
                "metrics_summary": {
                    "calories_kcal": 400,
                    "distance_millimeters": 5_000_000,
                    "average_heart_rate_beats_per_minute": 152,
                    "average_speed_millimeters_per_second": 2777.8,
                    "average_pace_seconds_per_meter": 0.36,
                    "elevation_gain_millimeters": 50_000,
                },
            },
        }

        meta = gh_api_client.extract_exercise_metadata(point)

        assert meta.calories_kcal == 400
        assert meta.distance_mm == 5_000_000.0
        assert meta.active_duration_seconds == 1800.0
        assert meta.average_hr_bpm == 152
        assert meta.average_speed_mm_s == 2777.8
        assert meta.average_pace_s_m == 0.36
        assert meta.elevation_gain_mm == 50_000.0
        assert meta.tracker_manufacturer == "Fitbit"
        assert meta.tracker_model == "Charge 6"


class TestIndoorCalorieGuard:
    """Verify 3-tier calorie guard preserves indoor treadmill/walking Fitbit calories."""

    def test_treadmill_zero_distance_preserves_measured_400_kcal(self):
        res = activities_computation.verify_and_resolve_calories(
            400,
            activity_type=40,  # Treadmill
            distance_m=0.0,
            moving_seconds=2700.0,
            weight_kg=75.0,
            avg_hr=148.0,
            tracker_manufacturer="Fitbit",
        )
        assert res.calories == 400
        assert res.status == "accepted"
        assert res.estimated_calories > 250  # HR/MET fallback, NOT ~55-70 BMR

    def test_treadmill_zero_distance_missing_raw_uses_hr_met_not_bmr(self):
        res = activities_computation.verify_and_resolve_calories(
            None,
            activity_type=40,  # Treadmill
            distance_m=0.0,
            moving_seconds=2700.0,
            weight_kg=75.0,
            avg_hr=150.0,
            tracker_manufacturer="Fitbit",
        )
        assert res.status == "generated"
        assert res.calories >= 300

    def test_indoor_walking_zero_distance_preserves_measured_calories(self):
        res = activities_computation.verify_and_resolve_calories(
            240,
            activity_type=31,  # Indoor walking
            distance_m=0.0,
            moving_seconds=2700.0,
            weight_kg=75.0,
            avg_hr=112.0,
            tracker_manufacturer="Fitbit",
        )
        assert res.calories == 240
        assert res.status == "accepted"
        assert res.estimated_calories >= 150

    def test_treadmill_5000m_preserves_measured_400_kcal(self):
        res = activities_computation.verify_and_resolve_calories(
            400,
            activity_type=40,  # Treadmill
            distance_m=5000.0,
            moving_seconds=1800.0,
            weight_kg=75.0,
            avg_hr=152.0,
            tracker_manufacturer="Fitbit",
        )
        assert res.calories == 400
        assert res.status == "accepted"

    def test_indoor_zero_distance_rejects_excessive_15000_kcal(self):
        for manuf in ("Fitbit", "Garmin", "Unknown"):
            res = activities_computation.verify_and_resolve_calories(
                15000,
                activity_type=40,  # Treadmill
                distance_m=0.0,
                moving_seconds=3600.0,
                weight_kg=75.0,
                avg_hr=145.0,
                tracker_manufacturer=manuf,
            )
            assert res.status == "recalculated"
            assert res.calories == res.estimated_calories
            assert res.calories < 15000


class TestIndoorActivityIngestionAndGraceWindow:
    """End-to-end tests for indoor ingestion (ingest_parsed_activity + HR stream) and GPS_GRACE_WINDOW."""

    def _run_sync(
        self,
        session_local,
        exercises: list[dict],
        *,
        tcx_side_effect=None,
        hr_samples: list[tuple[datetime, int]] | None = None,
        has_location_scope: bool = True,
    ):
        fake_client = MagicMock(spec=gh_api_client.GoogleHealthApiClient)
        fake_client.verify_identity.return_value = {"userId": "u1"}
        fake_client.list_exercises.return_value = exercises
        fake_client.has_location_scope.return_value = has_location_scope
        fake_client.list_heart_rates_for_interval.return_value = list(hr_samples or [])
        if tcx_side_effect is not None:
            fake_client.export_exercise_tcx.side_effect = tcx_side_effect
        else:
            fake_client.export_exercise_tcx.side_effect = gh_api_client.GoogleHealthApiError("No TCX", status_code=404)

        with (
            patch.object(gh_activity_utils, "SessionLocal", session_local),
            patch.object(gh_activity_utils, "_build_client_for_user", return_value=fake_client),
            patch(
                "modules.activities.activity.event_publishers.publish_activity_created",
            ),
        ):
            now = datetime.now(UTC)
            return gh_activity_utils.get_user_google_health_activities_by_dates(
                now - timedelta(days=1),
                now,
                user_id=1,
            )

    def test_strength_training_full_import_with_hr_stream_and_active_duration(self, sqlite_session_factory):
        factory, session_local = sqlite_session_factory
        start = datetime.now(UTC) - timedelta(minutes=55)
        end = start + timedelta(minutes=50)  # 3000s elapsed
        hr_samples = [
            (start + timedelta(minutes=5), 118),
            (start + timedelta(minutes=20), 142),
            (start + timedelta(minutes=35), 160),
        ]
        point = {
            "name": "users/me/dataTypes/exercise/dataPoints/ex-strength-full",
            "dataSource": {"device": {"displayName": "Versa 4"}},
            "exercise": {
                "exerciseType": "STRENGTH_TRAINING",
                "displayName": "Strength Session",
                "activeDuration": "2700s",
                "interval": {
                    "startTime": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "endTime": end.strftime("%Y-%m-%dT%H:%M:%SZ"),
                },
                "metricsSummary": {
                    "caloriesKcal": 390,
                    "steps": 850,
                    "averageHeartRateBeatsPerMinute": 135,
                },
            },
        }

        created = self._run_sync(session_local, [point], hr_samples=hr_samples)

        assert created is not None and len(created) == 1
        act = created[0]
        assert act.google_health_activity_id == "ex-strength-full"
        assert act.name == "Strength Session"
        assert act.distance == 0
        assert act.total_elapsed_time == pytest.approx(3000.0, abs=1.0)
        assert act.total_timer_time == pytest.approx(2700.0, abs=1.0)
        assert act.calories == 390
        assert act.average_hr == 140  # round((118 + 142 + 160) / 3)
        assert act.max_hr == 160
        assert act.average_speed is None
        assert act.pace is None
        assert act.timezone == "Europe/Budapest"
        assert act.tracker_manufacturer == "Fitbit"
        assert act.tracker_model == "Versa 4"

        with factory() as db:
            hr_stream = activity_streams_integration.get_stream_for_derivation(
                act.id, activity_streams_constants.STREAM_TYPE_HR, db
            )
            assert hr_stream is not None
            assert len(hr_stream.stream_waypoints) == 3
            assert [wp["hr"] for wp in hr_stream.stream_waypoints] == [118, 142, 160]

    def test_treadmill_distance_zero_and_5000_preserve_400_kcal(self, sqlite_session_factory):
        _, session_local = sqlite_session_factory
        base = datetime.now(UTC) - timedelta(hours=5)

        tread_zero = {
            "name": "users/me/dataTypes/exercise/dataPoints/ex-tread-0",
            "dataSource": {"device": {"displayName": "Versa 4"}},
            "exercise": {
                "exerciseType": "RUNNING_TREADMILL",
                "displayName": "Treadmill Zero",
                "activeDuration": "2700s",
                "interval": {
                    "startTime": base.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "endTime": (base + timedelta(minutes=45)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                },
                "metricsSummary": {
                    "caloriesKcal": 400,
                    "distanceMillimeters": 0,
                    "averageHeartRateBeatsPerMinute": 148,
                },
            },
        }
        tread_5k = {
            "name": "users/me/dataTypes/exercise/dataPoints/ex-tread-5k",
            "dataSource": {"device": {"displayName": "Versa 4"}},
            "exercise": {
                "exerciseType": "RUNNING_TREADMILL",
                "displayName": "Treadmill 5K",
                "activeDuration": "1800s",
                "interval": {
                    "startTime": (base + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "endTime": (base + timedelta(hours=2, minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                },
                "metricsSummary": {
                    "caloriesKcal": 400,
                    "distanceMillimeters": 5_000_000,
                    "averageHeartRateBeatsPerMinute": 155,
                },
            },
        }

        created = self._run_sync(session_local, [tread_zero, tread_5k])

        assert created is not None and len(created) == 2
        by_id = {a.google_health_activity_id: a for a in created}

        a0 = by_id["ex-tread-0"]
        assert a0.distance == 0
        assert a0.calories == 400
        assert a0.average_speed is None
        assert a0.pace is None

        a5 = by_id["ex-tread-5k"]
        assert a5.distance == 5000
        assert a5.calories == 400
        assert a5.average_speed == pytest.approx(5000.0 / 1800.0, rel=1e-3)
        assert a5.pace == pytest.approx(1800.0 / 5000.0, rel=1e-3)

    def test_gps_grace_window_defers_fresh_outdoor_running_without_reserving_dedup(self, sqlite_session_factory):
        factory, session_local = sqlite_session_factory
        now = datetime.now(UTC)
        fresh_end = now - timedelta(minutes=30)
        fresh_start = fresh_end - timedelta(minutes=30)

        fresh_run = {
            "name": "users/me/dataTypes/exercise/dataPoints/ex-fresh-run",
            "exercise": {
                "exerciseType": "RUNNING",
                "displayName": "Morning Run",
                "activeDuration": "1800s",
                "interval": {
                    "startTime": fresh_start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "endTime": fresh_end.strftime("%Y-%m-%dT%H:%M:%SZ"),
                },
                "metricsSummary": {"caloriesKcal": 350, "distanceMillimeters": 5_000_000},
            },
        }

        created = self._run_sync(session_local, [fresh_run])

        assert created == []
        with factory() as db:
            assert activity_integration.get_activity_by_google_health_id("ex-fresh-run", 1, db) is None

    def test_gps_grace_window_imports_expired_outdoor_running_and_fresh_indoor(self, sqlite_session_factory):
        factory, session_local = sqlite_session_factory
        now = datetime.now(UTC)

        expired_end = now - timedelta(hours=3)
        expired_start = expired_end - timedelta(minutes=40)
        expired_run = {
            "name": "users/me/dataTypes/exercise/dataPoints/ex-expired-run",
            "exercise": {
                "exerciseType": "RUNNING",
                "displayName": "Old GPS-less Run",
                "activeDuration": "2400s",
                "interval": {
                    "startTime": expired_start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "endTime": expired_end.strftime("%Y-%m-%dT%H:%M:%SZ"),
                },
                "metricsSummary": {"caloriesKcal": 420, "distanceMillimeters": 6_000_000},
            },
        }

        fresh_indoor_end = now - timedelta(minutes=10)
        fresh_indoor_start = fresh_indoor_end - timedelta(minutes=45)
        fresh_strength = {
            "name": "users/me/dataTypes/exercise/dataPoints/ex-fresh-strength",
            "exercise": {
                "exerciseType": "STRENGTH_TRAINING",
                "displayName": "Gym",
                "activeDuration": "2700s",
                "interval": {
                    "startTime": fresh_indoor_start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "endTime": fresh_indoor_end.strftime("%Y-%m-%dT%H:%M:%SZ"),
                },
                "metricsSummary": {"caloriesKcal": 310},
            },
        }

        created = self._run_sync(session_local, [expired_run, fresh_strength])

        assert created is not None and len(created) == 2
        ids = {a.google_health_activity_id for a in created}
        assert ids == {"ex-expired-run", "ex-fresh-strength"}
        with factory() as db:
            assert activity_integration.get_activity_by_google_health_id("ex-expired-run", 1, db) is not None
            assert activity_integration.get_activity_by_google_health_id("ex-fresh-strength", 1, db) is not None

    def test_fresh_outdoor_running_imports_immediately_when_location_scope_403(self, sqlite_session_factory):
        _, session_local = sqlite_session_factory
        now = datetime.now(UTC)
        fresh_end = now - timedelta(minutes=20)
        fresh_start = fresh_end - timedelta(minutes=25)
        fresh_run = {
            "name": "users/me/dataTypes/exercise/dataPoints/ex-run-no-loc-scope",
            "exercise": {
                "exerciseType": "RUNNING",
                "displayName": "Run Without Location Scope",
                "activeDuration": "1500s",
                "interval": {
                    "startTime": fresh_start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "endTime": fresh_end.strftime("%Y-%m-%dT%H:%M:%SZ"),
                },
                "metricsSummary": {"caloriesKcal": 280},
            },
        }

        created = self._run_sync(
            session_local,
            [fresh_run],
            tcx_side_effect=gh_api_client.GoogleHealthApiError("Forbidden", status_code=403),
        )

        assert created is not None and len(created) == 1
        assert created[0].google_health_activity_id == "ex-run-no-loc-scope"

    def test_build_indoor_parsed_activity_truncates_fractional_seconds(self):
        meta = gh_api_client.ExerciseMetadata(
            resource_name="users/me/dataTypes/exercise/dataPoints/ex-frac-1",
            exercise_id="ex-frac-1",
            exercise_type="STRENGTH_TRAINING",
            display_name="Fractional Time Workout",
            start_time="2026-12-20T09:00:00.987654Z",
            end_time="2026-12-20T10:45:12.654321+01:00",
            active_duration_seconds=2700.0,
            calories_kcal=350,
        )
        parsed = gh_activity_utils._build_indoor_parsed_activity(1, meta, [])
        assert parsed is not None
        assert parsed.activity.start_time.microsecond == 0
        assert parsed.activity.end_time.microsecond == 0
        assert parsed.activity.start_time == datetime(2026, 12, 20, 9, 0, 0, tzinfo=UTC)
        assert parsed.activity.end_time == datetime(2026, 12, 20, 9, 45, 12, tzinfo=UTC)

    def test_gpsless_200_tcx_calls_list_heart_rates_only_once(self, sqlite_session_factory):
        factory, session_local = sqlite_session_factory
        start = datetime.now(UTC) - timedelta(hours=3)
        end = start + timedelta(minutes=45)
        point = {
            "name": "users/me/dataTypes/exercise/dataPoints/ex-gpsless-tcx-200",
            "dataSource": {"device": {"displayName": "Versa 4"}},
            "exercise": {
                "exerciseType": "STRENGTH_TRAINING",
                "displayName": "Indoor Strength",
                "activeDuration": "2700s",
                "interval": {
                    "startTime": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "endTime": end.strftime("%Y-%m-%dT%H:%M:%SZ"),
                },
                "metricsSummary": {"caloriesKcal": 320},
            },
        }
        gpsless_tcx = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<TrainingCenterDatabase xmlns="http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2">'
            '<Activities><Activity Sport="Other">'
            f"<Id>{start.strftime('%Y-%m-%dT%H:%M:%SZ')}</Id>"
            f'<Lap StartTime="{start.strftime("%Y-%m-%dT%H:%M:%SZ")}">'
            "<TotalTimeSeconds>2700</TotalTimeSeconds>"
            "<DistanceMeters>0</DistanceMeters>"
            "<Calories>320</Calories>"
            "<Intensity>Active</Intensity>"
            "<TriggerMethod>Manual</TriggerMethod>"
            "<Track>"
            f"<Trackpoint><Time>{start.strftime('%Y-%m-%dT%H:%M:%SZ')}</Time></Trackpoint>"
            "</Track>"
            "</Lap></Activity></Activities></TrainingCenterDatabase>"
        )

        client = gh_api_client.GoogleHealthApiClient(
            access_token="tok",
            scopes=" ".join(gh_utils.OAUTH_SCOPES),
        )
        tcx_resp = MagicMock()
        tcx_resp.status_code = 200
        tcx_resp.text = gpsless_tcx

        hr_sample_ts = start + timedelta(minutes=10)
        with (
            patch.object(gh_activity_utils, "SessionLocal", session_local),
            patch.object(gh_activity_utils, "_build_client_for_user", return_value=client),
            patch.object(client, "verify_identity", return_value={"userId": "u1"}),
            patch.object(client, "list_exercises", return_value=[point]),
            patch.object(client, "_get", return_value=tcx_resp),
            patch.object(client, "list_heart_rates", return_value=[(hr_sample_ts, 132)]) as mock_list_hr,
            patch("modules.activities.activity.event_publishers.publish_activity_created"),
        ):
            now = datetime.now(UTC)
            created = gh_activity_utils.get_user_google_health_activities_by_dates(
                now - timedelta(days=1),
                now,
                user_id=1,
            )

        assert mock_list_hr.call_count == 1
        assert created is not None and len(created) == 1
        assert created[0].google_health_activity_id == "ex-gpsless-tcx-200"
        with factory() as db:
            hr_stream = activity_streams_integration.get_stream_for_derivation(
                created[0].id, activity_streams_constants.STREAM_TYPE_HR, db
            )
            assert hr_stream is not None
            assert [wp["hr"] for wp in hr_stream.stream_waypoints] == [132]


class TestGeneralizedMissingScopes:
    """Verify get_missing_scope_keys and backwards compatibility with missing_sleep_scope."""

    def test_unlinked_user_has_no_missing_scopes(self):
        unlinked = user_integrations_schema.UsersIntegrationsRead(id=1, user_id=1)
        assert gh_utils.get_missing_scope_keys(None) == []
        assert gh_utils.get_missing_scope_keys(unlinked) == []
        assert gh_utils.is_missing_sleep_scope(unlinked) is False

    def test_linked_user_missing_location_and_sleep(self):
        tok = core_cryptography.encrypt_token_fernet("tok")
        integrations = user_integrations_schema.UsersIntegrationsRead(
            id=1,
            user_id=1,
            google_health_token=tok,
            google_health_scopes=f"{gh_utils.ACTIVITY_SCOPE} {gh_utils.METRICS_SCOPE}",
        )
        assert gh_utils.get_missing_scope_keys(integrations) == ["location", "sleep"]
        assert gh_utils.is_missing_sleep_scope(integrations) is True

    def test_linked_user_with_all_scopes_has_empty_missing_list(self):
        tok = core_cryptography.encrypt_token_fernet("tok")
        integrations = user_integrations_schema.UsersIntegrationsRead(
            id=1,
            user_id=1,
            google_health_token=tok,
            google_health_scopes=" ".join(gh_utils.OAUTH_SCOPES),
        )
        assert gh_utils.get_missing_scope_keys(integrations) == []
        assert gh_utils.is_missing_sleep_scope(integrations) is False

    def test_schemas_support_both_missing_scopes_and_missing_sleep_scope(self):
        cfg = gh_schema.GoogleHealthConfigResponse(
            has_server_client=True,
            has_user_client=False,
            redirect_uri="https://example.com/google-health/callback",
            scopes=list(gh_utils.OAUTH_SCOPES),
            missing_sleep_scope=True,
            missing_scopes=["location", "sleep"],
        )
        assert cfg.missing_sleep_scope is True
        assert cfg.missing_scopes == ["location", "sleep"]

        me = users_schema.UsersMe(
            id=1,
            name="Test",
            username="test",
            email="test@example.com",
            access_type=users_schema.UserAccessType.REGULAR,
            active=True,
            is_google_health_linked=1,
            google_health_missing_sleep_scope=True,
            google_health_missing_scopes=["location", "sleep"],
        )
        assert me.google_health_missing_sleep_scope is True
        assert me.google_health_missing_scopes == ["location", "sleep"]


class TestGoogleHealthStepsAndRefresh:
    """Verify steps -> total_cycles mapping, GPS-less TCX INFO log, and best-effort refresh steps sync."""

    def test_build_indoor_parsed_activity_sets_total_cycles_for_foot_sports_only(self):
        walk_meta = gh_api_client.ExerciseMetadata(
            resource_name="users/me/dataTypes/exercise/dataPoints/w1",
            exercise_id="w1",
            exercise_type="WALKING",
            display_name="Afternoon Walk",
            start_time="2026-12-27T12:09:00Z",
            end_time="2026-12-27T12:15:00Z",
            calories_kcal=34,
            distance_mm=260_000.0,
            steps=424,
        )
        walk_parsed = gh_activity_utils._build_indoor_parsed_activity(1, walk_meta, [])
        assert walk_parsed is not None
        assert walk_parsed.activity.total_cycles == 424
        assert walk_parsed.activity.import_info is not None
        assert walk_parsed.activity.import_info["steps"] == 424

        ride_meta = gh_api_client.ExerciseMetadata(
            resource_name="users/me/dataTypes/exercise/dataPoints/r1",
            exercise_id="r1",
            exercise_type="BIKING",
            display_name="Ride",
            start_time="2026-12-27T12:09:00Z",
            end_time="2026-12-27T12:45:00Z",
            calories_kcal=250,
            distance_mm=10_000_000.0,
            steps=100,
        )
        ride_parsed = gh_activity_utils._build_indoor_parsed_activity(1, ride_meta, [])
        assert ride_parsed is not None
        assert ride_parsed.activity.total_cycles is None
        assert ride_parsed.activity.import_info is not None
        assert ride_parsed.activity.import_info["steps"] == 100

    def test_ingest_tcx_fills_missing_total_cycles_for_foot_sport_without_overwriting(self):
        created_missing = MagicMock()
        created_missing.id = 10
        created_missing.total_cycles = None
        created_missing.model_copy.return_value = MagicMock(id=10, total_cycles=424)
        fake_result = MagicMock(created=[created_missing], already_stored=[])
        valid_tcx = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<TrainingCenterDatabase xmlns="http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2">'
            "<Activities/></TrainingCenterDatabase>"
        )
        with (
            patch.object(gh_activity_utils, "SessionLocal") as mock_session_cls,
            patch.object(
                gh_activity_utils.activity_ingestion_integration,
                "ingest_activity_file_result",
                return_value=fake_result,
            ),
            patch.object(
                gh_activity_utils.activity_integration,
                "set_activity_total_cycles_if_missing",
                return_value=True,
            ) as mock_set,
        ):
            mock_db = MagicMock()
            mock_session_cls.return_value.__enter__.return_value = mock_db
            out = gh_activity_utils._ingest_tcx_for_exercise(
                1,
                "ex-tcx-1",
                valid_tcx,
                activity_name="Walk",
                activity_type=11,
                steps=424,
            )
            assert out is not None
            assert out.created[0].total_cycles == 424
            mock_set.assert_called_once_with(10, 424, mock_db)
            mock_db.commit.assert_called_once()

        created_existing = MagicMock()
        created_existing.id = 11
        created_existing.total_cycles = 500
        fake_existing_result = MagicMock(created=[created_existing], already_stored=[])
        with (
            patch.object(gh_activity_utils, "SessionLocal") as mock_session_cls,
            patch.object(
                gh_activity_utils.activity_ingestion_integration,
                "ingest_activity_file_result",
                return_value=fake_existing_result,
            ),
            patch.object(
                gh_activity_utils.activity_integration,
                "set_activity_total_cycles_if_missing",
            ) as mock_set,
        ):
            mock_db = MagicMock()
            mock_session_cls.return_value.__enter__.return_value = mock_db
            out = gh_activity_utils._ingest_tcx_for_exercise(
                1,
                "ex-tcx-2",
                valid_tcx,
                activity_name="Walk",
                activity_type=11,
                steps=424,
            )
            assert out is not None
            assert out.created[0].total_cycles == 500
            mock_set.assert_not_called()

    def test_gps_less_tcx_200_logs_safe_info(self, sqlite_session_factory, caplog):
        import logging

        _, session_local = sqlite_session_factory
        start = datetime.now(UTC) - timedelta(hours=5)
        end = start + timedelta(minutes=10)
        point = {
            "name": "users/me/dataTypes/exercise/dataPoints/ex-no-gps-200",
            "exercise": {
                "exerciseType": "WALKING",
                "displayName": "No GPS Walk",
                "interval": {
                    "startTime": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "endTime": end.strftime("%Y-%m-%dT%H:%M:%SZ"),
                },
                "metricsSummary": {"caloriesKcal": 34, "distanceMillimeters": 260_000, "steps": 424},
            },
        }
        empty_tcx = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<TrainingCenterDatabase xmlns="http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2"/>'
        )
        fake_client = MagicMock(spec=gh_api_client.GoogleHealthApiClient)
        fake_client.verify_identity.return_value = {"userId": "u1"}
        fake_client.list_exercises.return_value = [point]
        fake_client.has_location_scope.return_value = True
        fake_client.export_exercise_tcx.return_value = (empty_tcx, 0)
        fake_client.list_heart_rates_for_interval.return_value = []

        with (
            caplog.at_level(logging.INFO),
            patch.object(gh_activity_utils, "SessionLocal", session_local),
            patch.object(gh_activity_utils, "_build_client_for_user", return_value=fake_client),
            patch("modules.activities.activity.event_publishers.publish_activity_created"),
        ):
            gh_activity_utils.get_user_google_health_activities_by_dates(
                datetime.now(UTC) - timedelta(days=1),
                datetime.now(UTC),
                user_id=1,
            )

        assert any(
            "returned 200 without GPS trackpoints" in rec.message
            and "ex-no-gps-200" in rec.message
            and "has_gps=False" in rec.message
            and f"tcx_len={len(empty_tcx)}" in rec.message
            for rec in caplog.records
        )

    def test_provider_refresh_runs_best_effort_daily_steps_and_isolates_failure(self):
        import modules.google_health.provider_registry as gh_provider_registry

        now = datetime(2026, 12, 27, 15, 0, tzinfo=UTC)
        summary = MagicMock()
        fake_ui = MagicMock(google_health_token="enc")
        fake_client = MagicMock()

        with (
            patch.object(
                gh_provider_registry.google_health_activity_utils,
                "get_user_google_health_activities_by_dates_summary",
                return_value=summary,
            ),
            patch.object(gh_provider_registry, "SessionLocal") as mock_session_cls,
            patch.object(
                gh_provider_registry.user_integrations_crud,
                "get_user_integrations_by_user_id",
                return_value=fake_ui,
            ),
            patch.object(
                gh_provider_registry.google_health_activity_utils,
                "build_client_for_user",
                return_value=fake_client,
            ),
            patch.object(
                gh_provider_registry.google_health_health_utils,
                "fetch_and_process_steps_by_dates",
                side_effect=RuntimeError("missing metrics scope"),
            ) as mock_steps,
        ):
            mock_session_cls.return_value.__enter__.return_value = MagicMock()
            result = gh_provider_registry._fetch_window(1, now - timedelta(hours=12), now)

        assert result is summary
        mock_steps.assert_called_once_with(fake_client, (now - timedelta(days=1)).date(), now.date(), 1)
