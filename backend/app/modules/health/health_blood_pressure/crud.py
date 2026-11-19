"""Database access for blood pressure readings."""

from datetime import datetime, time
from decimal import Decimal
from zoneinfo import ZoneInfo

from fastapi import HTTPException, status
from sqlalchemy import desc, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import core.decorators as core_decorators
import modules.health.constants as health_constants
import modules.health.health_blood_pressure.categories as bp_categories
import modules.health.health_blood_pressure.models as bp_models
import modules.health.health_blood_pressure.schema as bp_schema
import modules.health.utils as health_utils
import modules.users.users.utils as users_utils
from modules.health.health_weight.models import HealthWeight
from modules.users.users.models import Users


def _local_day(user_id: int, measured_at: datetime, db: Session):
    """Calendar date of a measurement in the athlete's timezone."""
    zone = ZoneInfo(users_utils.resolve_user_timezone(user_id, db))
    return measured_at.astimezone(zone).date()


def _interval_start(user_id: int, interval: health_constants.Interval | None, db: Session) -> datetime | None:
    """UTC start of the selected window, or None when every reading is wanted."""
    if interval is None:
        return None
    start = health_utils.get_start_date_for_interval(interval.value, users_utils.user_local_today(user_id, db))
    zone = ZoneInfo(users_utils.resolve_user_timezone(user_id, db))
    return datetime.combine(start, time.min, tzinfo=zone)


def _age_on(user_id: int, on, db: Session) -> int | None:
    """Age in full years on a calendar date."""
    user = db.get(Users, user_id)
    birthdate = user.birthdate if user is not None else None
    return bp_categories.age_years(birthdate, on)


def _to_read(row: bp_models.HealthBloodPressure, db: Session) -> bp_schema.HealthBloodPressureRead:
    """Map a row to the API shape, including the category for that day."""
    day = _local_day(row.user_id, row.measured_at, db)
    category = bp_categories.category_for(row.systolic, row.diastolic, _age_on(row.user_id, day, db))
    weight = float(row.weight_kg) if row.weight_kg is not None else None
    return bp_schema.HealthBloodPressureRead(
        id=row.id,
        user_id=row.user_id,
        measured_at=row.measured_at,
        systolic=row.systolic,
        diastolic=row.diastolic,
        pulse=row.pulse,
        weight_kg=weight,
        arrhythmia=row.arrhythmia,
        source=row.source,
        external_id=row.external_id,
        category=category,
    )


def _remember_weight(user_id: int, measured_at: datetime, weight_kg: float | None, db: Session) -> None:
    """Copy the cuff weight onto that day's weight row when it is empty or already from OmroLog.

    A weight typed in by hand, or one that arrived from a watch, stays as it is.
    """
    if weight_kg is None:
        return
    day = _local_day(user_id, measured_at, db)
    row = db.execute(
        select(HealthWeight).where(HealthWeight.user_id == user_id, HealthWeight.date == day)
    ).scalar_one_or_none()
    if row is not None and (row.source or "") not in ("", "omrolog"):
        return
    if row is None:
        db.add(
            HealthWeight(
                user_id=user_id,
                date=day,
                weight=Decimal(str(weight_kg)),
                source="omrolog",
            )
        )
        return
    row.weight = Decimal(str(weight_kg))
    row.source = "omrolog"


def _apply(row: bp_models.HealthBloodPressure, payload: bp_schema.HealthBloodPressureBase) -> None:
    """Copy a payload onto a row. A manual edit does not invent a sync id."""
    row.measured_at = payload.measured_at
    row.systolic = payload.systolic
    row.diastolic = payload.diastolic
    row.pulse = payload.pulse
    row.weight_kg = Decimal(str(payload.weight_kg)) if payload.weight_kg is not None else None
    row.arrhythmia = payload.arrhythmia
    row.source = payload.source
    if payload.external_id:
        row.external_id = payload.external_id


def _filtered(user_id: int, db: Session, interval: health_constants.Interval | None):
    """Select this user's readings, optionally from the start of ``interval``."""
    stmt = select(bp_models.HealthBloodPressure).where(bp_models.HealthBloodPressure.user_id == user_id)
    start = _interval_start(user_id, interval, db)
    if start is not None:
        stmt = stmt.where(bp_models.HealthBloodPressure.measured_at >= start)
    return stmt


