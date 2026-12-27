"""Unit tests for GoogleHealthApiClient (401 refresh, 429/5xx backoff, 403 HR fallback, ACCOUNT_NOT_LINKED, echo filter)."""

from __future__ import annotations

from typing import Any

import pytest

import modules.google_health.api_client as api_client
import modules.google_health.utils as gh_utils


class _FakeResponse:
    def __init__(
        self,
        status_code: int,
        *,
        json_data: dict[str, Any] | None = None,
        text: str = "",
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status_code = status_code
        self._json_data = json_data
        self.text = text
        self.headers = headers or {}

    def json(self) -> dict[str, Any]:
        return self._json_data or {}


class _FakeSession:
    def __init__(self, responses: list[_FakeResponse]) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[str, dict[str, str]]] = []

    def get(self, url: str, *, headers: dict[str, str], timeout: int) -> _FakeResponse:
        self.calls.append((url, dict(headers)))
        return self._responses.pop(0)


class TestGoogleHealthApiClient:
    """Tests for Google Health API v4 HTTP client resilience and filtering."""

    def test_verify_identity_raises_account_not_linked(self):
        session = _FakeSession([_FakeResponse(400, text='{"error": {"message": "ACCOUNT_NOT_LINKED"}}')])
        client = api_client.GoogleHealthApiClient("tok-1", session=session)  # type: ignore[arg-type]

        with pytest.raises(api_client.GoogleHealthAccountNotLinkedError, match="not linked"):
            client.verify_identity()

    def test_401_triggers_single_refresh_and_retry(self):
        session = _FakeSession(
            [
                _FakeResponse(401, text="expired"),
                _FakeResponse(200, json_data={"userId": "u1"}),
            ]
        )
        refresh_calls = 0

        def _refresh() -> str:
            nonlocal refresh_calls
            refresh_calls += 1
            return "tok-refreshed"

        client = api_client.GoogleHealthApiClient(
            "tok-old",
            refresh_callback=_refresh,
            session=session,  # type: ignore[arg-type]
        )
        result = client.verify_identity()

        assert result == {"userId": "u1"}
        assert refresh_calls == 1
        assert session.calls[0][1]["Authorization"] == "Bearer tok-old"
        assert session.calls[1][1]["Authorization"] == "Bearer tok-refreshed"

    def test_401_after_refresh_raises_auth_error(self):
        session = _FakeSession([_FakeResponse(401), _FakeResponse(401)])
        client = api_client.GoogleHealthApiClient(
            "tok-old",
            refresh_callback=lambda: "tok-still-bad",
            session=session,  # type: ignore[arg-type]
        )

        with pytest.raises(gh_utils.GoogleHealthAuthError):
            client.verify_identity()

    def test_429_respects_retry_after_and_5xx_uses_exponential_backoff(self):
        sleeps: list[float] = []
        session = _FakeSession(
            [
                _FakeResponse(429, headers={"Retry-After": "3"}),
                _FakeResponse(503),
                _FakeResponse(200, json_data={"ok": True}),
            ]
        )
        client = api_client.GoogleHealthApiClient(
            "tok-1",
            session=session,  # type: ignore[arg-type]
            sleep_fn=sleeps.append,
            max_retries=3,
            base_backoff_seconds=1.0,
        )

        result = client.verify_identity()

        assert result == {"ok": True}
        assert sleeps == [3.0, 2.0]

    def test_403_on_heart_rates_gracefully_falls_back_without_crashing(self):
        session = _FakeSession([_FakeResponse(403, text="insufficient scopes")])
        client = api_client.GoogleHealthApiClient("tok-1", session=session)  # type: ignore[arg-type]

        first = client.list_heart_rates("2026-12-01T08:00:00Z", "2026-12-01T09:00:00Z")
        # Second call should short-circuit without hitting the network again
        second = client.list_heart_rates("2026-12-01T08:00:00Z", "2026-12-01T09:00:00Z")

        assert first == []
        assert second == []
        assert len(session.calls) == 1

    def test_list_exercises_paginates_and_filters_strivara_echo_origins(self):
        session = _FakeSession(
            [
                _FakeResponse(
                    200,
                    json_data={
                        "dataPoints": [
                            {
                                "name": "users/me/dataTypes/exercise/dataPoints/ex-1",
                                "dataOrigin": {"applicationId": "com.fitbit.FitbitMobile"},
                                "exercise": {"exerciseType": "RUNNING"},
                            },
                            {
                                "name": "users/me/dataTypes/exercise/dataPoints/ex-echo",
                                "dataOrigin": {"packageName": "com.aicon.strivara"},
                                "exercise": {"exerciseType": "RUNNING"},
                            },
                        ],
                        "nextPageToken": "page-2",
                    },
                ),
                _FakeResponse(
                    200,
                    json_data={
                        "dataPoints": [
                            {
                                "name": "users/me/dataTypes/exercise/dataPoints/ex-2",
                                "metadata": {"dataOrigin": "com.polar.beat"},
                                "exercise": {"exerciseType": "WALKING"},
                            },
                            {
                                "name": "users/me/dataTypes/exercise/dataPoints/ex-echo-2",
                                "exercise": {"dataOrigin": "Strivara Mobile"},
                            },
                        ],
                    },
                ),
            ]
        )
        client = api_client.GoogleHealthApiClient("tok-1", session=session)  # type: ignore[arg-type]

        exercises = client.list_exercises("2026-12-01", "2026-12-08")

        assert [api_client.point_id(p) for p in exercises] == ["ex-1", "ex-2"]
        assert len(session.calls) == 2
        assert "pageToken=page-2" in session.calls[1][0]
