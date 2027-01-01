"""Energy that would only go round between the batteries, or out and back in, with the losses (#821), and peak shaving that
cuts down a battery already covering the house (#822)."""
from dataclasses import replace
from datetime import datetime, time, timedelta, timezone

import pytest

from core.dayplan import plan_day
from core.engine import DevIn, Settings, World, compute
from core.goals import Goal
from core.models import Actual, Capabilities, Desired, DeviceConfig, Mode
from core.rates import RateTable, Slot
from core.schedule import ScheduleEntry

T0 = datetime(2026, 11, 3, 22, tzinfo=timezone.utc)
CHEAP = "held: another battery is charging from the grid, and would take it from this one"
GOAL = "held: its goal would only buy the charge back at this price or more"


def dev(did="a", soc=50.0, power=0.0, commanded=None, cap=10000, pv=None, modes=frozenset(Mode), **extra):
    return DevIn(DeviceConfig(did, did, "x", Capabilities(cap, 3000, 3000, 10, modes, True), extra={"control_enabled": True, **extra}),
                 Actual(online=True, soc=soc, power_w=power, pv_w=pv, mode=commanded or Mode.AUTO), controllable=True,
                 release_pending=commanded is not None, commanded=commanded)


def table(price):
    return RateTable([Slot(T0 + timedelta(minutes=30 * i), T0 + timedelta(minutes=30 * i + 30), price(T0 + timedelta(minutes=30 * i))) for i in range(96)], None, None)


GO = table(lambda t: .07 if t.hour < 5 else .28)
FLAT = table(lambda t: .25)


def world(devs, at=T0, rates=GO, **kw):
    now = rates.price_at(at)
    kw.setdefault("settings", Settings())
    kw.setdefault("grid_w", 400.0)
    later = max(s.price for s in rates.slots_between(at, at + timedelta(hours=6)))
    return World(now=at, devices=devs, rates=rates, price_now=now, price_later_max=later, buyback_price=.07 if rates is GO else .25, **kw)


def test_a_full_battery_does_not_feed_the_ones_charging_from_the_grid():
    two = T0 + timedelta(hours=4)                          # 02:00, the cheap hours
    goal = [Goal("g", frozenset({"a"}), 90, time(7))]
    r = compute(world([dev("a", 40), dev("b", 95)], two, goals=goal))
    assert r.wants["a"].mode is Mode.CHARGE and r.wants["b"] == Desired(Mode.HOLD) and r.reasons["b"] == CHEAP
    # a schedule's charging, and a backup reserve's, the same; a solar-only schedule's and an override's not
    for source, held in (("grid", True), ("both", True), ("solar", False)):
        s = [ScheduleEntry("s", frozenset({"a"}), time(1), time(4), Desired(Mode.CHARGE, 2000), source=source)]
        assert ("b" in compute(world([dev("a", 40), dev("b", 95)], two, schedules=s)).wants) is held, source
    assert compute(world([dev("a", 20), dev("b", 95)], two, backup_active=True)).reasons["b"] == CHEAP
    assert "b" not in compute(world([dev("a", 40), dev("b", 95)], two, overrides={"a": Desired(Mode.CHARGE, 2000)})).wants
    # at a dear price, with nothing dearer to come, it had better run the house
    late = [Goal("g", frozenset({"a"}), 90, time(7))]
    r = compute(world([dev("a", 40), dev("b", 95)], T0 + timedelta(hours=7.5), goals=late))
    assert r.wants["a"].mode is Mode.CHARGE and "b" not in r.wants
    # with some sun of its own as well, all of it used (#1371); not where the inverter has no room for it, nor an empty one
    assert compute(world([dev("a", 40), dev("b", 95, pv=500.0)], two, goals=goal)).wants["b"] == Desired(Mode.HOLD)
    assert "b" not in compute(world([dev("a", 40), dev("b", 95, pv=2900.0)], two, goals=goal)).wants
    assert "b" not in compute(world([dev("a", 40), dev("b", 10)], two, goals=goal)).wants


