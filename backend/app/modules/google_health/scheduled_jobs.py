"""Scheduled work owned by the Google Health module.

Activity syncs run via the shared hourly ``activity_ingestion`` provider refresh
durable job (one job per linked user).
"""

import core.scheduler as core_scheduler


def recurring_jobs() -> tuple[core_scheduler.ScheduledJob, ...]:
    """Return the Google Health module's recurring scheduled jobs."""
    return ()
