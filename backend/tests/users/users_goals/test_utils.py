"""Tests for user goals utility functions."""

from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

import modules.users.users_goals.models as user_goals_models
import modules.users.users_goals.schema as user_goals_schema
import modules.users.users_goals.utils as user_goals_utils


class TestCalculateUserGoals:
    """
    Test suite for calculate_user_goals function.
    """

    @patch("modules.users.users_goals.utils.user_goals_crud.get_user_goals_by_user_id")
    @patch("modules.users.users_goals.utils.calculate_goal_progress_by_activity_type")
    def test_calculate_user_goals_success(self, mock_calc_progress, mock_get_goals):
        """Test successful calculation of user goals."""
        # Arrange
        user_id = 1
        date = "2024-01-15"
        mock_db = MagicMock(spec=Session)

        mock_goal1 = MagicMock(spec=user_goals_models.UsersGoal)
        mock_goal2 = MagicMock(spec=user_goals_models.UsersGoal)
        mock_get_goals.return_value = [mock_goal1, mock_goal2]

        mock_progress1 = MagicMock(spec=user_goals_schema.UsersGoalProgress)
        mock_progress2 = MagicMock(spec=user_goals_schema.UsersGoalProgress)
        mock_calc_progress.side_effect = [mock_progress1, mock_progress2]

        # Act
        result = user_goals_utils.calculate_user_goals(user_id, date, mock_db, "sunday")

        # Assert
        assert result == [mock_progress1, mock_progress2]
        mock_get_goals.assert_called_once_with(user_id, mock_db)
        assert mock_calc_progress.call_args_list == [
            ((mock_goal1, date, mock_db, "sunday"),),
            ((mock_goal2, date, mock_db, "sunday"),),
        ]

    @patch("modules.users.users_goals.utils.user_goals_crud.get_user_goals_by_user_id")
    def test_calculate_user_goals_no_goals(self, mock_get_goals):
        """Test calculation returns None when no goals exist."""
        # Arrange
        user_id = 1
        date = "2024-01-15"
        mock_db = MagicMock(spec=Session)
        mock_get_goals.return_value = []

        # Act
        result = user_goals_utils.calculate_user_goals(user_id, date, mock_db, "monday")

        # Assert
        assert result is None

    @patch("modules.users.users_goals.utils.users_utils.user_local_today")
    @patch("modules.users.users_goals.utils.user_goals_crud.get_user_goals_by_user_id")
    def test_calculate_user_goals_no_date(self, mock_get_goals, mock_today):
        """Omitting the date anchors the period on the athlete's own calendar day."""
        # Arrange
        from datetime import date as date_type

        user_id = 1
        mock_db = MagicMock(spec=Session)
        mock_get_goals.return_value = []
        mock_today.return_value = date_type(2024, 1, 15)

        # Act
        result = user_goals_utils.calculate_user_goals(user_id, None, mock_db, "monday")

        # Assert
        assert result is None
        mock_get_goals.assert_called_once()
        # Resolved from the user's timezone, not the server's UTC clock.
        mock_today.assert_called_once_with(user_id, mock_db)

    @patch("modules.users.users_goals.utils.user_goals_crud.get_user_goals_by_user_id")
    def test_calculate_user_goals_value_error(self, mock_get_goals):
        """Test ValueError handling."""
        # Arrange
        user_id = 1
        date = "2024-01-15"
        mock_db = MagicMock(spec=Session)
        mock_get_goals.side_effect = ValueError("Invalid value")

        # Act & Assert
        with pytest.raises(HTTPException) as exc_info:
            user_goals_utils.calculate_user_goals(user_id, date, mock_db, "monday")

        assert exc_info.value.status_code == status.HTTP_400_BAD_REQUEST
        assert exc_info.value.detail == "Invalid data provided"


