"""Read-only public surface for the health steps module."""

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

import modules.health.health_steps.models as health_steps_models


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
