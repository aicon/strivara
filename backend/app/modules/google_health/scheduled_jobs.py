"""Scheduled work owned by the Google Health module.

Activity syncs run via the shared hourly ``activity_ingestion`` provider refresh
durable job (one job per linked user). Daily health metrics (steps, sleep, RHR,
HRV, SpO2, respiration, skin temp, weight) run on a 4-hourly schedule.
"""

import core.scheduler as core_scheduler
import modules.google_health.health_utils as google_health_health_utils


def recurring_jobs() -> tuple[core_scheduler.ScheduledJob, ...]:
    """Return the Google Health module's recurring scheduled jobs."""
    return (
        core_scheduler.ScheduledJob(
            google_health_health_utils.retrieve_google_health_users_health_for_days,
            240,
            "retrieve last 2 days Google Health users health data",
            [2],
            "google_health_health_sync",
        ),
    )