@pytest.mark.parametrize("held,surplus,hold", [(False, 2900, True), (False, 2980, False), (True, 2980, True), (True, 3100, False)])
def test_beside_grid_charging_it_is_released_only_for_solar_the_charging_does_not_take(held, surplus, hold):
    two = T0 + timedelta(hours=4)
    r = compute(world([dev("a", 40), dev("b", 95, commanded=Mode.HOLD if held else None)], two, goals=[Goal("g", frozenset({"a"}), 90, time(7))],
                      grid_w=-float(surplus)))
    assert r.wants["a"].power_w == 3000 and (r.wants.get("b") == Desired(Mode.HOLD)) is hold, r


def test_a_battery_at_its_goal_is_kept_there_when_nothing_clearly_cheaper_comes_before_it_is_due():
    goal = [Goal("g", frozenset(), 80, time(7))]
    for soc in (79.0, 80.0):
        assert compute(world([dev(soc=soc)], rates=FLAT, goals=goal)).reasons["a"] == GOAL, soc
    assert "a" not in compute(world([dev(soc=85)], rates=FLAT, goals=goal)).wants            # more than the goal asks: used
    assert "a" not in compute(world([dev(soc=80)], rates=GO, goals=goal)).wants              # the cheap hours are still to come
    assert "a" not in compute(world([dev(soc=80)], rates=FLAT, goals=goal, grid_w=-900.0)).wants       # spare solar: taken in
    slightly = table(lambda t: .25 if t < T0 + timedelta(hours=1) else .24)
    assert compute(world([dev(soc=80)], rates=slightly, goals=goal)).reasons["a"] == GOAL    # 4 % cheaper later: the losses are more
    # below a reserve raised for a dull day, the same
    assert compute(world([dev(soc=20)], rates=FLAT, goals=[Goal("g", frozenset(), 20, time(7))], reserve_floor_pct=35)).reasons["a"] == "held at the reserve of 35%"
    # cheaper hours to come, but the goal needs all of them: what is given now would be bought back now as well
    full = [Goal("g", frozenset(), 100, time(1))]
    ends = table(lambda t: .28 if t < T0 + timedelta(hours=2) else .07)
    w = world([dev(soc=60, cap=10000)], rates=ends, goals=full)      # 4 kWh needed, 3 to come in the cheap hour: the rest is
    assert compute(w).reasons["a"] == GOAL                           # bought just before that, and nothing given away until then (#1018)
    assert compute(replace(w, now=T0 + timedelta(minutes=95))).wants["a"].mode is Mode.CHARGE
    r = compute(world([dev(soc=72.6, cap=10000)], rates=ends, goals=full))
    assert r.reasons["a"] == GOAL and r.wants["a"].mode is Mode.HOLD, r


def test_what_buying_back_costs_goes_by_the_batteries_own_round_trip():
    """#880: with 60 % coming back, a kWh given away now and bought back for 0.20 costs 0.33."""
    goal = [Goal("g", frozenset(), 80, time(7))]
    w = world([dev(soc=80)], rates=table(lambda t: .25 if t < T0 + timedelta(hours=1) else .20), goals=goal)
    assert "a" not in compute(w).wants
    assert compute(replace(w, round_trip=.6)).reasons["a"] == GOAL
    # selling: down to the floor while it pays to buy it back in the night, else only to what the goal asks for
    w = replace(world([dev(soc=90)], settings=Settings(export_discharge=True), goals=goal, export_price_now=.1), buyback_price=.05)
    assert compute(w).wants["a"].reserve_soc == 10 and compute(replace(w, round_trip=.6)).wants["a"].reserve_soc == 80
    # and no selling at all, nor sun sent out, where even the cheapest price is not worth it
    assert compute(replace(w, goals=[])).wants["a"].mode is Mode.DISCHARGE
    assert "a" not in compute(replace(w, goals=[], round_trip=.4)).wants