class TestCalculateGoalProgressByActivityType:
    """
    Test suite for calculate_goal_progress_by_activity_type.
    """

    @patch("modules.users.users_goals.utils.activity_integration.list_user_activities_in_timeframe_by_types")
    @patch("modules.users.users_goals.utils.get_start_end_date_by_interval")
    def test_calculate_progress_calories_goal(self, mock_get_dates, mock_get_activities):
        """Test calculation for calories goal."""
        # Arrange
        mock_db = MagicMock(spec=Session)
        mock_goal = MagicMock(spec=user_goals_models.UsersGoal)
        mock_goal.id = 1
        mock_goal.user_id = 1
        mock_goal.interval = "weekly"
        mock_goal.activity_type = user_goals_schema.ActivityType.RUN
        mock_goal.goal_type = user_goals_schema.GoalType.CALORIES
        mock_goal.goal_calories = 5000
        mock_goal.goal_activities_number = None
        mock_goal.goal_distance = None
        mock_goal.goal_elevation = None
        mock_goal.goal_duration = None
        mock_goal.goal_steps = None

        mock_start = datetime(2024, 1, 15)
        mock_end = datetime(2024, 1, 21)
        mock_get_dates.return_value = (mock_start, mock_end)

        mock_activity = MagicMock()
        mock_activity.calories = 1500
        mock_get_activities.return_value = [mock_activity]

        # Act
        result = user_goals_utils.calculate_goal_progress_by_activity_type(
            mock_goal,
            "2024-01-15",
            mock_db,
            "monday",
        )

        # Assert
        assert result.goal_id == 1
        assert result.total_calories == 1500
        assert result.percentage_completed == 30

    @patch("modules.users.users_goals.utils.activity_integration.list_user_activities_in_timeframe_by_types")
    @patch("modules.users.users_goals.utils.get_start_end_date_by_interval")
    def test_calculate_progress_distance_goal(self, mock_get_dates, mock_get_activities):
        """Test calculation for distance goal."""
        # Arrange
        mock_db = MagicMock(spec=Session)
        mock_goal = MagicMock(spec=user_goals_models.UsersGoal)
        mock_goal.id = 1
        mock_goal.user_id = 1
        mock_goal.interval = "weekly"
        mock_goal.activity_type = user_goals_schema.ActivityType.RUN
        mock_goal.goal_type = user_goals_schema.GoalType.DISTANCE
        mock_goal.goal_calories = None
        mock_goal.goal_activities_number = None
        mock_goal.goal_distance = 50000
        mock_goal.goal_elevation = None
        mock_goal.goal_duration = None
        mock_goal.goal_steps = None

        mock_start = datetime(2024, 1, 15)
        mock_end = datetime(2024, 1, 21)
        mock_get_dates.return_value = (mock_start, mock_end)

        mock_activity = MagicMock()
        mock_activity.distance = 10000
        mock_activity.calories = None
        mock_get_activities.return_value = [mock_activity]

        # Act
        result = user_goals_utils.calculate_goal_progress_by_activity_type(
            mock_goal,
            "2024-01-15",
            mock_db,
            "monday",
        )

        # Assert
        assert result.total_distance == 10000
        assert result.percentage_completed == 20

    @patch("modules.users.users_goals.utils.activity_integration.list_user_activities_in_timeframe_by_types")
    @patch("modules.users.users_goals.utils.get_start_end_date_by_interval")
    def test_calculate_progress_activities_goal(self, mock_get_dates, mock_get_activities):
        """Test calculation for activities count goal."""
        # Arrange
        mock_db = MagicMock(spec=Session)
        mock_goal = MagicMock(spec=user_goals_models.UsersGoal)
        mock_goal.id = 1
        mock_goal.user_id = 1
        mock_goal.interval = "weekly"
        mock_goal.activity_type = user_goals_schema.ActivityType.RUN
        mock_goal.goal_type = user_goals_schema.GoalType.ACTIVITIES
        mock_goal.goal_calories = None
        mock_goal.goal_activities_number = 5
        mock_goal.goal_distance = None
        mock_goal.goal_elevation = None
        mock_goal.goal_duration = None
        mock_goal.goal_steps = None

        mock_start = datetime(2024, 1, 15)
        mock_end = datetime(2024, 1, 21)
        mock_get_dates.return_value = (mock_start, mock_end)

        mock_get_activities.return_value = [MagicMock(), MagicMock()]

        # Act
        result = user_goals_utils.calculate_goal_progress_by_activity_type(
            mock_goal,
            "2024-01-15",
            mock_db,
            "monday",
        )

        # Assert
        assert result.total_activities_number == 2
        assert result.percentage_completed == 40

    @patch(
        "modules.users.users_goals.utils.health_steps_integration.get_daily_steps_with_intervals_in_range",
        return_value={},
    )
    @patch("modules.users.users_goals.utils.activity_integration.list_user_activities_in_timeframe_by_types")
    @patch("modules.users.users_goals.utils.get_start_end_date_by_interval")
    def test_calculate_progress_steps_goal(self, mock_get_dates, mock_get_activities, _mock_daily_steps):
        """Test steps progress sums total_cycles across foot sports when no health_steps row exists."""
        from datetime import UTC

        mock_db = MagicMock(spec=Session)
        mock_goal = MagicMock(spec=user_goals_models.UsersGoal)
        mock_goal.id = 1
        mock_goal.user_id = 1
        mock_goal.interval = "daily"
        mock_goal.activity_type = user_goals_schema.ActivityType.FOOT
        mock_goal.goal_type = user_goals_schema.GoalType.STEPS
        mock_goal.goal_calories = None
        mock_goal.goal_activities_number = None
        mock_goal.goal_distance = None
        mock_goal.goal_elevation = None
        mock_goal.goal_duration = None
        mock_goal.goal_steps = 8000

        mock_get_dates.return_value = (datetime(2024, 1, 15), datetime(2024, 1, 15, 23, 59, 59))
        mock_activity = MagicMock(
            total_cycles=2000,
            start_time=datetime(2024, 1, 15, 10, 0, tzinfo=UTC),
            end_time=datetime(2024, 1, 15, 10, 30, tzinfo=UTC),
            timezone="UTC",
            google_health_activity_id=None,
            import_info=None,
        )
        mock_activity2 = MagicMock(
            total_cycles=2000,
            start_time=datetime(2024, 1, 15, 14, 0, tzinfo=UTC),
            end_time=datetime(2024, 1, 15, 14, 30, tzinfo=UTC),
            timezone="UTC",
            google_health_activity_id=None,
            import_info=None,
        )
        mock_get_activities.return_value = [mock_activity, mock_activity2]

        result = user_goals_utils.calculate_goal_progress_by_activity_type(
            mock_goal,
            "2024-01-15",
            mock_db,
            "monday",
        )

        assert result.total_steps == 4000
        assert result.percentage_completed == 50
        mock_get_activities.assert_called_once()
        called_types = mock_get_activities.call_args.args[1]
        assert called_types == user_goals_utils._FOOT_ACTIVITY_TYPES

    @patch("modules.users.users_goals.utils.users_utils.resolve_user_timezone", return_value="Europe/Budapest")
    @patch("modules.users.users_goals.utils.health_steps_integration.get_daily_steps_with_intervals_in_range")
    @patch("modules.users.users_goals.utils.activity_integration.list_user_activities_in_timeframe_by_types")
    @patch("modules.users.users_goals.utils.get_start_end_date_by_interval")
    def test_calculate_progress_steps_goal_uses_google_health_without_double_count(
        self,
        mock_get_dates,
        mock_get_activities,
        mock_daily_steps,
        _mock_tz,
    ):
        """Authoritative daily health_steps rows replace same-day activity total_cycles."""
        from datetime import UTC
        from datetime import date as date_type

        mock_db = MagicMock(spec=Session)
        mock_goal = MagicMock(spec=user_goals_models.UsersGoal)
        mock_goal.id = 2
        mock_goal.user_id = 1
        mock_goal.interval = "weekly"
        mock_goal.activity_type = user_goals_schema.ActivityType.FOOT
        mock_goal.goal_type = user_goals_schema.GoalType.STEPS
        mock_goal.goal_calories = None
        mock_goal.goal_activities_number = None
        mock_goal.goal_distance = None
        mock_goal.goal_elevation = None
        mock_goal.goal_duration = None
        mock_goal.goal_steps = 10000

        mock_get_dates.return_value = (datetime(2026, 12, 21), datetime(2026, 12, 27, 23, 59, 59))
        # Dec 26 has Garmin row (authoritative), Dec 27 has Google Health row (authoritative),
        # Dec 25 has only an activity-derived row (not authoritative -> uses activity total_cycles).
        mock_daily_steps.return_value = {
            date_type(2026, 12, 25): (1500, "activity", None),
            date_type(2026, 12, 26): (3000, "garmin", None),
            date_type(2026, 12, 27): (4200, "google_health", None),
        }
        mock_get_activities.return_value = [
            MagicMock(
                total_cycles=1500,
                start_time=datetime(2026, 12, 25, 10, 0, tzinfo=UTC),
                end_time=datetime(2026, 12, 25, 10, 30, tzinfo=UTC),
                timezone=None,
                google_health_activity_id=None,
                import_info=None,
            ),
            MagicMock(
                total_cycles=900,
                start_time=datetime(2026, 12, 26, 10, 0, tzinfo=UTC),
                end_time=datetime(2026, 12, 26, 10, 30, tzinfo=UTC),
                timezone=None,
                google_health_activity_id=None,
                import_info=None,
            ),
            MagicMock(
                total_cycles=424,
                start_time=datetime(2026, 12, 27, 12, 9, tzinfo=UTC),
                end_time=datetime(2026, 12, 27, 12, 20, tzinfo=UTC),
                timezone=None,
                google_health_activity_id="gh-1",
                import_info={"import_source": "google_health"},
            ),
        ]

        result = user_goals_utils.calculate_goal_progress_by_activity_type(
            mock_goal,
            "2026-12-27",
            mock_db,
            "monday",
        )

        # 3000 (garmin) + 4200 (google_health) + 1500 (Dec 25 activity fallback) = 8700
        assert result.total_steps == 8700
        assert result.percentage_completed == 87

    @patch("modules.users.users_goals.utils.health_steps_integration.get_daily_steps_with_intervals_in_range")
    @patch("modules.users.users_goals.utils.activity_integration.list_user_activities_in_timeframe_by_types")
    @patch("modules.users.users_goals.utils.get_start_end_date_by_interval")
    def test_calculate_progress_steps_goal_with_no_activities_uses_health_steps(
        self,
        mock_get_dates,
        mock_get_activities,
        mock_daily_steps,
    ):
        """Daily steps goal still counts health_steps even when no activities were recorded."""
        from datetime import date as date_type

        mock_db = MagicMock(spec=Session)
        mock_goal = MagicMock(spec=user_goals_models.UsersGoal)
        mock_goal.id = 3
        mock_goal.user_id = 1
        mock_goal.interval = "daily"
        mock_goal.activity_type = user_goals_schema.ActivityType.FOOT
        mock_goal.goal_type = user_goals_schema.GoalType.STEPS
        mock_goal.goal_calories = None
        mock_goal.goal_activities_number = None
        mock_goal.goal_distance = None
        mock_goal.goal_elevation = None
        mock_goal.goal_duration = None
        mock_goal.goal_steps = 4000

        mock_get_dates.return_value = (datetime(2026, 12, 27), datetime(2026, 12, 27, 23, 59, 59))
        mock_daily_steps.return_value = {date_type(2026, 12, 27): (2500, "google_health", None)}
        mock_get_activities.return_value = []

        result = user_goals_utils.calculate_goal_progress_by_activity_type(
            mock_goal,
            "2026-12-27",
            mock_db,
            "monday",
        )

        assert result.total_steps == 2500
        assert result.percentage_completed == 62

    @patch("modules.users.users_goals.utils.users_utils.resolve_user_timezone", return_value="Europe/Budapest")
    @patch("modules.users.users_goals.utils.health_steps_integration.get_daily_steps_with_intervals_in_range")
    @patch("modules.users.users_goals.utils.activity_integration.list_user_activities_in_timeframe_by_types")
    @patch("modules.users.users_goals.utils.get_start_end_date_by_interval")
    def test_calculate_progress_steps_goal_uses_max_of_lagging_gh_and_non_gh_activities(
        self,
        mock_get_dates,
        mock_get_activities,
        mock_daily_steps,
        _mock_tz,
    ):
        """Lagging Google Health dailyRollUp without intervals falls back to max(GH, non-GH)."""
        from datetime import UTC
        from datetime import date as date_type

        mock_db = MagicMock(spec=Session)
        mock_goal = MagicMock(spec=user_goals_models.UsersGoal)
        mock_goal.id = 4
        mock_goal.user_id = 1
        mock_goal.interval = "daily"
        mock_goal.activity_type = user_goals_schema.ActivityType.FOOT
        mock_goal.goal_type = user_goals_schema.GoalType.STEPS
        mock_goal.goal_calories = None
        mock_goal.goal_activities_number = None
        mock_goal.goal_distance = None
        mock_goal.goal_elevation = None
        mock_goal.goal_duration = None
        mock_goal.goal_steps = 10000

        mock_get_dates.return_value = (datetime(2026, 12, 27), datetime(2026, 12, 27, 23, 59, 59))
        mock_daily_steps.return_value = {date_type(2026, 12, 27): (1859, "google_health", None)}
        mock_get_activities.return_value = [
            MagicMock(
                total_cycles=5252,
                start_time=datetime(2026, 12, 27, 16, 9, tzinfo=UTC),
                end_time=datetime(2026, 12, 27, 17, 5, tzinfo=UTC),
                timezone=None,
                google_health_activity_id=None,
                import_info=None,
            ),
            MagicMock(
                total_cycles=285,
                start_time=datetime(2026, 12, 27, 16, 48, tzinfo=UTC),
                end_time=datetime(2026, 12, 27, 16, 55, tzinfo=UTC),
                timezone=None,
                google_health_activity_id="2563312946513007096",
                import_info=None,
            ),
        ]

        result = user_goals_utils.calculate_goal_progress_by_activity_type(
            mock_goal,
            "2026-12-27",
            mock_db,
            "monday",
        )

        # max(1859 GH dailyRollUp, 5252 non-GH walk) = 5252 (GH walk 285 excluded)
        assert result.total_steps == 5252
        assert result.percentage_completed == 53

        # Once Google Health catches up to 6690, max(6690, 5252) = 6690 (no double count).
        mock_daily_steps.return_value = {date_type(2026, 12, 27): (6690, "google_health", None)}
        result_updated = user_goals_utils.calculate_goal_progress_by_activity_type(
            mock_goal,
            "2026-12-27",
            mock_db,
            "monday",
        )
        assert result_updated.total_steps == 6690
        assert result_updated.percentage_completed == 67

    @patch("modules.users.users_goals.utils.users_utils.resolve_user_timezone", return_value="Europe/Budapest")
    @patch("modules.users.users_goals.utils.health_steps_integration.get_daily_steps_with_intervals_in_range")
    @patch("modules.users.users_goals.utils.activity_integration.list_user_activities_in_timeframe_by_types")
    @patch("modules.users.users_goals.utils.get_start_end_date_by_interval")
    def test_calculate_progress_steps_goal_gh_only_activity_uses_daily_rollup(
        self,
        mock_get_dates,
        mock_get_activities,
        mock_daily_steps,
        _mock_tz,
    ):
        """A Google Health workout is excluded even if its cycles exceed dailyRollUp."""
        from datetime import UTC
        from datetime import date as date_type

        mock_db = MagicMock(spec=Session)
        mock_goal = MagicMock(spec=user_goals_models.UsersGoal)
        mock_goal.id = 5
        mock_goal.user_id = 1
        mock_goal.interval = "daily"
        mock_goal.activity_type = user_goals_schema.ActivityType.FOOT
        mock_goal.goal_type = user_goals_schema.GoalType.STEPS
        mock_goal.goal_calories = None
        mock_goal.goal_activities_number = None
        mock_goal.goal_distance = None
        mock_goal.goal_elevation = None
        mock_goal.goal_duration = None
        mock_goal.goal_steps = 1000

        mock_get_dates.return_value = (datetime(2026, 12, 27), datetime(2026, 12, 27, 23, 59, 59))
        mock_daily_steps.return_value = {date_type(2026, 12, 27): (710, "google_health", None)}
        # 1200 > 710: non-tautological check that GH activity is genuinely excluded.
        mock_get_activities.return_value = [
            MagicMock(
                total_cycles=1200,
                start_time=datetime(2026, 12, 27, 12, 9, tzinfo=UTC),
                end_time=datetime(2026, 12, 27, 12, 30, tzinfo=UTC),
                timezone=None,
                google_health_activity_id="gh-walk-1",
                import_info={"import_source": "google_health"},
            ),
        ]

        result = user_goals_utils.calculate_goal_progress_by_activity_type(
            mock_goal,
            "2026-12-27",
            mock_db,
            "monday",
        )

        assert result.total_steps == 710
        assert result.percentage_completed == 71

    @patch("modules.users.users_goals.utils.activity_integration.list_user_activities_in_timeframe_by_types")
    @patch("modules.users.users_goals.utils.get_start_end_date_by_interval")
    def test_calculate_progress_caps_at_100_percent(self, mock_get_dates, mock_get_activities):
        """Test percentage is capped at 100."""
        # Arrange
        mock_db = MagicMock(spec=Session)
        mock_goal = MagicMock(spec=user_goals_models.UsersGoal)
        mock_goal.id = 1
        mock_goal.user_id = 1
        mock_goal.interval = "weekly"
        mock_goal.activity_type = user_goals_schema.ActivityType.RUN
        mock_goal.goal_type = user_goals_schema.GoalType.CALORIES
        mock_goal.goal_calories = 1000
        mock_goal.goal_activities_number = None
        mock_goal.goal_distance = None
        mock_goal.goal_elevation = None
        mock_goal.goal_duration = None
        mock_goal.goal_steps = None

        mock_start = datetime(2024, 1, 15)
        mock_end = datetime(2024, 1, 21)
        mock_get_dates.return_value = (mock_start, mock_end)

        mock_activity = MagicMock()
        mock_activity.calories = 5000  # Exceeds goal
        mock_get_activities.return_value = [mock_activity]

        # Act
        result = user_goals_utils.calculate_goal_progress_by_activity_type(
            mock_goal,
            "2024-01-15",
            mock_db,
            "monday",
        )

        # Assert
        assert result.percentage_completed == 100

    @patch("modules.users.users_goals.utils.activity_integration.list_user_activities_in_timeframe_by_types")
    @patch("modules.users.users_goals.utils.get_start_end_date_by_interval")
    def test_calculate_progress_excludes_hidden_activities(self, mock_get_dates, mock_get_activities):
        """Test that hidden activities are excluded from goal progress."""
        # Arrange
        mock_db = MagicMock(spec=Session)
        mock_goal = MagicMock(spec=user_goals_models.UsersGoal)
        mock_goal.id = 1
        mock_goal.user_id = 1
        mock_goal.interval = "weekly"
        mock_goal.activity_type = user_goals_schema.ActivityType.RUN
        mock_goal.goal_type = user_goals_schema.GoalType.ACTIVITIES
        mock_goal.goal_calories = None
        mock_goal.goal_activities_number = 5
        mock_goal.goal_distance = None
        mock_goal.goal_elevation = None
        mock_goal.goal_duration = None
        mock_goal.goal_steps = None

        mock_start = datetime(2024, 1, 15)
        mock_end = datetime(2024, 1, 21)
        mock_get_dates.return_value = (mock_start, mock_end)

        mock_get_activities.return_value = [MagicMock()]

        # Act
        user_goals_utils.calculate_goal_progress_by_activity_type(
            mock_goal,
            "2024-01-15",
            mock_db,
            "monday",
        )

        # Assert - verify exclude_hidden=True is passed
        mock_get_activities.assert_called_once()
        call_kwargs = mock_get_activities.call_args
        assert call_kwargs.kwargs.get("exclude_hidden") is True


