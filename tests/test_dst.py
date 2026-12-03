"""Clock-change days (Europe/London: 2026-03-29 is 23 hours long, 2026-10-25 is 25) must keep their real length."""
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from core.goals import Goal, next_deadline
from core.insights import LoadProfile
from core.rates import RateTable, infer_offpeak

LON = ZoneInfo("Europe/London")
UTC = timezone.utc


def cheap_hours(day_start_local: datetime, hours: float, **tariff) -> float:
    rt = RateTable(**tariff)
    lo = day_start_local
    hi = (lo.astimezone(UTC) + timedelta(hours=hours)).astimezone(LON)
    return sum((s.end - s.start).total_seconds() for s in rt.slots_between(lo, hi) if s.price == tariff["offpeak"]) / 3600


GO = dict(peak=30.0, offpeak=7.5, offpeak_start=time(0, 30), offpeak_end=time(4, 30))


def test_fixed_tariff_cheap_window_is_five_real_hours_on_the_25_hour_day():
    # 00:30-04:30 local on 2026-10-25 is 5 real hours (the 01:00-02:00 hour happens twice)
    assert cheap_hours(datetime(2026, 10, 25, 0, 0, tzinfo=LON), 25, **GO) == 5.0


def test_fixed_tariff_cheap_window_is_three_real_hours_on_the_23_hour_day():
    assert cheap_hours(datetime(2026, 3, 29, 0, 0, tzinfo=LON), 23, **GO) == 3.0


def test_an_ordinary_day_is_unchanged():
    assert cheap_hours(datetime(2026, 11, 10, 0, 0, tzinfo=LON), 24, **GO) == 4.0


def test_slots_are_back_to_back_and_half_an_hour_each_on_clock_change_days():
    for day, hours in ((datetime(2026, 10, 25, 0, 0, tzinfo=LON), 25), (datetime(2026, 3, 29, 0, 0, tzinfo=LON), 23)):
        hi = (day.astimezone(UTC) + timedelta(hours=hours)).astimezone(LON)
        slots = RateTable(**GO).slots_between(day, hi)
        assert sum((s.end - s.start).total_seconds() for s in slots) / 3600 == hours
        assert all(a.end == b.start for a, b in zip(slots, slots[1:]))
        assert all(timedelta(0) < s.end - s.start <= timedelta(minutes=30) for s in slots)


def test_load_profile_energy_over_a_25_and_a_23_hour_day():
    lp = LoadProfile()
    for kind in ("wd", "we"):
        lp.avg[kind] = [1000.0] * 48
        lp.n[kind] = [lp.MIN_VISITS] * 48
    assert lp.expected_wh(datetime(2026, 10, 25, 0, 0, tzinfo=LON), 25) == 25000.0       # one W for each real hour
    assert lp.expected_wh(datetime(2026, 3, 29, 0, 0, tzinfo=LON), 23) == 23000.0


def test_learnt_cheap_window_across_the_autumn_change():
    # a Go-style tariff, history spanning the clock change: still found as exactly 00:30-04:30
    samples = []
    day = datetime(2026, 10, 20, 0, 0, tzinfo=LON)
    for d in range(10):
        base = (day + timedelta(days=d))
        for hh, price in ((0, 30.0), (0.5, 7.5), (4.5, 30.0)):
            t = datetime.combine(base.date(), time(int(hh), int((hh % 1) * 60)), tzinfo=LON)
            samples.append((t, price))
    got = infer_offpeak(samples, datetime(2026, 10, 30, 0, 0, tzinfo=LON), LON)
    assert got is not None and (got.start, got.end) == (time(0, 30), time(4, 30))


def test_goal_deadline_across_a_clock_change_is_the_right_morning():
    g = Goal("g", frozenset(), 80, time(7, 0))
    now = datetime(2026, 10, 24, 20, 0, tzinfo=LON)                          # the evening before the 25-hour night
    d = next_deadline(g, now)
    assert d is not None and d.date().isoformat() == "2026-10-25" and d.hour == 7


def test_preview_walks_real_time_over_both_clock_changes():
    from datetime import datetime as DT, time as T, timedelta as D, timezone as Z
    from zoneinfo import ZoneInfo
    from core.models import Desired, Mode
    from core.preview import preview
    from core.schedule import ScheduleEntry

    tz = ZoneInfo("Europe/London")
    night = [ScheduleEntry("n", frozenset(), T(0, 30), T(2, 30), Desired(Mode.CHARGE, 1000))]
    for asked, minutes in ((DT(2026, 10, 24, 12, 0, tzinfo=tz), 180), (DT(2026, 3, 28, 12, 0, tzinfo=tz), 60)):
        segs = preview(night, ["a"], asked, hours=24)["a"]      # 00:30-02:30 on the clock: 3 real hours in autumn, 1 in spring
        assert sum((s.end.astimezone(Z.utc) - s.start.astimezone(Z.utc) for s in segs), D()) == D(minutes=minutes), segs


def test_fixed_tariff_fills_around_a_price_that_starts_off_the_half_hour():
    """An Intelligent Octopus dispatch at 13:15-13:45 over a fixed tariff: the peak rate fills 13:00-13:15 and 13:45-14:00 around
    it, never on top of it (overlapping slots let a goal book the same minutes twice, over its power limit)."""
    from datetime import datetime, time, timedelta, timezone
    from zoneinfo import ZoneInfo

    from core.dispatch import overlay
    from core.planner import Need, plan_charge
    from core.rates import RateTable

    tz = ZoneInfo("Europe/London")
    now = datetime(2026, 12, 3, 12, 0, tzinfo=tz)
    rt = RateTable([], 30.0, 7.0, time(23, 30), time(5, 30))
    rt.slots = overlay(rt.slots, [(datetime(2026, 12, 3, 13, 15, tzinfo=timezone.utc), datetime(2026, 12, 3, 13, 45, tzinfo=timezone.utc))], 7.0)
    got = rt.slots_between(now, now + timedelta(hours=3))
    assert [(s.start.strftime("%H:%M"), s.end.strftime("%H:%M"), s.price) for s in got[2:5]] == [
        ("13:00", "13:15", 30.0), ("13:15", "13:45", 7.0), ("13:45", "14:00", 30.0)]
    assert all(a.end == b.start for a, b in zip(got, got[1:])) and got[0].start == now and got[-1].end == now + timedelta(hours=3)
    allocs, _ = plan_charge(now, now + timedelta(hours=3), [Need("a", 50, 10000, 3000, 100)], got, 3000)
    assert all(sum(a.power_w for a in allocs if a.start < b.end and b.start < a.end) <= 3000 for b in allocs)


def test_fixed_tariff_in_a_zone_45_minutes_off_the_hour_never_overlaps_the_known_prices():
    from datetime import datetime, time, timedelta, timezone
    from zoneinfo import ZoneInfo

    from core.rates import RateTable, Slot

    tz = ZoneInfo("Asia/Kathmandu")                      # UTC+5:45: price slots on UTC half-hours are :15 / :45 there
    t0 = datetime(2026, 7, 2, 12, 0, tzinfo=timezone.utc)
    rt = RateTable([Slot(t0 + timedelta(hours=2), t0 + timedelta(hours=2, minutes=30), 10.0)], 30.0, 7.5, time(1, 0), time(5, 0))
    now = t0.astimezone(tz)
    got = rt.slots_between(now, now + timedelta(hours=6))
    assert all(a.end == b.start for a, b in zip(got, got[1:]))
    assert sum((s.end - s.start).total_seconds() for s in got) == 6 * 3600
    assert [s.price for s in got if s.start == t0 + timedelta(hours=2)] == [10.0]
