"""Copy foot-sport activity steps onto the daily health steps total.

An imported or phone-uploaded walk already stores its step count on the
activity. This module adds that count to the calendar day the activity was
recorded on, and subtracts it again when the activity is deleted. A Garmin or
hand-entered daily total already includes the walk, so those days are left
alone. Each activity is recorded in ``health_activity_steps`` so a redelivered
event cannot add the steps a second time.
"""

from datetime import date
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import delete as sa_delete
from sqlalchemy import select
from sqlalchemy import update as sa_update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import core.logger as core_logger
import core.pagination as core_pagination
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.schema as activity_schema
import modules.health.health_steps.models as health_steps_models
import modules.health.health_steps.schema as health_steps_schema
import modules.users.users.utils as users_utils

logger = core_logger.get_logger(__name__)

ACTIVITY_SOURCE = health_steps_schema.Source.ACTIVITY.value


def apply_activity_steps(activity_id: int, db: Session) -> bool:
    """Add one activity's steps to its local day's total.

    No-ops when the activity is missing, hidden, not a foot sport, has no
    steps, was already copied, or the day already holds a Garmin or manual
    total.

    Args:
        activity_id: The stored activity.
        db: Database session. Committed when steps are copied.

    Returns:
        True when this call added the steps.
    """
    activity = activity_integration.get_activity_by_id(activity_id, db)
    if activity is None or not _counts_as_steps(activity):
        return False
    user_id = activity.user_id
    steps = activity.total_cycles
    if user_id is None or steps is None:
        return False
    if _contribution(activity_id, db) is not None:
        return False

    day = _local_date(activity, user_id, db)
    row = _steps_row(user_id, day, db)
    if row is not None and row.source != ACTIVITY_SOURCE:
        return False

    contribution = health_steps_models.HealthActivitySteps(
        activity_id=activity.id,
        user_id=user_id,
        date=day,
        steps=steps,
        released=False,
    )
    db.add(contribution)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        return False

    if row is None:
        db.add(
            health_steps_models.HealthSteps(
                user_id=user_id,
                date=day,
                steps=steps,
                source=ACTIVITY_SOURCE,
            )
        )
    else:
        row.steps += steps
    db.commit()
    logger.debug(
        "Added activity steps to the daily total",
        extra=core_logger.context(activity_id=activity.id, user_id=user_id, steps=steps, date=day.isoformat()),
    )
    return True


def release_activity_steps(activity_id: int, db: Session) -> bool:
    """Remove one activity's steps from the daily total.

    A contribution the user already cleared (``released``) is dropped without
    changing whatever total exists now. A day that a Garmin sync or a manual
    entry has since replaced is left at that replacement.

    Args:
        activity_id: The removed activity.
        db: Database session. Committed when a contribution existed.

    Returns:
        True when a contribution was removed.
    """
    contribution = _contribution(activity_id, db)
    if contribution is None:
        return False
    if not contribution.released:
        row = _steps_row(contribution.user_id, contribution.date, db)
        if row is not None and row.source == ACTIVITY_SOURCE:
            remaining = row.steps - contribution.steps
            if remaining <= 0:
                db.delete(row)
            else:
                row.steps = remaining
    db.delete(contribution)
    db.commit()
    logger.debug(
        "Removed activity steps from the daily total",
        extra=core_logger.context(activity_id=activity_id, user_id=contribution.user_id),
    )
    return True


def void_contributions(user_id: int, day: date | None, db: Session) -> None:
    """Keep contributed steps from being added or subtracted again.

    Used when the user deletes an activity-derived day. The caller commits.

    Args:
        user_id: Owner of the day.
        day: The calendar date being cleared.
        db: Database session.
    """
    if day is None:
        return
    db.execute(
        sa_update(health_steps_models.HealthActivitySteps)
        .where(
            health_steps_models.HealthActivitySteps.user_id == user_id,
            health_steps_models.HealthActivitySteps.date == day,
        )
        .values(released=True)
    )


def drop_contributions(user_id: int, day: date | None, db: Session) -> None:
    """Forget contributions for a day a device or manual total now owns.

    The caller commits. A later activity delete then finds nothing to subtract,
    because that total already includes the walk.

    Args:
        user_id: Owner of the day.
        day: The calendar date being replaced.
        db: Database session.
    """
    if day is None:
        return
    db.execute(
        sa_delete(health_steps_models.HealthActivitySteps).where(
            health_steps_models.HealthActivitySteps.user_id == user_id,
            health_steps_models.HealthActivitySteps.date == day,
        )
    )


