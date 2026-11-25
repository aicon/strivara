"""Tests for the core activity ingestion service (store_parsed_activity)."""

from unittest.mock import MagicMock, patch

import pytest

import core.exceptions as core_exceptions


def _parsed(**overrides):
    """Build a ParsedActivity with a mock activity and components.

    The default activity carries no provider ids (an ``"upload"``), so
    ``_derive_dedup_key`` yields ``None`` and the idempotency no-op path stays
    inert unless a test opts in via ``source``/``activity`` overrides.
    """
    import modules.activities.activity.contracts as schema

    data = {
        "activity": MagicMock(strava_activity_id=None, garminconnect_activity_id=None, user_id=3),
        "components": {},
        "source": schema.ImportSource(kind="upload"),
    }
    data.update(overrides)
    return schema.ParsedActivity(**data)


class TestStoreParsedActivity:
    @patch("modules.activities.activity.ingestion_service.activity_event_publishers")
    @patch("modules.activities.activity.ingestion_service.activities_contributor_registry")
    @patch("modules.activities.activity.ingestion_service.activity_crud")
    def test_stores_activity_and_component(self, mock_crud, mock_registry, mock_pub):
        import modules.activities.activity.ingestion_service as ingestion_service

        created = MagicMock(id=7, user_id=3)
        mock_crud.create_activity = MagicMock(return_value=created)
        contributor = MagicMock(key="streams")
        mock_registry.get_activity_ingestion_contributor.return_value = contributor
        component_data = [MagicMock(stream_type=1, stream_waypoints=[{"hr": 100}])]

        db = MagicMock()
        parsed = _parsed(components={"streams": component_data})

        result = ingestion_service.store_parsed_activity(parsed, db)

        assert result is created
        mock_crud.create_activity.assert_called_once()
        mock_registry.get_activity_ingestion_contributor.assert_called_once_with("streams")
        contributor.persist.assert_called_once_with(component_data, created, db)
        mock_pub.publish_activity_created.assert_called_once()
        assert mock_pub.publish_activity_created.call_args.args[:2] == (7, 3)

    @patch("modules.activities.activity.ingestion_service.activity_event_publishers")
    @patch("modules.activities.activity.ingestion_service.activities_contributor_registry")
    @patch("modules.activities.activity.ingestion_service.activity_crud")
    def test_no_components_skips_contributor_lookup(self, mock_crud, mock_registry, mock_pub):
        import modules.activities.activity.ingestion_service as ingestion_service

        mock_crud.create_activity = MagicMock(return_value=MagicMock(id=1, user_id=1))

        ingestion_service.store_parsed_activity(_parsed(), MagicMock())

        mock_registry.get_activity_ingestion_contributor.assert_not_called()

    @patch("modules.activities.activity.ingestion_service.activity_event_publishers")
    @patch("modules.activities.activity.ingestion_service.activities_contributor_registry")
    @patch("modules.activities.activity.ingestion_service.activity_crud")
    def test_persists_each_non_null_component(self, mock_crud, mock_registry, mock_pub):
        import modules.activities.activity.ingestion_service as ingestion_service

        created = MagicMock(id=9, user_id=1)
        mock_crud.create_activity = MagicMock(return_value=created)
        contributors = {key: MagicMock(key=key) for key in ("laps", "sets", "workout_steps")}
        mock_registry.get_activity_ingestion_contributor.side_effect = contributors.get
        db = MagicMock()

        components = {
            "laps": [{"a": 1}],
            "sets": [{"b": 2}],
            "workout_steps": [{"c": 3}],
            "ignored": None,
        }
        ingestion_service.store_parsed_activity(_parsed(components=components), db)

        for key, contributor in contributors.items():
            contributor.persist.assert_called_once_with(components[key], created, db)
        assert mock_registry.get_activity_ingestion_contributor.call_count == 3

    @patch("modules.activities.activity.ingestion_service.activity_crud")
    def test_raises_when_activity_none(self, mock_crud):
        import modules.activities.activity.ingestion_service as ingestion_service

        mock_crud.create_activity = MagicMock(return_value=None)

        with pytest.raises(core_exceptions.ProcessingError) as exc:
            ingestion_service.store_parsed_activity(_parsed(), MagicMock())
        assert exc.value.status_code == 500

    @patch("modules.activities.activity.ingestion_service.activity_crud")
    def test_raises_when_nothing_is_created(self, mock_crud):
        import modules.activities.activity.ingestion_service as ingestion_service

        mock_crud.create_activity = MagicMock(return_value=None)

        with pytest.raises(core_exceptions.ProcessingError) as exc:
            ingestion_service.store_parsed_activity(_parsed(), MagicMock())
        assert exc.value.status_code == 500

    @patch("modules.activities.activity.ingestion_service.activity_event_publishers")
    @patch("modules.activities.activity.ingestion_service.activities_contributor_registry")
    @patch("modules.activities.activity.ingestion_service.activity_crud")
    def test_persists_components_and_activity_without_committing(self, mock_crud, mock_registry, mock_pub):
        import modules.activities.activity.ingestion_service as ingestion_service

        created = MagicMock(id=7, user_id=3, is_hidden=False)
        mock_crud.create_activity = MagicMock(return_value=created)
        contributor = MagicMock(key="streams")
        mock_registry.get_activity_ingestion_contributor.return_value = contributor
        db = MagicMock()

        component_data = [MagicMock(stream_type=1, stream_waypoints=[{"hr": 1}])]
        parsed = _parsed(components={"streams": component_data})
        ingestion_service.store_parsed_activity(parsed, db)

        # Activity, components and the event are only staged; the caller's single
        # commit makes them durable together.
        assert "commit" not in mock_crud.create_activity.call_args.kwargs
        assert "commit" not in contributor.persist.call_args.kwargs
        db.commit.assert_not_called()
        assert "commit" not in mock_pub.publish_activity_created.call_args.kwargs

    @patch("modules.activities.activity.ingestion_service.activity_event_publishers")
    @patch("modules.activities.activity.ingestion_service.activities_contributor_registry")
    @patch("modules.activities.activity.ingestion_service.activity_crud")
    def test_database_error_from_a_component_propagates_untranslated(self, mock_crud, mock_registry, mock_pub):
        from sqlalchemy.exc import SQLAlchemyError

        import modules.activities.activity.ingestion_service as ingestion_service

        mock_crud.create_activity = MagicMock(return_value=MagicMock(id=5, user_id=2, is_hidden=False))
        contributor = MagicMock(key="streams")
        contributor.persist.side_effect = SQLAlchemyError("boom")
        mock_registry.get_activity_ingestion_contributor.return_value = contributor
        db = MagicMock()

        parsed = _parsed(components={"streams": [MagicMock()]})

        # Not translated here: the transaction owner rolls back and the app's
        # database error handler renders the response.
        with pytest.raises(SQLAlchemyError):
            ingestion_service.store_parsed_activity(parsed, db)
        # No event is published for a store that never committed.
        mock_pub.publish_activity_created.assert_not_called()

    @patch("modules.activities.activity.ingestion_service.activity_crud")
    def test_unknown_component_fails_closed_before_activity_creation(self, mock_crud):
        import modules.activities.activity.ingestion_service as ingestion_service

        db = MagicMock()

        with pytest.raises(core_exceptions.ProcessingError) as raised:
            ingestion_service.store_parsed_activity(_parsed(components={"unregistered": [{}]}), db)

        # The component key is internal; it is logged, not returned to the client.
        assert "unregistered" not in raised.value.detail

        mock_crud.create_activity.assert_not_called()
        db.rollback.assert_called_once()

    @patch("modules.activities.activity.ingestion_service.activity_crud")
    def test_unknown_component_fails_before_dedup_noop(self, mock_crud):
        import modules.activities.activity.contracts as schema
        import modules.activities.activity.ingestion_service as ingestion_service

        db = MagicMock()
        parsed = _parsed(
            components={"unregistered": [{}]},
            source=schema.ImportSource(kind="strava", dedup_key="strava:123"),
        )

        with pytest.raises(core_exceptions.ProcessingError) as raised:
            ingestion_service.store_parsed_activity(parsed, db)

        assert "unregistered" not in raised.value.detail

        mock_crud.get_activity_by_dedup_key.assert_not_called()
        mock_crud.create_activity.assert_not_called()
        db.rollback.assert_called_once()

    @patch("modules.activities.activity.ingestion_service.activity_event_publishers")
    @patch("modules.activities.activity.ingestion_service.activities_contributor_registry")
    @patch("modules.activities.activity.ingestion_service.activity_crud")
    def test_noop_when_dedup_key_already_ingested(self, mock_crud, mock_registry, mock_pub):
        import modules.activities.activity.contracts as schema
        import modules.activities.activity.ingestion_service as ingestion_service

        existing = MagicMock(id=42, user_id=3)
        mock_crud.get_activity_by_dedup_key = MagicMock(return_value=existing)
        mock_crud.create_activity = MagicMock()
        db = MagicMock()

        parsed = _parsed(
            components={"streams": [MagicMock()]},
            source=schema.ImportSource(kind="strava", dedup_key="strava:123"),
        )

        result = ingestion_service.store_parsed_activity(parsed, db)

        # Re-import of an already-ingested dedup_key is a true no-op: the existing
        # activity is returned and nothing is created, staged, or published.
        assert result is existing
        mock_crud.get_activity_by_dedup_key.assert_called_once_with("strava:123", 3, db)
        mock_crud.create_activity.assert_not_called()
        mock_registry.get_activity_ingestion_contributor.assert_called_once_with("streams")
        mock_registry.get_activity_ingestion_contributor.return_value.persist.assert_not_called()
        mock_pub.publish_activity_created.assert_not_called()

    @patch("modules.activities.activity.ingestion_service.activity_event_publishers")
    @patch("modules.activities.activity.ingestion_service.activity_crud")
    def test_losing_the_insert_race_returns_the_winner(self, mock_crud, mock_pub):
        """The pre-insert dedup check is read-then-write, so concurrent imports race.

        The unique index on ``(user_id, dedup_key)`` is what actually guarantees
        idempotency. Losing the race means the other worker stored the activity —
        exactly the outcome the caller wanted — so it must be a no-op, not a 500.
        """
        import sqlalchemy.exc

        import modules.activities.activity.contracts as schema
        import modules.activities.activity.ingestion_service as ingestion_service

        winner = MagicMock(id=42, user_id=3)
        # Not found before the insert, found after the conflict — the race.
        mock_crud.get_activity_by_dedup_key = MagicMock(side_effect=[None, winner])
        mock_crud.create_activity = MagicMock(
            side_effect=sqlalchemy.exc.IntegrityError("INSERT", {}, Exception("duplicate key"))
        )
        db = MagicMock()

        parsed = _parsed(source=schema.ImportSource(kind="strava", dedup_key="strava:123"))

        result = ingestion_service.store_parsed_activity(parsed, db)

        assert result is winner
        db.rollback.assert_called_once()
        mock_pub.publish_activity_created.assert_not_called()

    @patch("modules.activities.activity.ingestion_service.activity_event_publishers")
    @patch("modules.activities.activity.ingestion_service.activity_crud")
    def test_an_unrelated_integrity_error_still_fails(self, mock_crud, mock_pub):
        """A constraint violation that is not the dedup race must not be swallowed."""
        import sqlalchemy.exc

        import modules.activities.activity.contracts as schema
        import modules.activities.activity.ingestion_service as ingestion_service

        # Nothing found on the retry -> this was not a dedup conflict.
        mock_crud.get_activity_by_dedup_key = MagicMock(side_effect=[None, None])
        mock_crud.create_activity = MagicMock(
            side_effect=sqlalchemy.exc.IntegrityError("INSERT", {}, Exception("fk violation"))
        )
        db = MagicMock()

        parsed = _parsed(source=schema.ImportSource(kind="strava", dedup_key="strava:123"))

        with pytest.raises(core_exceptions.ProcessingError) as exc:
            ingestion_service.store_parsed_activity(parsed, db)

        assert exc.value.status_code == 500
        db.rollback.assert_called_once()

    @patch("modules.activities.activity.ingestion_service.activity_event_publishers")
    @patch("modules.activities.activity.ingestion_service.activity_crud")
    def test_integrity_error_without_a_dedup_key_still_fails(self, mock_crud, mock_pub):
        """With no dedup key there is no race to recover from."""
        import sqlalchemy.exc

        import modules.activities.activity.ingestion_service as ingestion_service

        mock_crud.get_activity_by_dedup_key = MagicMock(return_value=None)
        mock_crud.create_activity = MagicMock(
            side_effect=sqlalchemy.exc.IntegrityError("INSERT", {}, Exception("boom"))
        )
        activity = MagicMock(strava_activity_id=None, garminconnect_activity_id=None, user_id=3)
        db = MagicMock()

        with pytest.raises(core_exceptions.ProcessingError) as exc:
            ingestion_service.store_parsed_activity(_parsed(activity=activity), db)

        assert exc.value.status_code == 500
        db.rollback.assert_called_once()

    @patch("modules.activities.activity.ingestion_service.activity_event_publishers")
    @patch("modules.activities.activity.ingestion_service.activity_crud")
    def test_derives_and_passes_strava_dedup_key(self, mock_crud, mock_pub):
        import modules.activities.activity.contracts as schema
        import modules.activities.activity.ingestion_service as ingestion_service

        mock_crud.get_activity_by_dedup_key = MagicMock(return_value=None)
        mock_crud.create_activity = MagicMock(return_value=MagicMock(id=7, user_id=3, is_hidden=False))

        activity = MagicMock(strava_activity_id=123, garminconnect_activity_id=None, user_id=3)
        parsed = _parsed(activity=activity, source=schema.ImportSource(kind="upload"))

        ingestion_service.store_parsed_activity(parsed, MagicMock())

        # The key is derived from the activity's Strava id (no explicit source key)
        # and forwarded to create_activity for persistence on the new row.
        mock_crud.get_activity_by_dedup_key.assert_called_once()
        assert mock_crud.get_activity_by_dedup_key.call_args.args[0] == "strava:123"
        assert mock_crud.create_activity.call_args.kwargs["dedup_key"] == "strava:123"

    @patch("modules.activities.activity.ingestion_service.activity_event_publishers")
    @patch("modules.activities.activity.ingestion_service.activity_crud")
    def test_derives_garmin_dedup_key_when_no_strava(self, mock_crud, mock_pub):
        import modules.activities.activity.contracts as schema
        import modules.activities.activity.ingestion_service as ingestion_service

        mock_crud.get_activity_by_dedup_key = MagicMock(return_value=None)
        mock_crud.create_activity = MagicMock(return_value=MagicMock(id=8, user_id=3, is_hidden=False))

        activity = MagicMock(strava_activity_id=None, garminconnect_activity_id=456, user_id=3)
        parsed = _parsed(activity=activity, source=schema.ImportSource(kind="garmin"))

        ingestion_service.store_parsed_activity(parsed, MagicMock())

        assert mock_crud.create_activity.call_args.kwargs["dedup_key"] == "garmin:456"

    @patch("modules.activities.activity.ingestion_service.activity_event_publishers")
    @patch("modules.activities.activity.ingestion_service.activity_crud")
    def test_noop_on_existing_content_hash(self, mock_crud, mock_pub):
        from datetime import UTC, datetime

        import modules.activities.activity.contracts as schema
        import modules.activities.activity.ingestion_service as ingestion_service

        existing = MagicMock(id=99, user_id=3)
        mock_crud.get_activity_by_dedup_key = MagicMock(return_value=existing)
        mock_crud.create_activity = MagicMock()

        activity = MagicMock(
            strava_activity_id=None,
            garminconnect_activity_id=None,
            user_id=3,
            start_time=datetime(2024, 1, 1, tzinfo=UTC),
        )
        parsed = _parsed(activity=activity, source=schema.ImportSource(kind="upload", content_hash="abc"))

        result = ingestion_service.store_parsed_activity(parsed, MagicMock())

        # A file-content dedup key (file:{hash}:{start}) makes re-import of the
        # same file a true no-op — the existing activity is returned, nothing is
        # created or published.
        assert result is existing
        epoch = int(datetime(2024, 1, 1, tzinfo=UTC).timestamp())
        args = mock_crud.get_activity_by_dedup_key.call_args.args
        assert args[0] == f"file:abc:{epoch}"
        assert args[1] == 3
        mock_crud.create_activity.assert_not_called()
        mock_pub.publish_activity_created.assert_not_called()


