"""Calendar-safe scheduling helpers for recurring accounting reports."""
from __future__ import annotations

from calendar import monthrange
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def validate_schedule(
    *, frequency: str, timezone: str, send_time: time,
    weekday: int | None = None, month_day: int | None = None,
) -> ZoneInfo:
    if frequency not in {"daily", "weekly", "monthly"}:
        raise ValueError("frequency must be daily, weekly or monthly")
    if not isinstance(send_time, time) or send_time.tzinfo is not None:
        raise ValueError("send_time must be a local wall-clock time")
    try:
        zone = ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError("timezone must be a valid IANA timezone") from None
    if frequency == "weekly":
        if weekday is None or not 0 <= weekday <= 6 or month_day is not None:
            raise ValueError("weekly schedules require weekday 0..6 only")
    elif frequency == "monthly":
        if month_day is None or not 1 <= month_day <= 28 or weekday is not None:
            raise ValueError("monthly schedules require month_day 1..28 only")
    elif weekday is not None or month_day is not None:
        raise ValueError("daily schedules do not accept weekday or month_day")
    return zone


def next_occurrence(
    *, after: datetime, frequency: str, timezone: str, send_time: time,
    weekday: int | None = None, month_day: int | None = None,
) -> datetime:
    """Return the first scheduled local wall-clock occurrence strictly after 'after'."""
    zone = validate_schedule(
        frequency=frequency, timezone=timezone, send_time=send_time,
        weekday=weekday, month_day=month_day,
    )
    if after.tzinfo is None or after.utcoffset() is None:
        raise ValueError("after must be timezone-aware")
    local_after = after.astimezone(zone)
    candidate_date = local_after.date()
    if frequency == "daily":
        candidate = datetime.combine(candidate_date, send_time, zone)
        if candidate <= local_after:
            candidate = datetime.combine(candidate_date + timedelta(days=1), send_time, zone)
        return candidate.astimezone(after.tzinfo)
    if frequency == "weekly":
        candidate_date += timedelta(days=(weekday - candidate_date.weekday()) % 7)
        candidate = datetime.combine(candidate_date, send_time, zone)
        if candidate <= local_after:
            candidate += timedelta(days=7)
        return candidate.astimezone(after.tzinfo)

    year, month = candidate_date.year, candidate_date.month
    for _ in range(3):
        day = min(int(month_day), monthrange(year, month)[1])
        candidate = datetime.combine(date(year, month, day), send_time, zone)
        if candidate > local_after:
            return candidate.astimezone(after.tzinfo)
        month += 1
        if month == 13:
            year, month = year + 1, 1
    raise RuntimeError("could not calculate next monthly occurrence")


def report_period(
    *, frequency: str, scheduled_for: datetime, timezone: str,
) -> tuple[date, date]:
    """Return the previous completed local calendar period for a scheduled run."""
    local_day = scheduled_for.astimezone(ZoneInfo(timezone)).date()
    if frequency == "daily":
        end = local_day - timedelta(days=1)
        return end, end
    if frequency == "weekly":
        current_week_start = local_day - timedelta(days=local_day.weekday())
        end = current_week_start - timedelta(days=1)
        return end - timedelta(days=6), end
    if frequency == "monthly":
        current_month_start = local_day.replace(day=1)
        end = current_month_start - timedelta(days=1)
        return end.replace(day=1), end
    raise ValueError("unsupported report frequency")
