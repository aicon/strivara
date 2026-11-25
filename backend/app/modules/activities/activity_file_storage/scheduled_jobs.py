"""Scheduled work owned by the activity-file-storage package."""

import jasil.runtime as platform_runtime

import core.logger as core_logger
import core.scheduler as core_scheduler
import modules.activities.activity_file_storage.constants as activity_file_storage_constants

logger = core_logger.get_logger(__name__)


def sweep_orphaned_activity_files() -> None:
    """Delete retained original activity files.

    Corrected tracks live in the database. The original upload under
    ``activity_files/processed/`` is not kept. Thumbnails and media are other
    storage areas and are not touched. Scheduler-invoked, with no request to
    carry the provider, so this entry point resolves it and holds the
    coordination lock so only one replica runs the pass.
    """
    platform = platform_runtime.get_active_platform()
    with platform.lock.try_acquire("activity_file_sweep") as acquired:
        if not acquired:
            logger.debug("Activity-file sweep: another replica holds the lock; skipping")
            return
        removed = platform.storage.delete_prefix(
            activity_file_storage_constants.ACTIVITY_FILE_STORAGE_AREA,
            "processed",
        )
        if removed:
            logger.info("Removed retained activity source files", extra=core_logger.context(removed=removed))


def recurring_jobs() -> tuple[core_scheduler.ScheduledJob, ...]:
    """Return the retained-file reconciliation jobs.

    Returns:
        The jobs to schedule.
    """
    return (
        core_scheduler.ScheduledJob(
            sweep_orphaned_activity_files,
            1440,
            "remove retained original activity files",
        ),
    )
