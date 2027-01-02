"""Core activity ingestion — persist a canonical :class:`ParsedActivity`.

This is the seam that makes parsing irrelevant to the activities core. It accepts
a format-agnostic :class:`~modules.activities.activity.contracts.ParsedActivity`,
persists its contributed components, and publishes ``activity.created``.
"""

import math
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import core.exceptions as core_exceptions
import core.logger as core_logger
import core.timezone as core_timezone
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.crud as activity_crud
import modules.activities.activity.event_publishers as activity_event_publishers
import modules.activities.activity.schema as activity_schema
import modules.activities.contributor_registry as activities_contributor_registry

logger = core_logger.get_logger(__name__)


@dataclass(frozen=True)
class ParsedActivityStoreResult:
    """What one store attempt did with a parsed activity.

    Attributes:
        activity: The stored row, whether this call inserted it or found it.
        already_stored: True when the sport/start/duration/distance rule
            refused a second copy. The caller did not insert a row.
    """

    activity: activity_schema.ActivityRead
    already_stored: bool

# Fallback start-time window used only when either recording lacks a positive
# duration. Otherwise, same-sport recordings match when their overlap covers at
# least OVERLAP_MATCH_RATIO of the shorter duration.
START_MATCH_WINDOW_SECONDS = 60
OVERLAP_MATCH_RATIO = 0.60


def _derive_dedup_key(
    activity: activity_schema.ActivityBase,
    source: activity_contracts.ImportSource | None,
) -> str | None:
    """Derive a stable idempotency key for an activity.

    Precedence:

    1. **Provider id** — Strava then Garmin Connect (both on the core ``Activity``
       schema). Provider ids are stable across server-side re-processing/edits, so
       they are the canonical identity for provider syncs. Garmin ids are salted
       with the start time because one multi-activity Garmin ``.fit`` splits into
       several activities that all carry the *same* Garmin activity id — without
       the salt every activity after the first was silently discarded as an
       already-ingested duplicate.
    2. **File content hash** — for file-based sources (upload / bulk import) that
       carry no provider id, ``source.content_hash`` (the SHA-256 of the parsed
       file) plus the activity's start time. The start-time salt keeps multiple
       activities parsed from one multi-activity ``.fit`` (which share a file
       hash) distinct.
    3. ``None`` — nothing to key on. A cross-source duplicate is then decided by
       :func:`recorded_activity_matches` (sport, start, duration, distance) and
       skipped instead of stored.

    Stays free of any file-format or provider-module coupling: it reads only the
    core schema + the ``ImportSource`` contract.

    Args:
        activity: The parsed activity schema.
        source: Where the activity came from, or None.

    Returns:
        The key, or None when there is nothing to key on.
    """
    if activity.strava_activity_id is not None:
        return f"strava:{activity.strava_activity_id}"
    if activity.garminconnect_activity_id is not None:
        if not isinstance(activity.start_time, datetime):
            return f"garmin:{activity.garminconnect_activity_id}"
        return f"garmin:{activity.garminconnect_activity_id}:{int(activity.start_time.timestamp())}"
    if isinstance(activity.google_health_activity_id, str) and activity.google_health_activity_id:
        if not isinstance(activity.start_time, datetime):
            return f"ghealth:{activity.google_health_activity_id}"
        return f"ghealth:{activity.google_health_activity_id}:{int(activity.start_time.timestamp())}"
    if source is not None and source.content_hash and isinstance(activity.start_time, datetime):
        return f"file:{source.content_hash}:{int(activity.start_time.timestamp())}"
    return None


def _valid_sport(value: object) -> int | None:
    """Return a sport code only when it is a real activity type.

    Args:
        value: The activity type read from a recording.

    Returns:
        The code, or None when it is missing or not a positive integer.
    """
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return None
    return value


def _valid_measure(value: object) -> float | None:
    """Return a non-negative finite measurement.

    Args:
        value: A duration in seconds or a distance in metres.

    Returns:
        The number, or None when it is missing, negative, or not finite.
    """
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    number = float(value)
    if not math.isfinite(number) or number < 0:
        return None
    return number


