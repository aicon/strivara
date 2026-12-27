"""Tests for time-windowed effective steps, unified surfaces, and timezone boundaries."""

from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

from sqlalchemy import create_engine
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import sessionmaker

import core.database as core_database
import model_registry as orm_model_registry
import modules.activities.activity.query as activity_query
import modules.google_health.api_client as gh_api_client
import modules.google_health.health_utils as gh_health_utils
import modules.google_health.provider_registry as gh_provider_registry
import modules.health.health_steps.effective_steps as effective_steps
import modules.health.health_steps.integration_service as health_steps_integration
import modules.health.health_steps.models as health_steps_models
import modules.health.health_steps.router as health_steps_router
import modules.health.router as health_router
import modules.users.users.models as users_models
import modules.users.users_goals.models as user_goals_models
import modules.users.users_goals.schema as user_goals_schema
import modules.users.users_goals.utils as user_goals_utils


def _ts(year: int, month: int, day: int, hour: int, minute: int, tz: str = "Europe/Budapest") -> int:
    return int(datetime(year, month, day, hour, minute, tzinfo=ZoneInfo(tz)).astimezone(UTC).timestamp())


def _dt(year: int, month: int, day: int, hour: int, minute: int, tz: str = "Europe/Budapest") -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=ZoneInfo(tz)).astimezone(UTC)


def _make_activity(
    *,
    start: datetime,
    end: datetime | None = None,
    total_cycles: int | None = None,
    timezone: str | None = None,
    gh_id: str | None = None,
    import_info: dict | None = None,
    total_elapsed_time: float | None = None,
    total_timer_time: float | None = None,
):
    return SimpleNamespace(
        start_time=start,
        end_time=end,
        total_cycles=total_cycles,
        timezone=timezone,
        google_health_activity_id=gh_id,
        import_info=import_info,
        total_elapsed_time=total_elapsed_time,
        total_timer_time=total_timer_time,
    )


