"""Unit tests for Google Health API v4 Phase 2 daily health sync and source priority."""

from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

import core.exceptions as core_exceptions
import model_registry as orm_model_registry
import modules.google_health.api_client as api_client
import modules.google_health.health_utils as gh_health_utils
import modules.google_health.scheduled_jobs as gh_scheduled_jobs
import modules.google_health.utils as gh_utils
import modules.health.health_sleep.models as health_sleep_models
import modules.health.health_sleep.schema as health_sleep_schema
import modules.health.health_steps.models as health_steps_models
import modules.health.health_steps.schema as health_steps_schema
import modules.health.health_weight.models as health_weight_models
import modules.health.health_weight.schema as health_weight_schema
import modules.users.users.models as users_models


def _mock_response(status_code: int = 200, payload: dict | None = None, headers: dict | None = None) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.headers = headers or {}
    resp.json.return_value = payload if payload is not None else {}
    resp.text = str(payload or "")
    return resp


class TestGoogleHealthApiClientPhase2:
    """Tests for Google Health v4 dailyRollUp, reconcile endpoints, conversions, and 403 fallback."""

    def test_daily_steps_chunks_over_90_days_and_parses_int64_strings(self):
        session = MagicMock()
        session.post.side_effect = [
            _mock_response(
                200,
                {
                    "rollupDataPoints": [
                        {
                            "civilStartTime": {"date": {"year": 2026, "month": 1, "day": 1}, "time": {}},
                            "steps": {"countSum": "10423"},
                        }
                    ]
                },
            ),
            _mock_response(
                200,
                {
                    "rollupDataPoints": [
                        {
                            "civilStartTime": "2026-04-15T00:00:00",
                            "steps": {"countSum": "8250"},
                        }
                    ]
                },
            ),
        ]
        client = api_client.GoogleHealthApiClient("tok", session=session, scopes=" ".join(gh_utils.OAUTH_SCOPES))
        result = client.list_daily_steps(date(2026, 1, 1), date(2026, 4, 30))

        assert session.post.call_count == 2
        first_body = session.post.call_args_list[0].kwargs["json"]
        second_body = session.post.call_args_list[1].kwargs["json"]
        assert first_body["windowSizeDays"] == 1
        assert first_body["range"]["start"] == {
            "date": {"year": 2026, "month": 1, "day": 1},
            "time": {"hours": 0, "minutes": 0, "seconds": 0},
        }
        assert first_body["range"]["end"] == {
            "date": {"year": 2026, "month": 4, "day": 1},
            "time": {"hours": 0, "minutes": 0, "seconds": 0},
        }
        assert second_body["range"]["start"]["date"] == {"year": 2026, "month": 4, "day": 1}
        assert second_body["range"]["end"]["date"] == {"year": 2026, "month": 5, "day": 1}
        assert result == {date(2026, 1, 1): 10423, date(2026, 4, 15): 8250}

    def test_sleep_reconcile_selects_main_sleep_and_converts_stages(self):
        session = MagicMock()
        session.get.side_effect = [
            _mock_response(
                200,
                {
                    "dataPoints": [
                        {
                            "name": "users/me/dataTypes/sleep/dataPoints/nap-1",
                            "sleep": {
                                "type": "NAP",
                                "metadata": {"mainSleep": False},
                                "interval": {
                                    "startTime": "2026-04-10T13:00:00Z",
                                    "endTime": "2026-04-10T13:30:00Z",
                                    "civilStartTime": "2026-04-10T15:00:00",
                                    "civilEndTime": "2026-04-10T15:30:00",
                                },
                                "summary": {"minutesAsleep": "30"},
                            },
                        },
                        {
                            "name": "users/me/dataTypes/sleep/dataPoints/main-1",
                            "sleep": {
                                "type": "STAGES",
                                "metadata": {"mainSleep": True},
                                "interval": {
                                    "startTime": "2026-04-09T21:00:00Z",
                                    "endTime": "2026-04-10T05:00:00Z",
                                    "civilStartTime": "2026-04-09T23:00:00",
                                    "civilEndTime": "2026-04-10T07:00:00",
                                },
                                "summary": {
                                    "minutesAsleep": "440",
                                    "minutesAwake": "40",
                                    "stagesSummary": [
                                        {"type": "DEEP", "minutes": "90"},
                                        {"type": "LIGHT", "minutes": "250"},
                                        {"type": "REM", "minutes": "100"},
                                        {"type": "AWAKE", "minutes": "40", "count": "3"},
                                    ],
                                },
                                "stages": [
                                    {
                                        "type": "DEEP",
                                        "startTime": "2026-04-09T21:30:00Z",
                                        "endTime": "2026-04-09T23:00:00Z",
                                    }
                                ],
                            },
                        },
                    ]
                },
            )
        ]
        client = api_client.GoogleHealthApiClient("tok", session=session, scopes=" ".join(gh_utils.OAUTH_SCOPES))
        sleeps = client.list_sleep_sessions(date(2026, 4, 10), date(2026, 4, 10))

        assert date(2026, 4, 10) in sleeps
        rec = sleeps[date(2026, 4, 10)]
        assert rec["google_health_sleep_id"] == "main-1"
        assert rec["total_sleep_seconds"] == 440 * 60
        assert rec["nap_time_seconds"] == 30 * 60
        assert rec["deep_sleep_seconds"] == 90 * 60
        assert rec["light_sleep_seconds"] == 250 * 60
        assert rec["rem_sleep_seconds"] == 100 * 60
        assert rec["awake_sleep_seconds"] == 40 * 60
        assert rec["awake_count"] == 3
        assert len(rec["sleep_stages"]) == 1
        assert rec["sleep_stages"][0]["stage_type"] == 0
        assert rec["sleep_stages"][0]["duration_seconds"] == 5400

    def test_weight_grams_height_mm_and_skin_temp_deviation(self):
        session = MagicMock()
        session.get.side_effect = [
            _mock_response(
                200,
                {
                    "dataPoints": [
                        {
                            "weight": {
                                "weightGrams": "81500",
                                "sampleTime": {"civilTime": "2026-04-10T07:00:00"},
                            }
                        },
                        {
                            "weight": {
                                "weightGrams": "81200",
                                "sampleTime": {"civilTime": "2026-04-10T08:30:00"},
                            }
                        },
                    ]
                },
            ),
            _mock_response(
                200,
                {
                    "dataPoints": [
                        {
                            "height": {
                                "heightMillimeters": "1800",
                                "sampleTime": {"civilTime": "2026-04-01T08:00:00"},
                            }
                        }
                    ]
                },
            ),
            _mock_response(
                200,
                {
                    "dataPoints": [
                        {
                            "dailySleepTemperatureDerivations": {
                                "date": "2026-04-10",
                                "nightlyTemperatureCelsius": 33.45,
                                "baselineTemperatureCelsius": 33.10,
                            }
                        }
                    ]
                },
            ),
        ]
        client = api_client.GoogleHealthApiClient("tok", session=session, scopes=" ".join(gh_utils.OAUTH_SCOPES))
        weights = client.list_weights(date(2026, 4, 10), date(2026, 4, 10))
        height_m = client.get_latest_height_meters()
        temps = client.list_daily_skin_temp_deviation(date(2026, 4, 10), date(2026, 4, 10))

        assert weights == {date(2026, 4, 10): 81.2}
        assert height_m == pytest.approx(1.8)
        assert temps == {date(2026, 4, 10): pytest.approx(0.35)}

    def test_sleep_403_graceful_fallback_without_raising_auth_error(self):
        session = MagicMock()
        session.get.side_effect = [
            _mock_response(403, {"error": {"status": "PERMISSION_DENIED"}}),
            _mock_response(
                200,
                {
                    "dataPoints": [
                        {"dailyRestingHeartRate": {"date": "2026-04-10", "beatsPerMinute": "54"}},
                    ]
                },
            ),
        ]
        # Scopes unknown (empty) so client tries sleep, hits 403, gracefully skips
        client = api_client.GoogleHealthApiClient("tok", session=session, scopes="")
        sleeps = client.list_sleep_sessions(date(2026, 4, 10), date(2026, 4, 10))
        rhr = client.list_daily_resting_heart_rate(date(2026, 4, 10), date(2026, 4, 10))

        assert sleeps == {}
        assert rhr == {date(2026, 4, 10): 54}
        # Subsequent sleep call is short-circuited without another HTTP call
        assert client.list_sleep_sessions(date(2026, 4, 10), date(2026, 4, 10)) == {}
        assert session.get.call_count == 2


