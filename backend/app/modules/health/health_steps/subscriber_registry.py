"""Subscriber registration and reconciliation for activity steps."""

from jasil.jobs.reconciliation import DurableSubscriberNet
from jasil.jobs.registry import JobHandlerRegistry
from jasil.providers import EventBusProvider

import modules.health.health_steps.scheduled_jobs as health_steps_scheduled_jobs
import modules.health.health_steps.subscribers as health_steps_subscribers


def register_bus_subscribers(events: EventBusProvider) -> None:
    """Register health-steps bus subscribers.

    Args:
        events: The event bus to subscribe on.
    """
    health_steps_subscribers.register_health_steps_subscribers(events)


def register_durable_handlers(registry: JobHandlerRegistry) -> None:
    """Register health-steps durable handlers.

    Args:
        registry: The durable-handler registry.
    """
    health_steps_subscribers.register_health_steps_durable_handlers(registry)


DURABLE_SUBSCRIBER_NETS: tuple[DurableSubscriberNet, ...] = (
    DurableSubscriberNet(
        health_steps_subscribers.RECORD_ACTIVITY_STEPS_SUBSCRIBER_ID,
        health_steps_scheduled_jobs.run_activity_steps_backfill,
    ),
    DurableSubscriberNet(
        health_steps_subscribers.FORGET_ACTIVITY_STEPS_SUBSCRIBER_ID,
        health_steps_scheduled_jobs.run_activity_steps_backfill,
    ),
)