class TestTimeWindowedStepMerge:
    """Verify time-windowed merging of Google Health intervals with non-GH foot workouts."""

    def test_dec27_preserves_passive_home_steps_and_avoids_walk_double_count(self):
        """Dec 27: 1859 GH (1438 home + 421 during walk) + 5252 Strivara walk = 6690."""
        intervals = [
            {"s": _ts(2026, 12, 27, 8, 0), "e": _ts(2026, 12, 27, 16, 0), "n": 1438},
            {"s": _ts(2026, 12, 27, 17, 10), "e": _ts(2026, 12, 27, 17, 50), "n": 421},
        ]
        strivara_walk = _make_activity(
            start=_dt(2026, 12, 27, 17, 9),
            end=_dt(2026, 12, 27, 18, 5),
            total_cycles=5252,
        )
        gh_walk = _make_activity(
            start=_dt(2026, 12, 27, 17, 48),
            end=_dt(2026, 12, 27, 17, 55),
            total_cycles=285,
            gh_id="2563312946513007096",
        )

        mock_db = MagicMock()
        result = effective_steps.calculate_effective_steps_by_day(
            1,
            date(2026, 12, 27),
            date(2026, 12, 27),
            mock_db,
            activities=[strivara_walk, gh_walk],
            daily_rows={date(2026, 12, 27): (1859, "google_health", intervals)},
            user_zone=ZoneInfo("Europe/Budapest"),
        )
        assert result[date(2026, 12, 27)] == 6690

    def test_dec27_partial_interval_overlap_splits_proportionally(self):
        """A GH interval straddling workout start splits proportionally inside/outside."""
        # 60-minute GH interval 16:30-17:30 with 600 steps -> 300 outside (16:30-17:00), 300 inside (17:00-17:30)
        intervals = [
            {"s": _ts(2026, 12, 27, 16, 30), "e": _ts(2026, 12, 27, 17, 30), "n": 600},
        ]
        walk = _make_activity(
            start=_dt(2026, 12, 27, 17, 0),
            end=_dt(2026, 12, 27, 18, 0),
            total_cycles=5000,
        )
        merged = effective_steps.merge_google_health_intervals_with_activities(600, intervals, [walk])
        # 300 outside + max(5000, 300) = 5300
        assert merged == 5300

    def test_dec26_overlapping_walk_does_not_double_count(self):
        """Dec 26: 5334 GH (2521 home + 2813 walk) + 3104 Strivara walk = 5625 (not 8438)."""
        intervals = [
            {"s": _ts(2026, 12, 26, 9, 0), "e": _ts(2026, 12, 26, 13, 0), "n": 2521},
            {"s": _ts(2026, 12, 26, 14, 0), "e": _ts(2026, 12, 26, 15, 0), "n": 2813},
        ]
        gh_walk = _make_activity(
            start=_dt(2026, 12, 26, 14, 0),
            end=_dt(2026, 12, 26, 15, 0),
            total_cycles=None,
            gh_id="gh-dec26",
            import_info={"import_source": "google_health", "steps": 2813},
        )
        strivara_walk = _make_activity(
            start=_dt(2026, 12, 26, 14, 0),
            end=_dt(2026, 12, 26, 15, 0),
            total_cycles=3104,
        )
        result = effective_steps.calculate_effective_steps_by_day(
            1,
            date(2026, 12, 26),
            date(2026, 12, 26),
            MagicMock(),
            activities=[gh_walk, strivara_walk],
            daily_rows={date(2026, 12, 26): (5334, "google_health", intervals)},
            user_zone=ZoneInfo("Europe/Budapest"),
        )
        assert result[date(2026, 12, 26)] == 5625

        # If Strivara walk is smaller (2500 < 2813), dailyRollUp (5334) wins cleanly.
        smaller_walk = _make_activity(
            start=_dt(2026, 12, 26, 14, 0),
            end=_dt(2026, 12, 26, 15, 0),
            total_cycles=2500,
        )
        result_small = effective_steps.calculate_effective_steps_by_day(
            1,
            date(2026, 12, 26),
            date(2026, 12, 26),
            MagicMock(),
            activities=[gh_walk, smaller_walk],
            daily_rows={date(2026, 12, 26): (5334, "google_health", intervals)},
            user_zone=ZoneInfo("Europe/Budapest"),
        )
        assert result_small[date(2026, 12, 26)] == 5334

    def test_multiple_non_gh_workouts_overlapping_and_disjoint(self):
        """Overlapping non-GH workouts merge into one window; disjoint ones stay separate."""
        intervals = [
            {"s": _ts(2026, 12, 27, 8, 0), "e": _ts(2026, 12, 27, 9, 0), "n": 500},  # outside
            {"s": _ts(2026, 12, 27, 10, 0), "e": _ts(2026, 12, 27, 11, 0), "n": 1000},  # inside w1
            {"s": _ts(2026, 12, 27, 15, 0), "e": _ts(2026, 12, 27, 16, 0), "n": 800},  # inside w2
        ]
        # Two overlapping workouts 10:00-10:40 and 10:30-11:00 -> merged window 10:00-11:00 (2000 steps)
        w1a = _make_activity(start=_dt(2026, 12, 27, 10, 0), end=_dt(2026, 12, 27, 10, 40), total_cycles=1200)
        w1b = _make_activity(start=_dt(2026, 12, 27, 10, 30), end=_dt(2026, 12, 27, 11, 0), total_cycles=800)
        # Disjoint workout 15:00-16:00 with only 600 steps (< 800 GH in window)
        w2 = _make_activity(start=_dt(2026, 12, 27, 15, 0), end=_dt(2026, 12, 27, 16, 0), total_cycles=600)

        merged = effective_steps.merge_google_health_intervals_with_activities(2300, intervals, [w1a, w1b, w2])
        # 500 (outside) + max(2000, 1000) + max(600, 800) = 3300
        assert merged == 3300

    def test_total_cycles_none_falls_back_to_import_info_steps(self):
        """Non-GH activity with total_cycles=None still contributes via import_info['steps']."""
        act = _make_activity(
            start=_dt(2026, 12, 27, 10, 0),
            end=_dt(2026, 12, 27, 10, 30),
            total_cycles=None,
            import_info={"import_source": "custom", "steps": 2400},
        )
        assert effective_steps.extract_activity_steps(act) == 2400

        empty_act = _make_activity(
            start=_dt(2026, 12, 27, 10, 0),
            end=_dt(2026, 12, 27, 10, 30),
            total_cycles=None,
            import_info=None,
        )
        assert effective_steps.extract_activity_steps(empty_act) == 0


