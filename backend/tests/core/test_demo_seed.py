"""Demo catalog window and the restart date rotation."""

from datetime import UTC, date, datetime, timedelta

import demo_seed


def test_opening_week_imports_the_first_ten() -> None:
    assert demo_seed.visible_catalog_count(date(2026, 11, 23), 17) == 10


def test_second_week_imports_fourteen() -> None:
    assert demo_seed.visible_catalog_count(date(2026, 12, 1), 17) == 14


def test_third_week_imports_the_whole_catalog() -> None:
    assert demo_seed.visible_catalog_count(date(2026, 12, 7), 17) == 17


def test_newest_activity_lands_one_day_before_restart() -> None:
    now = datetime(2026, 12, 1, 6, 26, tzinfo=UTC)

    start = demo_seed.demo_activity_start(now, index=13, total=14)

    assert start == now - timedelta(days=1, hours=8)


def test_older_activities_stay_outside_the_last_week() -> None:
    now = datetime(2026, 12, 1, 6, 26, tzinfo=UTC)

    start = demo_seed.demo_activity_start(now, index=0, total=14)

    assert start <= now - timedelta(days=8)
