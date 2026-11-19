"""Scheduled reconciliation for activity steps copied onto daily totals."""

import jasil.runtime as platform_runtime

import core.database as core_database
import core.logger as core_logger
import core.scheduler as core_scheduler
import modules.health.health_steps.activity_steps as health_activity_steps

logger = core_logger.get_logger(__name__)


def run_activity_steps_backfill() -> None:
    """Copy missed activity steps and drop contributions whose activity is gone.

    Acquires the coordination lock so only one replica runs the pass.
    """
    platform = platform_runtime.get_active_platform()
    with platform.lock.try_acquire("health_steps_backfill") as acquired:
        if not acquired:
            logger.debug("Health steps scheduler: another replica holds the backfill lock; skipping")
            return
        with core_database.SessionLocal() as db:
            health_activity_steps.reconcile_activity_steps(db)


def recurring_jobs() -> tuple[core_scheduler.ScheduledJob, ...]:
    """Return the activity-steps reconciliation job.

    Returns:
        The jobs to schedule.
    """
    return (
        core_scheduler.ScheduledJob(
            run_activity_steps_backfill,
            60,
            "backfill activity steps onto daily health totals",
        ),
    )


def schedule_activity_steps_backfill() -> None:
    """Queue one activity-steps reconciliation pass."""
    core_scheduler.run_once(
        run_activity_steps_backfill,
        job_id="strivara_backfill_activity_steps_oneshot",
        description="activity-steps backfill",
    )
