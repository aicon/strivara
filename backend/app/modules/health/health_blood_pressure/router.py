"""HTTP routes for blood pressure readings."""

from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Security, status
from sqlalchemy.orm import Session

import core.database as core_database
import core.dependencies as core_dependencies
import modules.auth.dependencies as auth_dependencies
import modules.health.constants as health_constants
import modules.health.health_blood_pressure.crud as bp_crud
import modules.health.health_blood_pressure.schema as bp_schema

router = APIRouter()


@router.get("", response_model=bp_schema.HealthBloodPressureListResponse)
def read_health_blood_pressure(
    _check_scopes: Annotated[Callable, Security(auth_dependencies.check_scopes, scopes=["health:read"])],
    _validate_pagination_values_on_query: Annotated[
        Callable, Depends(core_dependencies.validate_pagination_values_on_query)
    ],
    token_user_id: Annotated[int, Depends(auth_dependencies.get_sub_from_access_token)],
    db: Annotated[Session, Depends(core_database.get_db)],
    page_number: Annotated[int | None, Query(description="Pagination page number")] = None,
    num_records: Annotated[int | None, Query(description="Number of records per page")] = None,
    interval: Annotated[
        health_constants.Interval | None,
        Query(description="Filter by time interval"),
    ] = None,
) -> bp_schema.HealthBloodPressureListResponse:
    """List the signed-in user's readings, newest first."""
    total = bp_crud.get_health_blood_pressure_number_by_user_id(token_user_id, db, interval)
    records = bp_crud.get_health_blood_pressure_by_user_id(token_user_id, db, page_number, num_records, interval)
    return bp_schema.HealthBloodPressureListResponse(
        total=total,
        num_records=num_records,
        page_number=page_number,
        records=records,
    )


@router.get("/series", response_model=bp_schema.HealthBloodPressureSeriesResponse)
def read_health_blood_pressure_series(
    _check_scopes: Annotated[Callable, Security(auth_dependencies.check_scopes, scopes=["health:read"])],
    token_user_id: Annotated[int, Depends(auth_dependencies.get_sub_from_access_token)],
    db: Annotated[Session, Depends(core_database.get_db)],
    interval: Annotated[
        health_constants.Interval | None,
        Query(description="Filter by time interval"),
    ] = None,
) -> bp_schema.HealthBloodPressureSeriesResponse:
    """Return the chart points for the selected window, oldest first."""
    return bp_crud.get_health_blood_pressure_series(token_user_id, db, interval)


@router.post("", response_model=bp_schema.HealthBloodPressureRead, status_code=status.HTTP_201_CREATED)
def create_health_blood_pressure(
    payload: bp_schema.HealthBloodPressureCreate,
    token_user_id: Annotated[int, Depends(auth_dependencies.get_user_id_from_auth)],
    _check_scopes: Annotated[Callable, Security(auth_dependencies.check_auth_scopes, scopes=["health:write"])],
    db: Annotated[Session, Depends(core_database.get_db)],
) -> bp_schema.HealthBloodPressureRead:
    """Store a reading. A session or an API key with health:write may call this."""
    return bp_crud.create_health_blood_pressure(token_user_id, payload, db)


@router.put("", response_model=bp_schema.HealthBloodPressureRead)
def edit_health_blood_pressure(
    payload: bp_schema.HealthBloodPressureUpdate,
    token_user_id: Annotated[int, Depends(auth_dependencies.get_user_id_from_auth)],
    _check_scopes: Annotated[Callable, Security(auth_dependencies.check_auth_scopes, scopes=["health:write"])],
    db: Annotated[Session, Depends(core_database.get_db)],
) -> bp_schema.HealthBloodPressureRead:
    """Update a reading that belongs to the signed-in user."""
    return bp_crud.edit_health_blood_pressure(token_user_id, payload, db)


@router.delete("/external/{external_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_health_blood_pressure_by_external_id(
    external_id: str,
    token_user_id: Annotated[int, Depends(auth_dependencies.get_user_id_from_auth)],
    _check_scopes: Annotated[Callable, Security(auth_dependencies.check_auth_scopes, scopes=["health:write"])],
    db: Annotated[Session, Depends(core_database.get_db)],
) -> None:
    """Delete the OmroLog reading with this sync id. A missing row is already gone."""
    bp_crud.delete_health_blood_pressure_by_external_id(token_user_id, external_id, db)


@router.delete("/{reading_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_health_blood_pressure(
    reading_id: int,
    token_user_id: Annotated[int, Depends(auth_dependencies.get_user_id_from_auth)],
    _check_scopes: Annotated[Callable, Security(auth_dependencies.check_auth_scopes, scopes=["health:write"])],
    db: Annotated[Session, Depends(core_database.get_db)],
) -> None:
    """Delete a reading that belongs to the signed-in user."""
    bp_crud.delete_health_blood_pressure(token_user_id, reading_id, db)
