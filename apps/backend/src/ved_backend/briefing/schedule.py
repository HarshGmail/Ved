from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

CATCH_UP_WINDOW = timedelta(hours=2)
LOOKBACK_DAYS = (0, 1)


def due_briefing_day(
    now: datetime,
    send_at: time,
    zone: ZoneInfo,
    catch_up: timedelta = CATCH_UP_WINDOW,
) -> date | None:
    local_now = now.astimezone(zone)
    for days_back in LOOKBACK_DAYS:
        day = local_now.date() - timedelta(days=days_back)
        scheduled = datetime.combine(day, send_at, zone)
        elapsed = now.astimezone(UTC) - scheduled.astimezone(UTC)
        if timedelta(0) <= elapsed <= catch_up:
            return day
    return None
