"""Activity steps are copied onto the daily total, and taken back off on delete."""

from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy.exc import IntegrityError

import model_registry as orm_model_registry
import modules.activities.activity.schema as activity_schema
import modules.health.health_steps.activity_steps as health_activity_steps
import modules.health.health_steps.crud as health_steps_crud
import modules.health.health_steps.models as health_steps_models
import modules.health.health_steps.schema as health_steps_schema
import modules.health.health_steps.subscribers as health_steps_subscribers

# Constructing a health ORM row configures every mapper, including Users, which
# names the other health models by string. The app does this at startup.
orm_model_registry.import_all_models()


def _activity(**overrides) -> activity_schema.ActivityRead:
    """Build a walk that recorded steps, overriding any field a test cares about."""
    fields = {
        "id": 7,
        "user_id": 3,
        "distance": 1000,
        "name": "Walk",
        "activity_type": 11,
        "start_time": datetime(2026, 11, 19, 8, 0, tzinfo=UTC),
        "timezone": "UTC",
        "total_cycles": 1842,
        "is_hidden": False,
    }
    fields.update(overrides)
    return activity_schema.ActivityRead(**fields)


def _result(*, scalar=None, first=None) -> MagicMock:
    """A session result that serves both lookup shapes used by the copier."""
    result = MagicMock()
    result.scalar_one_or_none.return_value = scalar
    result.scalars.return_value.first.return_value = first
    return result


def _steps_row(**kwargs) -> MagicMock:
    """A daily steps row the copier can mutate."""
    row = MagicMock(spec=health_steps_models.HealthSteps)
    row.user_id = kwargs.get("user_id", 3)
    row.date = kwargs.get("date")
    row.steps = kwargs.get("steps", 0)
    row.source = kwargs.get("source")
    return row


