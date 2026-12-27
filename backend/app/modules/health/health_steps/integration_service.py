"""Read-only public surface for the health steps module."""

from datetime import date
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

import modules.health.health_steps.crud as health_steps_crud
import modules.health.health_steps.effective_steps as health_effective_steps
import modules.health.health_steps.models as health_steps_models
import modules.health.health_steps.schema as health_steps_schema
import modules.users.users.utils as users_utils


def get_daily_steps_in_range(
    user_id: int,
    start_date: date,
    end_date: date,
    db: Session,
) -> dict[date, tuple[int, str | None]]:
    """Return daily step rows for a user over ``[start_date, end_date]``.

    Args:
        user_id: Owning user ID.
        start_date: Inclusive start calendar date.
        end_date: Inclusive end calendar date.
        db: Database session.

    Returns:
        Mapping of calendar date to ``(steps, source)``.
    """
    stmt = (
        select(
            health_steps_models.HealthSteps.date,
            health_steps_models.HealthSteps.steps,
            health_steps_models.HealthSteps.source,
        )
        .where(
            health_steps_models.HealthSteps.user_id == user_id,
            health_steps_models.HealthSteps.date >= start_date,
            health_steps_models.HealthSteps.date <= end_date,
        )
        .order_by(health_steps_models.HealthSteps.date.asc())
    )
    rows = db.execute(stmt).all()
    result: dict[date, tuple[int, str | None]] = {}
    for row_date, row_steps, row_source in rows:
        if row_date is None or row_steps is None:
            continue
        result[row_date] = (int(row_steps), row_source)
    return result


def get_daily_steps_with_intervals_in_range(
    user_id: int,
    start_date: date,
    end_date: date,
    db: Session,
) -> dict[date, tuple[int, str | None, list[dict[str, Any]] | None]]:
    """Return ``(steps, source, step_intervals)`` per day over ``[start_date, end_date]``."""
    return health_effective_steps.get_daily_step_rows_with_intervals(user_id, start_date, end_date, db)


def calculate_effective_steps_by_day(
    user_id: int,
    start_date: date,
    end_date: date,
    db: Session,
    *,
    activities: list[Any] | None = None,
    daily_rows: dict[date, tuple[int, str | None, list[dict[str, Any]] | None]] | None = None,
    user_zone: ZoneInfo | None = None,
) -> dict[date, int]:
    """Return effective daily step counts over ``[start_date, end_date]``."""
    return health_effective_steps.calculate_effective_steps_by_day(
        user_id,
        start_date,
        end_date,
        db,
        activities=activities,
        daily_rows=daily_rows,
        user_zone=user_zone,
    )


def get_latest_effective_steps_for_dashboard(
    user_id: int,
    db: Session,
    *,
    today: date | None = None,
) -> int | None:
    """Return the latest effective daily step count for the Health Dashboard card.

    Checks today first: if today has a ``health_steps`` row OR a visible
    foot-sport activity with steps, returns today's effective total instead of
    staying on yesterday's row. Otherwise falls back to the latest stored day
    and applies the same effective calculation to that day.
    """
    local_today = today if today is not None else users_utils.user_local_today(user_id, db)
    today_rows = health_effective_steps.get_daily_step_rows_with_intervals(user_id, local_today, local_today, db)
    today_effective = health_effective_steps.calculate_effective_steps_by_day(
        user_id,
        local_today,
        local_today,
        db,
        daily_rows=today_rows,
    )
    if local_today in today_effective:
        return today_effective[local_today]
    if local_today in today_rows:
        return today_rows[local_today][0]

    latest = health_steps_crud.get_latest_steps_by_user_id(user_id, db)
    if latest is None:
        return None
    if latest.date is None:
        return latest.steps

    latest_effective = health_effective_steps.calculate_effective_steps_by_day(
        user_id,
        latest.date,
        latest.date,
        db,
    )
    return latest_effective.get(latest.date, latest.steps)


def apply_effective_steps_to_records(
    user_id: int,
    records: list[health_steps_schema.HealthStepsRead],
    db: Session,
) -> list[health_steps_schema.HealthStepsRead]:
    """Overlay effective daily step counts onto ``HealthStepsRead`` rows for ``GET /health/steps``."""
    dated = [r.date for r in records if r.date is not None]
    if not dated:
        return records
    effective_by_day = health_effective_steps.calculate_effective_steps_by_day(
        user_id,
        min(dated),
        max(dated),
        db,
    )
    updated: list[health_steps_schema.HealthStepsRead] = []
    for rec in records:
        src = (
            (str(rec.source.value if hasattr(rec.source, "value") else rec.source) if rec.source else "")
            .strip()
            .lower()
        )
        if rec.date is not None and src in ("google_health", "activity") and rec.date in effective_by_day:
            eff_val = effective_by_day[rec.date]
            if eff_val != rec.steps:
                updated.append(rec.model_copy(update={"steps": eff_val}))
                continue
        updated.append(rec)
    return updated