def reconcile_activity_steps(db: Session) -> None:
    """Copy steps the create event missed, and subtract steps for deleted activities.

    Args:
        db: Database session. Each activity is committed on its own.
    """
    after_id = 0
    while True:
        activity_ids = activity_integration.list_foot_step_activity_ids(
            db,
            after_id=after_id,
            limit=core_pagination.DEFAULT_MAINTENANCE_BATCH_SIZE,
        )
        if not activity_ids:
            break
        for activity_id in activity_ids:
            _reconcile_one(apply_activity_steps, activity_id, db)
        after_id = activity_ids[-1]

    after_id = 0
    while True:
        contribution_ids = _contribution_ids(
            db, after_id=after_id, limit=core_pagination.DEFAULT_MAINTENANCE_BATCH_SIZE
        )
        if not contribution_ids:
            break
        live = activity_integration.filter_existing_activity_ids(contribution_ids, db)
        for activity_id in contribution_ids:
            if activity_id not in live:
                _reconcile_one(release_activity_steps, activity_id, db)
        after_id = contribution_ids[-1]


def _reconcile_one(operation, activity_id: int, db: Session) -> None:
    """Run one reconcile step, keeping a single failure from stopping the pass.

    Args:
        operation: ``apply_activity_steps`` or ``release_activity_steps``.
        activity_id: The activity to reconcile.
        db: Database session.
    """
    try:
        operation(activity_id, db)
    except Exception as err:
        db.rollback()
        logger.error(
            "Activity step reconcile failed",
            exc_info=err,
            extra=core_logger.context(activity_id=activity_id),
        )


def _counts_as_steps(activity: activity_schema.ActivityRead | None) -> bool:
    """Return whether this activity's cycles are foot strikes to copy.

    Args:
        activity: The stored activity, or None.

    Returns:
        True for a visible foot-sport activity with a positive step count.
    """
    if activity is None or activity.is_hidden or activity.user_id is None or activity.start_time is None:
        return False
    if activity.activity_type not in activity_constants.FOOT_STEP_ACTIVITY_TYPES:
        return False
    return activity.total_cycles is not None and activity.total_cycles > 0


def _local_date(activity: activity_schema.ActivityRead, user_id: int, db: Session) -> date:
    """Return the calendar date the activity started on, in its own zone.

    Args:
        activity: The stored activity.
        user_id: The owner, used when the activity has no timezone.
        db: Database session.

    Returns:
        The local calendar date. Falls back to the athlete's today when the
        activity has no start time.
    """
    start = activity.start_time
    if start is None:
        return users_utils.user_local_today(user_id, db)
    if start.tzinfo is None:
        start = start.replace(tzinfo=ZoneInfo("UTC"))
    zone_name = activity.timezone or users_utils.resolve_user_timezone(user_id, db)
    try:
        zone = ZoneInfo(zone_name)
    except ZoneInfoNotFoundError:
        zone = ZoneInfo(users_utils.resolve_user_timezone(user_id, db))
    return start.astimezone(zone).date()


def _contribution(activity_id: int, db: Session) -> health_steps_models.HealthActivitySteps | None:
    """Return the contribution row for an activity.

    Args:
        activity_id: The activity id.
        db: Database session.

    Returns:
        The contribution, or None.
    """
    stmt = select(health_steps_models.HealthActivitySteps).where(
        health_steps_models.HealthActivitySteps.activity_id == activity_id
    )
    return db.execute(stmt).scalar_one_or_none()


def _steps_row(user_id: int, day: date, db: Session) -> health_steps_models.HealthSteps | None:
    """Return the daily steps row for a user.

    Args:
        user_id: The owner.
        day: The calendar date.
        db: Database session.

    Returns:
        The row, or None.
    """
    stmt = select(health_steps_models.HealthSteps).where(
        health_steps_models.HealthSteps.user_id == user_id,
        health_steps_models.HealthSteps.date == day,
    )
    return db.execute(stmt).scalars().first()


def _contribution_ids(db: Session, *, after_id: int, limit: int) -> list[int]:
    """Return one page of activity ids that have a contribution row.

    Args:
        db: Database session.
        after_id: Return only ids greater than this.
        limit: Maximum rows.

    Returns:
        Activity ids, ascending.
    """
    stmt = (
        select(health_steps_models.HealthActivitySteps.activity_id)
        .where(health_steps_models.HealthActivitySteps.activity_id > after_id)
        .order_by(health_steps_models.HealthActivitySteps.activity_id)
        .limit(limit)
    )
    return list(db.scalars(stmt).all())
