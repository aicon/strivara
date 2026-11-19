"""Request and response shapes for blood pressure readings."""

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictFloat, StrictInt, field_validator, model_validator

import core.timezone as core_timezone
import modules.health.schema as health_schema


class BloodPressureSource(StrEnum):
    """Where a reading came from."""

    MANUAL = "manual"
    OMROLOG = "omrolog"


class HealthBloodPressureBase(BaseModel):
    """Fields shared by a create and a stored reading."""

    measured_at: datetime = Field(description="UTC time of the cuff reading")
    systolic: StrictInt = Field(ge=90, le=200, description="Systolic pressure in mmHg")
    diastolic: StrictInt = Field(ge=50, le=130, description="Diastolic pressure in mmHg")
    pulse: StrictInt = Field(ge=40, le=160, description="Pulse in beats per minute")
    weight_kg: StrictFloat | None = Field(default=None, ge=0, le=500, description="Body weight in kilograms")
    arrhythmia: StrictBool = Field(default=False, description="Cuff flagged an irregular beat")
    source: BloodPressureSource = Field(default=BloodPressureSource.MANUAL, description="manual or omrolog")
    external_id: str | None = Field(default=None, max_length=64, description="OmroLog sync id")

    model_config = ConfigDict(extra="forbid", use_enum_values=True)

    @field_validator("measured_at", mode="before")
    @classmethod
    def _measured_at_utc(cls, value: datetime | str) -> datetime:
        """Store the measurement time in UTC."""
        return core_timezone.to_utc_aware(value)

    @field_validator("external_id", mode="before")
    @classmethod
    def _blank_external_id(cls, value: str | None) -> str | None:
        """Treat a blank sync id as no id, so several manual rows can coexist."""
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None

    @model_validator(mode="after")
    def _diastolic_below_systolic(self) -> "HealthBloodPressureBase":
        """Reject a reading whose diastolic number is not below the systolic one."""
        if self.diastolic >= self.systolic:
            raise ValueError("Diastolic pressure must be lower than systolic pressure")
        return self


class HealthBloodPressureCreate(HealthBloodPressureBase):
    """A new reading. An ``external_id`` updates the existing OmroLog row."""


class HealthBloodPressureUpdate(HealthBloodPressureBase):
    """An edited reading. The id and the owner come from the path and the token."""

    id: StrictInt = Field(description="Reading id")
    user_id: StrictInt = Field(description="Owning user id")


class HealthBloodPressureRead(HealthBloodPressureBase):
    """A stored reading plus the age-banded category."""

    id: StrictInt = Field(description="Reading id")
    user_id: StrictInt = Field(description="Owning user id")
    category: str = Field(description="low, normal, elevated or high")

    model_config = ConfigDict(from_attributes=True, extra="forbid", use_enum_values=True)


class HealthBloodPressureListResponse(health_schema.HealthListResponse):
    """One page of readings, newest first."""

    records: list[HealthBloodPressureRead] = Field(description="Readings on this page")


class HealthBloodPressureSeriesResponse(BaseModel):
    """Chart points in time order, plus the band edges for the viewer's age."""

    records: list[HealthBloodPressureRead] = Field(description="Readings from oldest to newest")
    low_systolic: StrictInt
    elevated_systolic: StrictInt
    high_systolic: StrictInt
    low_diastolic: StrictInt
    elevated_diastolic: StrictInt
    high_diastolic: StrictInt

    model_config = ConfigDict(extra="forbid")
