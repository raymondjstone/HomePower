"""Wall-clock times on the nights the clocks change (Europe/London)."""
from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo

from core.clock import local_at
from core.goals import Goal, next_deadline
from core.rates import RateTable

LON, UTC = ZoneInfo("Europe/London"), timezone.utc
SPRING = date(2026, 3, 29)          # 01:00 GMT -> 02:00 BST: 01:00-01:59 never happens


def test_a_time_the_clocks_skip_is_the_moment_of_the_jump():
    assert local_at(SPRING, time(1, 30), LON).astimezone(UTC) == datetime(2026, 3, 29, 1, 0, tzinfo=UTC)
    assert local_at(SPRING, time(1, 0), LON).astimezone(UTC) == datetime(2026, 3, 29, 1, 0, tzinfo=UTC)
    # times that happen are unchanged; an autumn time that happens twice is its first occurrence
    assert local_at(SPRING, time(2, 30), LON).astimezone(UTC) == datetime(2026, 3, 29, 1, 30, tzinfo=UTC)
    assert local_at(date(2026, 10, 25), time(1, 30), LON).astimezone(UTC) == datetime(2026, 10, 25, 0, 30, tzinfo=UTC)
    assert local_at(SPRING, time(1, 30), None) == datetime(2026, 3, 29, 1, 30)


def test_a_cheap_window_ending_in_the_skipped_hour_ends_at_the_jump():
    r = RateTable(peak=0.3, offpeak=0.07, offpeak_start=time(18, 0), offpeak_end=time(1, 30))
    end = r.cheap_window_end(datetime(2026, 3, 28, 22, 0, tzinfo=LON))
    assert end.astimezone(UTC) == datetime(2026, 3, 29, 1, 0, tzinfo=UTC)          # 02:00 BST, not 02:30


def test_a_goal_due_in_the_skipped_hour_is_due_at_the_jump():
    g = Goal("g", frozenset(), 90, time(1, 30))
    assert next_deadline(g, datetime(2026, 3, 28, 22, 0, tzinfo=LON)).astimezone(UTC) == datetime(2026, 3, 29, 1, 0, tzinfo=UTC)



def test_later_is_real_time_in_the_same_zone():
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    from core.clock import later

    L = ZoneInfo("Europe/London")
    t = datetime(2027, 3, 28, 0, 30, tzinfo=L)                         # 30 minutes before the clocks go forward
    assert later(t, timedelta(hours=1)) == datetime(2027, 3, 28, 2, 30, tzinfo=L) and later(t, timedelta(hours=1)).tzinfo is L
    assert t + timedelta(hours=1) != later(t, timedelta(hours=1)), "the wall clock would say 01:30, a time that does not happen"
    assert later(datetime(2027, 3, 28, 0, 30), timedelta(hours=1)) == datetime(2027, 3, 28, 1, 30), "no zone: plain addition"


def test_a_daily_time_the_clocks_skip_is_due_at_the_jump():
    from datetime import datetime, time
    from zoneinfo import ZoneInfo
    from core.clock import since

    L = ZoneInfo("Europe/London")
    assert since(datetime(2027, 3, 28, 2, 5, tzinfo=L), time(1, 30)) == 300, "01:30 never happens: due from 02:00"
    assert since(datetime(2027, 3, 28, 2, 5, tzinfo=L), time(0, 45)) == 1200, "00:45 GMT to 02:05 BST is 20 real minutes"
    assert since(datetime(2027, 3, 29, 8, 0, tzinfo=L), time(9, 0)) == -3600
    assert since(datetime(2027, 3, 29, 8, 0), time(7, 0)) == 3600, "no zone: the wall clock"


def test_the_next_cheap_window_end_is_the_one_under_way_or_the_next():
    r = RateTable(peak=0.3, offpeak=0.13, offpeak_start=time(23, 30), offpeak_end=time(7, 30))
    # outside the window, in the evening: the coming night's end, not now (#337)
    assert r.next_cheap_end(datetime(2026, 12, 6, 18, 3, tzinfo=LON)) == datetime(2026, 12, 7, 7, 30, tzinfo=LON)
    # in the morning after it: the next night's
    assert r.next_cheap_end(datetime(2026, 12, 6, 8, 0, tzinfo=LON)) == datetime(2026, 12, 7, 7, 30, tzinfo=LON)
    # inside it: this one's
    assert r.next_cheap_end(datetime(2026, 12, 7, 1, 0, tzinfo=LON)) == datetime(2026, 12, 7, 7, 30, tzinfo=LON)
    # exactly at its start, on the minute: this one's
    assert r.next_cheap_end(datetime(2026, 12, 6, 23, 30, tzinfo=LON)) == datetime(2026, 12, 7, 7, 30, tzinfo=LON)
    # seconds before the start: still the coming one
    assert r.next_cheap_end(datetime(2026, 12, 6, 23, 29, 59, tzinfo=LON)) == datetime(2026, 12, 7, 7, 30, tzinfo=LON)
    assert RateTable(peak=0.3).next_cheap_end(datetime(2026, 12, 6, 18, 0, tzinfo=LON)) is None