def _duration_seconds(activity: activity_schema.ActivityBase) -> float | None:
    """Return one recording's positive duration, preferring elapsed time.

    Args:
        activity: The recording to read.

    Returns:
        Positive elapsed seconds when usable, otherwise positive timer seconds,
        or None when neither is a positive duration.
    """
    elapsed = _valid_measure(activity.total_elapsed_time)
    if elapsed is not None and elapsed > 0:
        return elapsed
    timer = _valid_measure(activity.total_timer_time)
    if timer is not None and timer > 0:
        return timer
    return None


def _activity_interval(
    activity: activity_schema.ActivityBase,
) -> tuple[datetime, datetime, float | None] | None:
    """Return ``(start_utc, end_utc, duration_seconds)`` for an activity.

    Uses ``total_elapsed_time`` (falling back to ``total_timer_time``) to compute
    the end time from ``start_time``. When neither is positive, falls back to
    ``end_time`` if it is after ``start_time``.

    Args:
        activity: The recording to inspect.

    Returns:
        The UTC interval and positive duration (or None if missing/zero), or
        None when ``start_time`` is missing or invalid.
    """
    start = core_timezone.to_utc_aware(activity.start_time)
    if start is None:
        return None
    duration = _duration_seconds(activity)
    if duration is not None and duration > 0:
        return start, start + timedelta(seconds=duration), duration
    end_raw = getattr(activity, "end_time", None)
    end = core_timezone.to_utc_aware(end_raw) if isinstance(end_raw, datetime) else None
    if end is not None and end > start:
        return start, end, (end - start).total_seconds()
    return start, start, None


def _parsed_activity_has_gps(parsed: activity_contracts.ParsedActivity) -> bool:
    """Return whether an incoming parsed activity carries valid GPS trackpoints.

    Delegates through ``contributor_registry`` so ``activity`` never imports
    ``activity_streams`` (avoiding a package import cycle).

    Args:
        parsed: The canonical parsed activity.

    Returns:
        True when its streams include a ``STREAM_TYPE_MAP`` stream with at least
        one valid numeric lat/lon coordinate pair.
    """
    streams = parsed.components.get("streams")
    return activities_contributor_registry.parsed_activity_has_gps(streams)


def _stored_activities_with_gps(activity_ids: list[int], db: Session) -> set[int]:
    """Return which stored activity IDs carry valid GPS trackpoints.

    Delegates through ``contributor_registry`` so ``activity`` never imports
    ``activity_streams`` (avoiding a package import cycle).

    Args:
        activity_ids: Stored activity IDs to check.
        db: Database session.

    Returns:
        Set of IDs that have a ``STREAM_TYPE_MAP`` stream with at least one
        valid numeric lat/lon coordinate pair.
    """
    return activities_contributor_registry.stored_activities_with_gps(activity_ids, db)


def _is_better_non_gps(
    incoming: activity_schema.ActivityBase,
    existing: activity_schema.ActivityBase,
) -> bool:
    """Return whether an incoming GPS-less activity supersedes an existing one.

    Longer duration wins; on equal duration, greater distance wins.

    Args:
        incoming: The candidate replacement activity.
        existing: The currently stored GPS-less activity.

    Returns:
        True when ``incoming`` should replace ``existing``.
    """
    incoming_duration = _duration_seconds(incoming) or 0.0
    existing_duration = _duration_seconds(existing) or 0.0
    if incoming_duration > existing_duration:
        return True
    if incoming_duration < existing_duration:
        return False
    incoming_distance = _valid_measure(incoming.distance) or 0.0
    existing_distance = _valid_measure(existing.distance) or 0.0
    return incoming_distance > existing_distance


def _best_non_gps(candidates: list[activity_schema.ActivityRead]) -> activity_schema.ActivityRead:
    """Return the strongest GPS-less activity from a non-empty list.

    Args:
        candidates: Matching GPS-less stored activities.

    Returns:
        The candidate with the longest duration (tie-broken by distance).
    """
    best = candidates[0]
    for candidate in candidates[1:]:
        if _is_better_non_gps(candidate, best):
            best = candidate
    return best


def _dedup_key_kind(dedup_key: str) -> str:
    """Return the identity family encoded in a dedup key, without its value.

    Args:
        dedup_key: Stable idempotency key.

    Returns:
        ``strava``, ``garmin``, ``file``, ``profile``, or ``source`` for another explicit key.
    """
    kind, separator, _rest = dedup_key.partition(":")
    if separator and kind in {"strava", "garmin", "ghealth", "file", "profile"}:
        return kind
    return "source"


