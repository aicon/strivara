"""Mobile sliding 90 / absolute 365 refresh TTL helpers."""

from datetime import UTC, datetime, timedelta

import pytest

import modules.auth.constants as auth_constants
import modules.auth.exceptions as auth_exceptions
import modules.auth.sessions.utils as sessions_utils


class TestComputeMobileRefreshExpiry:
    def test_sliding_when_within_absolute_window(self):
        created = datetime(2026, 1, 1, tzinfo=UTC)
        now = datetime(2026, 2, 1, tzinfo=UTC)
        exp = sessions_utils.compute_mobile_refresh_expiry(created, now=now)
        assert exp == now + timedelta(days=auth_constants.MOBILE_REFRESH_SLIDING_DAYS)

    def test_caps_at_absolute_max(self):
        created = datetime(2026, 1, 1, tzinfo=UTC)
        # 300 days later: sliding 90 would go past absolute 365.
        now = created + timedelta(days=300)
        exp = sessions_utils.compute_mobile_refresh_expiry(created, now=now)
        absolute = created + timedelta(days=auth_constants.MOBILE_REFRESH_ABSOLUTE_DAYS)
        assert exp == absolute

    def test_past_absolute_raises_session_revoked(self):
        created = datetime(2025, 1, 1, tzinfo=UTC)
        now = created + timedelta(days=366)
        with pytest.raises(auth_exceptions.SessionRevokedError) as exc_info:
            sessions_utils.compute_mobile_refresh_expiry(created, now=now)
        assert exc_info.value.code == "session-revoked"

    def test_naive_sqlite_created_at_does_not_typeerror(self):
        """SQLite often returns naive UTC walls for DateTime(timezone=True)."""
        created_naive = datetime(2026, 1, 1)  # no tzinfo
        now = datetime(2026, 2, 1, tzinfo=UTC)
        exp = sessions_utils.compute_mobile_refresh_expiry(created_naive, now=now)
        assert exp.tzinfo is not None
        assert exp == now + timedelta(days=auth_constants.MOBILE_REFRESH_SLIDING_DAYS)

    def test_web_resolve_keeps_default_ttl(self):
        created = datetime(2026, 1, 1, tzinfo=UTC)
        now = datetime(2026, 2, 1, tzinfo=UTC)
        exp = sessions_utils.resolve_refresh_expiry(
            client_type="web", created_at=created, now=now
        )
        assert exp == now + timedelta(days=auth_constants.JWT_REFRESH_TOKEN_EXPIRE_DAYS)
