"""Batteries that share a house import limit are all charged at the cheap rate where there is room for it (#724)."""
from datetime import datetime, timedelta, timezone

import pytest

from core.planner import Alloc, Need, _cost, _plan, plan_charge, power_now
from core.rates import Slot

NOW = datetime(2026, 12, 1, 20, 0, tzinfo=timezone.utc)
HALF = timedelta(minutes=30)
SLOTS = [Slot(NOW + i * HALF, NOW + (i + 1) * HALF, 0.07 if 8 <= i < 16 else 0.30) for i in range(24)]      # four cheap hours


def power_at(allocs, slot, did=None):
    return sum(a.power_w for a in allocs if a.start <= slot.start < a.end and did in (None, a.device_id))


def test_a_slow_battery_is_not_pushed_out_of_the_cheap_hours_by_an_efficient_one():
    # the slow one needs all four cheap hours at its own 1000 W; the quick one, more efficient, would fill the limit first
    needs = [Need("quick", 20, 10000, 3000, 100, efficiency=0.95), Need("slow", 20, 4600, 1000, 100, efficiency=0.92)]
    for spread in (False, True):
        allocs, unmet = plan_charge(NOW, SLOTS[-1].end, needs, SLOTS, 3200, spread=spread)
        assert not unmet and {a.price for a in allocs} == {0.07}, allocs
        assert all(power_at(allocs, s) <= 3200 and power_at(allocs, s, "slow") <= 1000 for s in SLOTS)


def test_the_efficient_battery_still_goes_first_where_it_costs_no_more():
    needs = [Need("a", 50, 5000, 2500, 100, efficiency=0.95), Need("b", 50, 5000, 2500, 100, efficiency=0.85)]
    allocs, unmet = plan_charge(NOW, SLOTS[-1].end, needs, SLOTS, 2500)
    assert not unmet and min((a for a in allocs), key=lambda a: a.start).device_id == "a"


def test_another_order_than_price_is_kept_to():
    """Half-hours chosen by carbon: the plans are compared by that, not by price."""
    green = lambda s: (0.0 if s.start < NOW + 4 * HALF else 1.0, s.start)
    needs = [Need("quick", 20, 4000, 3000, 100, efficiency=0.95), Need("slow", 60, 4600, 1000, 100, efficiency=0.92)]
    allocs, unmet = plan_charge(NOW, SLOTS[-1].end, needs, SLOTS, 3000, key=green)
    assert not unmet and all(power_at(allocs, s) <= 3000 for s in SLOTS) and all(a.start < NOW + 6 * HALF for a in allocs)


# ------------------------------------------------------------------ what a goal's plan knows of the house limits

def test_a_small_battery_gets_to_its_target():
    # #1017: 25 Wh is 5 % of it, and was taken for nothing
    for spread in (False, True):
        for soc, starts in ((95.5, True), (98.5, True), (99.5, False)):
            allocs, unmet = plan_charge(NOW, SLOTS[-1].end, [Need("tiny", soc, 500, 250, 100)], SLOTS, None, spread=spread)
            assert bool(allocs) is starts and not unmet and all(a.power_w >= 50 for a in allocs), (soc, allocs)
    assert not plan_charge(NOW, SLOTS[-1].end, [Need("big", 99.8, 10000, 3000, 100)], SLOTS, None)[0]      # (as before)


def test_the_battery_with_the_lower_number_comes_first_under_a_shared_limit():
    needs = [Need("second", 50, 5000, 2500, 100, efficiency=0.95, priority=1), Need("first", 50, 5000, 2500, 100, efficiency=0.85)]
    allocs, unmet = plan_charge(NOW, SLOTS[-1].end, needs, SLOTS, 2500)
    assert not unmet and min(allocs, key=lambda a: a.start).device_id == "first"
    # no time for both: sharing by need would leave the first one short as well, for the sake of the second
    allocs, unmet = plan_charge(NOW, SLOTS[2].end, needs, SLOTS, 2500)
    assert set(unmet) == {"second"}, unmet