class TestSameTrack:
    def test_a_date_shift_does_not_change_the_track_fingerprint(self):
        import modules.activities.activity.ingestion_service as ingestion_service

        original = [
            {"time": "2026-11-24T16:47:00", "lat": 47.0, "lon": 19.0},
            {"time": "2026-11-24T16:47:05", "lat": 47.001, "lon": 19.001},
        ]
        shifted = [
            {"time": "2026-11-23T16:47:00", "lat": 47.0, "lon": 19.0},
            {"time": "2026-11-23T16:47:05", "lat": 47.001, "lon": 19.001},
        ]
        assert ingestion_service.track_fingerprint(original) == ingestion_service.track_fingerprint(shifted)

    @patch("modules.activities.activity.ingestion_service.activity_streams_integration")
    @patch("modules.activities.activity.ingestion_service.activity_event_publishers")
    @patch("modules.activities.activity.ingestion_service.activities_contributor_registry")
    @patch("modules.activities.activity.ingestion_service.activity_crud")
    def test_the_same_track_on_another_day_is_stored_hidden(
        self, mock_crud, mock_registry, mock_pub, mock_streams
    ):
        import modules.activities.activity.contracts as schema
        import modules.activities.activity.ingestion_service as ingestion_service

        points = [{"lat": 47.0, "lon": 19.0}, {"lat": 47.001, "lon": 19.001}]
        activity = schema.ActivityCore(
            user_id=3,
            name="Walk",
            distance=3740,
            activity_type=11,
            start_time="2026-11-23T16:47:00Z",
            end_time="2026-11-23T17:55:37Z",
            total_elapsed_time=4117,
            total_timer_time=3523,
        )
        hidden = activity.model_copy(update={"is_hidden": True})
        created = MagicMock(id=8, user_id=3, is_hidden=True)
        mock_crud.list_user_activity_ids.return_value = [4]
        mock_crud.list_user_activities_starting_near.return_value = []
        mock_crud.create_activity.return_value = created
        mock_registry.get_activity_ingestion_contributor.return_value = MagicMock(key="streams")
        mock_streams.get_gps_waypoints_for_activities.return_value = {4: points}
        stream = MagicMock(stream_type=7, stream_waypoints=points)

        ingestion_service.store_parsed_activity(
            schema.ParsedActivity(
                activity=activity,
                components={"streams": [stream]},
                source=schema.ImportSource(kind="upload"),
            ),
            MagicMock(),
        )

        stored = mock_crud.create_activity.call_args.args[0]
        assert stored.is_hidden is True
        assert stored == hidden
        assert mock_pub.publish_activity_created.call_args.kwargs["duplicate_start_time"] is True