def test_paid_export_keeps_what_the_goal_would_buy_back_dearer():
    st, goal = Settings(export_discharge=True), [Goal("g", frozenset(), 80, time(23, 30))]
    r = compute(world([dev(soc=90)], settings=st, goals=goal, export_price_now=.2, export_better=True))
    assert r.wants["a"].mode is Mode.DISCHARGE and r.wants["a"].reserve_soc == 80 and "down to 80%" in r.reasons["a"]
    assert compute(world([dev(soc=81.5)], settings=st, goals=goal, export_price_now=.2, export_better=True)).wants.get("a", Desired(Mode.AUTO)).mode is not Mode.DISCHARGE
    # due in the morning: bought back at 0.07 in the night, so it is sold down to its floor. The same with prices in pence
    goal = [Goal("g", frozenset(), 80, time(7))]
    w = world([dev(soc=90)], settings=st, goals=goal, export_price_now=.2, export_better=True)
    assert compute(w).wants["a"].reserve_soc == 10
    pence = table(lambda t: 7.0 if t.hour < 5 else 28.0)
    assert compute(replace(w, rates=pence, price_scale=.01)).wants["a"].reserve_soc == 10


def test_peak_shaving_leaves_a_battery_alone_that_covers_the_house_by_itself():
    st = Settings(import_limit_w=3000, peak_shaving=True)
    busy = world([dev(soc=67, power=-3000.0)], settings=st, grid_w=0.0)
    assert compute(busy).wants == {}                                                         # was: cut down to 150 W, 2850 W imported
    r = compute(replace(busy, grid_w=2900.0, devices=[dev(soc=67, power=-1000.0)]))
    assert r.reasons["a"] == "peak shaving" and r.wants["a"].power_w == 1050
    assert compute(replace(busy, grid_w=2600.0, devices=[dev(soc=67, power=-1000.0, commanded=Mode.DISCHARGE)])).wants["a"].power_w == 750


def test_peak_shaving_does_not_discharge_one_battery_for_anothers_grid_charging():
    st = Settings(import_limit_w=3000, peak_shaving=True)
    two, goal = T0 + timedelta(hours=4), [Goal("g", frozenset({"a"}), 100, time(7))]
    r = compute(world([dev("a", 10, 2600.0, Mode.CHARGE), dev("b", 95)], two, settings=st, goals=goal, grid_w=3000.0))
    assert r.wants["a"].power_w == 2600 and r.wants["b"] == Desired(Mode.HOLD)
    # it has just reached its goal and is still charging as this is read: that stops by itself
    r = compute(world([dev("a", 100, 2600.0, Mode.CHARGE), dev("b", 95)], two, settings=st, goals=goal, grid_w=3000.0))
    assert "b" not in r.wants
    # the house alone is over it: shaved
    r = compute(world([dev("a", 10, 0.0), dev("b", 95)], two, settings=st, goals=goal, grid_w=4000.0))
    assert r.wants["b"].mode is Mode.DISCHARGE and r.reasons["b"] == "peak shaving"


def test_charging_cut_to_next_to_nothing_is_not_started():
    s = [ScheduleEntry("s", frozenset(), time(1), time(4), Desired(Mode.CHARGE, 2000))]
    two = T0 + timedelta(hours=4)
    for commanded, mode in ((None, Mode.HOLD), (Mode.CHARGE, Mode.CHARGE)):
        r = compute(world([dev(soc=40, commanded=commanded)], two, settings=Settings(import_limit_w=3000), schedules=s, grid_w=2960.0))
        assert r.wants["a"].mode is mode, commanded
    s = [replace(s[0], desired=Desired(Mode.CHARGE, 60))]                      # asked for that little: done
    assert compute(world([dev(soc=40)], two, settings=Settings(import_limit_w=3000), schedules=s)).wants["a"].power_w == 60