class TestGoogleHealthSourcePriority:
    """Strict non-destructive source-priority tests for steps, sleep, and weight."""

    @patch("modules.google_health.health_utils.health_steps_crud")
    def test_steps_never_overwrites_manual_or_garmin_and_updates_activity_or_google_health(self, mock_crud):
        client = MagicMock()
        client.list_daily_steps.return_value = {
            date(2026, 4, 1): 9000,  # manual -> skip
            date(2026, 4, 2): 9100,  # garmin -> skip
            date(2026, 4, 3): 8500,  # activity (4000) -> promote to google_health
            date(2026, 4, 4): 3000,  # activity (5000) -> promote to google_health so intervals are cached
            date(2026, 4, 5): 11000,  # google_health -> update
            date(2026, 4, 6): 7500,  # empty -> create
        }
        existing_map = {
            "2026-04-01": SimpleNamespace(id=1, source=None, steps=10000),
            "2026-04-02": SimpleNamespace(id=2, source=health_steps_schema.Source.GARMIN.value, steps=9500),
            "2026-04-03": SimpleNamespace(id=3, source=health_steps_schema.Source.ACTIVITY.value, steps=4000),
            "2026-04-04": SimpleNamespace(id=4, source=health_steps_schema.Source.ACTIVITY.value, steps=5000),
            "2026-04-05": SimpleNamespace(id=5, source=health_steps_schema.Source.GOOGLE_HEALTH.value, steps=9000),
            "2026-04-06": None,
        }
        mock_crud.get_health_steps_by_date_and_user_id.side_effect = lambda _uid, d, _db: existing_map[d]

        count = gh_health_utils.fetch_and_process_steps_by_dates(
            client, date(2026, 4, 1), date(2026, 4, 6), 1, MagicMock()
        )
        assert count == 4
        assert mock_crud.edit_health_steps.call_count == 3
        edited_ids = [call.args[1].id for call in mock_crud.edit_health_steps.call_args_list]
        assert edited_ids == [3, 4, 5]
        assert mock_crud.create_health_steps.call_count == 1
        assert mock_crud.create_health_steps.call_args.args[1].date == date(2026, 4, 6)
        assert mock_crud.create_health_steps.call_args.args[1].source == "google_health"

    @patch("modules.google_health.health_utils.health_sleep_crud")
    def test_sleep_never_overwrites_manual_or_garmin_and_allows_rhr_only_day(self, mock_crud):
        client = MagicMock()
        client.list_sleep_sessions.return_value = {
            date(2026, 4, 1): {"google_health_sleep_id": "s1", "total_sleep_seconds": 25000},
            date(2026, 4, 2): {"google_health_sleep_id": "s2", "total_sleep_seconds": 26000},
            date(2026, 4, 3): {"google_health_sleep_id": "s3", "total_sleep_seconds": 27000},
        }
        client.list_daily_resting_heart_rate.return_value = {
            date(2026, 4, 3): 51,
            date(2026, 4, 4): 54,  # RHR-only day without sleep session
        }
        client.list_daily_hrv.return_value = {date(2026, 4, 3): 62.5}
        client.list_daily_spo2.return_value = {
            date(2026, 4, 3): {"avg_spo2": 97, "lowest_spo2": 94, "highest_spo2": 99}
        }
        client.list_daily_respiratory_rate.return_value = {date(2026, 4, 3): 15}
        client.list_daily_skin_temp_deviation.return_value = {date(2026, 4, 3): 0.25}

        existing_map = {
            "2026-04-01": SimpleNamespace(id=1, source=None, garminconnect_sleep_id=None, google_health_sleep_id=None),
            "2026-04-02": SimpleNamespace(
                id=2,
                source=health_sleep_schema.Source.GARMIN.value,
                garminconnect_sleep_id="g-99",
                google_health_sleep_id=None,
            ),
            "2026-04-03": None,
            "2026-04-04": None,
        }
        mock_crud.get_health_sleep_by_date_and_user_id.side_effect = lambda _uid, d, _db: existing_map[d]

        count = gh_health_utils.fetch_and_process_sleep_by_dates(
            client, date(2026, 4, 1), date(2026, 4, 4), 1, MagicMock()
        )
        assert count == 2
        assert mock_crud.edit_health_sleep.call_count == 0
        assert mock_crud.create_health_sleep.call_count == 2

        day3_payload = mock_crud.create_health_sleep.call_args_list[0].args[1]
        assert day3_payload.date == date(2026, 4, 3)
        assert day3_payload.total_sleep_seconds == 27000
        assert day3_payload.resting_heart_rate == 51
        assert day3_payload.hrv_rmssd == 62.5
        assert day3_payload.avg_spo2 == 97
        assert day3_payload.avg_respiration == 15
        assert day3_payload.avg_skin_temp_deviation == 0.25
        assert day3_payload.google_health_sleep_id == "s3"

        day4_payload = mock_crud.create_health_sleep.call_args_list[1].args[1]
        assert day4_payload.date == date(2026, 4, 4)
        assert day4_payload.total_sleep_seconds is None
        assert day4_payload.resting_heart_rate == 54

    @patch("modules.google_health.health_utils.health_weight_crud")
    def test_weight_never_overwrites_manual_omrolog_or_garmin_and_computes_bmi(self, mock_crud):
        client = MagicMock()
        client.list_weights.return_value = {
            date(2026, 4, 1): 80.0,  # manual -> skip
            date(2026, 4, 2): 80.5,  # omrolog -> skip
            date(2026, 4, 3): 81.0,  # garmin -> skip
            date(2026, 4, 4): 81.2,  # google_health -> update
            date(2026, 4, 5): 81.0,  # empty -> create with BMI
        }
        client.list_body_fat.return_value = {date(2026, 4, 5): 18.4}
        client.get_latest_height_meters.return_value = 1.8

        existing_map = {
            "2026-04-01": SimpleNamespace(id=1, source=None, weight=79.5),
            "2026-04-02": SimpleNamespace(id=2, source=health_weight_schema.Source.OMROLOG.value, weight=80.1),
            "2026-04-03": SimpleNamespace(id=3, source=health_weight_schema.Source.GARMIN.value, weight=80.8),
            "2026-04-04": SimpleNamespace(id=4, source=health_weight_schema.Source.GOOGLE_HEALTH.value, weight=81.5),
            "2026-04-05": None,
        }
        mock_crud.get_health_weight_by_date_and_user_id.side_effect = lambda _uid, d, _db: existing_map[d]

        count = gh_health_utils.fetch_and_process_weight_by_dates(
            client, date(2026, 4, 1), date(2026, 4, 5), 1, MagicMock()
        )
        assert count == 2
        assert mock_crud.edit_health_weight.call_count == 1
        assert mock_crud.edit_health_weight.call_args.args[1].id == 4
        assert mock_crud.create_health_weight.call_count == 1
        created = mock_crud.create_health_weight.call_args.args[1]
        assert created.weight == 81.0
        assert created.body_fat == 18.4
        assert created.bmi == pytest.approx(81.0 / (1.8**2), rel=1e-3)
        assert created.source == "google_health"


