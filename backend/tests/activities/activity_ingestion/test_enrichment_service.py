"""Tests for the activity_ingestion enrichment seam (privacy / gear / Garmin resolution)."""

from types import SimpleNamespace
from unittest.mock import ANY, MagicMock, patch

import modules.activities.activity_ingestion.enrichment_service as enrichment


def _privacy_settings() -> SimpleNamespace:
    """Privacy-settings DTO with one hidden field (hide_location) to prove mapping."""
    return SimpleNamespace(
        default_activity_visibility="public",
        hide_activity_start_time=False,
        hide_activity_location=True,
        hide_activity_map=False,
        hide_activity_hr=False,
        hide_activity_power=False,
        hide_activity_cadence=False,
        hide_activity_elevation=False,
        hide_activity_speed=False,
        hide_activity_pace=False,
        hide_activity_laps=False,
        hide_activity_workout_sets_steps=False,
        hide_activity_gear=False,
    )


class TestBuildActivityPrivacyKwargs:
    @patch("modules.activities.activity_ingestion.enrichment_service.users_integration")
    def test_maps_privacy_fields(self, mock_users):
        mock_users.default_visibility_to_int.return_value = 0

        kwargs = enrichment.build_activity_privacy_kwargs(_privacy_settings())

        assert kwargs["visibility"] == 0
        assert kwargs["hide_location"] is True
        assert kwargs["hide_start_time"] is False
        # visibility + 12 hide_* flags.
        assert len(kwargs) == 13


class TestResolveGearId:
    @patch("modules.activities.activity_ingestion.enrichment_service.users_integration")
    def test_default_gear_when_the_source_resolved_none(self, mock_users):
        mock_users.get_default_gear_for_activity_type.return_value = 42

        assert enrichment.resolve_gear_id(1, user_id=7, db=MagicMock()) == 42
        mock_users.get_default_gear_for_activity_type.assert_called_once_with(7, 1, ANY)

    @patch("modules.activities.activity_ingestion.enrichment_service.users_integration")
    def test_none_activity_type_skips_default_gear(self, mock_users):
        assert enrichment.resolve_gear_id(None, user_id=7, db=MagicMock()) is None
        mock_users.get_default_gear_for_activity_type.assert_not_called()

    @patch("modules.activities.activity_ingestion.enrichment_service.users_integration")
    def test_the_sources_gear_wins(self, mock_users):
        # The provider resolved its own synced gear; ingestion does not re-derive
        # it, which is what keeps this seam free of any provider import.
        assert enrichment.resolve_gear_id(1, user_id=7, db=MagicMock(), provider_gear_id=99) == 99
        mock_users.get_default_gear_for_activity_type.assert_not_called()

    @patch("modules.activities.activity_ingestion.enrichment_service.users_integration")
    def test_falls_back_to_default_when_the_source_resolved_nothing(self, mock_users):
        mock_users.get_default_gear_for_activity_type.return_value = 5

        assert enrichment.resolve_gear_id(1, user_id=7, db=MagicMock(), provider_gear_id=None) == 5


class TestEnrichParsedActivity:
    @patch("modules.activities.activity_ingestion.enrichment_service.users_integration")
    def test_sets_privacy_and_gear_non_garmin(self, mock_users):
        mock_users.default_visibility_to_int.return_value = 1
        mock_users.get_default_gear_for_activity_type.return_value = 12
        activity = SimpleNamespace(activity_type=4)

        enrichment.enrich_parsed_activity(
            activity, user_id=7, user_privacy_settings=_privacy_settings(), db=MagicMock()
        )

        assert activity.visibility == 1
        assert activity.hide_location is True
        assert activity.gear_id == 12
        # Non-Garmin import leaves the provider ids untouched.
        assert not hasattr(activity, "garminconnect_activity_id")

    @patch("modules.activities.activity_ingestion.enrichment_service.users_integration")
    def test_sets_garmin_ids_when_from_garmin(self, mock_users):
        mock_users.default_visibility_to_int.return_value = 0
        mock_users.get_default_gear_for_activity_type.return_value = None
        activity = SimpleNamespace(activity_type=1)

        enrichment.enrich_parsed_activity(
            activity,
            user_id=7,
            user_privacy_settings=_privacy_settings(),
            db=MagicMock(),
            from_garmin=True,
            garminconnect_gear_id="xyz",
            garmin_connect_activity_id=555,
        )

        assert activity.garminconnect_activity_id == 555
        assert activity.garminconnect_gear_id == "xyz"

    @patch("modules.activities.activity_ingestion.enrichment_service.users_integration")
    @patch("modules.health.health_weight.crud.get_latest_weight_by_user_id")
    def test_balatonakali_gpx_enrichment_recalculates_1028_to_approx_410(self, mock_weight, mock_users):
        """Balatonakali GPX has total_timer_time, elevation_gain, average_hr.

        Must resolve ~410 kcal and NEVER 0.
        """
        from datetime import UTC, datetime

        mock_users.default_visibility_to_int.return_value = 0
        mock_users.get_default_gear_for_activity_type.return_value = None
        mock_users.get_user.return_value = SimpleNamespace(
            gender="male",
            height=174.0,
            birthdate=datetime(1963, 1, 1, tzinfo=UTC),
        )
        mock_weight.return_value = SimpleNamespace(weight=105.4)

        activity = SimpleNamespace(
            activity_type=11,  # Walking
            distance=3980,
            total_timer_time=4375.0,
            total_elapsed_time=4400.0,
            elevation_gain=15,
            average_hr=105,
            average_power=None,
            calories=1028,
            start_time=datetime(2024, 1, 15, 8, tzinfo=UTC),
            tracker_manufacturer="Google",
        )

        enrichment.enrich_parsed_activity(
            activity,
            user_id=7,
            user_privacy_settings=_privacy_settings(),
            db=MagicMock(),
        )

        assert 400 <= activity.calories <= 450
        assert activity.calories != 0
        assert activity.import_info["raw_calories"] == 1028
        assert activity.import_info["calorie_status"] == "recalculated"
        assert 400 <= activity.import_info["estimated_calories"] <= 450

    @patch("modules.activities.activity_ingestion.enrichment_service.users_integration")
    def test_enrichment_safety_guard_preserves_positive_calories_when_metrics_missing(self, mock_users):
        """When total_timer_time and distance are 0/None, raw calories must NOT be set to 0."""
        mock_users.default_visibility_to_int.return_value = 0
        mock_users.get_default_gear_for_activity_type.return_value = None
        mock_users.get_user.return_value = None

        activity = SimpleNamespace(
            activity_type=11,
            distance=0,
            total_timer_time=0.0,
            total_elapsed_time=0.0,
            elevation_gain=0,
            calories=1028,
            start_time=None,
        )

        enrichment.enrich_parsed_activity(
            activity,
            user_id=7,
            user_privacy_settings=_privacy_settings(),
            db=MagicMock(),
        )

        # Safety guard: must preserve 1028, NEVER 0!
        assert activity.calories == 1028
        assert activity.calories != 0