class TestRecordedActivityMatches:
    def _activity(self, **overrides):
        import modules.activities.activity.contracts as schema

        data = {
            "user_id": 1,
            "name": "Walk",
            "distance": 0,
            "activity_type": 11,
            "start_time": "2026-11-18T19:01:00Z",
            "end_time": "2026-11-18T19:01:27Z",
            "total_elapsed_time": 27.0,
            "total_timer_time": 6.0,
        }
        data.update(overrides)
        return schema.ActivityCore(**data)

    def test_the_same_outing_matches(self):
        import modules.activities.activity.ingestion_service as ingestion_service

        assert ingestion_service.recorded_activity_matches(self._activity(), self._activity(name="Other file"))

    def test_a_start_inside_the_window_matches(self):
        import modules.activities.activity.ingestion_service as ingestion_service

        shifted = self._activity(start_time="2026-11-18T19:01:45Z", end_time="2026-11-18T19:02:12Z")
        assert ingestion_service.recorded_activity_matches(self._activity(), shifted)

    def test_a_start_on_the_60_second_boundary_matches(self):
        import modules.activities.activity.ingestion_service as ingestion_service

        shifted = self._activity(start_time="2026-11-18T19:02:00Z", end_time="2026-11-18T19:02:27Z")
        assert ingestion_service.recorded_activity_matches(self._activity(), shifted)

    def test_the_same_instant_in_another_offset_matches(self):
        import modules.activities.activity.ingestion_service as ingestion_service

        shifted = self._activity(start_time="2026-11-18T20:01:00+01:00", end_time="2026-11-18T20:01:27+01:00")
        assert ingestion_service.recorded_activity_matches(self._activity(), shifted)

    def test_a_start_outside_the_window_does_not_match(self):
        import modules.activities.activity.ingestion_service as ingestion_service

        shifted = self._activity(start_time="2026-11-18T19:02:01Z", end_time="2026-11-18T19:02:28Z")
        assert not ingestion_service.recorded_activity_matches(self._activity(), shifted)

    def test_duration_on_the_30_second_boundary_matches(self):
        import modules.activities.activity.ingestion_service as ingestion_service

        longer = self._activity(total_elapsed_time=57.0, end_time="2026-11-18T19:01:57Z")
        assert ingestion_service.recorded_activity_matches(self._activity(), longer)

    def test_duration_past_the_30_second_boundary_does_not_match(self):
        import modules.activities.activity.ingestion_service as ingestion_service

        longer = self._activity(total_elapsed_time=57.1, end_time="2026-11-18T19:01:57Z")
        assert not ingestion_service.recorded_activity_matches(self._activity(), longer)

    def test_duration_on_the_ten_percent_boundary_matches(self):
        import modules.activities.activity.ingestion_service as ingestion_service

        original = self._activity(total_elapsed_time=3600.0, distance=10000, end_time="2026-11-18T20:01:00Z")
        boundary = self._activity(total_elapsed_time=4000.0, distance=10000, end_time="2026-11-18T20:07:40Z")
        assert ingestion_service.recorded_activity_matches(original, boundary)

    def test_distance_on_the_100_metre_boundary_matches(self):
        import modules.activities.activity.ingestion_service as ingestion_service

        assert ingestion_service.recorded_activity_matches(self._activity(distance=0), self._activity(distance=100))

    def test_distance_past_the_100_metre_boundary_does_not_match(self):
        import modules.activities.activity.ingestion_service as ingestion_service

        assert not ingestion_service.recorded_activity_matches(self._activity(distance=0), self._activity(distance=101))

    def test_distance_on_the_five_percent_boundary_matches(self):
        import modules.activities.activity.ingestion_service as ingestion_service

        original = self._activity(distance=3800, total_elapsed_time=3600.0)
        boundary = self._activity(distance=4000, total_elapsed_time=3600.0)
        assert ingestion_service.recorded_activity_matches(original, boundary)

    def test_a_missing_sport_does_not_match(self):
        from types import SimpleNamespace

        import modules.activities.activity.ingestion_service as ingestion_service

        stored = self._activity()
        incoming = SimpleNamespace(
            activity_type=None,
            start_time=stored.start_time,
            total_elapsed_time=stored.total_elapsed_time,
            total_timer_time=stored.total_timer_time,
            distance=stored.distance,
        )
        assert not ingestion_service.recorded_activity_matches(incoming, stored)

    def test_a_missing_distance_does_not_match(self):
        from types import SimpleNamespace

        import modules.activities.activity.ingestion_service as ingestion_service

        stored = self._activity()
        incoming = SimpleNamespace(
            activity_type=stored.activity_type,
            start_time=stored.start_time,
            total_elapsed_time=stored.total_elapsed_time,
            total_timer_time=stored.total_timer_time,
            distance=None,
        )
        assert not ingestion_service.recorded_activity_matches(incoming, stored)

    def test_an_invalid_duration_does_not_match(self):
        from types import SimpleNamespace

        import modules.activities.activity.ingestion_service as ingestion_service

        stored = self._activity()
        incoming = SimpleNamespace(
            activity_type=stored.activity_type,
            start_time=stored.start_time,
            total_elapsed_time=float("nan"),
            total_timer_time=None,
            distance=stored.distance,
        )
        assert not ingestion_service.recorded_activity_matches(incoming, stored)

    def test_a_different_sport_does_not_match(self):
        import modules.activities.activity.ingestion_service as ingestion_service

        assert not ingestion_service.recorded_activity_matches(self._activity(), self._activity(activity_type=1))

    def test_a_different_duration_does_not_match(self):
        import modules.activities.activity.ingestion_service as ingestion_service

        longer = self._activity(total_elapsed_time=80.0, end_time="2026-11-18T19:02:20Z")
        assert not ingestion_service.recorded_activity_matches(self._activity(), longer)

    def test_a_long_activity_matches_within_ten_percent(self):
        import modules.activities.activity.ingestion_service as ingestion_service

        close = self._activity(total_elapsed_time=3900.0, distance=10000, end_time="2026-11-18T20:06:00Z")
        original = self._activity(total_elapsed_time=3600.0, distance=10000, end_time="2026-11-18T20:01:00Z")
        assert ingestion_service.recorded_activity_matches(original, close)

    def test_a_long_activity_outside_ten_percent_does_not_match(self):
        import modules.activities.activity.ingestion_service as ingestion_service

        far = self._activity(total_elapsed_time=4200.0, distance=10000, end_time="2026-11-18T20:11:00Z")
        original = self._activity(total_elapsed_time=3600.0, distance=10000, end_time="2026-11-18T20:01:00Z")
        assert not ingestion_service.recorded_activity_matches(original, far)

    def test_distance_within_five_percent_matches(self):
        import modules.activities.activity.ingestion_service as ingestion_service

        original = self._activity(distance=10000, total_elapsed_time=3600.0)
        close = self._activity(distance=10400, total_elapsed_time=3600.0)
        assert ingestion_service.recorded_activity_matches(original, close)

    def test_distance_outside_both_bands_does_not_match(self):
        import modules.activities.activity.ingestion_service as ingestion_service

        original = self._activity(distance=10000, total_elapsed_time=3600.0)
        far = self._activity(distance=10600, total_elapsed_time=3600.0)
        assert not ingestion_service.recorded_activity_matches(original, far)

    def test_timer_time_is_used_when_elapsed_time_is_missing(self):
        import modules.activities.activity.ingestion_service as ingestion_service

        left = self._activity(total_elapsed_time=None, total_timer_time=27.0)
        right = self._activity(total_elapsed_time=None, total_timer_time=27.0)
        assert ingestion_service.recorded_activity_matches(left, right)

    def test_a_missing_duration_does_not_match(self):
        import modules.activities.activity.ingestion_service as ingestion_service

        left = self._activity(total_elapsed_time=None, total_timer_time=None)
        assert not ingestion_service.recorded_activity_matches(left, self._activity())


