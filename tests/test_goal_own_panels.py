"""A battery whose own panels are giving power is not held, so at its goal it runs the house a little: it is not topped up again
for every point of charge, nor its power wound up for the last one (#1165)."""
from datetime import datetime, time, timedelta, timezone

import pytest

from core.engine import DevIn, Settings, World, _can_wait, _later_wh, compute
from core.goals import Goal
from core.models import Actual, Capabilities, Desired, DeviceConfig, Mode
from core.planner import Alloc
from core.rates import RateTable, Slot

NOON = datetime(2026, 6, 1, 12, tzinfo=timezone.utc)


def dev(soc, power=0, pv=2500.0):
    return DevIn(DeviceConfig("b", "b", "x", Capabilities(12000, 6000, 6000, 10)),
                 Actual(True, soc=soc, power_w=float(power or -1500), pv_w=pv, mode=Mode.CHARGE if power else Mode.AUTO, set_power_w=power),
                 commanded=Mode.CHARGE if power else None, has_solar=pv > 0)


def told(soc, now=NOON, power=0, pv=2500.0, cheap=(time(2), time(3))):
    w = World(now, [dev(soc, power, pv)], Settings(), goals=[Goal("g", frozenset(), 80, time(18))], grid_w=200.0,
              rates=RateTable([], peak=30.0, offpeak=10.0, offpeak_start=cheap[0], offpeak_end=cheap[1]))
    return compute(w).wants.get("b", Desired())


def test_it_is_not_topped_up_for_a_point_or_two_while_as_good_a_price_is_to_come():
    assert told(79.0).mode is told(77.0).mode is Mode.AUTO
    assert told(76.0).mode is Mode.CHARGE
    assert told(77.0, pv=0.0).mode is Mode.CHARGE                                       # it can be held: topped up once, and held
    assert told(77.0, now=NOON + timedelta(hours=5, minutes=45)).mode is Mode.CHARGE    # due soon: no time to wait
    assert told(77.0, cheap=(time(12), time(12, 30))).mode is Mode.CHARGE               # dearer from the next half-hour on


def test_the_last_point_is_charged_at_one_power():
    late = NOON + timedelta(minutes=20)
    assert told(79.0, now=late, power=300).power_w == 300                               # (783 W would fit it in this half-hour)
    assert told(79.0, now=late, power=300, cheap=(time(12), time(12, 30))).power_w > 700        # the next one is dearer
    assert told(77.0, now=late, power=300).power_w > 700                                # more than a point to go
    assert told(77.0, now=NOON + timedelta(minutes=29), power=300).power_w > 700        # ... however little of it is due in this half-hour


def test_no_day_long_round_of_running_the_house_and_topping_up():
    soc, mode, power, sent = 80.0, None, 0, 0
    for i in range(240):
        want = told(float(int(soc)), now=NOON + timedelta(minutes=i), power=power if mode is Mode.CHARGE else 0)
        now = (want.mode, want.power_w or 0) if want.mode is Mode.CHARGE else (None, 0)
        sent += now[0] is not mode or abs(now[1] - power) > 50
        mode, power = now
        soc += (power * .92 if mode else -1500) / 60 / 12000 * 100
    assert sent <= 45 and soc > 75, sent                                                # (it was 90 and more)


@pytest.mark.parametrize("next_price, gap, booked, waits", [(30.0, 0, 0, True), (31.0, 0, 0, False), (30.0, 30, 0, False), (30.0, 0, 6000, False)])
def test_what_can_wait_for_the_next_half_hour(next_price, gap, booked, waits):
    half = timedelta(minutes=30)
    slots = [Slot(NOON, NOON + half, 30.0), Slot(NOON + half + timedelta(minutes=gap), NOON + 2 * half + timedelta(minutes=gap), next_price)]
    allocs = [Alloc("b", slots[1].start, slots[1].end, booked, next_price)] if booked else []
    d = dev(79.0, 300)
    assert _can_wait(d, 200, slots, allocs, NOON) is waits
    assert not _can_wait(d, 2000, slots, allocs, NOON)                                  # more than a point of charge
    assert not _can_wait(d, 200, slots[:1], [], NOON) and not _can_wait(d, 200, slots, [], NOON - half)
    assert _later_wh(slots, d, NOON) == (3000 if next_price == 30 else 0) and _later_wh(slots, d, NOON - half) == _later_wh([], d, NOON) == 0


@pytest.mark.parametrize("minute, capacity, starts", [(50, 5000, False), (50, 1000, True), (0, 5000, False)])
def test_a_level_on_the_edge_of_a_point_does_not_start_and_stop_it(minute, capacity, starts):
    """58 % and nothing due before the cheap half-hours, 57 % and one point due in the dear one: every other minute (#1166)."""
    from core.engine import _crumb
    half, start = timedelta(minutes=30), NOON.replace(hour=14)
    d = DevIn(DeviceConfig("b", "b", "x", Capabilities(capacity, 1200, 1200, 10)), Actual(True, soc=57.0, power_w=0.0))
    now = start + timedelta(minutes=minute % 30)
    w = 50 * 3600 / (start + half - now).total_seconds()                                # 50 Wh due in this half-hour
    allocs = [Alloc("b", now, start + half, round(w), 24.0), Alloc("b", start + half, start + 2 * half, 1200, 18.0)]
    assert _crumb(allocs, d, now) is not starts
    assert _crumb(allocs[:1], d, now) is False                                          # its last: it is what there is
    if capacity == 5000:            # a point and the 25 Wh the plan leaves out: both come with one step of the level (#1349)
        assert _crumb([Alloc("b", now, start + half, round(w * 1.5), 24.0), allocs[1]], d, now) is True
    more = [Alloc("b", now, start + half, round(w * 2), 24.0), allocs[1]]
    assert _crumb(more, d, now) is False                                                # more than a point: it starts
    same = [allocs[0], Alloc("b", start + half, start + 2 * half, 1200, 24.0)]
    assert _crumb(same, d, now) is False                                                # no dearer than the next: it may as well start
