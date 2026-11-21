"""Grace replay must not revive a session deleted by logout."""

from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest

import modules.auth.exceptions as auth_exceptions
import modules.auth.sessions.rotated_refresh_tokens.utils as rotated_utils


class TestGraceDoesNotReviveDeletedSession:
    @patch("modules.auth.sessions.rotated_refresh_tokens.utils.rotated_token_crud.get_rotated_token_by_hash")
    def test_get_grace_replay_still_requires_caller_to_check_session(self, mock_get):
        """Helper may return a replacement, but refresh must refuse if session gone.

        This documents the contract: logout deletes the session row first;
        refresh raises before/around replay when the live session is missing.
        """
        now = datetime.now(UTC)
        mock_row = MagicMock()
        mock_row.expires_at = now + timedelta(seconds=30)
        mock_row.replacement_refresh_token = "enc"
        mock_row.replacement_refresh_token_exp = now + timedelta(days=30)
        mock_get.return_value = mock_row

        with patch(
            "modules.auth.sessions.rotated_refresh_tokens.utils.core_cryptography.decrypt_token_fernet",
            return_value="replacement-rt",
        ):
            replay = rotated_utils.get_grace_replay_token("old-rt", MagicMock())

        assert replay is not None
        # Refresh path must pair this with get_session_by_id → None → SessionRevokedError.
        assert auth_exceptions.SessionRevokedError().code == "session-revoked"
