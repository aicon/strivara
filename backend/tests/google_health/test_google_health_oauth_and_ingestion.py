"""Tests for Google Health OAuth2 flow, /privacy public route, dedup key, and Alembic migration."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import core.config as core_config
import core.cryptography as core_cryptography
import core.router as core_router
import model_registry as orm_model_registry
import modules.activities.activity.ingestion_service as activity_ingestion_service
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_ingestion.contracts as ingestion_contracts
import modules.google_health.utils as gh_utils
import modules.users.users_integrations.crud as user_integrations_crud
import modules.users.users_integrations.models as user_integrations_models
import modules.users.users_integrations.schema as user_integrations_schema


class TestPublicPrivacyRoute:
    """Verify the built-in public /privacy route works without authentication."""

    def test_privacy_route_returns_html_without_auth(self):
        test_app = FastAPI()
        test_app.include_router(core_router.router)
        client = TestClient(test_app)
        resp = client.get("/privacy")

        assert resp.status_code == 200
        assert "text/html" in resp.headers.get("content-type", "")
        assert "Strivara Privacy Policy" in resp.text
        assert "Google Health API v4" in resp.text
        assert "Android Health Connect" in resp.text
        assert "Write to Health Connect" in resp.text
        assert "Bluetooth Low Energy (BLE)" in resp.text
        assert "Google API Services User Data Policy" in resp.text
        assert "Limited Use" in resp.text
        assert "Full account &amp; data deletion" in resp.text

    def test_privacy_route_renders_configured_contact_email(self):
        test_app = FastAPI()
        test_app.include_router(core_router.router)
        client = TestClient(test_app)

        with patch.object(core_config.settings, "PRIVACY_CONTACT_EMAIL", "privacy@strivara.example.com"):
            resp = client.get("/privacy")

        assert resp.status_code == 200
        assert 'href="mailto:privacy@strivara.example.com"' in resp.text


class TestGoogleHealthOAuthAndCredentials:
    """Tests for hybrid per-user + server-fallback OAuth2 credentials and URL building."""

    def test_resolve_client_credentials_prefers_per_user_fernet_over_server_env(self):
        enc_id = core_cryptography.encrypt_token_fernet("user-client-id")
        enc_secret = core_cryptography.encrypt_token_fernet("user-client-secret")
        integrations = user_integrations_schema.UsersIntegrationsRead(
            id=1,
            user_id=1,
            google_health_client_id=enc_id,
            google_health_client_secret=enc_secret,
        )

        with (
            patch.object(core_config.settings, "GOOGLE_HEALTH_CLIENT_ID", "server-id"),
            patch.object(core_config.settings, "GOOGLE_HEALTH_CLIENT_SECRET", "server-secret"),
        ):
            cid, csec = gh_utils.resolve_client_credentials(integrations)

        assert cid == "user-client-id"
        assert csec == "user-client-secret"

    def test_resolve_client_credentials_falls_back_to_server_env(self):
        integrations = user_integrations_schema.UsersIntegrationsRead(id=1, user_id=1)

        with (
            patch.object(core_config.settings, "GOOGLE_HEALTH_CLIENT_ID", "server-id"),
            patch.object(core_config.settings, "GOOGLE_HEALTH_CLIENT_SECRET", "server-secret"),
        ):
            cid, csec = gh_utils.resolve_client_credentials(integrations)

        assert cid == "server-id"
        assert csec == "server-secret"

    def test_resolve_client_credentials_raises_when_none_configured(self):
        integrations = user_integrations_schema.UsersIntegrationsRead(id=1, user_id=1)

        with (
            patch.object(core_config.settings, "GOOGLE_HEALTH_CLIENT_ID", None),
            patch.object(core_config.settings, "GOOGLE_HEALTH_CLIENT_SECRET", None),
            pytest.raises(gh_utils.GoogleHealthConfigError),
        ):
            gh_utils.resolve_client_credentials(integrations)

    def test_build_authorization_url_includes_required_oauth_params_and_phase1_scopes(self):
        url = gh_utils.build_authorization_url(
            "cid-123",
            "state-xyz",
            redirect_uri="https://strivara.example.com/google-health/callback",
        )

        assert url.startswith("https://accounts.google.com/o/oauth2/v2/auth?")
        assert "client_id=cid-123" in url
        assert "state=state-xyz" in url
        assert "access_type=offline" in url
        assert "prompt=consent" in url
        assert "include_granted_scopes=true" in url
        assert "googlehealth.activity_and_fitness.readonly" in url
        assert "googlehealth.location.readonly" in url
        assert "googlehealth.health_metrics_and_measurements.readonly" in url

    def test_users_integrations_crud_encrypts_tokens_and_unlinks(self):
        orm_model_registry.import_all_models()
        engine = create_engine("sqlite:///:memory:")
        user_integrations_models.UsersIntegrations.__table__.create(engine)
        session_cls = sessionmaker(bind=engine)
        with session_cls() as db_session:
            user_integrations_crud.create_user_integrations(42, db_session)
            user_integrations_crud.set_user_google_health_client(42, "cid-abc", "csec-xyz", db_session)
            user_integrations_crud.set_user_google_health_state(42, "csrf-123", db_session)

            by_state = user_integrations_crud.get_user_integrations_by_google_health_state("csrf-123", db_session)
            assert by_state is not None
            assert by_state.user_id == 42
            # Stored values must be Fernet-encrypted, never plaintext
            assert by_state.google_health_client_id != "cid-abc"
            assert by_state.google_health_client_secret != "csec-xyz"

            expires_at = datetime.now(UTC) + timedelta(hours=1)
            user_integrations_crud.link_google_health_account(
                42,
                access_token="access-plain",
                refresh_token="refresh-plain",
                expires_at=expires_at,
                scopes=" ".join(gh_utils.PHASE1_SCOPES),
                db=db_session,
            )

            linked = user_integrations_crud.get_user_integrations_by_user_id(42, db_session)
            assert linked is not None
            assert linked.google_health_state is None
            assert linked.google_health_token != "access-plain"
            assert core_cryptography.decrypt_token_fernet(linked.google_health_token) == "access-plain"
            assert core_cryptography.decrypt_token_fernet(linked.google_health_refresh_token) == "refresh-plain"
            assert 42 in user_integrations_crud.list_user_ids_with_google_health_linked(0, 50, db_session)

            user_integrations_crud.unlink_google_health_account(42, db_session)
            unlinked = user_integrations_crud.get_user_integrations_by_user_id(42, db_session)
            assert unlinked is not None
            assert unlinked.google_health_token is None
            assert unlinked.google_health_refresh_token is None
            assert unlinked.google_health_client_id is None
            assert unlinked.google_health_client_secret is None

    def test_set_client_clears_old_tokens_and_expired_unlink_preserves_client(self):
        orm_model_registry.import_all_models()
        engine = create_engine("sqlite:///:memory:")
        user_integrations_models.UsersIntegrations.__table__.create(engine)
        session_cls = sessionmaker(bind=engine)
        with session_cls() as db_session:
            user_integrations_crud.create_user_integrations(7, db_session)
            user_integrations_crud.set_user_google_health_client(7, "cid-1", "csec-1", db_session)
            user_integrations_crud.link_google_health_account(
                7,
                access_token="tok-1",
                refresh_token="ref-1",
                expires_at=datetime.now(UTC) + timedelta(hours=1),
                scopes=" ".join(gh_utils.PHASE1_SCOPES),
                db=db_session,
            )

            # Updating per-user client credentials immediately invalidates stale tokens
            user_integrations_crud.set_user_google_health_client(7, "cid-2", "csec-2", db_session)
            after_change = user_integrations_crud.get_user_integrations_by_user_id(7, db_session)
            assert after_change is not None
            assert after_change.google_health_token is None
            assert after_change.google_health_refresh_token is None
            assert core_cryptography.decrypt_token_fernet(after_change.google_health_client_id) == "cid-2"

            # Re-link then simulate expired-token automatic unlink (clear_client=False)
            user_integrations_crud.link_google_health_account(
                7,
                access_token="tok-2",
                refresh_token="ref-2",
                expires_at=datetime.now(UTC) + timedelta(hours=1),
                scopes=" ".join(gh_utils.PHASE1_SCOPES),
                db=db_session,
            )
            user_integrations_crud.unlink_google_health_account(7, db_session, clear_client=False)
            after_expired = user_integrations_crud.get_user_integrations_by_user_id(7, db_session)
            assert after_expired is not None
            assert after_expired.google_health_token is None
            assert after_expired.google_health_refresh_token is None
            assert core_cryptography.decrypt_token_fernet(after_expired.google_health_client_id) == "cid-2"
            assert core_cryptography.decrypt_token_fernet(after_expired.google_health_client_secret) == "csec-2"

    def test_revoke_token_best_effort_posts_form_body_not_query_params(self):
        with patch("modules.google_health.utils.requests.post") as mock_post:
            gh_utils.revoke_token_best_effort("secret-refresh-token")

        mock_post.assert_called_once()
        _, kwargs = mock_post.call_args
        assert kwargs.get("data") == {"token": "secret-refresh-token"}
        assert "params" not in kwargs


class TestGoogleHealthDedupAndMigration:
    """Tests for GoogleHealthSource, ghealth dedup key, and Alembic migration metadata."""

    def test_google_health_source_and_dedup_key(self):
        source = ingestion_contracts.GoogleHealthSource(
            google_health_activity_id="ex-99",
            activity_name="Morning Run",
            activity_type=1,
        )
        assert source.kind == "google_health"

        start = datetime(2026, 12, 1, 8, 0, 0, tzinfo=UTC)
        activity = activity_schema.ActivityBase(
            user_id=1,
            name="Morning Run",
            distance=5000,
            activity_type=1,
            start_time=start,
            end_time=start + timedelta(minutes=30),
            google_health_activity_id="ex-99",
        )
        dedup = activity_ingestion_service._derive_dedup_key(activity, None)
        assert dedup == f"ghealth:ex-99:{int(start.timestamp())}"
        assert activity_ingestion_service._dedup_key_kind(dedup) == "ghealth"

    def test_alembic_migration_revises_previous_head(self):
        migration_path = (
            Path(__file__).resolve().parents[2]
            / "app"
            / "alembic"
            / "versions"
            / "v0_20_2"
            / "7_add_google_health_integration.py"
        )
        content = migration_path.read_text(encoding="utf-8")
        assert 'revision: str = "g4c9d2e15f37"' in content
        assert 'down_revision: str | None = "f3b8c1d04e26"' in content
        assert '"google_health_activity_id"' in content
        assert '"google_health_refresh_token"' in content