class TestGetStartEndDateByInterval:
    """
    Test suite for get_start_end_date_by_interval function.
    """

    def test_get_dates_daily_interval(self):
        """Test date calculation for daily interval."""
        # Act
        start, end = user_goals_utils.get_start_end_date_by_interval(
            "daily",
            "2024-01-15",
            "monday",
        )

        # Assert
        assert start == datetime(2024, 1, 15, 0, 0, 0)
        assert end == datetime(2024, 1, 15, 23, 59, 59)

    def test_get_dates_weekly_interval(self):
        """Test date calculation for weekly interval."""
        # Act
        start, end = user_goals_utils.get_start_end_date_by_interval(
            "weekly",
            "2024-01-15",  # Monday
            "monday",
        )

        # Assert
        assert start.weekday() == 0  # Monday
        assert end.weekday() == 6  # Sunday

    def test_get_dates_weekly_interval_with_sunday_start(self):
        """Test weekly dates respect a Sunday first day."""
        start, end = user_goals_utils.get_start_end_date_by_interval(
            "weekly",
            "2024-01-15",
            "sunday",
        )

        assert start == datetime(2024, 1, 14, 0, 0, 0)
        assert end == datetime(2024, 1, 20, 23, 59, 59)

    def test_get_dates_monthly_interval(self):
        """Test date calculation for monthly interval."""
        # Act
        start, end = user_goals_utils.get_start_end_date_by_interval(
            "monthly",
            "2024-01-15",
            "monday",
        )

        # Assert
        assert start.day == 1
        assert start.month == 1
        assert end.month == 1

    def test_get_dates_yearly_interval(self):
        """Test date calculation for yearly interval."""
        # Act
        start, end = user_goals_utils.get_start_end_date_by_interval(
            "yearly",
            "2024-06-15",
            "monday",
        )

        # Assert
        assert start == datetime(2024, 1, 1, 0, 0, 0)
        assert end == datetime(2024, 12, 31, 23, 59, 59)

    def test_get_dates_invalid_interval(self):
        """Test invalid interval raises exception."""
        # Act & Assert
        with pytest.raises(HTTPException) as exc_info:
            user_goals_utils.get_start_end_date_by_interval(
                "invalid",
                "2024-01-15",
                "monday",
            )

        assert exc_info.value.status_code == status.HTTP_400_BAD_REQUEST
        assert "Invalid interval" in exc_info.value.detail