class TestTimezoneBoundaries:
    """Verify midnight 00:30 CET (23:30 UTC) timezone=None handling and SQL fallback."""

    def test_midnight_cet_activity_excluded_from_previous_day_and_included_on_local_day(self):
        """2026-12-27 00:30 CET (2026-12-26 23:30 UTC) with timezone=None belongs strictly to Dec 27."""
        late_walk = _make_activity(
            start=datetime(2026, 12, 26, 23, 30, tzinfo=UTC),
            end=datetime(2026, 12, 26, 23, 55, tzinfo=UTC),
            total_cycles=1500,
            timezone=None,
        )
        zone = ZoneInfo("Europe/Budapest")

        # Dec 26 calculation must NOT leak Dec 27 00:30 CET activity onto Dec 26's total.
        dec26 = effective_steps.calculate_effective_steps_by_day(
            1,
            date(2026, 12, 26),
            date(2026, 12, 26),
            MagicMock(),
            activities=[late_walk],
            daily_rows={date(2026, 12, 26): (5334, "google_health", None)},
            user_zone=zone,
        )
        assert dec26 == {date(2026, 12, 26): 5334}

        # Dec 27 calculation includes it cleanly.
        dec27 = effective_steps.calculate_effective_steps_by_day(
            1,
            date(2026, 12, 27),
            date(2026, 12, 27),
            MagicMock(),
            activities=[late_walk],
            daily_rows={},
            user_zone=zone,
        )
        assert dec27 == {date(2026, 12, 27): 1500}

    def test_local_date_range_conditions_uses_fallback_timezone_in_sql(self):
        """SQL COALESCE uses the passed fallback_timezone instead of hardcoding UTC."""
        conditions = activity_query.local_date_range_conditions(
            date(2026, 12, 27),
            date(2026, 12, 27),
            end_exclusive=False,
            fallback_timezone="Europe/Budapest",
        )
        compiled = " ".join(
            str(c.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})) for c in conditions
        )
        assert "Europe/Budapest" in compiled

    def test_resolve_user_zone_handles_type_error(self):
        """Invalid non-string timezone from user utils safely falls back to UTC."""
        with patch("modules.health.health_steps.effective_steps.users_utils.resolve_user_timezone", return_value=None):
            assert effective_steps.resolve_user_zone(1, MagicMock()) == ZoneInfo("UTC")


