"""Copy activity steps onto the daily total when an activity is stored or removed."""

import jasil.event_versioning as platform_event_versioning
from jasil.events import Event
from jasil.jobs.registry import JobHandlerRegistry
from jasil.providers import EventBusProvider
from jasil.subscribers import best_effort

import core.database as core_database
import core.logger as core_logger
import modules.activities.activity.events as activity_events
import modules.health.health_steps.activity_steps as health_activity_steps

logger = core_logger.get_logger(__name__)

RECORD_ACTIVITY_STEPS_SUBSCRIBER_ID = "health_steps.record"
FORGET_ACTIVITY_STEPS_SUBSCRIBER_ID = "health_steps.forget"


def record_activity_steps_for_event(event: Event) -> None:
    """Add a created activity's steps to that day's total.

    Args:
        event: The ``activity.created`` event.
    """
    payload = platform_event_versioning.parse_payload(activity_events.ActivityCreatedPayload, event)
    with core_database.SessionLocal() as db:
        health_activity_steps.apply_activity_steps(payload.activity_id, db)
    logger.debug(
        "Handled activity.created for health steps",
        extra=core_logger.context(activity_id=payload.activity_id, user_id=payload.user_id),
    )


def forget_activity_steps_for_event(event: Event) -> None:
    """Subtract a deleted activity's steps from that day's total.

    Args:
        event: The ``activity.deleted`` event.
    """
    payload = platform_event_versioning.parse_payload(activity_events.ActivityDeletedPayload, event)
    with core_database.SessionLocal() as db:
        health_activity_steps.release_activity_steps(payload.activity_id, db)
    logger.debug(
        "Handled activity.deleted for health steps",
        extra=core_logger.context(activity_id=payload.activity_id),
    )


on_activity_created_record_steps = best_effort(record_activity_steps_for_event)
on_activity_deleted_forget_steps = best_effort(forget_activity_steps_for_event)


def register_health_steps_subscribers(events: EventBusProvider) -> None:
    """Register the health-steps subscribers on the running bus.

    Args:
        events: The event bus to subscribe on.
    """
    events.subscribe(activity_events.ACTIVITY_CREATED, on_activity_created_record_steps)
    events.subscribe(activity_events.ACTIVITY_DELETED, on_activity_deleted_forget_steps)


def register_health_steps_durable_handlers(registry: JobHandlerRegistry) -> None:
    """Register the health-steps handlers as durable job subscribers.

    Args:
        registry: The durable-subscriber registry.
    """
    registry.register(
        activity_events.ACTIVITY_CREATED,
        RECORD_ACTIVITY_STEPS_SUBSCRIBER_ID,
        record_activity_steps_for_event,
    )
    registry.register(
        activity_events.ACTIVITY_DELETED,
        FORGET_ACTIVITY_STEPS_SUBSCRIBER_ID,
        forget_activity_steps_for_event,
    )
