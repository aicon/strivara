"""Unit tests for Google Health automatic sync preferences and gating."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import core.database as core_database
import model_registry as orm_model_registry
import modules.auth.dependencies as auth_dependencies
import modules.google_health.health_utils as gh_health_utils
import modules.google_health.provider_registry as gh_provider_registry
import modules.google_health.router as gh_router
import modules.google_health.utils as gh_utils
import modules.users.users.models as users_models
import modules.users.users_integrations.crud as user_integrations_crud


@pytest.fixture
def sqlite_session_factory():
    orm_model_registry.import_all_models()
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    core_database.Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)

    with factory() as db:
        db.add(
            users_models.Users(
                id=1,
                email="gh@example.com",
                username="ghuser",
                name="GH User",
                access_type="regular",
                active=True,
                preferred_language="en",
                gender="male",
                units="metric",
                height=180,
                max_heart_rate=185,
                first_day_of_week="monday",
                currency="euro",
                timezone="Europe/Budapest",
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


def _build_client(session_factory):
    app = FastAPI()
    app.include_router(gh_router.router, prefix="/google-health")

    def _override_db():
        with session_factory() as db:
            yield db

    app.dependency_overrides[core_database.get_db] = _override_db
    app.dependency_overrides[auth_dependencies.validate_access_token] = lambda: None
    app.dependency_overrides[auth_dependencies.check_scopes] = lambda: None
    app.dependency_overrides[auth_dependencies.get_sub_from_access_token] = lambda: 1
    return TestClient(app)


class TestGoogleHealthSyncSettingsApi:
    def test_config_returns_default_true_and_put_updates_settings(self, sqlite_session_factory):
        factory, _ = sqlite_session_factory
        client = _build_client(factory)

        res = client.get("/google-health/config")
        assert res.status_code == 200
        data = res.json()
        assert data["sync_activities"] is True
        assert data["sync_health"] is True

        put_res = client.put(
            "/google-health/sync-settings",
            json={"sync_activities": False, "sync_health": True},
        )
        assert put_res.status_code == 200
        assert put_res.json() == {"sync_activities": False, "sync_health": True}

        res_after = client.get("/google-health/config")
        assert res_after.status_code == 200
        assert res_after.json()["sync_activities"] is False
        assert res_after.json()["sync_health"] is True

    def test_unlink_resets_both_sync_flags_to_true(self, sqlite_session_factory):
        factory, _ = sqlite_session_factory
        with factory() as db:
            user_integrations_crud.set_user_google_health_sync_settings(
                1, sync_activities=False, sync_health=False, db=db
            )
            updated = user_integrations_crud.get_user_integrations_by_user_id(1, db)
            assert updated is not None
            assert updated.google_health_sync_activities is False
            assert updated.google_health_sync_health is False

            user_integrations_crud.unlink_google_health_account(1, db)
            after_unlink = user_integrations_crud.get_user_integrations_by_user_id(1, db)
            assert after_unlink is not None
            assert after_unlink.google_health_sync_activities is True
            assert after_unlink.google_health_sync_health is True


class TestGoogleHealthSyncGating:
    def test_auto_activity_sync_skips_when_disabled_but_manual_still_runs(self, sqlite_session_factory):
        factory, session_local = sqlite_session_factory
        with factory() as db:
            user_integrations_crud.set_user_google_health_sync_settings(
                1, sync_activities=False, sync_health=True, db=db
            )
            assert user_integrations_crud.list_user_ids_with_google_health_linked(0, 50, db) == [1]
            assert user_integrations_crud.list_user_ids_with_google_health_activity_sync_enabled(0, 50, db) == []
            assert user_integrations_crud.list_user_ids_with_google_health_health_sync_enabled(0, 50, db) == [1]

        now = datetime(2027, 1, 2, 10, 30, 0, tzinfo=UTC)
        auto_start = now - timedelta(hours=23)
        manual_start = datetime(2027, 1, 1, 0, 0, 0, tzinfo=UTC)
        manual_end = datetime(2027, 1, 2, 23, 59, 59, tzinfo=UTC)

        with (
            patch.object(gh_provider_registry, "SessionLocal", session_local),
            patch.object(
                gh_provider_registry.google_health_activity_utils,
                "get_user_google_health_activities_by_dates_summary",
            ) as mock_summary,
            patch.object(gh_provider_registry, "_sync_recent_daily_steps_best_effort") as mock_steps,
        ):
            # Auto refresh -> skipped defensively
            out_auto = gh_provider_registry._fetch_window(1, auto_start, now)
            assert out_auto is None
            mock_summary.assert_not_called()
            mock_steps.assert_not_called()

            # Manual refresh -> still runs even when sync_activities=False
            mock_summary.return_value = MagicMock()
            out_manual = gh_provider_registry._fetch_window(1, manual_start, manual_end)
            assert out_manual is not None
            mock_summary.assert_called_once()
            mock_steps.assert_called_once()

            # Explicit is_auto_refresh=False overrides window-shape heuristic for same-day manual sync
            mock_summary.reset_mock()
            mock_steps.reset_mock()
            out_same_day_manual = gh_provider_registry._fetch_window(
                1, auto_start, now, is_auto_refresh=False
            )
            assert out_same_day_manual is not None
            mock_summary.assert_called_once_with(auto_start, now, 1, include_deleted=True)
            mock_steps.assert_called_once()

    def test_put_sync_settings_upserts_when_integrations_row_missing(self, sqlite_session_factory):
        factory, _ = sqlite_session_factory
        with factory() as db:
            db.add(
                users_models.Users(
                    id=2,
                    email="gh2@example.com",
                    username="ghuser2",
                    name="GH User 2",
                    access_type="regular",
                    active=True,
                    preferred_language="en",
                    gender="male",
                    units="metric",
                    height=180,
                    max_heart_rate=185,
                    first_day_of_week="monday",
                    currency="euro",
                    timezone="Europe/Budapest",
                )
            )
            db.commit()
            assert user_integrations_crud.get_user_integrations_by_user_id(2, db) is None

        app = FastAPI()
        app.include_router(gh_router.router, prefix="/google-health")

        def _override_db():
            with factory() as db:
                yield db

        app.dependency_overrides[core_database.get_db] = _override_db
        app.dependency_overrides[auth_dependencies.validate_access_token] = lambda: None
        app.dependency_overrides[auth_dependencies.check_scopes] = lambda: None
        app.dependency_overrides[auth_dependencies.get_sub_from_access_token] = lambda: 2
        client = TestClient(app)

        put_res = client.put(
            "/google-health/sync-settings",
            json={"sync_activities": False, "sync_health": True},
        )
        assert put_res.status_code == 200
        assert put_res.json() == {"sync_activities": False, "sync_health": True}

        with factory() as db:
            created = user_integrations_crud.get_user_integrations_by_user_id(2, db)
            assert created is not None
            assert created.google_health_sync_activities is False
            assert created.google_health_sync_health is True

    def test_best_effort_daily_steps_skips_when_sync_health_disabled(self, sqlite_session_factory):
        factory, session_local = sqlite_session_factory
        with factory() as db:
            user_integrations_crud.set_user_google_health_sync_settings(
                1, sync_activities=True, sync_health=False, db=db
            )

        with (
            patch.object(gh_provider_registry, "SessionLocal", session_local),
            patch.object(
                gh_provider_registry.google_health_activity_utils, "build_client_for_user"
            ) as mock_build_client,
            patch.object(
                gh_provider_registry.google_health_health_utils, "fetch_and_process_steps_by_dates"
            ) as mock_steps,
        ):
            gh_provider_registry._sync_recent_daily_steps_best_effort(1, datetime.now(UTC))
            mock_build_client.assert_not_called()
            mock_steps.assert_not_called()

    def test_auto_health_sync_skips_when_sync_health_disabled(self, sqlite_session_factory):
        factory, session_local = sqlite_session_factory
        with factory() as db:
            user_integrations_crud.set_user_google_health_sync_settings(
                1, sync_activities=True, sync_health=False, db=db
            )

        with (
            patch.object(gh_health_utils, "SessionLocal", session_local),
            patch.object(gh_health_utils, "get_user_google_health_health_by_dates") as mock_health_sync,
        ):
            gh_health_utils.retrieve_google_health_users_health_for_days(2)
            mock_health_sync.assert_not_called()

        with factory() as db:
            user_integrations_crud.set_user_google_health_sync_settings(
                1, sync_activities=True, sync_health=True, db=db
            )

        with (
            patch.object(gh_health_utils, "SessionLocal", session_local),
            patch.object(gh_health_utils, "get_user_google_health_health_by_dates") as mock_health_sync,
        ):
            gh_health_utils.retrieve_google_health_users_health_for_days(2)
            mock_health_sync.assert_called_once()

    def test_run_refresh_job_and_sync_linked_providers_forward_explicit_is_auto_refresh(self):
        import modules.activities.activity_ingestion.provider_registry as ingestion_provider_registry
        import modules.activities.activity_ingestion.refresh_entry_service as refresh_entry_service
        import modules.activities.activity_ingestion.service as ingestion_service

        received_flags: list[bool | None] = []

        def _fake_fetch(user_id, window_start, window_end, *, is_auto_refresh=None):
            received_flags.append(is_auto_refresh)
            return []

        ingestion_provider_registry.clear()
        try:
            ingestion_provider_registry.register(
                ingestion_provider_registry.ActivityProvider("google_health", _fake_fetch, lambda _a, _l: [])
            )

            start = datetime(2027, 1, 2, 0, 0, tzinfo=UTC)
            end = datetime(2027, 1, 2, 23, 59, 59, tzinfo=UTC)

            refresh_entry_service.sync_linked_providers(1, start, end, provider="google_health", is_auto_refresh=True)
            refresh_entry_service.sync_linked_providers(1, start, end, provider="google_health", is_auto_refresh=False)
            assert received_flags == [True, False]

            received_flags.clear()
            fake_db = MagicMock()
            fake_db.__enter__.return_value = fake_db
            fake_db.__exit__.return_value = False

            with (
                patch.object(ingestion_service.core_database, "SessionLocal", return_value=fake_db),
                patch.object(ingestion_service.activity_ingestion_crud, "mark_processing", return_value=True),
                patch.object(ingestion_service.activity_ingestion_crud, "mark_completed"),
            ):
                with patch.object(
                    ingestion_service.activity_ingestion_crud,
                    "get_refresh_scope",
                    return_value=(1, "google_health", None, None),
                ):
                    ingestion_service.run_refresh_job("job-auto", MagicMock())

                with patch.object(
                    ingestion_service.activity_ingestion_crud,
                    "get_refresh_scope",
                    return_value=(1, "google_health", start, end),
                ):
                    ingestion_service.run_refresh_job("job-manual", MagicMock())

            assert received_flags == [True, False]
        finally:
            ingestion_provider_registry.clear()
