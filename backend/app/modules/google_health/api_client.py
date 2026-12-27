"""Google Health API v4 HTTP client with retry, token refresh, and echo filtering."""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import requests

import core.logger as core_logger
import modules.google_health.tcx_merge as tcx_merge
import modules.google_health.utils as google_health_utils

logger = core_logger.get_logger(__name__)

API_BASE = "https://health.googleapis.com/v4"
IDENTITY_URL = f"{API_BASE}/users/me/identity"

_REQUEST_TIMEOUT_SECONDS = 120
_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
_MAX_BACKOFF_SECONDS = 60.0

# Package / origin substrings that identify exercises written by Strivara Mobile
# into Health Connect so we never echo-import our own recordings back.
_STRIVARA_ORIGIN_MARKERS: tuple[str, ...] = (
    "com.aicon.strivara",
    "strivara",
)


class GoogleHealthApiError(RuntimeError):
    """Raised when a Google Health API v4 call fails with a non-retryable error."""


class GoogleHealthAccountNotLinkedError(GoogleHealthApiError):
    """Raised when the authenticated Google account is not linked to Google Health / Fitbit."""


def lookback_civil_dates(days: int, today: date) -> tuple[str, str]:
    """Return ``(start_inclusive, end_exclusive)`` YYYY-MM-DD civil dates.

    Args:
        days: Number of days to look back (clamped to at least 1).
        today: Reference civil date.

    Returns:
        Tuple of ISO date strings ``(start_date, end_date_exclusive)``.
    """
    start = today - timedelta(days=max(1, days))
    end_exclusive = today + timedelta(days=1)
    return start.isoformat(), end_exclusive.isoformat()


def point_id(point: dict[str, Any]) -> str:
    """Extract the stable exercise data point ID from a Google Health dataPoint."""
    name = str(point.get("name") or "")
    if "/" in name:
        return name.rsplit("/", maxsplit=1)[-1]
    return name


def _iter_origin_strings(obj: Any) -> list[str]:
    """Collect string values from a ``dataOrigin`` field (string or nested dict)."""
    values: list[str] = []
    if isinstance(obj, str):
        values.append(obj)
    elif isinstance(obj, dict):
        for val in obj.values():
            values.extend(_iter_origin_strings(val))
    elif isinstance(obj, list):
        for item in obj:
            values.extend(_iter_origin_strings(item))
    return values


def is_strivara_echo_exercise(point: dict[str, Any]) -> bool:
    """Return True when an exercise data point originated from Strivara itself.

    Checks ``dataOrigin`` / ``data_origin`` at top-level, under ``metadata``,
    and under ``exercise`` so exercises written by Strivara Mobile to Health
    Connect are never echo-imported back into Strivara Server.

    Args:
        point: Raw exercise data point dict from Google Health API v4.

    Returns:
        ``True`` if the origin matches Strivara, ``False`` otherwise.
    """
    candidates: list[Any] = []
    for key in ("dataOrigin", "data_origin", "dataSource", "data_source"):
        if key in point:
            candidates.append(point[key])
    for container_key in ("metadata", "exercise"):
        container = point.get(container_key)
        if isinstance(container, dict):
            for key in ("dataOrigin", "data_origin", "dataSource", "data_source"):
                if key in container:
                    candidates.append(container[key])

    for raw in _iter_origin_strings(candidates):
        lowered = raw.strip().lower()
        if any(marker in lowered for marker in _STRIVARA_ORIGIN_MARKERS):
            return True
    return False


def _parse_retry_after(header_value: str | None) -> float | None:
    """Parse an integer/float ``Retry-After`` header value in seconds."""
    if not header_value:
        return None
    try:
        seconds = float(header_value.strip())
    except ValueError:
        return None
    if seconds < 0:
        return None
    return min(seconds, _MAX_BACKOFF_SECONDS)