class TestCrossSourceDuplicate:
    def _parsed(self):
        import modules.activities.activity.contracts as schema

        activity = schema.ActivityCore(
            user_id=3,
            name="Walk",
            distance=0,
            activity_type=11,
            start_time="2026-11-18T19:01:00Z",
            end_time="2026-11-18T19:01:27Z",
            total_elapsed_time=27.0,
            total_timer_time=6.0,
        )
        return schema.ParsedActivity(activity=activity, source=schema.ImportSource(kind="upload"))

    @patch("modules.activities.activity.ingestion_service.activity_event_publishers")
    @patch("modules.activities.activity.ingestion_service.activity_crud")
    def test_a_matching_recording_is_not_stored(self, mock_crud, mock_pub):
        import modules.activities.activity.ingestion_service as ingestion_service

        parsed = self._parsed()
        existing = MagicMock(
            id=5,
            activity_type=parsed.activity.activity_type,
            start_time=parsed.activity.start_time,
            distance=parsed.activity.distance,
            total_elapsed_time=parsed.activity.total_elapsed_time,
            total_timer_time=parsed.activity.total_timer_time,
        )
        mock_crud.list_user_activities_starting_near.return_value = [existing]
        mock_crud.create_activity = MagicMock()

        result = ingestion_service.store_parsed_activity(parsed, MagicMock())

        assert result is existing
        mock_crud.create_activity.assert_not_called()
        mock_pub.publish_activity_created.assert_not_called()

    @patch("modules.activities.activity.ingestion_service.activity_event_publishers")
    @patch("modules.activities.activity.ingestion_service.activity_crud")
    def test_a_different_sport_is_stored(self, mock_crud, mock_pub):
        import modules.activities.activity.ingestion_service as ingestion_service

        existing = self._parsed().activity.model_copy(update={"activity_type": 1})
        mock_crud.list_user_activities_starting_near.return_value = [existing]
        created = MagicMock(id=8, user_id=3, is_hidden=False)
        mock_crud.create_activity = MagicMock(return_value=created)

        result = ingestion_service.store_parsed_activity(self._parsed(), MagicMock())

        assert result is created
        mock_pub.publish_activity_created.assert_called_once()