def recorded_activity_matches(
    incoming: activity_schema.ActivityBase,
    existing: activity_schema.ActivityBase,
) -> bool:
    """Return whether two recordings represent the same activity.

    Requires the same positive sport code and valid start times. When both
    recordings have a positive duration, they match iff their intervals overlap
    (``existing_start < new_end`` and ``existing_end > new_start``) and
    ``overlap_seconds / min_duration >= OVERLAP_MATCH_RATIO`` (60%). If either
    duration is missing or zero, falls back to the ±60s start-time window.

    Args:
        incoming: The activity about to be stored.
        existing: An activity already stored for the same user.

    Returns:
        True when the recordings match.
    """
    incoming_sport = _valid_sport(incoming.activity_type)
    existing_sport = _valid_sport(existing.activity_type)
    if incoming_sport is None or existing_sport is None or incoming_sport != existing_sport:
        return False
    incoming_interval = _activity_interval(incoming)
    existing_interval = _activity_interval(existing)
    if incoming_interval is None or existing_interval is None:
        return False
    new_start, new_end, new_duration = incoming_interval
    existing_start, existing_end, existing_duration = existing_interval

    if new_duration is None or new_duration <= 0 or existing_duration is None or existing_duration <= 0:
        return abs((new_start - existing_start).total_seconds()) <= START_MATCH_WINDOW_SECONDS

    if not (existing_start < new_end and existing_end > new_start):
        return False

    overlap_seconds = (min(new_end, existing_end) - max(new_start, existing_start)).total_seconds()
    min_duration = min(new_duration, existing_duration)
    return (overlap_seconds / min_duration) >= OVERLAP_MATCH_RATIO


def _matching_stored_activities(
    activity: activity_schema.ActivityBase,
    db: Session,
) -> list[activity_schema.ActivityRead]:
    """Return all visible stored activities that overlap/match this recording.

    Args:
        activity: The activity about to be stored.
        db: Database session.

    Returns:
        Matching visible existing activities, ordered by id. Empty when none match.
    """
    user_id = activity.user_id if isinstance(activity.user_id, int) else None
    activity_type = _valid_sport(activity.activity_type)
    if user_id is None or activity_type is None:
        return []
    interval = _activity_interval(activity)
    if interval is None:
        return []
    start_utc, end_utc, _duration = interval
    candidates = activity_crud.list_user_activities_overlapping(
        user_id,
        activity_type,
        start_utc,
        end_utc,
        db,
        start_window_seconds=START_MATCH_WINDOW_SECONDS,
    )
    return [candidate for candidate in candidates if recorded_activity_matches(activity, candidate)]


def _matching_stored_activity(
    activity: activity_schema.ActivityBase,
    db: Session,
) -> activity_schema.ActivityRead | None:
    """Return the first stored activity this recording duplicates, if any.

    Args:
        activity: The activity about to be stored.
        db: Database session.

    Returns:
        The first matching existing activity, or None when none match.
    """
    matches = _matching_stored_activities(activity, db)
    return matches[0] if matches else None


def _restore_dedup_key(
    activity: activity_contracts.ActivityCore,
    *,
    original_activity_id: object,
    archived_dedup_key: object,
) -> str | None:
    """Return the identity a profile archive can be recognised by.

    The key stored in the archive wins: that is the row's identity at export
    time, and a later export of the restored row carries it again. Without one,
    a Strava or Garmin id is the same identity the file import uses. An activity
    with neither is keyed by the id it had in that archive, which stays stable
    when the same archive is imported again.

    Args:
        activity: The activity parsed from the archive.
        original_activity_id: The activity id recorded in the archive.
        archived_dedup_key: The dedup key recorded in the archive, if it had one.

    Returns:
        The key, or None when the archive activity has no stable identity.
    """
    if isinstance(archived_dedup_key, str) and archived_dedup_key:
        return archived_dedup_key
    derived = _derive_dedup_key(activity, None)
    if derived is not None:
        return derived
    if isinstance(original_activity_id, bool) or not isinstance(original_activity_id, int):
        return None
    if original_activity_id < 1:
        return None
    return f"profile:{original_activity_id}"


