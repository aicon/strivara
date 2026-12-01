"""Demo catalog window and the restart date rotation."""

from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

import demo_seed


def test_opening_week_imports_the_first_ten() -> None:
    assert demo_seed.visible_catalog_count(date(2026, 11, 23), 17) == 10


def test_second_week_imports_fourteen() -> None:
    assert demo_seed.visible_catalog_count(date(2026, 12, 1), 17) == 14


def test_third_week_imports_the_whole_catalog() -> None:
    assert demo_seed.visible_catalog_count(date(2026, 12, 7), 17) == 17


def test_newest_activity_stays_on_yesterdays_calendar_day() -> None:
    now = datetime(2026, 12, 1, 6, 26, tzinfo=UTC)
    zone = ZoneInfo("Europe/Vienna")

    start = demo_seed.demo_activity_start(now, index=13, total=14, zone="Europe/Vienna", clock=time(19, 0))
    local = start.astimezone(zone)

    assert local.date() == date(2026, 11, 30)
    assert local.hour == 19


def test_older_activities_start_eight_calendar_days_back() -> None:
    now = datetime(2026, 12, 1, 6, 26, tzinfo=UTC)

    start = demo_seed.demo_activity_start(now, index=0, total=14)

    assert start.astimezone(UTC).date() == date(2026, 11, 23)