class TestUnifiedSurfacesConsistency:
    """Verify Health Dashboard, Health Steps list, and Goals return identical effective steps."""

    def _make_sqlite_db(self):
        orm_model_registry.import_all_models()
        engine = create_engine("sqlite:///:memory:")
        core_database.Base.metadata.create_all(engine)
        session_factory = sessionmaker(bind=engine)
        db = session_factory()
        db.add(
            users_models.Users(
                id=1,
                email="u@example.com",
                username="u1",
                name="User One",
                access_type="regular",
                active=True,
                preferred_language="en",
                gender="male",
                units="metric",
                height=178,
                max_heart_rate=188,
                first_day_of_week="monday",
                currency="euro",
                timezone="Europe/Budapest",
            )
        )
        db.commit()
        return db

    def test_dashboard_steps_view_and_goals_agree_on_dec27_6690(self):
        """All three surfaces report 6690 for Dec 27 regardless of GH vs activity sync order."""
        db = self._make_sqlite_db()
        try:
            intervals = [
                {"s": _ts(2026, 12, 27, 8, 0), "e": _ts(2026, 12, 27, 16, 0), "n": 1438},
                {"s": _ts(2026, 12, 27, 17, 10), "e": _ts(2026, 12, 27, 17, 50), "n": 421},
            ]
            db.add(
                health_steps_models.HealthSteps(
                    user_id=1,
                    date=date(2026, 12, 27),
                    steps=1859,
                    source="google_health",
                    step_intervals=intervals,
                )
            )
            db.commit()

            strivara_walk = _make_activity(
                start=_dt(2026, 12, 27, 17, 9),
                end=_dt(2026, 12, 27, 18, 5),
                total_cycles=5252,
                timezone="Europe/Budapest",
            )
            goal = MagicMock(spec=user_goals_models.UsersGoal)
            goal.id = 1
            goal.user_id = 1
            goal.interval = "daily"
            goal.activity_type = user_goals_schema.ActivityType.FOOT
            goal.goal_type = user_goals_schema.GoalType.STEPS
            goal.goal_calories = None
            goal.goal_activities_number = None
            goal.goal_distance = None
            goal.goal_elevation = None
            goal.goal_duration = None
            goal.goal_steps = 10000

            with (
                patch(
                    "modules.activities.activity.integration_service.list_user_activities_in_timeframe_by_types",
                    return_value=[strivara_walk],
                ),
                patch("modules.users.users.utils.user_local_today", return_value=date(2026, 12, 27)),
                patch("modules.health.router.health_poop_crud.get_health_poop_by_date_and_user_id", return_value=[]),
            ):
                # 1. Goals endpoint calculation
                goal_progress = user_goals_utils.calculate_goal_progress_by_activity_type(
                    goal, "2026-12-27", db, "monday"
                )
                # 2. Health Dashboard endpoint (/health/stats/daily)
                dashboard = health_router.read_health_daily_stats(
                    _check_scopes=lambda: None,
                    token_user_id=1,
                    db=db,
                )
                # 3. Health Steps list endpoint (/health/steps)
                steps_list = health_steps_router.read_health_steps_all_pagination(
                    _check_scopes=lambda: None,
                    _validate_pagination_values_on_query=lambda: None,
                    token_user_id=1,
                    db=db,
                )

            assert goal_progress.total_steps == 6690
            assert dashboard.steps is not None
            assert dashboard.steps.steps == 6690
            assert len(steps_list.records) == 1
            assert steps_list.records[0].steps == 6690
        finally:
            db.close()

    def test_dashboard_uses_todays_activity_when_no_health_steps_row_exists_for_today(self):
        """GET /health/stats/daily returns today's walk steps instead of staying on yesterday's row."""
        db = self._make_sqlite_db()
        try:
            # Only yesterday's row exists in health_steps.
            db.add(
                health_steps_models.HealthSteps(
                    user_id=1,
                    date=date(2026, 12, 26),
                    steps=5334,
                    source="google_health",
                )
            )
            db.commit()

            todays_walk = _make_activity(
                start=_dt(2026, 12, 27, 9, 0),
                end=_dt(2026, 12, 27, 9, 45),
                total_cycles=4120,
                timezone="Europe/Budapest",
            )

            with (
                patch(
                    "modules.activities.activity.integration_service.list_user_activities_in_timeframe_by_types",
                    return_value=[todays_walk],
                ),
                patch("modules.users.users.utils.user_local_today", return_value=date(2026, 12, 27)),
                patch("modules.health.router.health_poop_crud.get_health_poop_by_date_and_user_id", return_value=[]),
            ):
                dashboard = health_router.read_health_daily_stats(
                    _check_scopes=lambda: None,
                    token_user_id=1,
                    db=db,
                )

            assert dashboard.steps is not None
            assert dashboard.steps.steps == 4120
        finally:
            db.close()

    def test_reverse_sync_order_strivara_before_gh_returns_6690_on_all_surfaces(self):
        """Dec 27: Strivara 5252 (source='activity') arrives BEFORE GH 1859 + intervals + 285 GH walk -> 6690."""
        db = self._make_sqlite_db()
        try:
            # 1. Strivara walk arrives first -> health_steps has source="activity", steps=5252.
            db.add(
                health_steps_models.HealthSteps(
                    user_id=1,
                    date=date(2026, 12, 27),
                    steps=5252,
                    source="activity",
                )
            )
            db.commit()

            # 2. Google Health sync arrives later with lower dailyRollUp (1859) + intervals.
            gh_intervals = [
                {"s": _ts(2026, 12, 27, 8, 0), "e": _ts(2026, 12, 27, 16, 0), "n": 1438},
                {"s": _ts(2026, 12, 27, 17, 10), "e": _ts(2026, 12, 27, 17, 50), "n": 421},
            ]
            client = MagicMock()
            client.list_daily_steps.return_value = {date(2026, 12, 27): 1859}
            client.list_step_intervals.return_value = {date(2026, 12, 27): gh_intervals}
            gh_health_utils.fetch_and_process_steps_by_dates(client, date(2026, 12, 27), date(2026, 12, 27), 1, db=db)

            # Row must be promoted to source="google_health" with cached step_intervals.
            rows = health_steps_integration.get_daily_steps_with_intervals_in_range(
                1, date(2026, 12, 27), date(2026, 12, 27), db
            )
            assert rows[date(2026, 12, 27)] == (1859, "google_health", gh_intervals)

            strivara_walk = _make_activity(
                start=_dt(2026, 12, 27, 17, 9),
                end=_dt(2026, 12, 27, 18, 5),
                total_cycles=5252,
                timezone="Europe/Budapest",
            )
            gh_walk = _make_activity(
                start=_dt(2026, 12, 27, 17, 48),
                end=_dt(2026, 12, 27, 17, 55),
                total_cycles=285,
                timezone="Europe/Budapest",
                gh_id="2563312946513007096",
            )
            goal = MagicMock(spec=user_goals_models.UsersGoal)
            goal.id = 1
            goal.user_id = 1
            goal.interval = "daily"
            goal.activity_type = user_goals_schema.ActivityType.FOOT
            goal.goal_type = user_goals_schema.GoalType.STEPS
            goal.goal_calories = None
            goal.goal_activities_number = None
            goal.goal_distance = None
            goal.goal_elevation = None
            goal.goal_duration = None
            goal.goal_steps = 10000

            with (
                patch(
                    "modules.activities.activity.integration_service.list_user_activities_in_timeframe_by_types",
                    return_value=[strivara_walk, gh_walk],
                ),
                patch("modules.users.users.utils.user_local_today", return_value=date(2026, 12, 27)),
                patch("modules.health.router.health_poop_crud.get_health_poop_by_date_and_user_id", return_value=[]),
            ):
                goal_progress = user_goals_utils.calculate_goal_progress_by_activity_type(
                    goal, "2026-12-27", db, "monday"
                )
                dashboard = health_router.read_health_daily_stats(
                    _check_scopes=lambda: None,
                    token_user_id=1,
                    db=db,
                )
                steps_list = health_steps_router.read_health_steps_all_pagination(
                    _check_scopes=lambda: None,
                    _validate_pagination_values_on_query=lambda: None,
                    token_user_id=1,
                    db=db,
                )

            assert goal_progress.total_steps == 6690
            assert dashboard.steps is not None
            assert dashboard.steps.steps == 6690
            assert len(steps_list.records) == 1
            assert steps_list.records[0].steps == 6690
        finally:
            db.close()

    def test_activity_only_day_does_not_double_count_gh_walk_with_strivara_walk(self):
        """Even on an activity-only day (no GH rollup row), GH 285 is not added on top of Strivara 5252."""
        strivara_walk = _make_activity(
            start=_dt(2026, 12, 27, 17, 9),
            end=_dt(2026, 12, 27, 18, 5),
            total_cycles=5252,
        )
        gh_walk = _make_activity(
            start=_dt(2026, 12, 27, 17, 48),
            end=_dt(2026, 12, 27, 17, 55),
            total_cycles=285,
            gh_id="2563312946513007096",
        )
        result = effective_steps.calculate_effective_steps_by_day(
            1,
            date(2026, 12, 27),
            date(2026, 12, 27),
            MagicMock(),
            activities=[strivara_walk, gh_walk],
            daily_rows={date(2026, 12, 27): (5252, "activity", None)},
            user_zone=ZoneInfo("Europe/Budapest"),
        )
        assert result[date(2026, 12, 27)] == 5252


