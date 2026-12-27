from datetime import date as date_type
from typing import TYPE_CHECKING

from sqlalchemy import JSON, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from core.database import Base

if TYPE_CHECKING:
    from modules.users.users.models import Users


class HealthSteps(Base):
    """
    SQLAlchemy model representing daily step count data for users.

    This model stores health and fitness tracking data related to the number of steps
    taken by a user on a specific date. It includes information about the data source
    and maintains a relationship with the Users model.

    Attributes:
        id: Primary key, auto-incremented unique identifier.
        user_id: Foreign key referencing users.id.
        date: Calendar date for which the step count is recorded.
        steps: Total number of steps taken on the date.
        source: Source of the step data (e.g., fitness device, app).
        user: Relationship to the Users model.

    Table:
        health_steps

    Relationships:
        - Many-to-One with Users model through user_id
    """

    __tablename__ = "health_steps"

    id: Mapped[int] = mapped_column(
        primary_key=True,
        autoincrement=True,
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="User ID that the health_steps belongs",
    )
    date: Mapped[date_type] = mapped_column(
        nullable=False,
        index=True,
        comment="Health steps date (date)",
    )
    steps: Mapped[int] = mapped_column(
        nullable=False,
        comment="Number of steps taken",
    )
    source: Mapped[str | None] = mapped_column(
        String(250),
        nullable=True,
        comment="Source of the health steps data",
    )
    step_intervals: Mapped[list[dict[str, int]] | None] = mapped_column(
        JSON,
        nullable=True,
        default=None,
        comment="Cached per-interval step counts from provider reconcile (e.g., Google Health)",
    )

    # Define a relationship to the Users model
    users: Mapped["Users"] = relationship(back_populates="health_steps")


class HealthActivitySteps(Base):
    """Steps one foot-sport activity has already contributed to a daily total.

    The activity row is gone by the time ``activity.deleted`` is handled, so
    this row is what a delete subtracts and what stops a redelivered
    ``activity.created`` from adding the same steps twice. ``released`` marks a
    contribution whose daily total the user removed: the activity must not be
    added again, and deleting the activity must not subtract from a later day.

    Attributes:
        activity_id: The activity these steps came from. Primary key, with no
            foreign key, so the row survives the activity being deleted.
        user_id: Owner of the activity and the daily total.
        date: Local calendar date the steps were added to.
        steps: Step count copied from the activity.
        released: True once the daily total was cleared by hand.
    """

    __tablename__ = "health_activity_steps"
    __table_args__ = (Index("ix_health_activity_steps_user_date", "user_id", "date"),)

    activity_id: Mapped[int] = mapped_column(
        primary_key=True,
        autoincrement=False,
        comment="Activity these steps were copied from",
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        comment="User ID that the contributed steps belong to",
    )
    date: Mapped[date_type] = mapped_column(
        nullable=False,
        comment="Local calendar date the steps were added to",
    )
    steps: Mapped[int] = mapped_column(
        nullable=False,
        comment="Step count copied from the activity",
    )
    released: Mapped[bool] = mapped_column(
        nullable=False,
        default=False,
        server_default="false",
        comment="True once the user cleared the daily total these steps fed",
    )
