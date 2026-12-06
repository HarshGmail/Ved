from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from ved_backend.briefing.schedule import CATCH_UP_WINDOW, due_briefing_day

KOLKATA = ZoneInfo("Asia/Kolkata")
NEW_YORK = ZoneInfo("America/New_York")
SEND_AT = time(7, 30)


def kolkata(day: int, hour: int, minute: int) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=KOLKATA)


def test_it_is_not_due_before_the_time():
    assert due_briefing_day(kolkata(6, 7, 29), SEND_AT, KOLKATA) is None


def test_it_is_due_at_the_time():
    assert (
        due_briefing_day(kolkata(6, 7, 30), SEND_AT, KOLKATA) == kolkata(6, 0, 0).date()
    )


def test_a_briefing_missed_by_less_than_two_hours_is_still_due():
    assert (
        due_briefing_day(kolkata(6, 9, 30), SEND_AT, KOLKATA) == kolkata(6, 0, 0).date()
    )


def test_a_briefing_missed_by_more_than_two_hours_is_skipped():
    assert due_briefing_day(kolkata(6, 9, 31), SEND_AT, KOLKATA) is None


def test_the_window_is_two_hours():
    assert timedelta(hours=2) == CATCH_UP_WINDOW


def test_the_same_instant_is_judged_in_the_configured_zone():
    instant = datetime(2026, 12, 6, 2, 0, tzinfo=UTC)

    assert due_briefing_day(instant, SEND_AT, KOLKATA) == kolkata(6, 0, 0).date()
    assert due_briefing_day(instant, SEND_AT, NEW_YORK) is None


def test_a_late_evening_time_stays_due_after_midnight():
    after_midnight = kolkata(7, 0, 15)

    assert (
        due_briefing_day(after_midnight, time(23, 30), KOLKATA)
        == kolkata(6, 0, 0).date()
    )


def test_daylight_saving_moves_the_utc_moment():
    winter_time = datetime(2026, 3, 7, 12, 45, tzinfo=UTC)
    summer_time = datetime(2026, 3, 8, 12, 15, tzinfo=UTC)
    too_early_in_summer = datetime(2026, 3, 8, 11, 15, tzinfo=UTC)

    assert due_briefing_day(winter_time, SEND_AT, NEW_YORK) is not None
    assert due_briefing_day(summer_time, SEND_AT, NEW_YORK) is not None
    assert due_briefing_day(too_early_in_summer, SEND_AT, NEW_YORK) is None