class GoogleHealthApiClient:
    """HTTP client for Google Health API v4 (Phase 1: identity, exercises, TCX, HR)."""

    def __init__(
        self,
        access_token: str,
        *,
        refresh_callback: Callable[[], str] | None = None,
        scopes: str | None = None,
        session: requests.Session | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        max_retries: int = 3,
        base_backoff_seconds: float = 1.0,
    ) -> None:
        self._access_token = access_token
        self._refresh_callback = refresh_callback
        self._scopes = scopes or ""
        self._session = session or requests.Session()
        self._sleep = sleep_fn
        self._max_retries = max(0, max_retries)
        self._base_backoff = max(0.0, base_backoff_seconds)
        self._hr_forbidden = False

    def has_metrics_scope(self) -> bool:
        """Return True if stored scopes include health metrics (or scopes are unknown)."""
        if not self._scopes:
            return True
        return google_health_utils.METRICS_SCOPE in self._scopes.split()

    def _headers(self, accept: str | None = None) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._access_token}",
            "Accept": accept or "application/json",
        }

    def _get(self, url: str, *, accept: str | None = None) -> requests.Response:
        """Perform a GET request with single 401 refresh-retry and 429/5xx backoff.

        Args:
            url: Absolute Google Health API URL.
            accept: Optional ``Accept`` header override.

        Returns:
            The HTTP response.

        Raises:
            GoogleHealthAuthError: On unrecoverable 401 authentication failure.
        """
        refreshed = False
        attempt = 0
        while True:
            resp = self._session.get(url, headers=self._headers(accept), timeout=_REQUEST_TIMEOUT_SECONDS)

            if resp.status_code == 401:
                if not refreshed and self._refresh_callback is not None:
                    self._access_token = self._refresh_callback()
                    refreshed = True
                    continue
                raise google_health_utils.GoogleHealthAuthError("Google Health API returned HTTP 401 Unauthorized")

            if resp.status_code in _RETRYABLE_STATUS_CODES and attempt < self._max_retries:
                retry_after = _parse_retry_after(resp.headers.get("Retry-After"))
                delay = (
                    retry_after
                    if retry_after is not None
                    else min(self._base_backoff * (2**attempt), _MAX_BACKOFF_SECONDS)
                )
                logger.warning(
                    f"Google Health API HTTP {resp.status_code}; retrying in {delay:.1f}s "
                    f"(attempt {attempt + 1}/{self._max_retries})"
                )
                self._sleep(delay)
                attempt += 1
                continue

            return resp

    def verify_identity(self) -> dict[str, Any]:
        """Verify that the Google account is linked to Google Health / Fitbit.

        Returns:
            Parsed JSON identity payload.

        Raises:
            GoogleHealthAccountNotLinkedError: When ``ACCOUNT_NOT_LINKED`` is returned.
            GoogleHealthApiError: For any other HTTP error.
        """
        resp = self._get(IDENTITY_URL)
        if resp.status_code == 400 and "ACCOUNT_NOT_LINKED" in resp.text:
            raise GoogleHealthAccountNotLinkedError(
                "Google account is not linked to Google Health / Fitbit. "
                "Open the Google Health / Fitbit app, link your account, and try again."
            )
        if resp.status_code >= 400:
            raise GoogleHealthApiError(f"Google Health identity check failed: HTTP {resp.status_code}")
        return resp.json()

    def list_exercises(self, start_date: str, end_date_exclusive: str) -> list[dict[str, Any]]:
        """List non-echo exercise data points in ``[start_date, end_date_exclusive)``.

        Google Health v4 only supports ``civil_start_time`` filtering on exercise
        data points.

        Args:
            start_date: Inclusive civil start date (``YYYY-MM-DD``).
            end_date_exclusive: Exclusive civil end date (``YYYY-MM-DD``).

        Returns:
            List of exercise data point dicts with Strivara echo exercises removed.

        Raises:
            GoogleHealthApiError: When the API returns an error response.
        """
        points: list[dict[str, Any]] = []
        page_token: str | None = None
        filt = (
            f'exercise.interval.civil_start_time >= "{start_date}" AND '
            f'exercise.interval.civil_start_time < "{end_date_exclusive}"'
        )
        while True:
            params: dict[str, str] = {
                "pageSize": "25",
                "filter": filt,
            }
            if page_token:
                params["pageToken"] = page_token
            url = f"{API_BASE}/users/me/dataTypes/exercise/dataPoints?{urlencode(params)}"
            resp = self._get(url)
            if resp.status_code >= 400:
                raise GoogleHealthApiError(f"Google Health exercise list failed: HTTP {resp.status_code}")
            data = resp.json()
            for item in data.get("dataPoints") or []:
                if is_strivara_echo_exercise(item):
                    logger.info(f"Skipping Strivara echo exercise {point_id(item)}")
                    continue
                points.append(item)
            page_token = data.get("nextPageToken") or None
            if not page_token:
                break
        return points

    def list_heart_rates(
        self,
        start_time: str,
        end_time: str,
        *,
        field: str = "physical_time",
    ) -> list[tuple[datetime, int]]:
        """Fetch intraday heart-rate samples in ``[start_time, end_time)``.

        Gracefully degrades to an empty list when HTTP 403 is returned (e.g. the
        user did not grant the health-metrics scope).

        Args:
            start_time: Inclusive start timestamp (RFC3339 Z or civil clock).
            end_time: Exclusive end timestamp (RFC3339 Z or civil clock).
            field: Google Health filter field (``physical_time`` or ``civil_time``).

        Returns:
            Sorted list of ``(timestamp, bpm)`` tuples.
        """
        if self._hr_forbidden or not self.has_metrics_scope():
            return []

        filt = f'heart_rate.sample_time.{field} >= "{start_time}" AND heart_rate.sample_time.{field} < "{end_time}"'
        points: list[dict[str, Any]] = []
        page_token: str | None = None
        while True:
            params: dict[str, str] = {
                "pageSize": "5000",
                "filter": filt,
            }
            if page_token:
                params["pageToken"] = page_token
            url = f"{API_BASE}/users/me/dataTypes/heart-rate/dataPoints?{urlencode(params)}"
            resp = self._get(url)
            if resp.status_code == 403:
                self._hr_forbidden = True
                logger.warning(
                    "Google Health heart-rate endpoint returned 403 (missing metrics scope); "
                    "continuing sync without heart-rate merge"
                )
                return []
            if resp.status_code >= 400:
                logger.warning(f"Google Health heart-rate list failed: HTTP {resp.status_code}")
                return []
            data = resp.json()
            points.extend(data.get("dataPoints") or [])
            page_token = data.get("nextPageToken") or None
            if not page_token:
                break

        samples: list[tuple[datetime, int]] = []
        for point in points:
            hr = point.get("heartRate") or point.get("heart_rate") or {}
            bpm_raw = hr.get("beatsPerMinute") or hr.get("beats_per_minute")
            sample = hr.get("sampleTime") or hr.get("sample_time") or {}
            sample_time = sample.get("physicalTime") or sample.get("physical_time")
            if bpm_raw is None or not sample_time:
                continue
            dt = tcx_merge.parse_rfc3339(str(sample_time))
            try:
                bpm = round(float(bpm_raw))
            except (TypeError, ValueError):
                continue
            if dt is None or not (1 <= bpm <= 300):
                continue
            samples.append((dt, bpm))
        samples.sort(key=lambda item: item[0])
        return samples

    def _heart_rates_for_export(
        self,
        tcx: str,
        start_time: str | None,
        end_time: str | None,
    ) -> list[tuple[datetime, int]]:
        """Query heart-rate samples matching a TCX window (physical_time, then civil_time)."""
        start = tcx_merge.parse_rfc3339(start_time or "")
        end = tcx_merge.parse_rfc3339(end_time or "")
        tcx_start, tcx_end = tcx_merge.tcx_time_window(tcx)
        if start is None:
            start = tcx_start
        if end is None:
            end = tcx_end
        start, end = tcx_merge.pad_window(start, end)
        if start is None or end is None:
            return []
        if self._hr_forbidden or not self.has_metrics_scope():
            return []

        physical = self.list_heart_rates(
            tcx_merge.to_rfc3339_z(start),
            tcx_merge.to_rfc3339_z(end),
            field="physical_time",
        )
        if physical:
            return physical

        civil_start, civil_end = tcx_merge.pad_window(tcx_start, tcx_end)
        if civil_start is None or civil_end is None:
            civil_start, civil_end = start, end
        return self.list_heart_rates(
            tcx_merge.to_civil_clock(civil_start),
            tcx_merge.to_civil_clock(civil_end),
            field="civil_time",
        )

    def export_exercise_tcx(
        self,
        resource_name: str,
        *,
        exercise_type: str | None = None,
        start_time: str | None = None,
        end_time: str | None = None,
        average_hr_bpm: int | None = None,
    ) -> tuple[str, int]:
        """Export an exercise as TCX, normalize sport/creator, and merge intraday HR.

        Args:
            resource_name: Google Health exercise resource name.
            exercise_type: Exercise type enum string from ``exercise/dataPoints``.
            start_time: Optional exercise start timestamp (RFC3339).
            end_time: Optional exercise end timestamp (RFC3339).
            average_hr_bpm: Optional summary average HR fallback.

        Returns:
            Tuple of ``(tcx_xml_text, merged_hr_sample_count)``.

        Raises:
            GoogleHealthApiError: When the TCX export fails or is not valid TCX XML.
        """
        name = resource_name.lstrip("/")
        params = {"alt": "media", "partialData": "false"}
        url = f"{API_BASE}/{name}:exportExerciseTcx?{urlencode(params)}"
        resp = self._get(url, accept="application/tcx+xml, application/xml, text/xml, */*")
        if resp.status_code >= 400:
            raise GoogleHealthApiError(f"exportExerciseTcx failed for {resource_name}: HTTP {resp.status_code}")

        text = resp.text
        if "<TrainingCenterDatabase" not in text and "<Activity" not in text:
            raise GoogleHealthApiError(f"TCX export response is not XML-like for {resource_name}")

        text = tcx_merge.fix_tcx(text, exercise_type=exercise_type)
        if not tcx_merge.has_gps_trackpoints(text):
            return text, 0

        samples = self._heart_rates_for_export(text, start_time, end_time)
        text = tcx_merge.merge_heart_rate_into_tcx(text, samples, lap_avg_bpm=average_hr_bpm)
        return text, len(samples)