def restore_activity(
    activity: activity_contracts.ActivityCore,
    db: Session,
    *,
    original_activity_id: int | None = None,
    archived_dedup_key: str | None = None,
) -> activity_contracts.RestoredActivity:
    """Stage one profile-restore activity, or return the row already stored for it.

    Nothing is committed and ``activity.created`` is not published: a bulk
    restore must not notify, render thumbnails or geocode inside the import
    loop. The caller commits. A second import of the same archive finds the key
    stored on the first one and inserts nothing.

    Args:
        activity: The activity parsed from the archive.
        db: Database session.
        original_activity_id: The activity id recorded in the archive.
        archived_dedup_key: The dedup key recorded in the archive, if it had one.

    Returns:
        The stored activity and whether this call inserted it.

    Raises:
        ProcessingError: When the activity could not be created and no stored
            row explains the conflict.
    """
    dedup_key = _restore_dedup_key(
        activity,
        original_activity_id=original_activity_id,
        archived_dedup_key=archived_dedup_key,
    )
    try:
        if isinstance(activity.user_id, int):
            activity_crud.lock_user_activity_import(activity.user_id, db)

        if dedup_key is not None and activity.user_id is not None:
            existing = activity_crud.get_activity_by_dedup_key(dedup_key, activity.user_id, db)
            if existing is not None:
                logger.info(
                    "Skipped profile restore because the activity is already stored",
                    extra=core_logger.context(
                        match="dedup_key",
                        key_kind=_dedup_key_kind(dedup_key),
                        activity_id=existing.id,
                    ),
                )
                return activity_contracts.RestoredActivity(activity=existing, created=False)

        created_activity = activity_crud.create_activity(activity, db, dedup_key=dedup_key)
        if created_activity is None or created_activity.user_id is None:
            raise core_exceptions.ProcessingError("Error creating activity")
        return activity_contracts.RestoredActivity(activity=created_activity, created=True)
    except IntegrityError as err:
        # The unique (user_id, dedup_key) index, or the global Strava id, lost a
        # race with another restore. The other transaction stored the row.
        db.rollback()
        winner = (
            activity_crud.get_activity_by_dedup_key(dedup_key, activity.user_id, db)
            if dedup_key is not None and activity.user_id is not None
            else None
        )
        if winner is None and activity.strava_activity_id is not None and activity.user_id is not None:
            winner = activity_crud.get_activity_by_strava_id_from_user_id(
                activity.strava_activity_id,
                activity.user_id,
                db,
            )
        if winner is None:
            logger.error(
                "Integrity error in restore_activity: no stored row explains the conflict",
                exc_info=err,
                extra=core_logger.context(dedup_key=dedup_key),
            )
            raise core_exceptions.ProcessingError("Error creating activity") from err
        logger.info(
            "Skipped profile restore because the activity was stored concurrently",
            extra=core_logger.context(
                match="dedup_key",
                key_kind=_dedup_key_kind(dedup_key) if dedup_key is not None else "strava",
                activity_id=winner.id,
            ),
        )
        return activity_contracts.RestoredActivity(activity=winner, created=False)
    except core_exceptions.DomainError:
        db.rollback()
        raise


def store_parsed_activity(
    parsed: activity_contracts.ParsedActivity,
    db: Session,
) -> activity_schema.ActivityRead:
    """Stage a canonical parsed activity and return the stored row.

    A similarity skip still returns the existing row. Callers that need to
    tell a new row from that skip use :func:`store_parsed_activity_result`.
    """
    return store_parsed_activity_result(parsed, db).activity