@core_decorators.handle_db_errors
def get_health_blood_pressure_by_user_id(
    user_id: int,
    db: Session,
    page_number: int | None = None,
    num_records: int | None = None,
    interval: health_constants.Interval | None = None,
) -> list[bp_schema.HealthBloodPressureRead]:
    """Return one page of readings, newest first."""
    stmt = _filtered(user_id, db, interval).order_by(desc(bp_models.HealthBloodPressure.measured_at))
    if page_number is not None and num_records is not None:
        stmt = stmt.offset((page_number - 1) * num_records).limit(num_records)
    rows = db.execute(stmt).scalars().all()
    return [_to_read(row, db) for row in rows]


@core_decorators.handle_db_errors
def get_health_blood_pressure_number_by_user_id(
    user_id: int,
    db: Session,
    interval: health_constants.Interval | None = None,
) -> int:
    """Count the readings in the same window the list uses."""
    stmt = select(func.count()).select_from(_filtered(user_id, db, interval).subquery())
    return db.execute(stmt).scalar_one()


@core_decorators.handle_db_errors
def get_health_blood_pressure_series(
    user_id: int,
    db: Session,
    interval: health_constants.Interval | None = None,
) -> bp_schema.HealthBloodPressureSeriesResponse:
    """Return every reading in the window, oldest first, with the viewer's band edges."""
    stmt = _filtered(user_id, db, interval).order_by(bp_models.HealthBloodPressure.measured_at)
    rows = db.execute(stmt).scalars().all()
    today = users_utils.user_local_today(user_id, db)
    bands = bp_categories.bands_for_age(_age_on(user_id, today, db))
    return bp_schema.HealthBloodPressureSeriesResponse(
        records=[_to_read(row, db) for row in rows],
        **bands,
    )


def _find_by_external_id(user_id: int, external_id: str, db: Session) -> bp_models.HealthBloodPressure | None:
    """Return the row OmroLog already synced, if any."""
    return db.execute(
        select(bp_models.HealthBloodPressure).where(
            bp_models.HealthBloodPressure.user_id == user_id,
            bp_models.HealthBloodPressure.external_id == external_id,
        )
    ).scalar_one_or_none()


@core_decorators.handle_db_errors
def create_health_blood_pressure(
    user_id: int,
    payload: bp_schema.HealthBloodPressureCreate,
    db: Session,
) -> bp_schema.HealthBloodPressureRead:
    """Insert a reading, or update the one that already has this OmroLog id.

    Raises:
        HTTPException: 404 when the token user does not exist.
    """
    if db.get(Users, user_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    existing = _find_by_external_id(user_id, payload.external_id, db) if payload.external_id else None
    row = existing or bp_models.HealthBloodPressure(user_id=user_id)
    _apply(row, payload)
    if existing is None:
        db.add(row)
    _remember_weight(user_id, payload.measured_at, payload.weight_kg, db)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        if not payload.external_id:
            raise
        winner = _find_by_external_id(user_id, payload.external_id, db)
        if winner is None:
            raise
        _apply(winner, payload)
        _remember_weight(user_id, payload.measured_at, payload.weight_kg, db)
        db.commit()
        db.refresh(winner)
        return _to_read(winner, db)
    db.refresh(row)
    return _to_read(row, db)


@core_decorators.handle_db_errors
def edit_health_blood_pressure(
    user_id: int,
    payload: bp_schema.HealthBloodPressureUpdate,
    db: Session,
) -> bp_schema.HealthBloodPressureRead:
    """Update a reading the token user owns.

    Raises:
        HTTPException: 404 when the reading is missing or belongs to someone else.
    """
    row = db.get(bp_models.HealthBloodPressure, payload.id)
    if row is None or row.user_id != user_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Blood pressure reading not found")
    _apply(row, payload)
    _remember_weight(user_id, payload.measured_at, payload.weight_kg, db)
    db.commit()
    db.refresh(row)
    return _to_read(row, db)


@core_decorators.handle_db_errors
def delete_health_blood_pressure_by_external_id(user_id: int, external_id: str, db: Session) -> None:
    """Delete the signed-in user's row with this OmroLog sync id.

    A repeated delete, or a delete for a row that was never stored, does nothing.
    """
    cleaned = external_id.strip()
    if not cleaned:
        return
    row = _find_by_external_id(user_id, cleaned, db)
    if row is None:
        return
    db.delete(row)
    db.commit()


@core_decorators.handle_db_errors
def delete_health_blood_pressure(user_id: int, reading_id: int, db: Session) -> None:
    """Delete a reading the token user owns.

    Raises:
        HTTPException: 404 when the reading is missing or belongs to someone else.
    """
    row = db.get(bp_models.HealthBloodPressure, reading_id)
    if row is None or row.user_id != user_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Blood pressure reading not found")
    db.delete(row)
    db.commit()