class TestGoogleHealthIntervalSyncAndTimezones:
    """Verify local-midnight interval splitting, error preservation, and sync timezones."""

    def test_list_step_intervals_splits_across_local_midnight(self):
        """An interval spanning 23:30-00:30 Europe/Budapest splits 50/50 across Dec 26 and Dec 27."""
        client = gh_api_client.GoogleHealthApiClient(access_token="tok")
        fake_resp = MagicMock(status_code=200)
        fake_resp.json.return_value = {
            "dataPoints": [
                {
                    "steps": {
                        "count": "200",
                        "interval": {
                            # 23:30 CET Dec 26 -> 00:30 CET Dec 27
                            "physicalStartTime": "2026-12-26T22:30:00Z",
                            "physicalEndTime": "2026-12-26T23:30:00Z",
                        },
                    }
                }
            ]
        }

        with patch.object(client, "_get", return_value=fake_resp):
            by_day = client.list_step_intervals(
                date(2026, 12, 26),
                date(2026, 12, 27),
                user_zone=ZoneInfo("Europe/Budapest"),
            )

        assert by_day is not None
        assert len(by_day[date(2026, 12, 26)]) == 1
        assert len(by_day[date(2026, 12, 27)]) == 1
        assert by_day[date(2026, 12, 26)][0]["n"] == 100
        assert by_day[date(2026, 12, 27)][0]["n"] == 100
        # Dec 26 segment ends exactly at local midnight (23:00Z); Dec 27 segment starts there.
        midnight_utc = int(datetime(2026, 12, 26, 23, 0, tzinfo=UTC).timestamp())
        assert by_day[date(2026, 12, 26)][0]["e"] == midnight_utc
        assert by_day[date(2026, 12, 27)][0]["s"] == midnight_utc

    def test_list_step_intervals_preserves_autumn_dst_foldback_interval(self):
        """Europe/Budapest autumn DST fold-back (00:30Z -> 01:15Z, 02:30+02 -> 02:15+01) is not dropped."""
        client = gh_api_client.GoogleHealthApiClient(access_token="tok")
        fake_resp = MagicMock(status_code=200)
        fake_resp.json.return_value = {
            "dataPoints": [
                {
                    "steps": {
                        "count": "450",
                        "interval": {
                            "physicalStartTime": "2026-10-25T00:30:00Z",
                            "physicalEndTime": "2026-10-25T01:15:00Z",
                        },
                    }
                }
            ]
        }

        with patch.object(client, "_get", return_value=fake_resp):
            by_day = client.list_step_intervals(
                date(2026, 10, 25),
                date(2026, 10, 25),
                user_zone=ZoneInfo("Europe/Budapest"),
            )

        assert by_day is not None
        assert len(by_day[date(2026, 10, 25)]) == 1
        seg = by_day[date(2026, 10, 25)][0]
        assert seg["n"] == 450
        assert seg["s"] == int(datetime(2026, 10, 25, 0, 30, tzinfo=UTC).timestamp())
        assert seg["e"] == int(datetime(2026, 10, 25, 1, 15, tzinfo=UTC).timestamp())

    def test_list_step_intervals_single_day_captures_pre_midnight_cross_day_slice(self):
        """1-day query for Dec 27 filters from Dec 26 and keeps only the Dec 27 00:00-00:30 slice."""
        client = gh_api_client.GoogleHealthApiClient(access_token="tok")
        fake_resp = MagicMock(status_code=200)
        fake_resp.json.return_value = {
            "dataPoints": [
                {
                    "steps": {
                        "count": "200",
                        "interval": {
                            "physicalStartTime": "2026-12-26T22:30:00Z",
                            "physicalEndTime": "2026-12-26T23:30:00Z",
                        },
                    }
                }
            ]
        }

        with patch.object(client, "_get", return_value=fake_resp) as mock_get:
            by_day = client.list_step_intervals(
                date(2026, 12, 27),
                date(2026, 12, 27),
                user_zone=ZoneInfo("Europe/Budapest"),
            )

        called_url = mock_get.call_args.args[0]
        assert "2026-12-26" in called_url
        assert by_day is not None
        assert date(2026, 12, 26) not in by_day
        assert len(by_day[date(2026, 12, 27)]) == 1
        assert by_day[date(2026, 12, 27)][0]["n"] == 100

    def test_reconcile_failure_preserves_previously_cached_step_intervals(self):
        """When list_step_intervals returns None (error), cached step_intervals stay intact."""
        orm_model_registry.import_all_models()
        engine = create_engine("sqlite:///:memory:")
        core_database.Base.metadata.create_all(engine)
        session_factory = sessionmaker(bind=engine)
        db = session_factory()
        try:
            db.add(
                users_models.Users(
                    id=1,
                    email="u@example.com",
                    username="u1",
                    name="User One",
                    access_type="regular",
                    active=True,
                    preferred_language="en",
                    gender="male",
                    units="metric",
                    height=178,
                    max_heart_rate=188,
                    first_day_of_week="monday",
                    currency="euro",
                    timezone="Europe/Budapest",
                )
            )
            cached = [{"s": _ts(2026, 12, 27, 8, 0), "e": _ts(2026, 12, 27, 9, 0), "n": 500}]
            db.add(
                health_steps_models.HealthSteps(
                    user_id=1,
                    date=date(2026, 12, 27),
                    steps=500,
                    source="google_health",
                    step_intervals=cached,
                )
            )
            db.commit()

            client = MagicMock()
            client.list_daily_steps.return_value = {date(2026, 12, 27): 1859}
            client.list_step_intervals.return_value = None  # simulated API error

            gh_health_utils.fetch_and_process_steps_by_dates(client, date(2026, 12, 27), date(2026, 12, 27), 1, db=db)

            rows = health_steps_integration.get_daily_steps_with_intervals_in_range(
                1, date(2026, 12, 27), date(2026, 12, 27), db
            )
            assert rows[date(2026, 12, 27)][0] == 1859
            assert rows[date(2026, 12, 27)][2] == cached  # preserved on error!

            # Successful empty reconcile ({}) explicitly clears stale intervals to [].
            client.list_step_intervals.return_value = {}
            gh_health_utils.fetch_and_process_steps_by_dates(client, date(2026, 12, 27), date(2026, 12, 27), 1, db=db)
            rows_after = health_steps_integration.get_daily_steps_with_intervals_in_range(
                1, date(2026, 12, 27), date(2026, 12, 27), db
            )
            assert rows_after[date(2026, 12, 27)][2] == []
        finally:
            db.close()

    def test_provider_registry_sync_handles_aware_cet_and_naive_western_timezone(self):
        """Aware 23:30Z -> next day in Europe/Budapest; naive 00:00 in New York stays same day."""
        mock_client = MagicMock()
        mock_integ = MagicMock(google_health_token="tok")

        with (
            patch("modules.google_health.provider_registry.SessionLocal") as mock_session_cls,
            patch(
                "modules.google_health.provider_registry.user_integrations_crud.get_user_integrations_by_user_id",
                return_value=mock_integ,
            ),
            patch(
                "modules.google_health.provider_registry.google_health_activity_utils.build_client_for_user",
                return_value=mock_client,
            ),
            patch(
                "modules.google_health.provider_registry.google_health_health_utils.fetch_and_process_steps_by_dates"
            ) as mock_fetch,
        ):
            mock_session_cls.return_value.__enter__.return_value = MagicMock()

            with patch(
                "modules.google_health.provider_registry.users_utils.resolve_user_timezone",
                return_value="Europe/Budapest",
            ):
                gh_provider_registry._sync_recent_daily_steps_best_effort(1, datetime(2026, 12, 26, 23, 30, tzinfo=UTC))
            assert mock_fetch.call_args.args[1:3] == (date(2026, 12, 26), date(2026, 12, 27))

            with patch(
                "modules.google_health.provider_registry.users_utils.resolve_user_timezone",
                return_value="America/New_York",
            ):
                gh_provider_registry._sync_recent_daily_steps_best_effort(1, datetime(2026, 12, 20, 0, 0, 0))
            assert mock_fetch.call_args.args[1:3] == (date(2026, 12, 19), date(2026, 12, 20))

    def test_scheduled_4h_sync_uses_user_local_today(self):
        """retrieve_google_health_users_health_for_days queries each user's local today."""
        mock_user = SimpleNamespace(id=1)
        with (
            patch("modules.google_health.health_utils.SessionLocal") as mock_session_cls,
            patch("modules.google_health.health_utils.users_crud.get_all_users", return_value=[mock_user]),
            patch(
                "modules.google_health.health_utils.users_utils.user_local_today",
                return_value=date(2026, 12, 27),
            ),
            patch("modules.google_health.health_utils.get_user_google_health_health_by_dates") as mock_sync,
        ):
            mock_session_cls.return_value.__enter__.return_value = MagicMock()
            gh_health_utils.retrieve_google_health_users_health_for_days(3)

        mock_sync.assert_called_once()
        start_dt, end_dt, uid = mock_sync.call_args.args
        assert uid == 1
        assert start_dt.date() == date(2026, 12, 25)
        assert end_dt.date() == date(2026, 12, 27)