def test_solar_charging_starts_at_100_w_and_goes_on_down_to_30():
    s = [ScheduleEntry("s", frozenset(), time(0), time(23, 59), Desired(Mode.CHARGE, 2000), source="solar")]
    assert compute(world([dev(soc=40)], schedules=s, grid_w=-90.0)).wants["a"].mode is Mode.HOLD
    assert compute(world([dev(soc=40)], schedules=s, grid_w=-110.0)).wants["a"].power_w == 110
    on = dev(soc=40, power=60.0, commanded=Mode.CHARGE)
    on = replace(on, actual=replace(on.actual, set_power_w=60))
    assert compute(world([on], schedules=s, grid_w=0.0)).wants["a"].power_w == 60


def test_the_day_plan_does_not_keep_back_what_it_plans_for_this_very_half_hour():
    slots = [Slot(T0 + timedelta(minutes=30 * i), T0 + timedelta(minutes=30 * i + 30), .25 if i < 4 else .07) for i in range(8)]
    p = plan_day(T0, slots, None, lambda a, h: 2500 * h, 300, 0)
    assert round(p.slots[0].house_wh) == 300 and not p.hold_now               # 300 Wh left, all for now
    dear = [replace(s, price=.4) if i == 3 else s for i, s in enumerate(slots)]
    assert plan_day(T0, dear, None, lambda a, h: 2500 * h, 300, 0).hold_now   # planned for a dearer one: held


def _dev(i, soc, power=0.0, commanded=None, **act):
    return DevIn(DeviceConfig(i, i, "x", Capabilities(10000, 3000, 3000, 10, frozenset(Mode), True), extra={"control_enabled": True}),
                 Actual(online=True, soc=soc, power_w=power, **act), controllable=True, commanded=commanded, release_pending=commanded is not None)


def _wants(devs, grid, settings=None, goals=(), price=.25, **kw):
    slots = RateTable([Slot(T0 + timedelta(minutes=30 * i), T0 + timedelta(minutes=30 * i + 30), price) for i in range(96)], None, None)
    return compute(World(now=T0, devices=devs, settings=settings or Settings(), rates=slots, goals=list(goals), price_now=price,
                         price_later_max=price, buyback_price=price, grid_w=grid, **kw))


def test_a_battery_is_not_held_for_charging_that_the_import_limit_leaves_no_room_for():
    """Nothing is bought then, and the house over its limit needs what the other battery can give (#821)."""
    soon = Goal("g", frozenset({"a"}), 90, (T0 + timedelta(hours=2)).time())
    # (b has no discharge command, as an EcoFlow: peak shaving cannot use it, its own control can)
    b = _dev("b", 80)
    b = replace(b, config=replace(b.config, caps=replace(b.config.caps, supported_modes=frozenset(Mode) - {Mode.DISCHARGE})))
    for house, shave, held in ((500.0, True, True), (4500.0, True, False), (4500.0, False, True)):
        r = _wants([_dev("a", 40), b], house, Settings(import_limit_w=3000, peak_shaving=shave), [soon])
        assert r.reasons.get("b", "").startswith("held: another battery is charging") is held, (house, r.reasons)
        assert (r.wants["a"].mode is Mode.CHARGE) is (house < 3000)


def test_a_battery_told_to_discharge_goes_on_to_the_level_itself():
    """Started above 12 % and stopped at 12 %, it did both in turn (#821)."""
    def sells(soc, commanded):
        r = _wants([_dev("a", soc, commanded=commanded)], 300.0, grid_event=True)
        return "a" in r.wants and r.wants["a"].mode is Mode.DISCHARGE
    assert [sells(s, None) for s in (13, 12, 11)] == [True, False, False]
    assert [sells(s, Mode.DISCHARGE) for s in (12, 11, 10)] == [True, True, False]