class TestActivityTypeMap:
    """
    Test suite for activity type mapping constants.
    """

    def test_activity_type_map_exists(self):
        """Test _ACTIVITY_TYPE_MAP constant exists."""
        assert hasattr(user_goals_utils, "_ACTIVITY_TYPE_MAP")
        assert isinstance(user_goals_utils._ACTIVITY_TYPE_MAP, dict)

    def test_default_activity_types_exists(self):
        """Test _DEFAULT_ACTIVITY_TYPES constant exists."""
        assert hasattr(user_goals_utils, "_DEFAULT_ACTIVITY_TYPES")
        assert isinstance(user_goals_utils._DEFAULT_ACTIVITY_TYPES, list)

    def test_activity_type_map_has_expected_types(self):
        """Test mapping contains expected activity types."""
        type_map = user_goals_utils._ACTIVITY_TYPE_MAP

        assert user_goals_schema.ActivityType.RUN in type_map
        assert user_goals_schema.ActivityType.BIKE in type_map
        assert user_goals_schema.ActivityType.SWIM in type_map
        assert user_goals_schema.ActivityType.WALK in type_map
        assert user_goals_schema.ActivityType.CARDIO in type_map

    def test_cardio_includes_jump_rope_id(self):
        """Test CARDIO mapping includes the jump rope activity ID (47)."""
        type_map = user_goals_utils._ACTIVITY_TYPE_MAP

        assert 47 in type_map[user_goals_schema.ActivityType.CARDIO]

    def test_strength_uses_default_types(self):
        """Test STRENGTH not in map, uses default."""
        type_map = user_goals_utils._ACTIVITY_TYPE_MAP

        # STRENGTH should NOT be in map (uses defaults)
        assert user_goals_schema.ActivityType.STRENGTH not in type_map
