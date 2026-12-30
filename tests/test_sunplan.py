"""Keeping energy for dearer hours with the sun to come in it (core/sunplan.py, #1188)."""
import random
from datetime import datetime, timedelta, timezone
from functools import lru_cache

import pytest
from core.dayplan import plan_day
from core.rates import Slot
from core.solar_forecast import spread_day, sun_between
from core.sunplan import GRID, NONE, REST, plan_hold

UTC = timezone.utc
T0 = datetime(2026, 6, 10, 8, 0, tzinfo=UTC)


def slots(prices, minutes=60):
    return [Slot(T0 + timedelta(minutes=minutes * i), T0 + timedelta(minutes=minutes * (i + 1)), p) for i, p in enumerate(prices)]


def by_hour(values):
    return lambda t, h: values[int((t - T0).total_seconds() // 3600)] * h


# 08:00 at 0.20, ... 17:00-19:00 at 0.40, cheapest (0.05) at 03:00
DAY = [0.20] * 9 + [0.40] * 2 + [0.25] * 8 + [0.05] * 2 + [0.20] * 5
SUNNY = [500.0, 1500, 2500, 3000, 3000, 2500, 1500, 500] + [0.0] * 18


def test_what_the_sun_brings_back_before_the_peak_is_not_kept():
    use = lambda t, h: 1000.0 * h                                                 # noqa: E731
    assert plan_day(T0, slots(DAY), None, use, 2000, 0).hold_now, "by price alone it is kept for the peak"
    args = (T0, slots(DAY), use)
    sunny = plan_hold(*args, by_hour(SUNNY), 2000, 5000, 3000)
    assert not sunny.hold_now and not sunny.hold_on and sunny.slots[0].house_wh == 500 and sunny.slots[0].load_wh == 500, "the sun runs the other half"
    dull = plan_hold(*args, lambda t, h: 0.0, 2000, 5000, 3000)
    assert dull.hold_now and dull.hold_on and dull.until == T0 + timedelta(hours=19) == dull.slots[-1].end
    assert [round(p.house_wh) for p in dull.slots if p.house_wh] == [1000, 1000] and dull.used_wh == 2000
    slow = plan_hold(*args, by_hour(SUNNY), 2000, 5000, 100)
    assert slow.hold_now, "batteries that hardly charge from it have to keep theirs"


def test_without_sun_it_decides_as_the_day_plan():
    r = random.Random(1188)
    for _ in range(400):
        sl = slots([round(r.uniform(-0.05, 0.4), 3) for _ in range(24)])
        load = [r.uniform(100, 2000) for _ in range(24)]
        budget, power, wear = r.uniform(0, 9000), r.choice([None, 800, 3000]), r.choice([0.0, 0.04])
        a = plan_day(T0, sl, None, by_hour(load), budget, 0, wear, discharge_max_w=power)
        b = plan_hold(T0, sl, by_hour(load), lambda t, h: 0.0, budget, 10000, 3000, wear, discharge_max_w=power)
        assert (a.until, a.hold_now, a.hold_on, len(a.slots)) == (b.until, b.hold_now, b.hold_on, len(b.slots))
        assert all(abs(x.house_wh - y.house_wh) <= 10 for x, y in zip(a.slots, b.slots)), "(the last 10 Wh are left alone there)"


def test_after_the_cheapest_price_the_sun_counts_only_where_nothing_fills_the_batteries_regardless():
    prices = [0.12] * 4 + [0.10] + [0.12] * 4 + [0.14] * 3                          # the cheapest after 4 hours, then the sun
    sun = by_hour([0.0] * 5 + [6000.0] * 4 + [0.0] * 3)
    use = lambda t, h: 500.0 * h                                                  # noqa: E731
    kw = dict(round_trip=0.8)                                                     # (bought again it costs 0.125)
    full = lambda refill: plan_hold(T0, slots(prices), use, sun, 4000, 4000, 3000, refill=refill, **kw)      # noqa: E731
    assert full(GRID).slots[0].house_wh == 0, "a goal fills them whatever the sun does: what is left saves buying it"
    assert full(REST).slots[0].house_wh == 500 and full(NONE).slots[0].house_wh == 500, "the sun fills them for nothing"
    assert len(full(REST).slots) == 4 and len(full(NONE).slots) == 12


@pytest.mark.parametrize("refill", [GRID, REST, NONE])
def test_no_other_use_of_the_first_half_hour_would_be_worth_more(refill):
    """Every possible use, tried one by one (whole units of energy)."""
    r = random.Random(refill)
    for _ in range(150):
        n = r.randint(3, 7)
        prices = [r.randint(1, 9) / 10 for _ in range(n)]
        load, sun = [r.randint(0, 4) * 1000 for _ in range(n)], [r.choice([0, 0, 2, 5, 9]) * 1000 for _ in range(n)]
        size, power, fast = r.randint(1, 9), r.randint(1, 4), r.randint(1, 5)
        have = r.randint(0, size)
        cheapest = prices.index(min(prices))
        end = cheapest if refill == GRID else n
        if end == 0:
            continue
        plan = plan_hold(T0, slots(prices), by_hour(load), by_hour(sun), have * 1000, size * 1000, fast * 1000, discharge_max_w=power * 1000,
                         round_trip=1.0, refill=refill)

        def go(i, e, u):
            stored = min(max(0, sun[i] - load[i]) // 1000, fast)
            return u * prices[i] + best(i + 1, min(size, e + stored - u))

        def can(i, e):
            return min(max(0, load[i] - sun[i]) // 1000, power, e)

        @lru_cache(None)
        def best(i, e):
            if i == end:
                return e * min(prices)
            at = [max(go(i, x, u) for u in range(can(i, x) + 1)) - (x - e) * min(prices)
                  for x in range(e, size + 1 if refill == REST and i == cheapest else e + 1)]        # (bought here, as much as pays)
            return max(at)

        if refill == REST and cheapest == 0:
            continue                                                              # (it is bought now: nothing to plan)
        first = plan.slots[0].house_wh / 1000
        assert first == int(first) and first <= can(0, have)
        assert abs(go(0, have, int(first)) - best(0, have)) < 1e-9, (prices, load, sun, size, power, fast, have, first)


def test_edges():
    use = lambda t, h: None                                                       # noqa: E731
    none = lambda t, h: 0.0                                                       # noqa: E731
    assert plan_hold(T0, slots([0.2]), use, none, 1000, 5000, 3000) is None, "one price is no plan"
    now = plan_hold(T0, slots([0.1, 0.2]), use, none, 1000, 5000, 3000)
    assert now.slots == [] and not now.hold_now and now.until == T0, "it is cheapest now"
    p = plan_hold(T0.replace(tzinfo=None).astimezone(), slots([0.3, 0.2, 0.1]), use, none, 1000, 5000, 3000)
    assert p.slots[0].load_wh == 400, "a usual use not learned yet"
    assert plan_hold(T0, slots([0.1, 0.2]), use, none, 1000, 5000, 3000, refill=REST).slots[0].start == T0


def test_the_days_solar_spread_and_added_up():
    day = spread_day(10.0, T0.replace(hour=6), T0.replace(hour=18))
    assert abs(sum(day) - 10000) < 1e-6 and day[5] == day[18] == 0 and abs(day[11] - max(day)) < 1e-6 and abs(day[6] - day[17]) < 1e-6
    assert spread_day(10.0, T0.replace(hour=18), T0.replace(hour=6)) == [0.0] * 24
    hours = {"2026-06-10": [100.0 * i for i in range(24)]}
    assert sun_between(hours, T0, 0.5) == 400 and sun_between(hours, T0 + timedelta(minutes=30), 1.0) == 850
    assert sun_between(hours, T0.replace(hour=23), 2.0) == 2300, "the next day is not known"