def world(limits, socs=(20.0,), caps=(10000, 5000), prices=None, now=NOW, goal_w=None, commanded=None, control=True, usage=None, priority=(0, 0, 0)):
    from core.engine import DevIn, Settings, World
    from core.goals import Goal
    from core.models import Actual, Capabilities, DeviceConfig, Mode
    from core.rates import RateTable
    slots = SLOTS if prices is None else [Slot(NOW + i * HALF, NOW + (i + 1) * HALF, p) for i, p in enumerate(prices)]
    devs = [DevIn(DeviceConfig(f"d{i}", f"d{i}", "x", Capabilities(caps[0], caps[1], caps[1], 10, frozenset(Mode), power_control=control), priority=priority[i]),
                  Actual(online=True, soc=s, power_w=0.0, mode=commanded or Mode.AUTO), commanded=commanded) for i, s in enumerate(socs)]
    return World(now=now, devices=devs, settings=Settings(**limits), rates=RateTable(slots=slots), grid_w=300.0, usage_wh=usage,
                 goals=[Goal("g", frozenset(), 100, slots[-1].end.time(), max_power_w=goal_w)])


def planned(w):
    from core.engine import compute
    return compute(w)


def test_a_goal_is_planned_within_the_house_limits():
    # #1018: at 5 kW it would need two hours; held to 2 kW it needs over four, and must be told so from the start
    free = planned(world({}))
    assert len({a.start for a in free.allocs}) == 4 and max(a.power_w for a in free.allocs) == 5000
    for limits, usage, most in (({"charge_cap_w": 2000}, None, 2000), ({"import_limit_w": 2400}, None, 2000),
                                ({"import_limit_w": 2500}, lambda _t, h: 500 * h, 2000), ({"import_limit_w": 9000, "charge_cap_w": 1500}, None, 1500)):
        r = planned(world(limits, usage=usage))
        assert max(a.power_w for a in r.allocs) == most, limits
        assert sum(a.power_w for a in r.allocs) / 2 > 8000 and not any("cannot fully" in n for n in r.notes), limits
    assert max(a.power_w for a in planned(world({"charge_cap_w": 2000}, goal_w=1000)).allocs) == 1000       # the goal's own limit is less
    r = planned(world({"charge_cap_w": 500}))
    assert any("cannot fully reach 100%" in n for n in r.notes)                                             # and it says when there is no time


def test_a_battery_that_takes_no_power_setting_is_planned_when_the_limit_has_room_for_it():
    # the house's use is only a guess: whether there is room is seen when it starts
    r = planned(world({"import_limit_w": 5200}, control=False))
    assert r.allocs and all(a.power_w == 5000 for a in r.allocs)
    assert not planned(world({"import_limit_w": 4000}, control=False)).allocs                               # never room for it


def test_a_battery_is_not_started_for_next_to_nothing():
    from core.models import Mode
    # the half-hour now is the second cheapest: the cheapest later one takes all but 1 % of the battery
    prices = [0.10, 0.30, 0.05] + [0.30] * 5
    w = world({}, socs=(74.0,), prices=prices)           # 2600 Wh / 0.92 = 2826: 2500 in the cheapest, 326 now
    assert planned(w).wants["d0"].mode is Mode.CHARGE
    w = world({}, socs=(76.0,), prices=prices)           # 2609: 109 Wh now, 1 % of it
    assert "d0" not in planned(w).wants or planned(w).wants["d0"].mode is not Mode.CHARGE
    w = world({}, socs=(76.0,), prices=prices, commanded=Mode.CHARGE)      # charging already: it goes on
    assert planned(w).wants["d0"].mode is Mode.CHARGE
    # two minutes before the next half-hour, in which it goes on: no reason to wait
    w = world({}, socs=(60.0,), prices=[0.10] * 8, now=NOW + timedelta(minutes=28))
    assert planned(w).wants["d0"].mode is Mode.CHARGE


def test_goals_of_their_own_share_the_house_limit():
    # #1018: each planned as if the whole limit were its own, and the half-hours held twice what they could give
    from dataclasses import replace

    from core.goals import Goal
    w = world({"charge_cap_w": 3000}, socs=(50.0, 60.0))
    goals = [Goal("late", frozenset({"d1"}), 100, (NOW + 22 * HALF).time()), Goal("early", frozenset({"d0"}), 100, (NOW + 18 * HALF).time())]
    for spread in (False, True):
        r = planned(replace(w, goals=goals, settings=replace(w.settings, spread_charge=spread)))
        assert all(power_at(r.allocs, s) <= 3000 for s in SLOTS) and not any("cannot fully" in n for n in r.notes), r.notes
        assert {a.price for a in r.allocs if a.goal == "early"} == {0.07}                      # the one due first has its pick
        assert sum(a.power_w for a in r.allocs if a.goal == "late") / 2 > 4200
    both = planned(replace(w, goals=[Goal("a", frozenset({"d0"}), 80, (NOW + 18 * HALF).time()), Goal("b", frozenset({"d0"}), 100, (NOW + 22 * HALF).time())]))
    assert max(power_at([a for a in both.allocs if a.goal == g], s) for g in "ab" for s in SLOTS) == 3000      # one battery's two goals are one charge