class TestGoogleHealthRouterAndSchedulerPhase2:
    """Tests for GET /google-health/health, missing_sleep_scope config, and 4h scheduler."""

    def test_scheduled_jobs_registers_four_hourly_health_sync(self):
        jobs = gh_scheduled_jobs.recurring_jobs()
        assert len(jobs) == 1
        job = jobs[0]
        assert job.lock_name == "google_health_health_sync"
        assert job.minutes == 240
        assert job.func is gh_health_utils.retrieve_google_health_users_health_for_days

    def test_retrieve_health_endpoint_returns_202_and_validates_dates(self):
        import core.database as core_db
        import modules.auth.dependencies as auth_deps
        import modules.google_health.router as gh_router

        app = FastAPI()
        app.include_router(gh_router.router, prefix="/google-health")
        app.dependency_overrides[auth_deps.validate_access_token] = lambda: None
        app.dependency_overrides[auth_deps.check_scopes] = lambda: None
        app.dependency_overrides[auth_deps.get_sub_from_access_token] = lambda: 7
        app.dependency_overrides[core_db.get_db] = lambda: MagicMock()

        client = TestClient(app)
        with patch(
            "modules.google_health.router.google_health_health_utils.get_user_google_health_health_by_dates"
        ) as mock_sync:
            resp = client.get("/google-health/health?start_date=2026-04-01&end_date=2026-04-10")
            assert resp.status_code == 202
            mock_sync.assert_called_once()
            args = mock_sync.call_args.args
            assert args[0] == datetime(2026, 4, 1, 0, 0, tzinfo=UTC)
            assert args[1].date() == date(2026, 4, 10)
            assert args[2] == 7

    def test_missing_sleep_scope_helper(self):
        phase1 = SimpleNamespace(
            google_health_token="enc",
            google_health_scopes=" ".join(gh_utils.PHASE1_SCOPES),
        )
        phase2 = SimpleNamespace(
            google_health_token="enc",
            google_health_scopes=" ".join(gh_utils.OAUTH_SCOPES),
        )
        unlinked = SimpleNamespace(google_health_token=None, google_health_scopes=None)

        assert gh_utils.is_missing_sleep_scope(phase1) is True
        assert gh_utils.is_missing_sleep_scope(phase2) is False
        assert gh_utils.is_missing_sleep_scope(unlinked) is False

    def test_retrieve_health_and_activities_reject_range_over_365_days(self):
        import core.database as core_db
        import core.dependencies as core_deps
        import modules.auth.dependencies as auth_deps
        import modules.google_health.router as gh_router

        app = FastAPI()
        core_exceptions.register_exception_handlers(app)
        app.include_router(gh_router.router, prefix="/google-health")
        app.dependency_overrides[auth_deps.validate_access_token] = lambda: None
        app.dependency_overrides[auth_deps.check_scopes] = lambda: None
        app.dependency_overrides[auth_deps.get_sub_from_access_token] = lambda: 7
        app.dependency_overrides[core_db.get_db] = lambda: MagicMock()
        app.dependency_overrides[core_deps.get_storage] = lambda: MagicMock()

        client = TestClient(app)

        resp_health_over = client.get("/google-health/health?start_date=2025-01-01&end_date=2026-01-02")
        assert resp_health_over.status_code == 400
        assert "365" in resp_health_over.json()["detail"]

        resp_activities_over = client.get("/google-health/activities?start_date=2025-01-01&end_date=2026-01-02")
        assert resp_activities_over.status_code == 400
        assert "365" in resp_activities_over.json()["detail"]

        with patch(
            "modules.google_health.router.google_health_health_utils.get_user_google_health_health_by_dates"
        ) as mock_sync:
            resp_exact = client.get("/google-health/health?start_date=2025-01-01&end_date=2026-01-01")
            assert resp_exact.status_code == 202
            mock_sync.assert_called_once()


