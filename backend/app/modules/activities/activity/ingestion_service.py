"""Core activity ingestion — persist a canonical :class:`ParsedActivity`.

This is the seam that makes parsing irrelevant to the activities core. It accepts
a format-agnostic :class:`~modules.activities.activity.contracts.ParsedActivity`,
persists its contributed components, and publishes ``activity.created``.
"""

from datetime import datetime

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

# A second recording of the same outing. All four have to hold; any miss keeps
# both activities, so two real outings that merely start close together stay.
START_MATCH_WINDOW_SECONDS = 60
DURATION_MATCH_ABSOLUTE_SECONDS = 30
DURATION_MATCH_RATIO = 0.10
DISTANCE_MATCH_ABSOLUTE_METERS = 100
DISTANCE_MATCH_RATIO = 0.05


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
    if source is not None and source.content_hash and isinstance(activity.start_time, datetime):
        return f"file:{source.content_hash}:{int(activity.start_time.timestamp())}"
    return None


def _within_tolerance(left: float, right: float, absolute: float, ratio: float) -> bool:
    """Return whether two measurements agree within an absolute or relative band.

    Args:
        left: First measurement.
        right: Second measurement.
        absolute: Maximum absolute difference that still counts as the same.
        ratio: Maximum relative difference, measured against the larger value.

    Returns:
        True when the difference is inside either band.
    """
    delta = abs(left - right)
    if delta <= absolute:
        return True
    baseline = max(abs(left), abs(right))
    return baseline > 0 and delta / baseline <= ratio


def _shared_duration(
    incoming: activity_schema.ActivityBase,
    existing: activity_schema.ActivityBase,
) -> tuple[float, float] | None:
    """Return one duration pair both activities actually recorded.

    Elapsed time is the wall clock of the outing. Timer time is the fallback
    when neither file recorded elapsed time. Mixing the two would treat a pause
    difference as a match.

    Args:
        incoming: The activity about to be stored.
        existing: An activity already stored for the same user.

    Returns:
        The two durations in seconds, or None when they cannot be compared.
    """
    if incoming.total_elapsed_time is not None and existing.total_elapsed_time is not None:
        return float(incoming.total_elapsed_time), float(existing.total_elapsed_time)
    if incoming.total_timer_time is not None and existing.total_timer_time is not None:
        return float(incoming.total_timer_time), float(existing.total_timer_time)
    return None


def recorded_activity_matches(
    incoming: activity_schema.ActivityBase,
    existing: activity_schema.ActivityBase,
) -> bool:
    """Return whether two recordings are the same outing.

    Same sport, start within :data:`START_MATCH_WINDOW_SECONDS`, duration within
    :data:`DURATION_MATCH_ABSOLUTE_SECONDS` or :data:`DURATION_MATCH_RATIO`, and
    distance within :data:`DISTANCE_MATCH_ABSOLUTE_METERS` or
    :data:`DISTANCE_MATCH_RATIO`. A missing duration is not a match.

    Args:
        incoming: The activity about to be stored.
        existing: An activity already stored for the same user.

    Returns:
        True when every condition holds.
    """
    if incoming.activity_type != existing.activity_type:
        return False
    incoming_start = core_timezone.to_utc_aware(incoming.start_time)
    existing_start = core_timezone.to_utc_aware(existing.start_time)
    if incoming_start is None or existing_start is None:
        return False
    if abs((incoming_start - existing_start).total_seconds()) > START_MATCH_WINDOW_SECONDS:
        return False
    durations = _shared_duration(incoming, existing)
    if durations is None:
        return False
    if not _within_tolerance(*durations, DURATION_MATCH_ABSOLUTE_SECONDS, DURATION_MATCH_RATIO):
        return False
    return _within_tolerance(
        float(incoming.distance),
        float(existing.distance),
        DISTANCE_MATCH_ABSOLUTE_METERS,
        DISTANCE_MATCH_RATIO,
    )


def _matching_stored_activity(
    activity: activity_schema.ActivityBase,
    db: Session,
) -> activity_schema.ActivityRead | None:
    """Return the stored activity this recording duplicates, if there is one.

    Args:
        activity: The activity about to be stored.
        db: Database session.

    Returns:
        The existing activity to keep, or None when this recording should be stored.
    """
    start = activity.start_time if isinstance(activity.start_time, datetime) else None
    user_id = activity.user_id if isinstance(activity.user_id, int) else None
    activity_type = activity.activity_type if isinstance(activity.activity_type, int) else None
    if start is None or user_id is None or activity_type is None:
        return None
    aware_start = core_timezone.to_utc_aware(start)
    if aware_start is None:
        return None
    nearby = activity_crud.list_user_activities_starting_near(
        user_id,
        activity_type,
        aware_start,
        START_MATCH_WINDOW_SECONDS,
        db,
    )
    for candidate in nearby:
        if recorded_activity_matches(activity, candidate):
            return candidate
    return None


def store_parsed_activity(
    parsed: activity_contracts.ParsedActivity,
    db: Session,
) -> activity_schema.ActivityRead:
    """Stage a parsed activity, its children and ``activity.created``.

    Nothing is committed: the caller commits, and the event follows that commit.
    A re-import of an already stored activity stages nothing.

    Args:
        parsed: The canonical parsed activity to store.
        db: Database session.

    Returns:
        The created activity schema (with generated id / ``created_at``).

    Raises:
        ProcessingError: When the activity could not be created.
    """
    # Bound before the try so the IntegrityError handler can always read it.
    dedup_key: str | None = None
    try:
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
                logger.debug(
                    "Skipping re-import: dedup key already ingested",
                    extra=core_logger.context(
                        dedup_key=dedup_key,
                        activity_id=existing.id,
                        user_id=parsed.activity.user_id,
                    ),
                )
                return existing

        # A different file or provider of the same outing has a different dedup
        # key. Skip it when sport, start, duration and distance all agree, so
        # the row is never stored and never shown.
        existing_recording = _matching_stored_activity(parsed.activity, db)
        if existing_recording is not None:
            logger.debug(
                "Skipping re-import: recorded activity already stored",
                extra=core_logger.context(
                    activity_id=existing_recording.id,
                    user_id=parsed.activity.user_id,
                    activity_type=parsed.activity.activity_type,
                ),
            )
            return existing_recording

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

        return created_activity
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

        logger.debug(
            "Lost the insert race for dedup key; treating re-import as a no-op",
            extra=core_logger.context(
                dedup_key=dedup_key,
                activity_id=winner.id,
                user_id=parsed.activity.user_id,
            ),
        )
        return winner
    except core_exceptions.DomainError:
        # Roll back the in-flight unit of work so no partial rows survive and the
        # session stays clean for the caller (bulk import reuses one session).
        # Caught only to clean up — this layer never constructs the error, and
        # never decides its status.
        db.rollback()
        raise
