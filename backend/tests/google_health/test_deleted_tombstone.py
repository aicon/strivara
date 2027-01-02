"""Tests for Google Health deleted activity tombstone protection."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import core.database as core_database
import model_registry as orm_model_registry
import modules.activities.activity.crud as activity_crud
import modules.activities.activity.models as activity_models
import modules.activities.activity_ingestion.contracts as ingestion_contracts
import modules.google_health.activity_utils as gh_activity_utils
import modules.google_health.provider_registry as gh_provider_registry
import modules.users.users.models as users_models


def _make_sqlite_session():
    orm_model_registry.import_all_models()
    engine = create_engine("sqlite:///:memory:")
    core_database.Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine)
    return engine, session_factory()


def test_delete_activity_records_google_health_tombstone():
    engine, db_session = _make_sqlite_session()
    try:
        user = users_models.Users(
            name="Test User",
            username="gh_tombstone_user",
            email="gh_tombstone@example.com",
            access_type="regular",
            active=True,
            preferred_language="en",
            first_day_of_week="monday",
            units="metric",
            currency="euro",
            timezone="UTC",
        )
        db_session.add(user)
        db_session.commit()
        db_session.refresh(user)

        activity = activity_models.Activity(
            user_id=user.id,
            name="Morning GH Run",
            distance=5000,
            activity_type=1,
            start_time=datetime(2026, 12, 20, 8, 0, tzinfo=UTC),
            end_time=datetime(2026, 12, 20, 8, 30, tzinfo=UTC),
            total_elapsed_time=1800,
            total_timer_time=1800,
            created_at=datetime(2026, 12, 20, 8, 31, tzinfo=UTC),
            visibility=0,
            is_hidden=False,
            hide_start_time=False,
            hide_location=False,
            hide_map=False,
            hide_hr=False,
            hide_power=False,
            hide_cadence=False,
            hide_elevation=False,
            hide_speed=False,
            hide_pace=False,
            hide_laps=False,
            hide_workout_sets_steps=False,
            hide_gear=False,
            google_health_activity_id="gh-ex-del-1",
        )
        db_session.add(activity)
        db_session.commit()
        db_session.refresh(activity)

        activity_crud.delete_activity(activity.id, user.id, db_session)
        db_session.commit()

        deleted_ids = activity_crud.list_deleted_provider_external_ids(user.id, "google_health", db_session)
        assert deleted_ids == {"gh-ex-del-1"}

        # Idempotent re-record does not raise or duplicate
        activity_crud.record_deleted_provider_activity(user.id, "google_health", "gh-ex-del-1", db_session)
        db_session.commit()
        assert activity_crud.list_deleted_provider_external_ids(user.id, "google_health", db_session) == {"gh-ex-del-1"}

        # Clear removes tombstone
        activity_crud.clear_deleted_provider_external_id(user.id, "google_health", "gh-ex-del-1", db_session)
        db_session.commit()
        assert activity_crud.list_deleted_provider_external_ids(user.id, "google_health", db_session) == set()
    finally:
        db_session.close()
        engine.dispose()


def _make_fake_client():
    client = MagicMock()
    client.has_location_scope.return_value = False
    client.list_exercises.return_value = [{"name": "users/me/dataTypes/exercise/dataPoints/gh-ex-1"}]
    return client


def _make_meta():
    return SimpleNamespace(
        resource_name="users/me/dataTypes/exercise/dataPoints/gh-ex-1",
        exercise_id="gh-ex-1",
        exercise_type="STRENGTH_TRAINING",
        display_name="Deleted Workout",
        start_time="2026-12-20T08:00:00Z",
        end_time="2026-12-20T08:45:00Z",
        average_hr_bpm=120,
        active_duration_seconds=2700,
        distance_mm=0,
        elevation_gain_mm=0,
        average_speed_mm_s=None,
        average_pace_s_m=None,
        calories_kcal=300,
        steps=None,
        tracker_manufacturer=None,
        tracker_model=None,
    )


def test_google_health_auto_sync_skips_tombstoned_exercise():
    fake_db = MagicMock()
    fake_db.__enter__.return_value = fake_db
    fake_db.__exit__.return_value = False
    fake_client = _make_fake_client()
    fake_integrations = SimpleNamespace(google_health_token="tok")

    with (
        patch.object(gh_activity_utils, "SessionLocal", return_value=fake_db),
        patch.object(
            gh_activity_utils.user_integrations_crud,
            "get_user_integrations_by_user_id",
            return_value=fake_integrations,
        ),
        patch.object(
            gh_activity_utils.activity_integration,
            "list_deleted_provider_external_ids",
            return_value={"gh-ex-1"},
        ),
        patch.object(gh_activity_utils, "_build_client_for_user", return_value=fake_client),
        patch.object(gh_activity_utils, "_extract_exercise_metadata", return_value=_make_meta()),
        patch.object(gh_activity_utils, "_ingest_indoor_exercise") as mock_ingest,
    ):
        summary = gh_activity_utils.get_user_google_health_activities_by_dates_summary(
            datetime(2026, 12, 19, tzinfo=UTC),
            datetime(2026, 12, 21, tzinfo=UTC),
            user_id=7,
            include_deleted=False,
        )

    assert summary is not None
    assert summary.created == []
    assert summary.skipped_duplicates == []
    mock_ingest.assert_not_called()


def test_google_health_manual_sync_reimports_and_clears_tombstone():
    fake_db = MagicMock()
    fake_db.__enter__.return_value = fake_db
    fake_db.__exit__.return_value = False
    fake_client = _make_fake_client()
    fake_integrations = SimpleNamespace(google_health_token="tok")
    created_activity = SimpleNamespace(id=99, name="Deleted Workout", start_time=None, timezone=None)

    with (
        patch.object(gh_activity_utils, "SessionLocal", return_value=fake_db),
        patch.object(
            gh_activity_utils.user_integrations_crud,
            "get_user_integrations_by_user_id",
            return_value=fake_integrations,
        ),
        patch.object(
            gh_activity_utils.activity_integration,
            "list_deleted_provider_external_ids",
            return_value={"gh-ex-1"},
        ),
        patch.object(
            gh_activity_utils.activity_integration,
            "get_activity_by_google_health_id",
            return_value=None,
        ),
        patch.object(
            gh_activity_utils.activity_integration,
            "clear_deleted_provider_external_id",
        ) as mock_clear,
        patch.object(gh_activity_utils, "_build_client_for_user", return_value=fake_client),
        patch.object(gh_activity_utils, "_extract_exercise_metadata", return_value=_make_meta()),
        patch.object(
            gh_activity_utils,
            "_ingest_indoor_exercise",
            return_value=ingestion_contracts.FileImportResult(created=[created_activity], already_stored=[]),
        ),
    ):
        summary = gh_activity_utils.get_user_google_health_activities_by_dates_summary(
            datetime(2026, 12, 19, tzinfo=UTC),
            datetime(2026, 12, 21, tzinfo=UTC),
            user_id=7,
            include_deleted=True,
        )

    assert summary is not None
    assert [a.id for a in summary.created] == [99]
    mock_clear.assert_called_once_with(7, "google_health", "gh-ex-1", fake_db)


def test_provider_registry_sets_include_deleted_flag():
    now = datetime(2026, 12, 27, 12, 30, tzinfo=UTC)
    auto_start = now - timedelta(days=1)
    manual_start = datetime(2026, 12, 20, 0, 0, tzinfo=UTC)
    manual_end = datetime(2026, 12, 27, 23, 59, 59, tzinfo=UTC)
    fake_db = MagicMock()
    fake_db.__enter__.return_value = fake_db
    fake_db.__exit__.return_value = False

    with (
        patch.object(gh_provider_registry, "SessionLocal", return_value=fake_db),
        patch.object(
            gh_provider_registry.user_integrations_crud,
            "get_user_integrations_by_user_id",
            return_value=SimpleNamespace(google_health_sync_activities=True),
        ),
        patch.object(
            gh_provider_registry.google_health_activity_utils,
            "get_user_google_health_activities_by_dates_summary",
            return_value=None,
        ) as mock_sync,
    ):
        gh_provider_registry._fetch_window(1, auto_start, now)
        assert mock_sync.call_args.kwargs["include_deleted"] is False

        gh_provider_registry._fetch_window(1, manual_start, manual_end)
        assert mock_sync.call_args.kwargs["include_deleted"] is True