class TestGoogleHealthPhase2AuditHardening:
    """Tests for M1 (legacy sources in real SQLite), M2 (isolation/DST/BMI), L1 (zero), L2 (DB pool), L3 (UTC)."""

    def test_legacy_empty_and_manual_sources_in_real_sqlite_are_preserved(self):
        orm_model_registry.import_all_models()
        engine = create_engine("sqlite:///:memory:")
        users_models.Users.__table__.create(engine)
        health_steps_models.HealthSteps.__table__.create(engine)
        health_sleep_models.HealthSleep.__table__.create(engine)
        health_weight_models.HealthWeight.__table__.create(engine)
        session_cls = sessionmaker(bind=engine)

        with session_cls() as db_session:
            db_session.add(
                users_models.Users(
                    id=1,
                    name="Legacy User",
                    username="legacy",
                    email="legacy@example.com",
                    preferred_language="en",
                    active=1,
                    access_type=1,
                )
            )
            # Steps rows with legacy source="" and source="manual"
            db_session.add_all(
                [
                    health_steps_models.HealthSteps(user_id=1, date=date(2026, 4, 1), steps=1111, source=""),
                    health_steps_models.HealthSteps(user_id=1, date=date(2026, 4, 2), steps=2222, source="manual"),
                    health_sleep_models.HealthSleep(
                        user_id=1, date=date(2026, 4, 1), total_sleep_seconds=25000, source=""
                    ),
                    health_sleep_models.HealthSleep(
                        user_id=1, date=date(2026, 4, 2), total_sleep_seconds=26000, source="manual"
                    ),
                    health_weight_models.HealthWeight(user_id=1, date=date(2026, 4, 1), weight=75.0, source=""),
                    health_weight_models.HealthWeight(user_id=1, date=date(2026, 4, 2), weight=76.0, source="manual"),
                ]
            )
            db_session.commit()

            client = MagicMock()
            client.list_daily_steps.return_value = {
                date(2026, 4, 1): 9999,
                date(2026, 4, 2): 8888,
                date(2026, 4, 3): 7777,
            }
            client.list_sleep_sessions.return_value = {
                date(2026, 4, 1): {"google_health_sleep_id": "gh-1", "total_sleep_seconds": 30000},
                date(2026, 4, 2): {"google_health_sleep_id": "gh-2", "total_sleep_seconds": 30000},
                date(2026, 4, 3): {"google_health_sleep_id": "gh-3", "total_sleep_seconds": 28800},
            }
            client.list_daily_resting_heart_rate.return_value = {}
            client.list_daily_hrv.return_value = {}
            client.list_daily_spo2.return_value = {}
            client.list_daily_respiratory_rate.return_value = {}
            client.list_daily_skin_temp_deviation.return_value = {}
            client.list_weights.return_value = {
                date(2026, 4, 1): 90.0,
                date(2026, 4, 2): 91.0,
                date(2026, 4, 3): 80.5,
            }
            client.list_body_fat.return_value = {}
            client.get_latest_height_meters.return_value = 1.8

            steps_n = gh_health_utils.fetch_and_process_steps_by_dates(
                client, date(2026, 4, 1), date(2026, 4, 3), 1, db_session
            )
            sleep_n = gh_health_utils.fetch_and_process_sleep_by_dates(
                client, date(2026, 4, 1), date(2026, 4, 3), 1, db_session
            )
            weight_n = gh_health_utils.fetch_and_process_weight_by_dates(
                client, date(2026, 4, 1), date(2026, 4, 3), 1, db_session
            )

            assert steps_n == 1
            assert sleep_n == 1
            assert weight_n == 1

            # Verify legacy rows were untouched and day 3 was created
            steps_rows = {
                r.date: (r.steps, r.source)
                for r in db_session.execute(select(health_steps_models.HealthSteps)).scalars().all()
            }
            assert steps_rows == {
                date(2026, 4, 1): (1111, ""),
                date(2026, 4, 2): (2222, "manual"),
                date(2026, 4, 3): (7777, "google_health"),
            }

            sleep_rows = {
                r.date: (r.total_sleep_seconds, r.source)
                for r in db_session.execute(select(health_sleep_models.HealthSleep)).scalars().all()
            }
            assert sleep_rows == {
                date(2026, 4, 1): (25000, ""),
                date(2026, 4, 2): (26000, "manual"),
                date(2026, 4, 3): (28800, "google_health"),
            }

            weight_rows = {
                r.date: (r.weight, r.source)
                for r in db_session.execute(select(health_weight_models.HealthWeight)).scalars().all()
            }
            assert weight_rows == {
                date(2026, 4, 1): (75.0, ""),
                date(2026, 4, 2): (76.0, "manual"),
                date(2026, 4, 3): (80.5, "google_health"),
            }

    def test_daily_steps_paginates_with_next_page_token(self):
        session = MagicMock()
        session.post.side_effect = [
            _mock_response(
                200,
                {
                    "rollupDataPoints": [
                        {"civilStartTime": {"date": {"year": 2026, "month": 1, "day": 1}}, "steps": {"countSum": "5"}}
                    ],
                    "nextPageToken": "p2",
                },
            ),
            _mock_response(
                200,
                {
                    "rollupDataPoints": [
                        {"civilStartTime": {"date": {"year": 2026, "month": 1, "day": 2}}, "steps": {"countSum": "7"}}
                    ]
                },
            ),
        ]
        client = api_client.GoogleHealthApiClient("tok", session=session, scopes=" ".join(gh_utils.OAUTH_SCOPES))
        result = client.list_daily_steps(date(2026, 1, 1), date(2026, 1, 2))

        assert result == {date(2026, 1, 1): 5, date(2026, 1, 2): 7}
        assert "pageToken" not in session.post.call_args_list[0].kwargs["json"]
        assert session.post.call_args_list[1].kwargs["json"]["pageToken"] == "p2"

    def test_daily_steps_400_logs_safe_error_excerpt(self, caplog):
        session = MagicMock()
        resp = _mock_response(400)
        resp.text = '{"error":  {"message": "Invalid\\n value"}}  Bearer ya29.SECRET ' + "x" * 1000
        session.post.return_value = resp
        client = api_client.GoogleHealthApiClient("tok", session=session, scopes=" ".join(gh_utils.OAUTH_SCOPES))

        with caplog.at_level("WARNING"):
            assert client.list_daily_steps(date(2026, 1, 1), date(2026, 1, 2)) == {}

        joined = " ".join(r.getMessage() for r in caplog.records)
        assert "HTTP 400" in joined
        assert "Invalid" in joined
        assert "ya29.SECRET" not in joined
        assert len(joined) < 800

    def test_safe_error_excerpt_normalizes_and_truncates(self):
        resp = MagicMock()
        resp.text = "a \n\n  b " + "z" * 600
        out = api_client._safe_error_excerpt(resp)
        assert out.startswith("a b zzz")
        assert len(out) <= 503

    def test_parse_civil_date_supports_nested_flat_and_iso(self):
        expected = date(2026, 3, 4)
        assert api_client._parse_civil_date({"date": {"year": 2026, "month": 3, "day": 4}}) == expected
        assert api_client._parse_civil_date({"year": 2026, "month": 3, "day": 4}) == expected
        assert api_client._parse_civil_date("2026-03-04T00:00:00") == expected

    def test_falsy_zero_values_preserved_for_steps_sleep_and_hrv(self):
        session = MagicMock()
        session.post.return_value = _mock_response(
            200,
            {
                "rollupDataPoints": [
                    {
                        "civilStartTime": {"date": {"year": 2026, "month": 4, "day": 10}},
                        "steps": {"countSum": 0},
                    }
                ]
            },
        )
        session.get.side_effect = [
            _mock_response(
                200,
                {
                    "dataPoints": [
                        {
                            "name": "users/me/dataTypes/sleep/dataPoints/s-zero",
                            "sleep": {
                                "type": "STAGES",
                                "metadata": {"mainSleep": True},
                                "interval": {
                                    "startTime": "2026-04-09T22:00:00Z",
                                    "endTime": "2026-04-10T05:00:00Z",
                                    "civilStartTime": "2026-04-10T00:00:00",
                                    "civilEndTime": "2026-04-10T07:00:00",
                                },
                                "summary": {
                                    "minutesAsleep": 420,
                                    "minutesAwake": 0,
                                },
                            },
                        }
                    ]
                },
            ),
            _mock_response(
                200,
                {
                    "dataPoints": [
                        {
                            "dailyHeartRateVariability": {
                                "date": "2026-04-10",
                                "averageHeartRateVariabilityMilliseconds": 0,
                            }
                        }
                    ]
                },
            ),
        ]

        client = api_client.GoogleHealthApiClient("tok", session=session, scopes=" ".join(gh_utils.OAUTH_SCOPES))
        steps = client.list_daily_steps(date(2026, 4, 10), date(2026, 4, 10))
        sleeps = client.list_sleep_sessions(date(2026, 4, 10), date(2026, 4, 10))
        hrv = client.list_daily_hrv(date(2026, 4, 10), date(2026, 4, 10))

        assert steps == {date(2026, 4, 10): 0}
        assert sleeps[date(2026, 4, 10)]["awake_sleep_seconds"] == 0
        assert hrv == {date(2026, 4, 10): 0.0}

    @patch("modules.google_health.health_utils.health_weight_crud")
    def test_extreme_bmi_over_100_falls_back_to_none_and_saves_weight(self, mock_crud):
        client = MagicMock()
        client.list_weights.return_value = {date(2026, 4, 10): 120.0}
        client.list_body_fat.return_value = {}
        client.get_latest_height_meters.return_value = 0.5  # BMI = 480 > 100
        mock_crud.get_health_weight_by_date_and_user_id.return_value = None

        count = gh_health_utils.fetch_and_process_weight_by_dates(
            client, date(2026, 4, 10), date(2026, 4, 10), 1, MagicMock()
        )
        assert count == 1
        created = mock_crud.create_health_weight.call_args.args[1]
        assert created.weight == 120.0
        assert created.bmi is None

    @patch("modules.google_health.health_utils.health_sleep_crud")
    def test_per_day_validation_error_isolation_and_dst_fallback_sleep(self, mock_crud):
        client = MagicMock()
        client.list_sleep_sessions.return_value = {
            # Invalid GMT interval (start > end) -> triggers ValidationError on day 1
            date(2026, 10, 24): {
                "google_health_sleep_id": "bad-gmt",
                "sleep_start_time_gmt": datetime(2026, 10, 24, 7, 0, tzinfo=UTC),
                "sleep_end_time_gmt": datetime(2026, 10, 24, 6, 0, tzinfo=UTC),
                "total_sleep_seconds": 3600,
            },
            # Autumn DST fallback: GMT is valid, local civilStart > civilEnd -> local dropped, record saved
            date(2026, 10, 25): {
                "google_health_sleep_id": "dst-ok",
                "sleep_start_time_gmt": datetime(2026, 10, 25, 0, 30, tzinfo=UTC),
                "sleep_end_time_gmt": datetime(2026, 10, 25, 1, 15, tzinfo=UTC),
                "sleep_start_time_local": datetime(2026, 10, 25, 2, 30, tzinfo=UTC),
                "sleep_end_time_local": datetime(2026, 10, 25, 2, 15, tzinfo=UTC),
                "total_sleep_seconds": 2700,
            },
        }
        client.list_daily_resting_heart_rate.return_value = {}
        client.list_daily_hrv.return_value = {}
        client.list_daily_spo2.return_value = {}
        client.list_daily_respiratory_rate.return_value = {}
        client.list_daily_skin_temp_deviation.return_value = {}
        mock_crud.get_health_sleep_by_date_and_user_id.return_value = None

        count = gh_health_utils.fetch_and_process_sleep_by_dates(
            client, date(2026, 10, 24), date(2026, 10, 25), 1, MagicMock()
        )
        assert count == 1
        assert mock_crud.create_health_sleep.call_count == 1
        created = mock_crud.create_health_sleep.call_args.args[1]
        assert created.date == date(2026, 10, 25)
        assert created.google_health_sleep_id == "dst-ok"
        assert created.sleep_start_time_local is None
        assert created.sleep_end_time_local is None
        assert created.total_sleep_seconds == 2700

    def test_weight_body_fat_and_height_compare_timestamps_in_utc_across_tz_offsets(self):
        session = MagicMock()
        session.get.side_effect = [
            _mock_response(
                200,
                {
                    "dataPoints": [
                        {
                            # 09:00+02:00 == 07:00 UTC (lexicographically greater than 08:00Z, but earlier in UTC!)
                            "weight": {
                                "weightGrams": "82500",
                                "sampleTime": {
                                    "civilTime": "2026-04-10T09:00:00",
                                    "physicalTime": "2026-04-10T09:00:00+02:00",
                                },
                            }
                        },
                        {
                            # 08:00Z == 08:00 UTC (later in UTC!)
                            "weight": {
                                "weightGrams": "81900",
                                "sampleTime": {
                                    "civilTime": "2026-04-10T08:00:00",
                                    "physicalTime": "2026-04-10T08:00:00Z",
                                },
                            }
                        },
                    ]
                },
            ),
            _mock_response(
                200,
                {
                    "dataPoints": [
                        {
                            "bodyFat": {
                                "percentage": 19.5,
                                "sampleTime": {
                                    "civilTime": "2026-04-10T09:00:00",
                                    "physicalTime": "2026-04-10T09:00:00+02:00",
                                },
                            }
                        },
                        {
                            "bodyFat": {
                                "percentage": 18.8,
                                "sampleTime": {
                                    "civilTime": "2026-04-10T08:00:00",
                                    "physicalTime": "2026-04-10T08:00:00Z",
                                },
                            }
                        },
                    ]
                },
            ),
            _mock_response(
                200,
                {
                    "dataPoints": [
                        {
                            "height": {
                                "heightMillimeters": "1780",
                                "sampleTime": {"physicalTime": "2026-04-10T09:00:00+02:00"},
                            }
                        },
                        {
                            "height": {
                                "heightMillimeters": "1810",
                                "sampleTime": {"physicalTime": "2026-04-10T08:00:00Z"},
                            }
                        },
                    ]
                },
            ),
        ]

        client = api_client.GoogleHealthApiClient("tok", session=session, scopes=" ".join(gh_utils.OAUTH_SCOPES))
        weights = client.list_weights(date(2026, 4, 10), date(2026, 4, 10))
        body_fat = client.list_body_fat(date(2026, 4, 10), date(2026, 4, 10))
        height_m = client.get_latest_height_meters()

        assert weights == {date(2026, 4, 10): 81.9}
        assert body_fat == {date(2026, 4, 10): 18.8}
        assert height_m == pytest.approx(1.81)

    def test_orchestrator_releases_db_session_during_http_and_isolates_metric_errors(self):
        active_sessions = 0
        sessions_open_during_http: list[int] = []

        class _TrackingSession:
            def __enter__(self):
                nonlocal active_sessions
                active_sessions += 1
                return MagicMock()

            def __exit__(self, *_args):
                nonlocal active_sessions
                active_sessions -= 1
                return False

        fake_client = MagicMock()

        def _steps_fetch(_s, _e):
            sessions_open_during_http.append(active_sessions)
            raise RuntimeError("transient steps failure")

        def _sleep_fetch(_s, _e):
            sessions_open_during_http.append(active_sessions)
            return {}

        def _rhr_fetch(_s, _e):
            sessions_open_during_http.append(active_sessions)
            return {date(2026, 4, 10): 52}

        def _weight_fetch(_s, _e):
            sessions_open_during_http.append(active_sessions)
            return {date(2026, 4, 10): 80.0}

        fake_client.list_daily_steps.side_effect = _steps_fetch
        fake_client.list_sleep_sessions.side_effect = _sleep_fetch
        fake_client.list_daily_resting_heart_rate.side_effect = _rhr_fetch
        fake_client.list_daily_hrv.return_value = {}
        fake_client.list_daily_spo2.return_value = {}
        fake_client.list_daily_respiratory_rate.return_value = {}
        fake_client.list_daily_skin_temp_deviation.return_value = {}
        fake_client.list_weights.side_effect = _weight_fetch
        fake_client.list_body_fat.return_value = {}
        fake_client.get_latest_height_meters.return_value = 1.8

        fake_integrations = SimpleNamespace(google_health_token="enc-tok")

        with (
            patch("modules.google_health.health_utils.SessionLocal", side_effect=_TrackingSession),
            patch(
                "modules.google_health.health_utils.user_integrations_crud.get_user_integrations_by_user_id",
                return_value=fake_integrations,
            ),
            patch(
                "modules.google_health.health_utils.google_health_activity_utils.build_client_for_user",
                return_value=fake_client,
            ),
            patch(
                "modules.google_health.health_utils.health_sleep_crud.get_health_sleep_by_date_and_user_id",
                return_value=None,
            ),
            patch("modules.google_health.health_utils.health_sleep_crud.create_health_sleep"),
            patch(
                "modules.google_health.health_utils.health_weight_crud.get_health_weight_by_date_and_user_id",
                return_value=None,
            ),
            patch("modules.google_health.health_utils.health_weight_crud.create_health_weight"),
        ):
            summary = gh_health_utils.get_user_google_health_health_by_dates(
                datetime(2026, 4, 10, tzinfo=UTC),
                datetime(2026, 4, 10, tzinfo=UTC),
                1,
            )

        assert summary == {"steps": 0, "sleep": 1, "weight": 1}
        assert sessions_open_during_http == [0, 0, 0, 0]
        assert active_sessions == 0