def test_dear_half_hours_are_taken_after_the_cheap_ones_first_then_just_before_them():
    # #1018: at one price the earliest came first, so what the night could not give was bought the evening before
    def times(soc, spread):
        allocs, unmet = plan_charge(NOW, SLOTS[-1].end, [Need("a", soc, 20000, 2000, 100)], SLOTS, None, spread=spread)
        assert not unmet
        return sorted((a.start - NOW) // HALF for a in allocs if a.price == 0.30)
    for spread in (False, True):
        assert times(70, spread) == []                                                       # 6.5 kWh: the cheap hours do
    assert times(55, False) == [16, 17]                                                      # 9.8 kWh of 8
    assert times(20, False) == [6, 7, *range(16, 24)]                                        # 17.4: all after, then the nearest before
    assert set(times(55, True)) <= set(range(16, 24))
    flat = [Slot(s.start, s.end, 0.2) for s in SLOTS]
    allocs, _ = plan_charge(NOW, SLOTS[-1].end, [Need("a", 90, 20000, 2000, 100)], flat, None)
    assert min(a.start for a in allocs) == NOW                                               # one price all day: as soon as possible


@pytest.mark.parametrize("makes", [
    [(6000, 3000, False), (6000, 3000, False)],                             # two alike, power can be set
    [(6000, 2500, True), (6000, 2500, True)],                               # at their own rate only
    [(10000, 2500, False), (5000, 2500, True)],
])
@pytest.mark.parametrize("spread", [False, True])
def test_batteries_that_share_a_limit_do_not_swap_places_all_night(makes, spread):
    """The limit is enough for one at a time: the one that charges carries on, though the other needs more by now (#1156)."""
    soc, on, changes = [31.0, 30.0], [False, False], 0
    slots = [Slot(NOW + i * HALF, NOW + (i + 1) * HALF, 0.07) for i in range(20)]
    for minute in range(0, 600):
        now = NOW + timedelta(minutes=minute)
        needs = [Need(f"b{i}", int(soc[i]), cap, most, 90, fixed_rate=fixed, charging=on[i]) for i, (cap, most, fixed) in enumerate(makes)]
        allocs, _ = plan_charge(now, slots[-1].end, needs, slots, 3000, spread=spread)
        power = [power_now(allocs, f"b{i}", now) for i in (0, 1)]
        assert sum(power) <= 3000
        changes += sum((p > 0) != was for p, was in zip(power, on))
        on = [p > 0 for p in power]
        soc = [min(100.0, x + p / 60 * .92 / makes[i][0] * 100) for i, (x, p) in enumerate(zip(soc, power))]
    assert min(soc) >= 89 and changes <= 12, (soc, changes)


def test_one_that_needs_much_longer_goes_before_the_one_that_is_charging():
    # least time to spare first: an hour more counts, a few minutes more do not stop what is charging (#1156)
    def first(slow_soc):
        needs = [Need("slow", slow_soc, 4000, 1000, 100), Need("quick", 30, 10000, 3000, 100, charging=True)]
        allocs, _ = _plan(SLOTS[8].start, SLOTS[16].start, needs, SLOTS[8:16], 3000, 0.92, share=False, tight=True)
        return power_at(allocs, SLOTS[8], "slow")
    assert first(20) == 1000 and first(39) == 0            # 3.5 h and 2.65 h, against 2.54 h


def test_a_way_of_sharing_that_is_as_good_and_stops_nothing_is_kept():
    """Which way of sharing came out best changed with one step of a charge level, and the batteries took turns (#1156)."""
    now = SLOTS[8].start + timedelta(minutes=26)

    def plan(soc, charging):
        needs = [Need("a", 20, 10000, 3000, 90), Need("b", soc, 5000, 2500, 90, fixed_rate=True, charging=charging)]
        return plan_charge(now, SLOTS[-1].end, needs, SLOTS, 3000)
    for soc in (44, 47, 50):
        carried, fresh = plan(soc, True), plan(soc, False)
        assert power_now(carried[0], "b", now) == 2500 and power_now(fresh[0], "b", now) == 0, soc
        assert _cost(carried[0], None) <= 1.02 * _cost(fresh[0], None) and sum(carried[1].values()) <= sum(fresh[1].values()) + 50


def test_two_alike_that_are_charging_keep_their_share_of_the_limit():
    """The one with more of the limit goes on with it: by need alone the two swapped full and half power every cycle (#1161)."""
    from datetime import datetime, timedelta, timezone

    from core.planner import Need, plan_charge, power_now
    from core.rates import Slot
    now = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    slots = [Slot(now + timedelta(minutes=30 * i), now + timedelta(minutes=30 * i + 30), 5.0) for i in range(6)]
    for spread in (False, True):
        for soc in (19.0, 20.0, 21.0):          # the slower one a little behind, level, a little ahead
            needs = [Need("fast", 20.0, 12000, 3000, 100, charging=True, set_w=3000), Need("slow", soc, 12000, 3000, 100, charging=True, set_w=1500)]
            for order in (needs, needs[::-1]):
                allocs, _ = plan_charge(now, slots[-1].end, order, slots, 4500, spread=spread)
                assert (power_now(allocs, "fast", now), power_now(allocs, "slow", now)) == (3000, 1500), (spread, soc)


def test_spread_and_flat_out_do_not_take_turns():
    """Two ways of planning that cost the same but for a hair: whole per cents of charge had them swap all night (#1162)."""
    from datetime import datetime, timedelta, timezone

    from core.planner import Need, plan_charge, power_now
    from core.rates import Slot
    t0 = datetime(2026, 12, 2, 0, 12, tzinfo=timezone.utc)
    dear = datetime(2026, 12, 2, 5, 30, tzinfo=timezone.utc)
    slots = [Slot(a, a + timedelta(minutes=30), 14.0 if a < dear else 29.0) for a in (datetime(2026, 12, 2, tzinfo=timezone.utc) + timedelta(minutes=30 * i) for i in range(14))]
    caps = {"a": (10000, 2500, 0.88), "b": (5000, 3000, 0.85), "c": (3800, 1200, 0.86), "d": (25000, 6000, 0.9)}
    levels = [(71, 76, 90, 34), (71, 76, 90, 34), (72, 76, 90, 35), (72, 77, 90, 35), (72, 77, 90, 35), (72, 77, 90, 36), (72, 77, 90, 36), (72, 77, 90, 37),
              (72, 77, 90, 37), (72, 77, 90, 37), (72, 77, 90, 38), (73, 77, 90, 38), (73, 77, 90, 39), (73, 77, 90, 39), (73, 77, 90, 40), (73, 77, 90, 40)]
    for start in ({}, {"a": 181, "d": 3819}, {"a": 561, "b": 241, "c": 75, "d": 3123}):      # none charging, spread out, all at once
        told, seen = dict(start), []
        for i, socs in enumerate(levels):
            now = t0 + timedelta(minutes=2 * i)
            needs = [Need(k, float(s), c, w, 100, efficiency=e, charging=bool(told.get(k)), set_w=told.get(k, 0)) for (k, (c, w, e)), s in zip(caps.items(), socs)]
            allocs, _ = plan_charge(now, slots[-1].end, needs, slots, 4000, spread=True)
            told = {k: power_now(allocs, k, now) for k in caps}
            seen.append(frozenset(k for k, p in told.items() if p))
        assert sum(a != b for a, b in zip(seen, seen[1:])) <= 1, seen


def test_a_shared_limit_is_not_split_again_at_every_reading():
    """What two batteries have of the limit stays as it is while it is about their share, and all of it (#1163)."""
    from datetime import datetime, time, timezone

    from core.engine import DevIn, Settings, World, compute
    from core.goals import Goal
    from core.models import Actual, Capabilities, DeviceConfig, Mode
    from core.rates import RateTable
    now = datetime(2026, 12, 2, 1, 40, tzinfo=timezone.utc)

    def told(socs, powers):
        devs = [DevIn(DeviceConfig(k, k, "x", Capabilities(c, w, w, 10)),
                      Actual(True, soc=s, power_w=float(p), mode=Mode.CHARGE if p else Mode.AUTO, set_power_w=p), commanded=Mode.CHARGE if p else None)
                for (k, c, w), s, p in zip((("small", 5000, 3000), ("big", 25000, 6000)), socs, powers)]
        w = World(now, devs, Settings(), goals=[Goal("g", frozenset(), 80, time(5, 30), max_power_w=5000)], grid_w=5300.0, price_scale=0.01,
                  rates=RateTable([], peak=29.0, offpeak=14.0, offpeak_start=time(1, 30), offpeak_end=time(2, 30)))
        got = compute(w).wants
        return got["small"].power_w, got["big"].power_w
    fresh = told((60.0, 74.0), (0, 0))
    assert sum(fresh) in (4999, 5000)
    for small in (1250, 1400, 1600):                                  # the small one gets there in time: left as it is
        assert told((60.0, 74.0), (small, 5000 - small)) == (small, 5000 - small)
    assert sum(told((60.0, 74.0), (1250, 3550))) >= 4999              # not all of the limit used: split again
    assert told((60.0, 74.0), (400, 4600)) != (400, 4600)             # too little for the small one: split again


def test_none_is_stopped_for_less_than_a_point_of_the_largest_battery():
    """Whole per cents say no better: 127 Wh out of 17 kWh stopped two of the three that were charging (#1163)."""
    from datetime import datetime, timedelta, timezone

    from core.planner import Need, plan_charge, power_now
    from core.rates import Slot
    now = datetime(2026, 12, 2, tzinfo=timezone.utc)
    slots = [Slot(now + timedelta(minutes=30 * i), now + timedelta(minutes=30 * i + 30), 14.0) for i in range(8)]
    needs = [Need("c", 94.0, 3800, 1200, 100, efficiency=0.86), Need("d", 90.0, 10000, 2500, 100, True, 0.88, charging=True, set_w=2500),
             Need("a", 64.0, 5000, 3000, 100, efficiency=0.85, charging=True, set_w=3000), Need("b", 17.0, 25000, 6000, 100, efficiency=0.9, charging=True, set_w=6000)]
    allocs, _ = plan_charge(now, slots[-1].end, needs, slots, 5000)
    assert all(power_now(allocs, k, now) for k in "dab")


def test_who_keeps_its_share_of_a_limit():
    """Enough to get there in time, and never on through a dear half-hour for one whose own are cheaper (#1163)."""
    from datetime import datetime, timedelta, timezone

    from core.engine import DevIn, _same_split
    from core.models import Actual, Capabilities, DeviceConfig, Mode
    from core.planner import Alloc
    now = datetime(2026, 12, 2, tzinfo=timezone.utc)
    h = [now + timedelta(minutes=30 * i) for i in range(4)]

    def dev(k, p, fixed=False):
        return DevIn(DeviceConfig(k, k, "x", Capabilities(10000, 4000, 4000, 10, power_control=not fixed)),
                     Actual(True, soc=50.0, power_w=float(p), mode=Mode.CHARGE if p else Mode.AUTO, set_power_w=p), commanded=Mode.CHARGE if p else None)

    def plan(*rows):
        return [Alloc(k, h[i], h[i + 1], p, price) for k, i, p, price in rows]
    level = plan(("a", 0, 4000, 14.0), ("a", 1, 1000, 14.0), ("b", 1, 3000, 14.0))      # (2500 W and 1500 W on average)
    assert _same_split(level, [dev("a", 2400), dev("b", 1600)], now) == {"a": 2400, "b": 1600}      # b goes on, though the plan has it wait
    assert _same_split(level, [dev("a", 1900), dev("b", 2100)], now) == {}                          # a would come short
    assert _same_split(level, [dev("a", 2400), dev("b", 1400)], now) == {}                          # not all of the limit
    assert _same_split(level, [dev("a", 4000), dev("b", 0)], now) == {}                             # one alone: nothing to split
    cheaper = plan(("a", 0, 4000, 14.0), ("a", 1, 1000, 9.0), ("b", 1, 3000, 9.0))
    assert _same_split(cheaper, [dev("a", 2400), dev("b", 1600)], now) == {}                        # b's own half-hour is cheaper: it waits
    done = plan(("a", 0, 4000, 14.0))
    assert _same_split(done, [dev("a", 2400), dev("b", 1600)], now) == {}                           # b has all it needs
    flat_out = plan(("a", 0, 2500, 14.0), ("b", 0, 1500, 14.0))
    assert _same_split(flat_out, [dev("a", 2500), dev("b", 0, fixed=True)], now) == {}              # b is to start
    assert _same_split(flat_out, [dev("a", 2500), dev("b", 1500, fixed=True)], now) == {"a": 2500, "b": 1500}
    assert _same_split([], [dev("a", 2400), dev("b", 1600)], now) == {}


def _guarded(discharging, commanded, chargers=(), held=None, grid=-1425.0, limit=1500, **kw):
    from core.grid import export_guard
    return export_guard(grid, limit, discharging, chargers, commanded, held, **kw)


def test_a_battery_that_is_selling_is_not_cut_for_one_that_would_start():
    """An all but empty battery took the sale from a full one for minutes, whenever the sun had put a point or two back (#1167)."""
    full = {"full": 3000.0, "scrap": 3000.0}
    for discharging in ({"full": 2925.0, "scrap": 0.0}, {"scrap": 0.0, "full": 2925.0}):
        trims, _ = _guarded(discharging, full)
        assert trims == {"scrap": 0, "full": 2925}
    trims, _ = _guarded({"a": 2000.0, "b": 925.0}, {"a": 2000.0, "b": 2000.0})      # cut already: it stays the one that is cut
    assert trims == {"b": 925}
    trims, _ = _guarded({"small": 500.0, "big": 2000.0}, {"small": 500.0, "big": 5000.0})
    assert trims == {"big": 2000}                                                    # not the small one, which gives all it is asked for


def test_the_emptier_of_two_that_start_selling_together_is_cut():
    from datetime import datetime, timezone

    from core.engine import DevIn, Settings, World, compute
    from core.models import Actual, Capabilities, DeviceConfig, Mode

    def orders(a, b):
        devs = [DevIn(DeviceConfig(k, k, "x", Capabilities(10000, 3000, 3000, 10)), Actual(True, soc=s, power_w=0.0)) for k, s in (("a", a), ("b", b))]
        got = compute(World(datetime(2026, 6, 1, 12, tzinfo=timezone.utc), devs, Settings(export_discharge=True, export_limit_w=1500), grid_w=1500.0,
                            export_price_now=.25, buyback_price=.1)).wants
        return {k: x.power_w if x.mode is Mode.DISCHARGE else 0 for k, x in got.items()}
    assert orders(90.0, 40.0)["b"] < orders(90.0, 40.0)["a"] and orders(40.0, 90.0)["a"] < orders(40.0, 90.0)["b"]


def test_charging_under_the_export_limit_is_not_split_again_at_every_reading():
    """Two batteries traded some 100 W to and fro every other minute, all day (#1168)."""
    def split(cur, room, held=("a", "b"), most=None):
        chargers = [(k, float(c), 6000, float(r)) for k, c, r in zip("ab", cur, room)]
        return _guarded({}, {}, chargers, set(held), most=most)[1]
    assert split((1600, 1400), (1500, 1500)) == {"a": 1600, "b": 1400}
    assert split((2100, 900), (1500, 1500)) == {"a": 1500, "b": 1500}               # far from fair now
    assert split((1600, 1400), (1500, 1500), most=2000) == {"a": 1000, "b": 1000}   # less than that is allowed in all: split again
    assert split((1100, 900), (1500, 1500), most=2000) == {"a": 1100, "b": 900}     # what the limit cuts it to is what is kept
    assert split((1600, 1400), (1500, 1500), held=("a",)) == {"a": 1600}            # one that only charges by itself is no part of it
    chargers = [("a", 1600.0, 6000, 1500.0), ("b", 1400.0, 6000, 1500.0)]
    assert _guarded({}, {}, chargers, {"a", "b"}, grid=-1925.0)[1] == {"a": 1750, "b": 1750}     # more to take in


@pytest.mark.parametrize("mode", ["charge", "discharge"])
def test_a_schedules_total_is_not_split_again_at_every_reading(mode):
    """Two batteries under one total power traded some 100 W every minute as they came near full, or empty (#1168)."""
    from datetime import datetime, time, timezone

    from core.engine import DevIn, Settings, World, compute
    from core.models import Actual, Capabilities, Desired, DeviceConfig, Mode
    from core.schedule import ScheduleEntry
    m = Mode(mode)

    def told(socs, now):
        level = [s if m is Mode.DISCHARGE else 100 - s for s in socs]
        devs = [DevIn(DeviceConfig(k, k, "x", Capabilities(10000, 3000, 3000, 2)),
                      Actual(True, soc=float(s), power_w=float(p if m is Mode.CHARGE else -p), mode=m if p else Mode.AUTO, set_power_w=p), commanded=m if p else None)
                for k, s, p in zip("ab", level, now)]
        w = World(datetime(2026, 6, 1, 12, tzinfo=timezone.utc), devs, Settings(), grid_w=0.0,
                  schedules=[ScheduleEntry("s", frozenset(), time(0), time(0), Desired(m), all_day=True, total_power_w=2400)])
        got = compute(w).wants
        return got["a"].power_w, got["b"].power_w
    assert told((10, 10), (0, 0)) == (1200, 1200)
    assert told((9, 10), (1200, 1200)) == told((10, 9), (1200, 1200)) == (1200, 1200)
    assert told((10, 30), (1200, 1200)) == (600, 1800)                              # far from fair: split again
    assert told((9, 10), (1200, 0)) != (1200, 0) and sum(told((9, 10), (1200, 0))) == 2400


def _run(soc, prices):
    """Two batteries on a 3 kW limit, one of which picks its own rate, planned again every minute until the deadline: (levels, changes)."""
    slots = [Slot(NOW + i * HALF, NOW + (i + 1) * HALF, prices(i)) for i in range(12)]
    soc, on, changes = {"set": soc[0], "own": soc[1]}, {"set": 3000}, 0
    for minute in range(360):
        now = NOW + timedelta(minutes=minute)
        needs = [Need(d, int(soc[d]), 6000, 3000, 100, fixed_rate=d == "own", charging=d in on, set_w=on.get(d, 0)) for d in soc]
        allocs, _ = plan_charge(now, slots[-1].end, needs, slots, 3000)
        new = {d: w for d in soc if (w := power_now(allocs, d, now))}
        assert sum(new.values()) <= 3000
        changes += set(new) != set(on)
        on = new
        for d, w in on.items():
            soc[d] = min(100.0, soc[d] + w / 60 * 0.92 / 60)
    return soc, changes


def test_a_battery_that_picks_its_own_rate_does_not_trade_places_with_another_at_every_step():
    """Whole half-hours were counted in the cost though it stops at its target, so the cheapest way of sharing changed all day (#1170)."""
    soc, changes = _run((38.0, 55.0), lambda i: 0.10 + 0.02 * (i // 2))
    assert min(soc.values()) > 99.5 and changes <= 4, (soc, changes)          # (it was 9)


@pytest.mark.parametrize("start", [(20.0, 20.0), (44.0, 47.0), (30.0, 62.0)])
def test_the_limit_is_not_half_used_while_another_battery_goes_short(start):
    """Half power through the half-hour, though the other could only start once this one is done: it ended short of its target (#1171)."""
    soc, _ = _run(start, lambda i: 0.30 - 0.01 * (i // 2))
    assert min(soc.values()) > 99.5, soc


def test_one_goes_flat_out_now_where_another_would_end_short_and_leaves_what_others_have_booked():
    needs = [Need("set", 87, 6000, 3000, 100, charging=True, set_w=1700), Need("own", 67, 6000, 3000, 100, fixed_rate=True)]
    two = SLOTS[8:10]
    allocs, unmet = plan_charge(two[0].start, two[1].end, needs, two, 3000)
    mine = next(a for a in allocs if a.device_id == "set")
    assert unmet and mine.power_w == 3000 and mine.end == two[0].end          # (whole half-hours: the engine looks for what follows on)
    allocs, unmet = plan_charge(two[0].start, two[1].end, needs, two, 3000, left={two[0].start: 2000})
    assert unmet and power_now(allocs, "set", two[0].start) == 2000


def test_what_a_plan_costs_counts_no_more_than_the_battery_takes():
    whole = [Alloc("own", s.start, s.end, 3000, s.price) for s in (SLOTS[8], SLOTS[7])]       # 0.07, and 0.30 before it
    assert _cost(whole, None) == pytest.approx(1.5 * 0.37)
    assert _cost(whole, None, {"own": 2000.0}) == pytest.approx(1.5 * 0.30 + 0.5 * 0.07)


@pytest.mark.parametrize("spread", [False, True])
def test_two_alike_do_not_take_turns_when_a_cheaper_hour_comes_later(spread):
    """What is charging had first pick of the cheap hours too, so this half-hour went to the other, at every cycle (#1172)."""
    slots = [Slot(NOW + i * HALF, NOW + (i + 1) * HALF, 0.07 if i >= 6 else 0.28) for i in range(9)]
    soc, on, changes = {"a": 65.0, "b": 53.0}, {}, 0
    for minute in range(0, 180, 5):
        now = NOW + timedelta(minutes=minute)
        needs = [Need(d, int(soc[d]), 16000, 5000, 100, charging=d in on, set_w=on.get(d, 0)) for d in soc]
        allocs, _ = plan_charge(now, slots[-1].end, needs, slots, 5000, spread=spread)
        new = {d: w for d in soc if (w := power_now(allocs, d, now))}
        changes += len(set(new) ^ set(on))
        on = new
        for d, w in on.items():
            soc[d] = min(100.0, soc[d] + w / 12 * 0.92 / 160)
    assert changes <= 4, (changes, soc)


def _turns(prices, first, level, prio, minutes, limit=3000, target=90, end=6):
    """Who charges, minute by minute, where there is room for one: "a" picks its own rate, "b" is told its power."""
    at = datetime(2026, 12, 2, 3, 30, tzinfo=timezone.utc)
    slots = [Slot(at + HALF * i, at + HALF * (i + 1), p) for i, p in enumerate(prices)]
    on, level, seen = first, dict(level), []
    for m in minutes:
        now = at + timedelta(minutes=m)
        needs = [Need(k, float(int(v)), 5000, 3000, target, fixed_rate=k == "a", charging=k == on, set_w=3000 if k == on else 0, priority=prio[k]) for k, v in level.items()]
        allocs, _ = plan_charge(now, at.replace(hour=end, minute=0), needs, slots, limit)
        now_on = [k for k in level if power_now(allocs, k, now)]
        assert len(now_on) == 1 and sum(a.power_w for a in allocs if a.start <= now < a.end) <= limit, allocs
        on = now_on[0]
        seen.append(on)
        level[on] += 3000 * 0.95 / 60 / 5000 * 100
    return "".join(seen)


def test_batteries_that_do_not_all_fit_do_not_take_turns():
    """Every step of a level read in whole per cent moved what each needs, and with it who charges now (#1349)."""
    prices = (0.059, 0.079, 0.084, 0.219, 0.18)
    seen = _turns(prices, "a", {"a": 60.84, "b": 40.32}, {"a": 0, "b": 0}, range(23, 30))
    assert len(set(seen)) == 1, seen
    # one put before another too: it takes its place at the quarter of an hour, not in the middle of it
    seen = _turns((0.2, 0.2), "a", {"a": 14.0, "b": 65.0}, {"a": 1, "b": 0}, range(3, 20), target=80, end=4)
    assert seen[:12] == "a" * 12 and "b" in seen[12:14], seen


def test_what_charges_keeps_its_power_when_it_goes_on():
    """Its part of the limit, not all of it: the rest is for the others (#1349)."""
    now = datetime(2026, 12, 2, 3, 40, tzinfo=timezone.utc)
    slots = [Slot(now - timedelta(minutes=10) + HALF * i, now - timedelta(minutes=10) + HALF * (i + 1), 0.1) for i in range(5)]
    needs = [Need("a", 20, 10000, 3000, 90, charging=True, set_w=1000, priority=1), Need("b", 20, 10000, 3000, 90)]
    allocs, _ = _plan(now, slots[-1].end, needs, slots, 3000, 0.92, share=False, keep=True)
    assert (power_now(allocs, "a", now), power_now(allocs, "b", now)) == (1000, 2000)
    later = now + HALF
    assert (power_now(allocs, "a", later), power_now(allocs, "b", later)) == (0, 3000)            # from the next half-hour on, by priority
