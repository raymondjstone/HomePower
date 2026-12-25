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


def test_the_next_cheap_start_and_the_greener_hours_step_in_real_time_across_a_clock_change():
    from core.goodtime import green_now, next_cheap
    # the night the clocks go back has 01:00-02:00 twice: stepping on the wall clock skipped the second one, so a cheap period
    # starting in it was found an hour late
    now = datetime(2026, 10, 24, 12, 0, tzinfo=LON)
    soon = datetime(2026, 10, 25, 1, 0, tzinfo=UTC)                    # 01:00 GMT, the second 01:00
    got = next_cheap(now, lambda t: t.astimezone(UTC) >= soon)
    assert got is not None and got.astimezone(UTC) == soon
    seen = []
    assert green_now(lambda t: seen.append(t.astimezone(UTC)) or 100.0, now) is True
    steps = {(b - a).total_seconds() for a, b in zip(seen[1:], seen[2:])}
    assert steps == {1800.0}                       # every half-hour of the coming day, the extra autumn hour included


def test_the_next_cheap_quarter_of_an_hour_is_found():
    from core.goodtime import next_cheap
    now, cheap = datetime(2026, 12, 9, 12, 2, tzinfo=LON), datetime(2026, 12, 9, 15, 15, tzinfo=LON)
    for start in (cheap, cheap.replace(minute=10)):                    # a quarter only (#805); one off the quarter, to the minute
        assert next_cheap(now, lambda t: start <= t < cheap.replace(minute=30)) == start


def test_the_overnight_charge_is_sized_to_the_next_cheap_window():
    """With several cheap windows a day (Cosy) the charge has to last until the next one, not a whole day (#730)."""
    at = lambda h, m=0, d=9: datetime(2026, 12, d, h, m, tzinfo=LON)   # noqa: E731
    cosy = RateTable(peak=0.3, offpeak=0.15, offpeak_start=time(4), offpeak_end=time(7), extra_windows=[(time(13), time(16)), (time(22), time(0))])
    assert cosy.after_main_window(at(2)) == (at(7), 6.0) and cosy.after_main_window(at(9)) == (at(7, d=10), 6.0)
    go = RateTable(peak=0.3, offpeak=0.07, offpeak_start=time(23, 30), offpeak_end=time(5, 30))
    assert go.after_main_window(at(2)) == (at(5, 30), 18.0) and go.after_main_window(at(12)) == (at(5, 30, 10), 18.0)
    split = RateTable(peak=0.3, offpeak=0.07, offpeak_start=time(22), offpeak_end=time(0), extra_windows=[(time(0), time(5))])
    assert split.after_main_window(at(12)) == (at(5, d=10), 17.0)          # one night typed as two windows
    dear = RateTable(peak=0.3, offpeak=0.07, offpeak_start=time(16), offpeak_end=time(18), dear=0.4, dear_windows=[(time(16), time(19))])
    assert dear.after_main_window(at(12)) == (at(18), 22.0)                # (its start priced at the peak rate: its typed end)
    assert RateTable(peak=0.3).after_main_window(at(2)) is None


def test_a_dated_message_missed_on_its_day_is_sent_late_and_once():
    """#841: Home Assistant off on the 1st: the month's report comes when it is back, unless that is too long after."""
    from core.clock import message_due

    state = {}
    assert not message_due(state, "m", "2026-11", 20, True, 7) and state == {"m": "2026-11"}      # just turned on: none for before
    assert not message_due(state, "m", "2026-12", 0, False, 7) and state == {"m": "2026-11"}      # not its time yet
    assert message_due(state, "m", "2026-12", 0, True, 7) and not message_due(state, "m", "2026-12", 1, True, 7)
    assert not message_due(state, "m", "2027-01", 2, False, 7)                                    # late, but not in the night
    assert message_due(state, "m", "2027-01", 2, True, 7) and not message_due(state, "m", "2027-01", 3, True, 7)
    assert not message_due(state, "m", "2027-02", 8, True, 7) and state == {"m": "2027-02"}       # too long ago: not sent
    assert message_due({}, "m", "2026-12", 0, True, 7)                                            # turned on that morning
    assert not message_due({"y": 2027}, "y", "2027", 0, True, 14)                                 # (kept as a number before)
