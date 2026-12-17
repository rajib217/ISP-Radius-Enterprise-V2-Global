"""Tests for timezone-aware accounting report scheduling."""
from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

import pytest

from isp_radius.billing.report_schedules import (
    next_occurrence,
    report_period,
    validate_schedule,
)


def test_daily_schedule_uses_local_wall_clock_and_next_day_after_cutoff():
    after = datetime(2026, 12, 17, 4, 0, tzinfo=UTC)
    due = next_occurrence(
        after=after, frequency="daily", timezone="Asia/Dhaka", send_time=time(10, 30),
    )
    assert due == datetime(2026, 12, 17, 4, 30, tzinfo=UTC)
    next_due = next_occurrence(
        after=due, frequency="daily", timezone="Asia/Dhaka", send_time=time(10, 30),
    )
    assert next_due == datetime(2026, 12, 18, 4, 30, tzinfo=UTC)


def test_weekly_schedule_advances_to_requested_local_weekday():
    after = datetime(2026, 12, 17, 4, 0, tzinfo=UTC)
    due = next_occurrence(
        after=after, frequency="weekly", timezone="Asia/Dhaka",
        send_time=time(9, 0), weekday=0,
    )
    assert due.astimezone(ZoneInfo("Asia/Dhaka")) == datetime(
        2026, 12, 21, 9, 0, tzinfo=ZoneInfo("Asia/Dhaka"),
    )


def test_monthly_schedule_handles_year_rollover():
    after = datetime(2026, 12, 31, 18, 0, tzinfo=UTC)
    due = next_occurrence(
        after=after, frequency="monthly", timezone="Asia/Dhaka",
        send_time=time(9, 0), month_day=5,
    )
    assert due.astimezone(ZoneInfo("Asia/Dhaka")).date() == date(2027, 1, 5)


@pytest.mark.parametrize(
    ("frequency", "weekday", "month_day"),
    [
        ("daily", 1, None),
        ("weekly", None, None),
        ("weekly", 7, None),
        ("monthly", None, None),
        ("monthly", None, 29),
    ],
)
def test_schedule_rejects_inconsistent_calendar_fields(frequency, weekday, month_day):
    with pytest.raises(ValueError):
        validate_schedule(
            frequency=frequency, timezone="Asia/Dhaka", send_time=time(9, 0),
            weekday=weekday, month_day=month_day,
        )


def test_invalid_timezone_is_rejected():
    with pytest.raises(ValueError, match="IANA timezone"):
        validate_schedule(
            frequency="daily", timezone="Mars/Olympus", send_time=time(9, 0),
        )


def test_previous_daily_weekly_and_monthly_reporting_periods():
    scheduled = datetime(2026, 12, 17, 4, 30, tzinfo=UTC)
    assert report_period(
        frequency="daily", scheduled_for=scheduled, timezone="Asia/Dhaka",
    ) == (date(2026, 12, 16), date(2026, 12, 16))
    assert report_period(
        frequency="weekly", scheduled_for=scheduled, timezone="Asia/Dhaka",
    ) == (date(2026, 12, 7), date(2026, 12, 13))
    assert report_period(
        frequency="monthly", scheduled_for=scheduled, timezone="Asia/Dhaka",
    ) == (date(2026, 11, 1), date(2026, 11, 30))