def test_solar_charging_just_told_to_start_is_not_stopped_by_a_reading_behind():
    """60 W of spare sun: not worth starting for, but a battery already told to charge goes on (#821)."""
    sunny = Goal("g", frozenset(), 90, (T0 + timedelta(hours=2)).time(), source="solar")
    for commanded, charges in ((None, False), (Mode.CHARGE, True)):
        r = _wants([_dev("a", 40, commanded=commanded)], -60.0, goals=[sunny])
        assert ("a" in r.wants and r.wants["a"].mode is Mode.CHARGE) is charges, commanded


def test_a_selling_battery_over_the_export_limit_is_trimmed_before_it_is_charged():
    """Its reading a cycle behind (still 0 W) made it swing between full charge and full discharge under an export limit (#819)."""
    limit = Settings(export_limit_w=1000)
    for commanded, charges in ((Mode.DISCHARGE, False), (Mode.HOLD, True)):
        r = _wants([_dev("a", 50, commanded=commanded)], -3000.0, limit, grid_event=True)
        assert (r.wants["a"].mode is Mode.CHARGE) is charges, (commanded, r.wants)
        assert charges or r.wants["a"].mode is Mode.HOLD


@pytest.mark.parametrize("behind", [0, 1])
def test_two_batteries_share_the_room_under_the_import_limit_without_swinging(behind):
    """A meter one reading behind showed each change as room once more: charging and hold in turn, all night (#823)."""
    goal, told, meter, seen = Goal("g", frozenset(), 100, (T0 + timedelta(hours=9)).time()), [0, 0], [300.0], []
    for k in range(80):
        house = 300 + (2000 if 40 <= k < 50 else 0)               # (a kettle's worth on top, and off again)
        devs = [_dev(d, 40, float(told[i]), Mode.CHARGE if told[i] else Mode.HOLD, mode=Mode.CHARGE if told[i] else Mode.HOLD,
                     set_power_w=told[i] or None) for i, d in enumerate("ab")]
        r = _wants(devs, meter[-1 - min(behind, len(meter) - 1)], Settings(import_limit_w=4500), [goal])
        told = [(3000 if w.power_w is None else w.power_w) if (w := r.wants[d]).mode is Mode.CHARGE else 0 for d in "ab"]
        meter.append(house + sum(told))
        seen.append(tuple(told))
    for part in (seen[25:40], seen[70:]):
        assert all(4100 <= sum(x) <= 4230 and min(x) > 1000 for x in part), part
    assert sum((a[1] > 0) is not (b[1] > 0) for a, b in zip(seen, seen[1:])) <= 4, seen


@pytest.mark.parametrize("behind,slow", [(0, 0), (1, 0), (1, 1)])
def test_selling_settles_under_the_export_limit_with_a_meter_and_a_battery_that_are_late(behind, slow):
    """The same on the way out: hold and full discharge in turn, over the limit every other time (#823)."""
    sent, meter, does = [{"a": 0, "b": 0}], [300.0], {"a": 0, "b": 0}
    for k in range(80):
        house = 300 + (1500 if 40 <= k < 50 else 0)
        devs = [_dev(d, 80, -float(does[d]), Mode.DISCHARGE if sent[-1][d] else Mode.HOLD, mode=Mode.DISCHARGE if does[d] else Mode.HOLD,
                     set_power_w=does[d] or None) for d in "ab"]
        r = _wants(devs, meter[-1 - min(behind, len(meter) - 1)], Settings(export_limit_w=1500), grid_event=True)
        sent.append({d: w.power_w if (w := r.wants[d]).mode is Mode.DISCHARGE else 0 for d in "ab"})
        does = {"a": sent[-1 - slow]["a"], "b": sent[-1]["b"]}
        meter.append(house - sum(does.values()))
    for part in (meter[26:40], meter[72:]):
        assert all(-1500 <= x <= -1300 for x in part), part
    assert sum((x[d] > 0) is not (y[d] > 0) for x, y in zip(sent[25:], sent[26:]) for d in "ab") <= 4, sent


