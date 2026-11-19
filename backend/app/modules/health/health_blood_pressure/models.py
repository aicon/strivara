"""Blood pressure measurements."""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import DateTime, ForeignKey, Index, Integer, Numeric, String, text
from sqlalchemy.orm import Mapped, mapped_column

from core.database import Base


class HealthBloodPressure(Base):
    """One cuff reading: pressure, pulse and the weight taken with it.

    Attributes:
        id: Primary key.
        user_id: Owning user.
        measured_at: UTC time of the measurement.
        systolic: Systolic pressure in mmHg.
        diastolic: Diastolic pressure in mmHg.
        pulse: Pulse in beats per minute.
        weight_kg: Body weight captured with this reading, in kilograms.
        arrhythmia: Whether the cuff flagged an irregular beat.
        source: ``manual`` or ``omrolog``.
        external_id: OmroLog sync id, empty for a reading typed in here.
    """

    __tablename__ = "health_blood_pressure"
    __table_args__ = (
        Index(
            "uq_health_blood_pressure_user_external",
            "user_id",
            "external_id",
            unique=True,
            postgresql_where=text("external_id IS NOT NULL"),
            sqlite_where=text("external_id IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="User ID that the reading belongs to",
    )
    measured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        index=True,
        comment="UTC time of the cuff reading",
    )
    systolic: Mapped[int] = mapped_column(Integer, nullable=False, comment="Systolic pressure in mmHg")
    diastolic: Mapped[int] = mapped_column(Integer, nullable=False, comment="Diastolic pressure in mmHg")
    pulse: Mapped[int] = mapped_column(Integer, nullable=False, comment="Pulse in beats per minute")
    weight_kg: Mapped[Decimal | None] = mapped_column(
        Numeric(precision=6, scale=2),
        nullable=True,
        comment="Body weight in kilograms captured with this reading",
    )
    arrhythmia: Mapped[bool] = mapped_column(
        nullable=False,
        default=False,
        server_default=text("false"),
        comment="Cuff flagged an irregular beat",
    )
    source: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="manual",
        server_default=text("'manual'"),
        comment="manual or omrolog",
    )
    external_id: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
        comment="OmroLog sync id; empty for a reading entered here",
    )