def store_parsed_activity_result(
    parsed: activity_contracts.ParsedActivity,
    db: Session,
) -> ParsedActivityStoreResult:
    """Stage a parsed activity, its children and ``activity.created``.

    Nothing is committed: the caller commits, and the event follows that commit.
    A re-import of an already stored activity stages nothing.

    Args:
        parsed: The canonical parsed activity to store.
        db: Database session.

    Returns:
        The stored activity, and whether the similarity rule refused a new row.

    Raises:
        ProcessingError: When the activity could not be created.
    """
    # Bound before the try so the IntegrityError handler can always read it.
    dedup_key: str | None = None
    try:
        # One user's imports share a transaction lock on PostgreSQL, so a
        # similarity check cannot miss a row the other request has not committed
        # yet. The unique ``(user_id, dedup_key)`` index remains the guarantee
        # for an identical source; SQLite has no advisory lock and relies on it.
        if isinstance(parsed.activity.user_id, int):
            activity_crud.lock_user_activity_import(parsed.activity.user_id, db)

        # Idempotency: a stable dedup_key makes re-import of an
        # already-ingested activity a true no-op. Prefer an explicit key from the
        # source, otherwise derive one from the activity's provider ids. When a
        # key is present and already stored for this owner, return the existing
        # activity without creating a duplicate row, its children, or
        # re-publishing ``activity.created``.
        source = parsed.source
        dedup_key = (
            source.dedup_key if source is not None and source.dedup_key else _derive_dedup_key(parsed.activity, source)
        )

        component_work = []
        for key, data in parsed.components.items():
            if data is None:
                continue
            contributor = activities_contributor_registry.get_activity_ingestion_contributor(key)
            if contributor is None:
                logger.error(
                    "No activity ingestion contributor is registered for a parsed component",
                    extra=core_logger.context(component=key),
                )
                raise core_exceptions.ProcessingError()
            component_work.append((contributor, data))

        if dedup_key is not None and parsed.activity.user_id is not None:
            existing = activity_crud.get_activity_by_dedup_key(dedup_key, parsed.activity.user_id, db)
            if existing is not None:
                logger.info(
                    "Skipped activity import because the source identity is already stored",
                    extra=core_logger.context(
                        match="dedup_key",
                        key_kind=_dedup_key_kind(dedup_key),
                        activity_id=existing.id,
                    ),
                )
                return ParsedActivityStoreResult(activity=existing, already_stored=False)

        # Time-overlap collision resolution with GPS priority (no data/HR merge):
        # - Existing GPS + New non-GPS -> keep existing GPS, skip new.
        # - Existing non-GPS + New GPS -> delete overlapping non-GPS row(s), store new GPS.
        # - Existing non-GPS + New non-GPS -> keep longer (tie-break: greater distance).
        # - Existing GPS + New GPS -> keep existing GPS, skip new.
        matching = _matching_stored_activities(parsed.activity, db)
        if matching:
            gps_ids = _stored_activities_with_gps([item.id for item in matching], db)
            matching_gps = [item for item in matching if item.id in gps_ids]
            matching_non_gps = [item for item in matching if item.id not in gps_ids]
            incoming_has_gps = _parsed_activity_has_gps(parsed)

            if matching_gps:
                # When one or more visible overlapping GPS records already exist
                # (even alongside legacy overlapping GPS-less records), reject the
                # incoming record without modifying or deleting any existing rows.
                winner = matching_gps[0]
                logger.info(
                    "Skipped activity import because an overlapping GPS activity is already stored",
                    extra=core_logger.context(
                        match="overlap_gps_kept",
                        activity_id=winner.id,
                        incoming_has_gps=incoming_has_gps,
                    ),
                )
                return ParsedActivityStoreResult(activity=winner, already_stored=True)

            if incoming_has_gps:
                for candidate in matching_non_gps:
                    activity_crud.delete_activity(candidate.id, parsed.activity.user_id, db, record_tombstone=False)
                    activity_event_publishers.publish_activity_deleted(candidate.id, parsed.activity.user_id, db)
                logger.info(
                    "Replaced overlapping GPS-less activity records with incoming GPS activity",
                    extra=core_logger.context(
                        match="overlap_gps_replaced_non_gps",
                        deleted_count=len(matching_non_gps),
                    ),
                )
            else:
                best_existing = _best_non_gps(matching_non_gps)
                if _is_better_non_gps(parsed.activity, best_existing):
                    for candidate in matching_non_gps:
                        activity_crud.delete_activity(candidate.id, parsed.activity.user_id, db, record_tombstone=False)
                        activity_event_publishers.publish_activity_deleted(candidate.id, parsed.activity.user_id, db)
                    logger.info(
                        "Replaced overlapping GPS-less activity with longer/farther GPS-less activity",
                        extra=core_logger.context(
                            match="overlap_non_gps_replaced",
                            deleted_count=len(matching_non_gps),
                        ),
                    )
                else:
                    logger.info(
                        "Skipped activity import because a better or equal overlapping GPS-less activity is already stored",
                        extra=core_logger.context(
                            match="overlap_non_gps_kept",
                            activity_id=best_existing.id,
                        ),
                    )
                    return ParsedActivityStoreResult(activity=best_existing, already_stored=True)

        created_activity = activity_crud.create_activity(parsed.activity, db, dedup_key=dedup_key)

        if created_activity is None:
            logger.error(
                "store_parsed_activity: create_activity returned no activity",
                extra=core_logger.context(user_id=parsed.activity.user_id, dedup_key=dedup_key),
            )
            raise core_exceptions.ProcessingError("Error creating activity")

        if created_activity.user_id is None:
            logger.error(
                "store_parsed_activity: created activity has no owner",
                extra=core_logger.context(activity_id=created_activity.id, dedup_key=dedup_key),
            )
            raise core_exceptions.ProcessingError("Error creating activity")

        source_kind = source.kind if source is not None else "unknown"
        logger.debug(
            "Created activity from parsed file",
            extra=core_logger.context(
                activity_id=created_activity.id,
                user_id=created_activity.user_id,
                source_kind=source_kind,
            ),
        )

        # Contributors only stage, so the parent and children land in one
        # transaction. Unknown keys fail closed above rather
        # than silently dropping parsed data.
        for contributor, data in component_work:
            contributor.persist(data, created_activity, db)

        logger.debug(
            "Stored parsed activity components",
            extra=core_logger.context(
                activity_id=created_activity.id,
                component_keys=tuple(contributor.key for contributor, _data in component_work),
            ),
        )

        # Stage the domain fact with the rows. Derived work reacts by subscribing to
        # ``activity.created``; this service has no knowledge of what consumes it.
        # When durable jobs are enabled the outbox row joins the caller's
        # transaction and commits with the domain rows; otherwise the event
        # dispatches on the bus after the caller's commit (best-effort — the stored
        # activity is the source of truth).
        activity_event_publishers.publish_activity_created(
            created_activity.id,
            created_activity.user_id,
            duplicate_start_time=created_activity.is_hidden,
            db=db,
            source=f"ingest:{source_kind}",
        )

        return ParsedActivityStoreResult(activity=created_activity, already_stored=False)
    except IntegrityError as err:
        # The pre-insert dedup check above is read-then-write, so a concurrent
        # import of the same activity can pass it and both inserts race. The
        # unique index on (user_id, dedup_key) is what actually guarantees
        # idempotency; losing that race means the other worker stored it, which
        # is precisely the outcome the caller wanted. Roll back and return the
        # winner rather than surfacing a 500 for a successful import.
        db.rollback()
        if dedup_key is None or parsed.activity.user_id is None:
            logger.error(
                "Integrity error in store_parsed_activity: no dedup key to resolve the conflict",
                exc_info=err,
                extra=core_logger.context(user_id=parsed.activity.user_id, dedup_key=dedup_key),
            )
            raise core_exceptions.ProcessingError("Error creating activity") from err

        winner = activity_crud.get_activity_by_dedup_key(dedup_key, parsed.activity.user_id, db)
        if winner is None:
            # The integrity error was not the dedup race (some other constraint).
            logger.error(
                "Integrity error in store_parsed_activity: not a dedup-key race",
                exc_info=err,
                extra=core_logger.context(user_id=parsed.activity.user_id, dedup_key=dedup_key),
            )
            raise core_exceptions.ProcessingError("Error creating activity") from err

        logger.info(
            "Skipped activity import because the source identity was stored concurrently",
            extra=core_logger.context(
                match="dedup_key",
                key_kind=_dedup_key_kind(dedup_key),
                activity_id=winner.id,
            ),
        )
        return ParsedActivityStoreResult(activity=winner, already_stored=False)
    except core_exceptions.DomainError:
        # Roll back the in-flight unit of work so no partial rows survive and the
        # session stays clean for the caller (bulk import reuses one session).
        # Caught only to clean up — this layer never constructs the error, and
        # never decides its status.
        db.rollback()
        raise
    except Exception:
        # Ensure any unexpected error during delete + insert rolls back the
        # transaction atomically so replaced rows are never lost on failure.
        db.rollback()
        raise
