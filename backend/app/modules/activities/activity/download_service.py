"""Owner-only download of an activity as a portable GPS file."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy.orm import Session

import core.exceptions as core_exceptions
import modules.activities.activity.crud as activity_crud
import modules.activities.activity.gpx_export as activity_gpx_export

_CONTENT_TYPES = {
    ".gpx": "application/gpx+xml",
    ".tcx": "application/vnd.garmin.tcx+xml",
    ".fit": "application/octet-stream",
}


def activity_local_start(activity: object) -> datetime | None:
    """The activity start in the timezone stored on the activity.

    Args:
        activity: Anything with ``start_time`` and ``timezone``.

    Returns:
        The local start, or ``None`` when the activity has no start.
    """
    start = getattr(activity, "start_time", None)
    if not isinstance(start, datetime):
        return None
    moment = start if start.tzinfo is not None else start.replace(tzinfo=UTC)
    timezone_name = getattr(activity, "timezone", None)
    if isinstance(timezone_name, str) and timezone_name:
        try:
            return moment.astimezone(ZoneInfo(timezone_name))
        except (ZoneInfoNotFoundError, ValueError):
            return moment.astimezone(UTC)
    return moment.astimezone(UTC)


def download_filename(name: str | None, extension: str, when: datetime | None = None) -> str:
    """Build a safe download filename from the activity title and local start.

    Args:
        name: Activity name.
        extension: File extension, with or without a leading dot.
        when: Local start. The filename then ends with ``YYYY-MM-DD_HH-MM``.

    Returns:
        A single-path-segment filename such as ``Afternoon_Walk_2026-11-24_15-47.gpx``.
    """
    title = name.strip() if isinstance(name, str) else ""
    stem = re.sub(r"[^\w\s.-]+", "", title, flags=re.UNICODE).strip()
    stem = re.sub(r"[\s.]+", "_", stem).strip("._") or "activity"
    if when is not None:
        stem = f"{stem}_{when.strftime('%Y-%m-%d_%H-%M')}"
    ext = extension if extension.startswith(".") else f".{extension}"
    return f"{stem}{ext.lower()}"


def content_disposition(filename: str) -> str:
    """RFC 5987 Content-Disposition for an attachment.

    Args:
        filename: The suggested download name.

    Returns:
        The header value.
    """
    ascii_name = filename.encode("ascii", "replace").decode("ascii").replace('"', "")
    return f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{quote(filename)}'


def download_activity_file(
    activity_id: int,
    user_id: int,
    db: Session,
) -> tuple[bytes, str, str]:
    """Return a GPX built from the activity's stored, corrected streams.

    The original upload is not kept. Elevation, heart rate, cadence and calories
    are the values saved at import, and the GPX ``creator`` is the recording
    device stored on the activity. Only the owner may download. A missing
    activity, a non-owner, or an activity with no GPS stream is not found.

    Args:
        activity_id: The activity to export.
        user_id: The authenticated caller.
        db: Database session.

    Returns:
        ``(bytes, filename, media_type)``.

    Raises:
        core_exceptions.NotFoundError: When the caller may not download a file.
    """
    activity = activity_crud.get_activity_by_id_from_user_id(activity_id, user_id, db)
    if activity is None:
        raise core_exceptions.NotFoundError("Activity not found")

    payload = activity_gpx_export.gpx_bytes_from_streams(activity, db)
    if payload is None:
        raise core_exceptions.NotFoundError("Activity file not found")
    return (
        payload,
        download_filename(activity.name, ".gpx", when=activity_local_start(activity)),
        _CONTENT_TYPES[".gpx"],
    )