def test_a_battery_slow_to_stop_does_not_count_as_told_to_discharge():
    """Told to hold but still giving 600 W: more room is taken up from the 700 W asked for last time, not from what both do now (#823)."""
    a = _dev("a", 80, -600.0, Mode.HOLD, mode=Mode.DISCHARGE, set_power_w=600)
    b = _dev("b", 80, -700.0, Mode.DISCHARGE, mode=Mode.DISCHARGE, set_power_w=700)
    r = _wants([a, b], -700.0, Settings(export_limit_w=1500), grid_event=True)
    # room: 1300 W now + (95 % of 1500 W - 700 W going out) = 2025 W; halfway there from 700 W
    assert sum(w.power_w or 0 for w in r.wants.values()) in (1362, 1363), r.wants


def test_one_export_price_all_day_does_not_stop_and_start_selling():
    """Now and later are worth the same but for the rounding of the sums: selling stopped for a cycle now and then (#820)."""
    slots = [Slot(T0 + timedelta(minutes=30 * i), T0 + timedelta(minutes=30 * i + 30), .07 if i == 6 else .28) for i in range(48)]
    for load in (290, 317, 400, 700):
        plans = [plan_day(T0 + timedelta(seconds=10 * k), slots, lambda t: .3, lambda a, h, w=load: w * h, 1300, 7200) for k in range(150)]
        # the same energy in what is left of this half-hour: more power each time, and never none
        assert all(2500 < a.export_now_w <= b.export_now_w for a, b in zip(plans, plans[1:])), (load, [p.export_now_w for p in plans])


def test_a_moment_of_import_does_not_hold_batteries_that_are_storing_spare_sun():
    """600 W of sun going in, and 120 W of import for one reading (a cloud, a kettle): all were held, and let go again (#821)."""
    for grid, commanded, held in ((120.0, None, False), (120.0, Mode.HOLD, True), (280.0, None, True)):
        r = _wants([_dev("a", 50, 700.0, commanded), _dev("b", 50, 0.0, commanded)], grid, Settings(save_for_peak=True), cheap_now=True)
        assert ("b" in r.wants and r.wants["b"].mode is Mode.HOLD) is held, (grid, commanded, r.reasons)


def test_a_solar_goal_is_not_started_for_its_last_point():
    """At 99 % it was told to charge and handed back in turn with every cloud: its own control takes the last point in (#821)."""
    sunny = Goal("g", frozenset(), 100, (T0 + timedelta(hours=2)).time(), source="solar")
    for soc, commanded, charges in ((98, None, True), (99, None, False), (99, Mode.CHARGE, True)):
        r = _wants([_dev("a", soc, commanded=commanded)], -800.0, goals=[sunny])
        assert ("a" in r.wants and r.wants["a"].mode is Mode.CHARGE) is charges, (soc, commanded)


def test_a_battery_that_only_charges_flat_out_still_gets_its_room_beside_another():
    """It starts only with room for all of its power: offered half of what is free, it would wait for ever (#823)."""
    b = _dev("b", 40, commanded=Mode.HOLD)
    b = replace(b, config=replace(b.config, caps=replace(b.config.caps, power_control=False)))
    a = _dev("a", 40, 3000.0, Mode.CHARGE, mode=Mode.CHARGE, set_power_w=3000)
    goal = Goal("g", frozenset(), 100, (T0 + timedelta(hours=2)).time())
    r = _wants([a, b], 3300.0, Settings(import_limit_w=6500), [goal])
    assert r.wants["b"].mode is Mode.CHARGE, r.wants


