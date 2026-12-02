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