class TestProfileRestore:
    def _activity(self, **updates):
        import modules.activities.activity.contracts as schema

        fields = {
            "user_id": 3,
            "name": "Walk",
            "distance": 4000,
            "activity_type": 11,
            "start_time": "2026-11-18T19:01:00Z",
            "end_time": "2026-11-18T19:28:00Z",
            "total_elapsed_time": 1620.0,
            "total_timer_time": 1600.0,
        }
        fields.update(updates)
        return schema.ActivityCore(**fields)

    @patch("modules.activities.activity.ingestion_service.activity_event_publishers")
    @patch("modules.activities.activity.ingestion_service.activity_crud")
    def test_an_archived_key_that_is_already_stored_inserts_nothing(self, mock_crud, mock_pub):
        import modules.activities.activity.ingestion_service as ingestion_service

        existing = MagicMock(id=9)
        mock_crud.get_activity_by_dedup_key.return_value = existing
        db = MagicMock()

        result = ingestion_service.restore_activity(
            self._activity(strava_activity_id=5),
            db,
            original_activity_id=4,
            archived_dedup_key="file:abc:1",
        )

        assert result.created is False
        assert result.activity is existing
        mock_crud.get_activity_by_dedup_key.assert_called_once_with("file:abc:1", 3, db)
        mock_crud.create_activity.assert_not_called()
        mock_pub.publish_activity_created.assert_not_called()

    @patch("modules.activities.activity.ingestion_service.activity_event_publishers")
    @patch("modules.activities.activity.ingestion_service.activity_crud")
    def test_a_new_archive_activity_is_stored_under_its_archive_id(self, mock_crud, mock_pub):
        import modules.activities.activity.ingestion_service as ingestion_service

        created = MagicMock(id=8, user_id=3)
        mock_crud.get_activity_by_dedup_key.return_value = None
        mock_crud.create_activity.return_value = created

        result = ingestion_service.restore_activity(self._activity(), MagicMock(), original_activity_id=4)

        assert result.created is True
        assert result.activity is created
        assert mock_crud.create_activity.call_args.kwargs["dedup_key"] == "profile:4"
        mock_pub.publish_activity_created.assert_not_called()

    @patch("modules.activities.activity.ingestion_service.activity_event_publishers")
    @patch("modules.activities.activity.ingestion_service.activity_crud")
    def test_a_strava_id_is_the_key_when_the_archive_has_none(self, mock_crud, mock_pub):
        import modules.activities.activity.ingestion_service as ingestion_service

        mock_crud.get_activity_by_dedup_key.return_value = None
        mock_crud.create_activity.return_value = MagicMock(id=8, user_id=3)
        db = MagicMock()

        ingestion_service.restore_activity(self._activity(strava_activity_id=5), db, original_activity_id=4)

        mock_crud.get_activity_by_dedup_key.assert_called_once_with("strava:5", 3, db)
        assert mock_crud.create_activity.call_args.kwargs["dedup_key"] == "strava:5"
        mock_pub.publish_activity_created.assert_not_called()

    @patch("modules.activities.activity.ingestion_service.activity_event_publishers")
    @patch("modules.activities.activity.ingestion_service.activity_crud")
    def test_losing_the_insert_race_returns_the_stored_row(self, mock_crud, mock_pub):
        import sqlalchemy.exc

        import modules.activities.activity.ingestion_service as ingestion_service

        winner = MagicMock(id=42)
        mock_crud.get_activity_by_dedup_key.side_effect = [None, winner]
        mock_crud.create_activity.side_effect = sqlalchemy.exc.IntegrityError("INSERT", {}, Exception("duplicate key"))
        db = MagicMock()

        result = ingestion_service.restore_activity(self._activity(), db, original_activity_id=4)

        assert result.created is False
        assert result.activity is winner
        db.rollback.assert_called_once()
        mock_pub.publish_activity_created.assert_not_called()