class TestApplyActivitySteps:
    """Which activities land on the daily total."""

    def test_a_walk_opens_the_day_when_nothing_is_recorded_yet(self, mock_db):
        """The first foot activity of a day becomes that day's step count."""
        mock_db.execute.side_effect = [_result(scalar=None), _result(first=None)]

        with patch(
            "modules.health.health_steps.activity_steps.activity_integration.get_activity_by_id",
            return_value=_activity(),
        ):
            added = health_activity_steps.apply_activity_steps(7, mock_db)

        assert added is True
        stored = [call.args[0] for call in mock_db.add.call_args_list]
        contribution = next(item for item in stored if isinstance(item, health_steps_models.HealthActivitySteps))
        day = next(item for item in stored if isinstance(item, health_steps_models.HealthSteps))
        assert contribution.activity_id == 7
        assert contribution.steps == 1842
        assert contribution.released is False
        assert day.steps == 1842
        assert day.source == "activity"
        assert day.date.isoformat() == "2026-11-19"
        mock_db.commit.assert_called_once()

    def test_a_second_walk_the_same_day_is_added_to_the_first(self, mock_db):
        """Two walks on one day accumulate."""
        existing = _steps_row(steps=1000, source="activity")
        mock_db.execute.side_effect = [_result(scalar=None), _result(first=existing)]

        with patch(
            "modules.health.health_steps.activity_steps.activity_integration.get_activity_by_id",
            return_value=_activity(total_cycles=500),
        ):
            added = health_activity_steps.apply_activity_steps(8, mock_db)

        assert added is True
        assert existing.steps == 1500
        stored = [call.args[0] for call in mock_db.add.call_args_list]
        assert len(stored) == 1
        assert isinstance(stored[0], health_steps_models.HealthActivitySteps)

    def test_a_garmin_day_is_left_alone(self, mock_db):
        """Garmin's daily total already includes the walk."""
        mock_db.execute.side_effect = [_result(scalar=None), _result(first=_steps_row(steps=9000, source="garmin"))]

        with patch(
            "modules.health.health_steps.activity_steps.activity_integration.get_activity_by_id",
            return_value=_activity(),
        ):
            added = health_activity_steps.apply_activity_steps(7, mock_db)

        assert added is False
        mock_db.add.assert_not_called()
        mock_db.commit.assert_not_called()

    def test_a_hand_entered_day_is_left_alone(self, mock_db):
        """A number the user typed is the day's total."""
        mock_db.execute.side_effect = [_result(scalar=None), _result(first=_steps_row(steps=4000, source=None))]

        with patch(
            "modules.health.health_steps.activity_steps.activity_integration.get_activity_by_id",
            return_value=_activity(),
        ):
            added = health_activity_steps.apply_activity_steps(7, mock_db)

        assert added is False
        mock_db.commit.assert_not_called()

    @pytest.mark.parametrize("activity_type", [4, 8, 13])
    def test_cycles_that_are_not_steps_are_ignored(self, mock_db, activity_type):
        """Pedal revolutions, swim strokes and rowing strokes are not steps."""
        with patch(
            "modules.health.health_steps.activity_steps.activity_integration.get_activity_by_id",
            return_value=_activity(activity_type=activity_type),
        ):
            added = health_activity_steps.apply_activity_steps(7, mock_db)

        assert added is False
        mock_db.execute.assert_not_called()

    def test_a_hidden_duplicate_is_ignored(self, mock_db):
        """A second import of the same start time must not count the walk twice."""
        with patch(
            "modules.health.health_steps.activity_steps.activity_integration.get_activity_by_id",
            return_value=_activity(is_hidden=True),
        ):
            added = health_activity_steps.apply_activity_steps(7, mock_db)

        assert added is False
        mock_db.execute.assert_not_called()

    def test_a_redelivered_event_does_not_add_again(self, mock_db):
        """The contribution row is what makes create idempotent."""
        mock_db.execute.side_effect = [_result(scalar=MagicMock())]

        with patch(
            "modules.health.health_steps.activity_steps.activity_integration.get_activity_by_id",
            return_value=_activity(),
        ):
            added = health_activity_steps.apply_activity_steps(7, mock_db)

        assert added is False
        mock_db.commit.assert_not_called()

    def test_a_lost_race_on_the_contribution_row_rolls_back(self, mock_db):
        """Two workers copying the same activity leave a single total."""
        mock_db.execute.side_effect = [_result(scalar=None), _result(first=None)]
        mock_db.flush.side_effect = IntegrityError("duplicate", None, None)

        with patch(
            "modules.health.health_steps.activity_steps.activity_integration.get_activity_by_id",
            return_value=_activity(),
        ):
            added = health_activity_steps.apply_activity_steps(7, mock_db)

        assert added is False
        mock_db.rollback.assert_called_once()
        mock_db.commit.assert_not_called()

    def test_the_day_follows_the_activity_timezone(self, mock_db):
        """A walk that starts late in UTC still belongs to the athlete's next morning."""
        mock_db.execute.side_effect = [_result(scalar=None), _result(first=None)]
        late_utc = datetime(2026, 11, 18, 23, 30, tzinfo=UTC)

        with patch(
            "modules.health.health_steps.activity_steps.activity_integration.get_activity_by_id",
            return_value=_activity(start_time=late_utc, timezone="Europe/Budapest"),
        ):
            health_activity_steps.apply_activity_steps(7, mock_db)

        day = next(
            item
            for item in (call.args[0] for call in mock_db.add.call_args_list)
            if isinstance(item, health_steps_models.HealthSteps)
        )
        assert day.date.isoformat() == "2026-11-19"


