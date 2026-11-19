"""Two PostgreSQL connections importing one outing for the same user.

The unique ``(user_id, dedup_key)`` index does not cover this case: the two
sources have different keys. ``store_parsed_activity`` takes a transaction
advisory lock before the similarity read, and the caller commits only after it
returns, so the second connection has to wait and then see the committed row.
"""

import threading
from datetime import UTC, datetime, timedelta

import jasil.testing as jasil_testing
from sqlalchemy import func, select

import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.models as activity_models
from tests._helpers.db import ensure_user

_USER_ID = 1
_PRIVACY_FLAGS = (
    "hide_start_time",
    "hide_location",
    "hide_map",
    "hide_hr",
    "hide_power",
    "hide_cadence",
    "hide_elevation",
    "hide_speed",
    "hide_pace",
    "hide_laps",
    "hide_workout_sets_steps",
    "hide_gear",
)


def _parsed(dedup_key: str) -> activity_contracts.ParsedActivity:
    start = datetime(2026, 7, 28, 19, 0, tzinfo=UTC)
    return activity_contracts.ParsedActivity(
        activity=activity_contracts.ActivityCore(
            user_id=_USER_ID,
            name="Esti Séta",
            distance=4000,
            activity_type=11,
            start_time=start,
            end_time=start + timedelta(minutes=27),
            total_elapsed_time=1620.0,
            total_timer_time=1600.0,
            **{flag: False for flag in _PRIVACY_FLAGS},
        ),
        components={},
        source=activity_contracts.ImportSource(kind="upload", dedup_key=dedup_key),
    )


def _committed_activities(factory) -> int:
    with factory() as db:
        return db.scalar(select(func.count()).select_from(activity_models.Activity)) or 0


def test_two_connections_importing_one_outing_store_a_single_row(pg_factory, tmp_path):
    """The second import blocks until the first transaction commits, then stores nothing."""
    jasil_testing.install_test_platform(tmp_path)
    ensure_user(pg_factory, _USER_ID)

    first_holding = threading.Event()
    release = threading.Event()
    second_done = threading.Event()
    stored_ids: list[int] = []
    errors: list[BaseException] = []

    def hold_the_import() -> None:
        try:
            with pg_factory() as db:
                stored = activity_integration.store_parsed_activity(_parsed("file:first"), db)
                stored_ids.append(stored.id)
                first_holding.set()
                assert release.wait(timeout=10)
                db.commit()
        except BaseException as err:
            errors.append(err)
            first_holding.set()

    def import_while_the_first_is_open() -> None:
        try:
            assert first_holding.wait(timeout=10)
            with pg_factory() as db:
                stored = activity_integration.store_parsed_activity(_parsed("file:second"), db)
                stored_ids.append(stored.id)
                db.commit()
        except BaseException as err:
            errors.append(err)
        finally:
            second_done.set()

    holder = threading.Thread(target=hold_the_import)
    follower = threading.Thread(target=import_while_the_first_is_open)
    holder.start()
    follower.start()
    try:
        assert first_holding.wait(timeout=10)
        assert not second_done.wait(timeout=1)
    finally:
        release.set()
    holder.join(timeout=10)
    follower.join(timeout=10)

    assert errors == []
    assert second_done.is_set()
    assert not holder.is_alive()
    assert not follower.is_alive()
    assert stored_ids[0] == stored_ids[1]
    assert _committed_activities(pg_factory) == 1