class TestDeriveDedupKey:
    def test_prefers_strava_over_garmin(self):
        import modules.activities.activity.ingestion_service as ingestion_service

        activity = MagicMock(strava_activity_id=1, garminconnect_activity_id=2)
        assert ingestion_service._derive_dedup_key(activity, None) == "strava:1"

    def test_falls_back_to_garmin(self):
        import modules.activities.activity.ingestion_service as ingestion_service

        activity = MagicMock(strava_activity_id=None, garminconnect_activity_id=2)
        assert ingestion_service._derive_dedup_key(activity, None) == "garmin:2"

    def test_garmin_key_is_salted_with_start_time(self):
        """One multi-activity Garmin .fit yields several activities sharing an id.

        Without the salt every activity after the first collided with the first
        one's key and was silently discarded as already-ingested.
        """
        from datetime import UTC, datetime

        import modules.activities.activity.ingestion_service as ingestion_service

        first = MagicMock(
            strava_activity_id=None,
            garminconnect_activity_id=999,
            start_time=datetime(2024, 1, 1, 10, tzinfo=UTC),
        )
        second = MagicMock(
            strava_activity_id=None,
            garminconnect_activity_id=999,
            start_time=datetime(2024, 1, 1, 12, tzinfo=UTC),
        )

        k1 = ingestion_service._derive_dedup_key(first, None)
        k2 = ingestion_service._derive_dedup_key(second, None)
        assert k1 != k2
        assert k1.startswith("garmin:999:")
        assert k2.startswith("garmin:999:")

    def test_garmin_key_is_stable_for_the_same_activity(self):
        from datetime import UTC, datetime

        import modules.activities.activity.ingestion_service as ingestion_service

        def _activity():
            return MagicMock(
                strava_activity_id=None,
                garminconnect_activity_id=999,
                start_time=datetime(2024, 1, 1, 10, tzinfo=UTC),
            )

        assert ingestion_service._derive_dedup_key(_activity(), None) == ingestion_service._derive_dedup_key(
            _activity(), None
        )

    def test_none_for_plain_upload_without_hash(self):
        import modules.activities.activity.contracts as schema
        import modules.activities.activity.ingestion_service as ingestion_service

        activity = MagicMock(strava_activity_id=None, garminconnect_activity_id=None)
        assert ingestion_service._derive_dedup_key(activity, schema.ImportSource(kind="upload")) is None

    def test_content_hash_key_when_no_provider_id(self):
        from datetime import UTC, datetime

        import modules.activities.activity.contracts as schema
        import modules.activities.activity.ingestion_service as ingestion_service

        activity = MagicMock(
            strava_activity_id=None,
            garminconnect_activity_id=None,
            start_time=datetime(2024, 1, 1, tzinfo=UTC),
        )
        source = schema.ImportSource(kind="upload", content_hash="abc123")
        epoch = int(datetime(2024, 1, 1, tzinfo=UTC).timestamp())
        assert ingestion_service._derive_dedup_key(activity, source) == f"file:abc123:{epoch}"

    def test_provider_id_wins_over_content_hash(self):
        import modules.activities.activity.contracts as schema
        import modules.activities.activity.ingestion_service as ingestion_service

        activity = MagicMock(strava_activity_id=9, garminconnect_activity_id=None)
        source = schema.ImportSource(kind="upload", content_hash="abc123")
        assert ingestion_service._derive_dedup_key(activity, source) == "strava:9"

    def test_multi_activity_distinct_start_times_yield_distinct_keys(self):
        from datetime import UTC, datetime

        import modules.activities.activity.contracts as schema
        import modules.activities.activity.ingestion_service as ingestion_service

        # Two activities parsed from the SAME multi-activity file share the file
        # hash but differ by start time, so the start-time salt keeps their keys
        # distinct (they must not dedup against each other).
        source = schema.ImportSource(kind="upload", content_hash="deadbeef")
        a1 = MagicMock(
            strava_activity_id=None, garminconnect_activity_id=None, start_time=datetime(2024, 1, 1, 10, tzinfo=UTC)
        )
        a2 = MagicMock(
            strava_activity_id=None, garminconnect_activity_id=None, start_time=datetime(2024, 1, 1, 12, tzinfo=UTC)
        )
        k1 = ingestion_service._derive_dedup_key(a1, source)
        k2 = ingestion_service._derive_dedup_key(a2, source)
        assert k1 != k2
        assert k1.startswith("file:deadbeef:")
        assert k2.startswith("file:deadbeef:")