class TestReleaseActivitySteps:
    """Deleting the activity takes its steps back off the day."""

    def test_subtracts_from_an_activity_derived_day(self, mock_db):
        """One of two walks leaving the day keeps the other walk's steps."""
        contribution = MagicMock(steps=400, released=False, user_id=3, date=datetime(2026, 11, 19).date())
        row = _steps_row(steps=1500, source="activity")
        mock_db.execute.side_effect = [_result(scalar=contribution), _result(first=row)]

        removed = health_activity_steps.release_activity_steps(7, mock_db)

        assert removed is True
        assert row.steps == 1100
        mock_db.delete.assert_called_once_with(contribution)
        mock_db.commit.assert_called_once()

    def test_removes_the_day_when_the_last_walk_is_deleted(self, mock_db):
        """A day that only existed because of this activity goes away with it."""
        contribution = MagicMock(steps=400, released=False, user_id=3, date=datetime(2026, 11, 19).date())
        row = _steps_row(steps=400, source="activity")
        mock_db.execute.side_effect = [_result(scalar=contribution), _result(first=row)]

        health_activity_steps.release_activity_steps(7, mock_db)

        assert mock_db.delete.call_args_list[0].args == (row,)
        assert mock_db.delete.call_args_list[1].args == (contribution,)

    def test_does_not_subtract_from_a_garmin_total(self, mock_db):
        """After Garmin replaced the day, the activity's steps are already inside that total."""
        contribution = MagicMock(steps=400, released=False, user_id=3, date=datetime(2026, 11, 19).date())
        row = _steps_row(steps=9000, source="garmin")
        mock_db.execute.side_effect = [_result(scalar=contribution), _result(first=row)]

        health_activity_steps.release_activity_steps(7, mock_db)

        assert row.steps == 9000
        mock_db.delete.assert_called_once_with(contribution)

    def test_a_cleared_day_is_not_subtracted_from_later(self, mock_db):
        """Steps the user already dismissed must not come off a newer total."""
        contribution = MagicMock(steps=400, released=True, user_id=3, date=datetime(2026, 11, 19).date())
        mock_db.execute.side_effect = [_result(scalar=contribution)]

        health_activity_steps.release_activity_steps(7, mock_db)

        mock_db.delete.assert_called_once_with(contribution)
        assert mock_db.execute.call_count == 1


class TestManualOwnership:
    """A number the user types replaces the activity sum."""

    def test_editing_an_activity_day_voids_the_contributions(self, mock_db):
        """The typed number stands on its own, and the backfill must not add to it."""
        user_id = 3
        existing = _steps_row(steps=1842, source="activity", date=datetime(2026, 11, 19).date())
        existing.id = 1
        mock_db.execute.return_value.scalar_one_or_none.return_value = existing
        update = health_steps_schema.HealthStepsUpdate(id=1, user_id=user_id, steps=2000, date=existing.date)

        with patch("modules.health.health_steps.crud.health_activity_steps.void_contributions") as void:
            health_steps_crud.edit_health_steps(user_id, update, mock_db)

        assert existing.source is None
        assert existing.steps == 2000
        void.assert_called_once_with(user_id, existing.date, mock_db)

    def test_deleting_an_activity_day_voids_the_contributions(self, mock_db):
        """Removing the day keeps the backfill from writing the same sum back."""
        existing = _steps_row(steps=1842, source="activity", date=datetime(2026, 11, 19).date())
        mock_db.execute.return_value.scalar_one_or_none.return_value = existing

        with patch("modules.health.health_steps.crud.health_activity_steps.void_contributions") as void:
            health_steps_crud.delete_health_steps(3, 1, mock_db)

        void.assert_called_once_with(3, existing.date, mock_db)
        mock_db.delete.assert_called_once_with(existing)


class TestSubscribers:
    """The activity events are what trigger the copy."""

    def test_create_copies_the_new_activity(self):
        """``activity.created`` adds that activity's steps."""
        event = MagicMock()
        payload = MagicMock(activity_id=7, user_id=3)
        with (
            patch(
                "modules.health.health_steps.subscribers.platform_event_versioning.parse_payload",
                return_value=payload,
            ),
            patch("modules.health.health_steps.subscribers.core_database.SessionLocal") as session_local,
            patch("modules.health.health_steps.subscribers.health_activity_steps.apply_activity_steps") as apply,
        ):
            session = session_local.return_value.__enter__.return_value
            health_steps_subscribers.record_activity_steps_for_event(event)

        apply.assert_called_once_with(7, session)

    def test_delete_removes_the_activity(self):
        """``activity.deleted`` subtracts that activity's steps."""
        event = MagicMock()
        payload = MagicMock(activity_id=7)
        with (
            patch(
                "modules.health.health_steps.subscribers.platform_event_versioning.parse_payload",
                return_value=payload,
            ),
            patch("modules.health.health_steps.subscribers.core_database.SessionLocal") as session_local,
            patch("modules.health.health_steps.subscribers.health_activity_steps.release_activity_steps") as release,
        ):
            session = session_local.return_value.__enter__.return_value
            health_steps_subscribers.forget_activity_steps_for_event(event)

        release.assert_called_once_with(7, session)