def test_selling_beside_a_goal_starts_with_clearly_room_to_buy_it_back():
    """One cheap half-hour before the goal: from the level where it is just full, each point of sun started selling for one cycle (#820)."""
    slots = RateTable([Slot(T0 + timedelta(minutes=30 * i), T0 + timedelta(minutes=30 * i + 30), .07 if i == 4 else .28) for i in range(16)], None, None)
    goal = Goal("g", frozenset(), 60, (T0 + timedelta(hours=6)).time())

    def sells(soc, commanded):
        r = compute(World(now=T0, devices=[_dev("a", soc, commanded=commanded)], settings=Settings(export_discharge=True), rates=slots, goals=[goal],
                          price_now=.28, price_later_max=.28, buyback_price=.07, export_price_now=.2, grid_w=300.0))
        return "a" in r.wants and r.wants["a"].mode is Mode.DISCHARGE
    starts = min(s for s in range(30, 60) if sells(s, None))
    goes_on = min(s for s in range(30, 60) if sells(s, Mode.DISCHARGE))
    assert 2 <= starts - goes_on <= 5, (starts, goes_on)


def test_a_full_battery_that_stays_held_does_not_take_the_margin_from_the_others():
    """100 W of spare sun, the line for a held battery being 150 W and for one that is not 50 W: each has its own (#821)."""
    r = _wants([_dev("a", 100, commanded=Mode.HOLD), _dev("b", 50)], -100.0, Settings(save_for_peak=True), cheap_now=True)
    assert r.wants["a"].mode is Mode.HOLD and "b" not in r.wants, r.reasons


def test_charging_is_not_started_for_the_margin_under_the_export_limit():
    """1450 W going out with a limit of 1500 W: 25 W of charging was started and stopped again with every cloud (#819)."""
    for grid, commanded, charges in ((-1450.0, None, False), (-1600.0, None, True), (-1450.0, Mode.CHARGE, True)):
        r = _wants([_dev("a", 50, 200.0 if commanded else 0.0, commanded)], grid, Settings(export_limit_w=1500))
        assert ("a" in r.wants and r.wants["a"].mode is Mode.CHARGE) is charges, (grid, commanded, r.wants)


def test_a_little_sun_on_one_battery_does_not_let_the_others_go():
    """What a battery's own panels give it never reaches the house: with the house importing there is none to spare (#1157)."""
    goal = [Goal("g", frozenset({"a"}), 80, time(7))]
    sunny = dev("b", 60, power=400.0, pv=400.0)
    kw = {"rates": FLAT, "goals": goal}
    assert compute(world([dev(soc=80), sunny], grid_w=3500.0, **kw)).reasons["a"] == GOAL
    assert "a" not in compute(world([dev(soc=80), sunny], grid_w=-600.0, **kw)).wants         # the house has solar over: let go
    assert "a" not in compute(world([dev(soc=80), sunny], grid_w=None, **kw)).wants           # no meter to tell: let go too
    assert "a" not in compute(world([dev(soc=80, pv=400.0), sunny], grid_w=3500.0, **kw)).wants      # its own panels: left to them


def test_the_planned_hold_does_not_come_and_go_within_a_half_hour():
    """What is left over covers about half of this half-hour: held, it stays held until clearly more is covered (#1158)."""
    dear = RateTable([Slot(T0 + timedelta(minutes=30 * i), T0 + timedelta(minutes=30 * i + 30), .25 if i < 2 else .4 if i < 4 else .07) for i in range(48)], None, None)
    soc, told, changes = 10 + (2 * 1250 + 700) / 100, None, 0
    for k in range(29 * 6):
        at = T0 + timedelta(seconds=10 * k)
        plan = plan_day(at, dear.slots_between(at, at + timedelta(hours=24)), None, lambda a, h: 2500 * h, (soc - 10) * 100, 0)
        want = compute(world([dev(soc=soc, power=0.0 if told else -2500.0, commanded=told)], at, dear, grid_w=2500.0 if told else 0.0,
                             settings=Settings(hold_for_dearer=True), day_plan=plan)).wants.get("a")
        now = Mode.HOLD if want is not None and want.mode is Mode.HOLD else None
        changes, told = changes + (now is not told), now
        soc -= 0 if now else 2500 / 360 / 100
    assert 1 <= changes <= 8, changes
