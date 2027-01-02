"""Batteries beside one that sells its stored energy (paid export, a grid event), and spare solar meanwhile (#818, #819, #820)."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from core.dayplan import DayPlan, PlanSlot, plan_day
from core.engine import NO_ROOM, DevIn, Settings, World, compute
from core.goals import Goal
from core.grid import export_guard
from core.models import Actual, Capabilities, Desired, DeviceConfig, Mode
from core.rates import RateTable, Slot
from core.schedule import ScheduleEntry
from datetime import time

T0 = datetime(2026, 6, 2, 12, tzinfo=timezone.utc)
PRICES = [Slot(T0 + timedelta(minutes=30 * i), T0 + timedelta(minutes=30 * i + 30), .25 if i < 24 else .08) for i in range(48)]


def run(soc, sun=0.0, load=300.0, minutes=30, plan=False, event=False, limit=None, caps=None, price=.2):
    """The batteries under compute() every 10 seconds. Returns (mode changes, highest export after the first minute, Wh charged
    by each, Wh sent out, the last result)."""
    n, caps = len(soc), caps or Capabilities(10000, 3000, 3000, 10, frozenset(Mode), True)
    soc, last, held = list(soc), [(Mode.AUTO, 0.0)] * n, [False] * n
    grid, flips, most, charged, sent, r = load - sun, 0, 0.0, [0.0] * n, 0.0, None
    for k in range(minutes * 6):
        now = T0 + timedelta(seconds=10 * k)
        devs = [DevIn(DeviceConfig(str(i), str(i), "x", caps, extra={"control_enabled": True}),
                      Actual(online=True, soc=int(soc[i]), power_w=last[i][1], mode=last[i][0]), controllable=True,
                      release_pending=last[i][0] is not Mode.AUTO, commanded=last[i][0], guard_held=held[i]) for i in range(n)]
        dp = plan_day(now, [s for s in PRICES if s.end > now], lambda t: price, lambda a, h: load * h,
                      sum(max(0, int(s) - 10) * 100 for s in soc), 3000 * n, discharge_max_w=3000 * n) if plan else None
        r = compute(World(now=now, devices=devs, settings=Settings(export_discharge=not event, export_limit_w=limit), price_now=.25,
                          buyback_price=.08, export_price_now=price, export_better=True, grid_w=grid, grid_event=event, day_plan=dp))
        net, modes, power = load - sun, [], [0.0] * n
        for i in range(n):
            want = r.wants.get(str(i))
            modes.append(want.mode if want else Mode.AUTO)
            asked = 3000 if want is None or want.power_w is None else want.power_w
            power[i] = {Mode.CHARGE: asked, Mode.DISCHARGE: -asked}.get(modes[i], 0.0)
        for i in range(n):
            if modes[i] is Mode.AUTO:                    # its own control: the meter kept at zero
                x = -(net + sum(power))
                power[i] = max(-3000, min(3000, x)) if x > 0 or soc[i] > 10 else 0.0
            held[i] = r.guard_held.get(str(i), False)
            flips += modes[i] is not last[i][0]
            last[i] = (modes[i], power[i])
            soc[i] += power[i] / 360 / 100
            charged[i] += max(0.0, power[i]) / 360
        grid = net + sum(power)
        sent += max(0.0, -grid) / 360
        most = max(most, -grid) if k > 6 else most
    return flips, most, charged, sent, r


@pytest.mark.parametrize("event", [False, True])
def test_an_empty_battery_does_not_charge_from_what_another_sells(event):
    flips, _, charged, sent, r = run([90, 11], event=event)
    assert flips <= 2 and charged[1] == 0 and sent > 1300, (flips, charged, sent)
    assert r.reasons["1"] == "held: another battery is selling, and it would charge from that"
    # one that cannot be told to discharge (an EcoFlow), however full
    d = [DevIn(DeviceConfig(i, i, "x", Capabilities(10000, 3000, 3000, 10, m, True), extra={"control_enabled": True}),
               Actual(online=True, soc=80, power_w=0.0), controllable=True) for i, m in (("a", frozenset(Mode)), ("b", frozenset(Mode) - {Mode.DISCHARGE}))]
    r = compute(World(now=T0, devices=d, settings=Settings(export_discharge=True), price_now=.25, buyback_price=.08, export_price_now=.2,
                      grid_w=300.0, grid_event=event))
    assert r.wants["a"].mode is Mode.DISCHARGE and r.wants["b"].mode is Mode.HOLD
    # a house that takes all of what is sold, and more: nothing goes out, so the other is left alone
    assert "1" not in run([90, 11], load=5000, event=event, minutes=2)[4].wants


@pytest.mark.parametrize("pv,watts,held", [(1500, True, True), (2800, True, False), (1500, False, False)])
def test_a_battery_with_its_own_panels_does_not_store_what_it_then_sells(pv, watts, held):
    """At the level it may sell down to, its own sun goes straight out: stored first, it was sold again minutes later (#911).
    Near its inverter's limit, or held through its reserve (it charges all the same), it is left to charge."""
    caps = Capabilities(10000, 3000, 3000, 10, frozenset(Mode), watts)
    d = [DevIn(DeviceConfig("a", "a", "x", caps, extra={"control_enabled": True}), Actual(online=True, soc=13, power_w=0.0, pv_w=pv), controllable=True)]
    r = compute(World(now=T0, devices=d, settings=Settings(export_discharge=True), price_now=.25, buyback_price=.08, export_price_now=.2,
                      export_better=True, grid_w=300.0 - pv, export_keep_pct=12))
    assert (r.reasons.get("a") == "held: spare solar earns more going out now than stored") is held, r
    # beside one that sells, with sun of its own that the house takes: held as well, or it took in all that the other sells (#1370)
    two = [d[0], DevIn(DeviceConfig("b", "b", "x", replace(caps, power_control=True), extra={"control_enabled": True}), Actual(online=True, soc=80, power_w=0.0), controllable=True)]
    r = compute(World(now=T0, devices=two, settings=Settings(export_discharge=True), price_now=.25, buyback_price=.08, export_price_now=.2,
                      grid_w=100.0, export_keep_pct=13))
    assert r.wants["b"].mode is Mode.DISCHARGE and ("a" in r.wants) is held, r
    assert not held or r.wants["a"].mode is Mode.HOLD and r.reasons["a"] == "held: another battery is selling, and it would charge from that"


@pytest.mark.parametrize("sun", [800, 2500, 4000])
def test_spare_solar_goes_straight_out_while_selling_pays(sun):
    flips, _, charged, sent, r = run([13], sun=sun, minutes=60)
    assert flips <= 3 and sum(charged) < 100 and sent >= .95 * (sun - 300), (flips, charged, sent)
    assert r.reasons["0"] == "held: spare solar earns more going out now than stored"
    # not where buying it back costs more: with 30 % coming back, 0.08 is 0.27 (#880)
    d = [DevIn(DeviceConfig("a", "a", "x", Capabilities(10000, 3000, 3000, 10), extra={"control_enabled": True}), Actual(online=True, soc=12, power_w=0.0), controllable=True)]
    for back, held in ((.85, True), (.3, False)):
        w = World(now=T0, devices=d, settings=Settings(export_discharge=True), price_now=.25, buyback_price=.08, export_price_now=.2, grid_w=-float(sun), round_trip=back)
        assert ("a" in compute(w).wants) is held, back


def test_the_day_plan_stores_spare_solar_only_as_far_as_it_earns_more():
    # the evening at 0.25 is worth more than selling at 0.20: stored first, and only then sold, without going in and out all day
    flips, _, charged, sent, r = run([13], sun=2500, minutes=180, plan=True)
    assert flips <= 12 and 2000 < sum(charged) < 3500 and sent > 3500, (flips, charged, sent)
    assert r.reasons["0"].startswith("held: spare solar") or r.wants["0"].mode is Mode.DISCHARGE
    # selling does not pay: left to its own control, which stores all of it
    assert run([13], sun=2500, minutes=5, plan=True, price=.05)[4].wants == {}


def test_a_meter_one_reading_behind_does_not_release_a_held_battery():
    """The battery just held was keeping the meter at 0, and that is what a late reading still says."""
    def b(commanded, power, grid, event):
        caps = Capabilities(10000, 3000, 3000, 10, frozenset(Mode), True)
        d = [DevIn(DeviceConfig(i, i, "x", caps, extra={"control_enabled": True}), Actual(online=True, soc=s, power_w=p), controllable=True, commanded=c)
             for i, s, p, c in (("a", 80, power, None), ("b", 11, 0.0, commanded))]
        r = compute(World(now=T0, devices=d, settings=Settings(export_discharge=True), price_now=.25, buyback_price=.08, grid_event=event,
                          export_price_now=.2, grid_w=grid))
        return "b" in r.wants and r.wants["b"].mode is Mode.HOLD
    for event in (False, True):
        assert b(Mode.HOLD, -3000.0, 0.0, event) and not b(None, -3000.0, 0.0, event) and not b(Mode.HOLD, -3000.0, 200.0, event)


def test_the_day_plan_starts_selling_only_with_something_worth_sending_out():
    def told(out_wh, commanded):
        slot = PlanSlot(T0, T0 + timedelta(minutes=30), .25, .2, 150, 150, out_wh)
        d = DevIn(DeviceConfig("a", "a", "x", Capabilities(10000, 3000, 3000, 10, frozenset(Mode), True), extra={"control_enabled": True}),
                  Actual(online=True, soc=60, power_w=0.0), controllable=True, commanded=commanded)
        r = compute(World(now=T0, devices=[d], settings=Settings(export_discharge=True), price_now=.25, buyback_price=.08, export_price_now=.2,
                          grid_w=300.0, day_plan=DayPlan([slot], export_now_w=int(300 + 2 * out_wh))))
        return "a" in r.wants and r.wants["a"].mode is Mode.DISCHARGE
    assert told(250, None) and not told(100, None) and told(100, Mode.DISCHARGE)      # 2 % of 10 kWh starts it; once going, less goes on


NO_HOLD = Capabilities(10000, 3000, 3000, 10, frozenset({Mode.AUTO, Mode.CHARGE, Mode.DISCHARGE}), True)


@pytest.mark.parametrize("soc,sun", [([11], 2500), ([90, 11], 0), ([90, 11], 2500), ([90, 11.9], 800)])
def test_a_battery_that_cannot_be_held_is_charged_a_little_instead(soc, sun):
    """A Solis has no Hold: left to its own control it took in all that the other one sold, and sold it again (#1403)."""
    flips, _, charged, sent, r = run(soc, sun=sun, minutes=60, caps=NO_HOLD)
    last = str(len(soc) - 1)
    assert r.wants[last] == Desired(Mode.CHARGE, 100) and r.reasons[last].endswith("(it cannot hold: charging a little instead)")
    assert flips <= 3 and charged[-1] < 120 and sent > (sun - 300) * .95 + 2500 * (len(soc) - 1), (flips, charged, sent)


def test_a_battery_that_cannot_be_held_is_left_alone_where_that_helps_nothing():
    assert run([11], sun=2500, minutes=1, caps=replace(NO_HOLD, power_control=False))[4].wants == {}         # it would charge flat out
    assert run([11], sun=0, minutes=1, caps=NO_HOLD)[4].wants == {}                                          # nothing goes out
    for soc, kept in ((99.0, True), (100.0, False)):                                                         # full, it takes nothing
        d = [DevIn(DeviceConfig(i, i, "x", c, extra={"control_enabled": True}), Actual(online=True, soc=s, power_w=0.0), controllable=True)
             for i, s, c in (("a", 80, replace(NO_HOLD, supported_modes=frozenset(Mode))), ("b", soc, replace(NO_HOLD, supported_modes=NO_HOLD.supported_modes - {Mode.DISCHARGE})))]
        r = compute(World(now=T0, devices=d, settings=Settings(export_discharge=True), price_now=.25, buyback_price=.08, export_price_now=.2, grid_w=300.0))
        assert r.wants["a"].mode is Mode.DISCHARGE and ("b" in r.wants) is kept


@pytest.mark.parametrize("extra,soc,pv,grid,b", [
    ({}, 60, 0, 300.0, Mode.CHARGE), ({}, 60, 0, None, Mode.CHARGE), ({"grid_event": True}, 60, 0, 300.0, Mode.CHARGE),
    ({"grid_event": True}, 60, 0, None, Mode.AUTO),                     # no meter, in an event: it may be needed for the house
    ({}, 60, 0, 2600.0, Mode.AUTO),                                     # the house takes all that is sold, and more: this one helps
    ({}, 60, 1500, 300.0, Mode.CHARGE),
    ({}, 100, 0, 300.0, Mode.AUTO), ({}, 60, 2900, 300.0, Mode.AUTO),    # full; or its own sun fills it
    ({"grid_event": True, "load_blocks": frozenset({"charge"})}, 60, 0, 300.0, Mode.AUTO)])
def test_one_that_cannot_be_held_and_has_no_part_in_the_sale_does_not_take_it_in(extra, soc, pv, grid, b):
    """The total limit leaves its own part nothing: on its own control it took in the 2500 W the other one sold (#1404)."""
    d = [DevIn(DeviceConfig(i, i, "x", c, extra={"control_enabled": True}), Actual(online=True, soc=s, power_w=0.0, pv_w=sun), controllable=True)
         for i, s, c, sun in (("a", 80, replace(NO_HOLD, supported_modes=frozenset(Mode)), 0), ("b", soc, NO_HOLD, pv))]
    r = compute(World(now=T0, devices=d, settings=Settings(export_discharge=True, discharge_cap_w=2500), price_now=.25, buyback_price=.08, export_price_now=.2,
                      grid_w=grid, **extra))
    assert r.wants["a"] == Desired(Mode.DISCHARGE, 2500, reserve_soc=r.wants["a"].reserve_soc)
    assert r.wants["b"] == (Desired(Mode.CHARGE, 100) if b is Mode.CHARGE else Desired(Mode.AUTO)), r.reasons
    assert r.reasons["b"].endswith("charging a little instead)" if b is Mode.CHARGE else "left to its own control)")


def test_a_hold_schedule_for_solar_does_not_end_the_little_charge():
    """Its source says nothing for a Hold; the 100 W was taken for solar-only charging without sun, and it was left to itself (#1404)."""
    d = [DevIn(DeviceConfig(i, i, "x", c, extra={"control_enabled": True}), Actual(online=True, soc=s, power_w=0.0), controllable=True)
         for i, s, c in (("a", 80, replace(NO_HOLD, supported_modes=frozenset(Mode))), ("b", 11, NO_HOLD))]
    sch = [ScheduleEntry("s", frozenset(["b"]), time(0), time(23, 59), Desired(Mode.HOLD), source="solar")]
    r = compute(World(now=T0, devices=d, settings=Settings(export_discharge=True), schedules=sch, price_now=.25, buyback_price=.08, export_price_now=.2, grid_w=300.0))
    assert r.wants["b"] == Desired(Mode.CHARGE, 100)
    assert r.reasons["b"] == "held: another battery is selling, and it would charge from that (it cannot hold: charging a little instead)"


@pytest.mark.parametrize("grid", [-20.0, 300.0])
def test_one_that_cannot_be_held_is_charged_from_nothing_while_no_other_sells_or_buys(grid):
    d = [DevIn(DeviceConfig("b", "b", "x", NO_HOLD, extra={"control_enabled": True}), Actual(online=True, soc=50, power_w=0.0), controllable=True)]
    sch = [ScheduleEntry("s", frozenset(["b"]), time(0), time(23, 59), Desired(Mode.CHARGE), source="solar")]
    r = compute(World(now=T0, devices=d, schedules=sch, price_now=.25, grid_w=grid))         # waits for the sun
    assert r.wants["b"] == Desired(Mode.AUTO)
    r = compute(World(now=T0, devices=d, settings=Settings(save_for_peak=True), price_now=.08, cheap_now=True, grid_w=grid))
    assert r.wants == {}                                                                     # nor told anything to save its charge


def beside_two_that_sell(load, soc, caps, told=None, each=1000.0, cap=2000):
    """The orders where "a" and "c" would sell 3000 W each, under a total discharge limit, and "b" has `soc`."""
    both = replace(NO_HOLD, supported_modes=frozenset(Mode))
    p = 100.0 if told is Mode.CHARGE else 0.0
    d = [DevIn(DeviceConfig(i, i, "x", c, extra={"control_enabled": True}), Actual(online=True, soc=s, power_w=w), controllable=True, commanded=m,
               release_pending=m is not None) for i, s, c, w, m in (("a", 80, both, -each, None), ("c", 80, both, -each, None), ("b", soc, caps, p, told))]
    return compute(World(now=T0, devices=d, settings=Settings(export_discharge=True, discharge_cap_w=cap), price_now=.25, buyback_price=.08, export_price_now=.2,
                         grid_w=load - 2 * each + p)).wants


@pytest.mark.parametrize("soc", [11, 60])       # nothing to sell; with a part of its own, which the limit leaves no room for
def test_it_goes_on_a_little_past_the_line_it_was_started_at(soc):
    """2000 W are sold: with the house at just as much, it is not started and stopped in turn."""
    does = {(told, load): (x := beside_two_that_sell(load, soc, NO_HOLD, told).get("b")) is not None and x == Desired(Mode.CHARGE, 100)
            for told in (None, Mode.CHARGE) for load in (1990.0, 2000.0, 2030.0, 2200.0)}
    assert does == {(None, 1990.0): True, (None, 2000.0): False, (None, 2030.0): False, (None, 2200.0): False,
                    (Mode.CHARGE, 1990.0): True, (Mode.CHARGE, 2000.0): True, (Mode.CHARGE, 2030.0): True, (Mode.CHARGE, 2200.0): False}


def test_what_the_house_takes_in_full_holds_no_battery_back():
    """6000 W were to be sold, of which the total limit leaves 2000: a battery with charge was held while the house bought the rest (#1406)."""
    cloud = replace(NO_HOLD, supported_modes=frozenset(Mode) - {Mode.DISCHARGE}, power_control=False)
    full = replace(NO_HOLD, supported_modes=frozenset(Mode))
    for soc, caps in ((80, cloud), (11, full)):
        for told, free in ((None, None), (Mode.HOLD, Desired(Mode.AUTO))):
            assert beside_two_that_sell(1900.0, soc, caps, told)["b"] == Desired(Mode.HOLD)
            assert [beside_two_that_sell(x, soc, caps, told).get("b") for x in (2600.0, 4500.0, 6500.0)] == [free] * 3
            assert beside_two_that_sell(4500.0, soc, caps, told, each=3000.0, cap=None)["b"] == Desired(Mode.HOLD)      # 1500 W do go out
            assert beside_two_that_sell(6500.0, soc, caps, told, each=3000.0, cap=9000).get("b") == free               # (a limit above what they sell)


@pytest.mark.parametrize("event", [False, True])
def test_one_whose_own_sun_fills_its_inverter_holds_no_battery_back(event):
    """It is told to sell 800 W beside 700 W of its own sun, and all of that is used in the house: nothing of its charge goes out (#1407)."""
    small, full = Capabilities(5000, 800, 800, 10, frozenset(Mode), True), Capabilities(10000, 3000, 3000, 10, frozenset(Mode), True)

    def other(load, sun, told=None, gives=0.0):
        d = [DevIn(DeviceConfig("a", "a", "x", small, extra={"control_enabled": True}), controllable=True, release_pending=True, commanded=Mode.DISCHARGE,
                   actual=Actual(online=True, soc=80, power_w=-gives, pv_w=sun, mode=Mode.DISCHARGE, set_power_w=800)),
             DevIn(DeviceConfig("b", "b", "x", full, extra={"control_enabled": True}), Actual(online=True, soc=12, power_w=0.0), controllable=True,
                   commanded=told, release_pending=told is not None)]
        return compute(World(now=T0, devices=d, settings=Settings(export_discharge=not event), price_now=.25, buyback_price=.08, export_price_now=.2,
                             grid_w=load - sun - gives, grid_event=event)).wants.get("b")
    for told, free in ((None, None), (Mode.HOLD, Desired(Mode.AUTO))):
        assert other(1500.0, 780.0, told) == free                                   # the house buys 720 W
        assert other(600.0, 0.0, told, gives=800.0) == Desired(Mode.HOLD)           # without sun 200 W of its charge are sold


def test_a_schedule_that_sells_less_than_the_house_takes_holds_no_battery_back():
    """500 W of 3,000 W it could give: counted is what it is told."""
    full = Capabilities(10000, 3000, 3000, 10, frozenset(Mode), True)
    d = [DevIn(DeviceConfig(i, i, "x", full, extra={"control_enabled": True}), Actual(online=True, soc=s, power_w=0.0), controllable=True) for i, s in (("a", 80), ("b", 11))]
    job = ScheduleEntry("s", frozenset({"a"}), time(0), time(23), Desired(Mode.DISCHARGE, 500))
    w = World(now=T0, devices=d, settings=Settings(export_discharge=True), schedules=[job], price_now=.25, buyback_price=.08, export_price_now=.2)
    assert ["b" in compute(replace(w, grid_w=x)).wants for x in (300.0, 1500.0)] == [True, False]


@pytest.mark.parametrize("blocks, held", [(frozenset(), ("handing back to the battery", Mode.AUTO)),
                                          (frozenset({"discharge"}), ("held: a protected load is running", Mode.HOLD))])
def test_a_sale_that_the_export_limit_trims_to_nothing_holds_no_battery_back(blocks, held):
    """Its sun fills its 800 W inverter and charges it with the rest: told to sell, that would go out too, over the limit, so it stays held.
    The other one was held for that sale all the same, while the house bought 700 W (#1407)."""
    small, full = Capabilities(5000, 800, 800, 10, frozenset(Mode), True), Capabilities(10000, 3000, 3000, 10, frozenset(Mode), True)
    d = [DevIn(DeviceConfig("a", "a", "x", small, extra={"control_enabled": True}), controllable=True, release_pending=True, commanded=Mode.HOLD,
               actual=Actual(online=True, soc=60, power_w=2100.0, pv_w=2900.0, mode=Mode.HOLD)),
         DevIn(DeviceConfig("b", "b", "x", full, extra={"control_enabled": True}), Actual(online=True, soc=12, power_w=0.0), controllable=True,
               release_pending=True, commanded=Mode.HOLD)]
    r = compute(World(now=T0, devices=d, settings=Settings(export_limit_w=1500), price_now=.25, buyback_price=.08, grid_w=700.0, grid_event=True,
                      load_blocks=blocks))
    assert r.wants["a"].mode is Mode.HOLD and (r.reasons["b"], r.wants["b"].mode) == held


@pytest.mark.parametrize("sun", [0, 1000, 1800, 2300, 4000])
@pytest.mark.parametrize("second", [11, 60])
@pytest.mark.parametrize("event", [False, True])
def test_the_export_limit_holds_with_selling_batteries_and_sun(sun, second, event):
    flips, most, _, _, r = run([60, second], sun=sun, limit=1500, event=event)
    assert most <= 1500 and flips <= 3, (most, flips, r.reasons)


def test_export_guard_lets_its_own_charging_go_before_anything_discharges():
    # 1425 W of spare sun at a 1500 W limit (1425 aimed for), "c" still soaking 500 W: nothing may be discharged for it to take in
    trims, charges = export_guard(-925.0, 1500, {"d": 0.0}, [("c", 500.0, 3000, 1.0)], commanded={"d": 3000.0}, held={"c"})
    assert trims == {"d": 0} and charges == {}
    trims, charges = export_guard(-1425.0, 1500, {"d": 0.0}, [("c", 500.0, 3000, 1.0)], commanded={"d": 3000.0}, held={"c"})
    assert trims == {"d": 0} and charges == {"c": 500}


def test_a_goal_does_not_take_its_own_battery_s_discharge_for_spare_solar():
    # it was selling at 3000 W when its solar goal starts, and 200 W of sun is spare: 200 W, not 3000 W bought from the grid
    d = DevIn(DeviceConfig("a", "a", "x", Capabilities(10000, 3000, 3000, 10, frozenset(Mode), True), extra={"control_enabled": True}),
              Actual(online=True, soc=60, power_w=-3000.0, mode=Mode.DISCHARGE), controllable=True, release_pending=True)
    w = World(now=T0, devices=[d], goals=[Goal("g", frozenset(), 100, time(20), source="solar")], grid_w=-3200.0)
    assert compute(w).wants["a"].power_w == 200
    assert compute(replace(w, grid_w=-2700.0)).wants["a"].mode is Mode.AUTO


@pytest.mark.parametrize("minute, watts, wh, soc, house_price, starts", [
    (0, 3000, 10000, 60, .2, True),
    (28, 3000, 10000, 60, .2, True),            # two minutes of the half-hour left: still 5 kWh to sell
    (0, 800, 20000, 60, .2, True),              # a big battery with a low output: half an hour of it is under 3 % of it
    (28, 3000, 10000, 12, .2, False),           # hardly anything to sell
    (28, 3000, 10000, 22, .25, False),          # the house needs what there is, where buying costs more than selling pays
])
def test_selling_starts_with_a_price_sensor_that_gives_only_the_price_now(minute, watts, wh, soc, house_price, starts):
    now = T0 + timedelta(minutes=minute)
    prices = [Slot(s.start, s.end, .08 if s.price == .08 else house_price) for s in PRICES if s.end > now]
    plan = plan_day(now, prices, lambda t: .2 if t == now else None, lambda a, h: 300.0 * h, wh * (soc - 10) / 100, watts, discharge_max_w=watts)
    d = DevIn(DeviceConfig("a", "a", "x", Capabilities(wh, watts, watts, 10, frozenset(Mode), True), extra={"control_enabled": True}),
              Actual(online=True, soc=soc, power_w=0.0), controllable=True)
    r = compute(World(now=now, devices=[d], settings=Settings(export_discharge=True), price_now=house_price, buyback_price=.08,
                      export_price_now=.2, grid_w=300.0, day_plan=plan))
    assert ("a" in r.wants and r.wants["a"].mode is Mode.DISCHARGE) is starts, (r.reasons, plan)
    assert plan.export_now_w > 0 or house_price > .2


def test_what_there_is_to_sell_without_an_export_price_is_what_is_planned_to_go_out():
    slot = PlanSlot(T0, T0 + timedelta(minutes=30), .25, None, 150, 150, 0)
    assert DayPlan([slot], budget_wh=5000).to_sell_wh == 0 and DayPlan().to_sell_wh == 0


def test_nothing_buys_it_back_the_house_still_uses_what_is_not_sold():
    """#914: too cheap to sell where nothing charges from the grid: the house uses it, also in half-hours cheaper than that."""
    t0 = datetime(2026, 11, 18, 10, 0, tzinfo=timezone.utc)

    def plan(prices, sells):
        slots = [Slot(t0 + timedelta(minutes=30 * i), t0 + timedelta(minutes=30 * i + 30), p) for i, p in enumerate(prices)]
        return plan_day(t0, slots, lambda t: sells, lambda a, h: 400.0 * h, 9000.0, 3000.0, refill=False)
    p = plan([.12] * 4 + [.45] * 8 + [.02], .13)
    assert p.threshold < .12 < .13 < p.sell_above and p.export_wh == 0
    assert all(s.house_wh == pytest.approx(200) for s in p.slots) and len(p.slots) == 12
    flat = plan([.3] * 6 + [.29] + [.3] * 5, .2)
    assert flat.sell_above == flat.threshold > .3 and flat.export_wh == 0          # (buying it back is no cheaper: never sold for less)


def test_a_battery_that_is_charging_and_told_to_discharge_stays_under_the_export_limit():
    """Told to discharge it stops charging too, and that goes out as well: the limit was broken every other cycle (#1155)."""
    sell = [ScheduleEntry("s", frozenset(), time(0), time(0), Desired(Mode.DISCHARGE, 1500), all_day=True)]

    def orders(house, pv, power):
        """What it is told and what goes over the meter, cycle by cycle. `house`: the rest of the home (- = sun over); `pv`: the
        battery's own panels; `power`: what it takes in at the start. Held, it goes on charging from its panels."""
        told, out = None, []
        for _ in range(12):
            act = Actual(online=True, soc=60, power_w=power, pv_w=pv, mode=told.mode if told else Mode.AUTO, set_power_w=told.power_w if told else None)
            dev = DevIn(DeviceConfig("a", "A", "x", Capabilities(10000, 3000, 3000, 10, frozenset(Mode), True)), act, commanded=told.mode if told else None)
            told = compute(World(now=T0, devices=[dev], settings=Settings(export_limit_w=1500), schedules=sell, grid_w=house - pv + power)).wants["a"]
            power = -float(told.power_w) if told.mode is Mode.DISCHARGE else pv
            out.append((told.mode, house - pv + power))
        return out

    own = orders(-1100.0, 1090.0, 1090.0)                           # room for 325 W, and 1090 W of its own sun going in
    assert all(m is Mode.HOLD and g >= -1500 for m, g in own), own
    roomy = orders(500.0, 600.0, 600.0)                             # room for its sun and more: sold, up to the limit
    assert all(m is Mode.DISCHARGE and g >= -1500 for m, g in roomy) and roomy[-1][1] < -1300, roomy
    surplus = orders(-1000.0, 0.0, 1000.0)                          # the home's spare sun it was taking in goes out again
    assert all(m is Mode.DISCHARGE and g >= -1500 for m, g in surplus) and surplus[-1][1] < -1300, surplus


def test_export_guard_counts_the_charging_that_ends():
    assert export_guard(0.0, 1500, {"d": 0.0}, [], commanded={"d": 1500.0}, turning={"d": 1000.0}) == ({"d": 425}, {})
    # its charging alone is over the limit once it ends: another battery takes that in at once
    trims, charges = export_guard(0.0, 1500, {"d": 0.0}, [("c", 0.0, 3000, 1.0)], commanded={"d": 1500.0}, turning={"d": 2500.0})
    assert trims == {"d": 0} and charges == {"c": 1075}


def test_an_empty_battery_goes_on_taking_in_what_is_over_the_export_limit_in_a_grid_event():
    """The event handed it back each time the export limit had told it to charge: a command every cycle (#1159)."""
    caps, told, grid, modes = Capabilities(10000, 3000, 3000, 10, frozenset(Mode), True), None, -2500.0, []
    for _ in range(6):
        act = Actual(online=True, soc=10, power_w=-2500.0 - grid if told is None else float(told.power_w or 0), mode=told.mode if told else Mode.AUTO,
                     set_power_w=told.power_w if told else None)
        dev = DevIn(DeviceConfig("a", "a", "x", caps), act, commanded=told.mode if told else None, release_pending=told is not None)
        told = compute(World(now=T0, devices=[dev], settings=Settings(export_limit_w=1500), grid_w=grid, grid_event=True)).wants["a"]
        modes.append(told.mode)
        grid = -2500.0 + (told.power_w or 0)
        assert grid >= -1500
    assert set(modes) == {Mode.CHARGE}, modes
    # its charge level lost meanwhile: not charged blindly, and no crash
    lost = replace(dev, actual=replace(dev.actual, soc=None, power_w=1000.0), commanded=Mode.CHARGE)
    assert compute(World(now=T0, devices=[lost], settings=Settings(export_limit_w=1500), grid_w=-1500.0, grid_event=True)).wants["a"].mode is Mode.AUTO
    # the sun gone again, it is handed back
    dev = replace(dev, actual=replace(dev.actual, power_w=1000.0), commanded=Mode.CHARGE)
    assert compute(World(now=T0, devices=[dev], settings=Settings(export_limit_w=1500), grid_w=800.0, grid_event=True)).wants["a"].mode is Mode.AUTO


@pytest.mark.parametrize("source", ["solar", "both"])
@pytest.mark.parametrize("plan", [None, DayPlan([PlanSlot(T0, T0 + timedelta(minutes=30), .25, .25, 150.0, export_wh=1500.0)], export_now_w=3000)])
def test_nothing_is_sold_below_what_a_goal_fills_from_the_sun(source, plan):
    """It sold a little, filled up from the sun and sold again, all afternoon (#1164). What is above the target is sold."""
    from core.rates import RateTable

    def told(soc, was, limits=None):
        d = DevIn(DeviceConfig("b", "b", "x", Capabilities(10000, 3000, 3000, 10)), Actual(True, soc=soc, power_w=-3000.0 if was else 0.0,
                  mode=was or Mode.AUTO, set_power_w=3000 if was else None, limits=limits), commanded=was)
        w = World(T0, [d], Settings(export_discharge=True), goals=[Goal("g", frozenset(), 80, time(18), source=source)], grid_w=-4000.0 if was else -1000.0,
                  rates=RateTable(PRICES), export_price_now=.25, buyback_price=.08, day_plan=plan)
        return compute(w).wants.get("b", Desired()).mode
    assert told(80.0, Mode.DISCHARGE) is not Mode.DISCHARGE and told(79.0, Mode.DISCHARGE) is not Mode.DISCHARGE
    assert told(90.0, None) is Mode.DISCHARGE and told(85.0, Mode.DISCHARGE) is Mode.DISCHARGE
    assert told(75.0, None, limits=(70, 10, None, False)) is Mode.DISCHARGE      # its own charge limit is lower: that is its level


@pytest.mark.parametrize("source", ["solar", "both"])
def test_a_goal_due_after_another_days_sun_leaves_the_dear_evening_to_be_sold(source):
    """Past today's deadline the goal is tomorrow's: the evening's dear half-hours went unsold for it, or sold and refilled in turn (#1169)."""
    def told(hour, soc, by, selling=True, planned=True, on=True):
        now = datetime(2026, 6, 1, hour, 30, tzinfo=timezone.utc)
        slot = PlanSlot(now, now + timedelta(minutes=30), .5, .4, 150.0, export_wh=1500.0 if selling else 0.0)
        d = DevIn(DeviceConfig("b", "b", "x", Capabilities(10000, 3000, 3000, 10)), Actual(True, soc=soc, power_w=0.0))
        w = World(now, [d], Settings(export_discharge=on), goals=[Goal("g", frozenset(), 80, time(by), source=source)], grid_w=-1000.0,
                  rates=RateTable([], peak=50.0, offpeak=8.0, offpeak_start=time(1), offpeak_end=time(5)), price_scale=.01,
                  export_price_now=.4 if selling or planned else .05, buyback_price=.08, export_better=False,
                  day_plan=DayPlan([slot], export_now_w=3000 if selling else 0) if planned else None)
        return compute(w).wants.get("b", Desired()).mode
    from core.rates import RateTable
    assert told(17, 60.0, 16) is Mode.DISCHARGE                         # due in 22.5 hours: sold, and no sun taken in
    assert told(17, 60.0, 16, planned=False) is Mode.DISCHARGE          # without a day plan too
    assert told(17, 60.0, 16, selling=False) is Mode.CHARGE             # nothing to sell now: it takes the sun
    assert told(17, 60.0, 16, selling=False, planned=False) is Mode.CHARGE
    assert told(17, 60.0, 16, on=False) is Mode.CHARGE                  # selling is off
    assert told(14, 60.0, 18) is Mode.CHARGE                            # due today: kept for it


def test_one_held_for_spare_solar_is_not_let_go_while_another_stores_its_own_sun():
    """With a held, c (too much sun to be held itself) puts its own surplus away, and none goes out: let go, a took that in, showed it as
    spare and was held again, every cycle (#1374)."""
    def b(name, power, pv, held=False, told=None):
        now = Mode.HOLD if held else told or Mode.AUTO
        return DevIn(DeviceConfig(name, name, "x", Capabilities(10000, 3000, 3000, 10, frozenset(Mode), True), extra={"control_enabled": True}),
                     Actual(online=True, soc=40, power_w=power, mode=now, pv_w=pv), controllable=True, release_pending=now is not Mode.AUTO, commanded=now)

    def a_is(a, c, grid, **kw):
        r = compute(World(now=T0, devices=[a, c], settings=Settings(export_discharge=True), price_now=.25, buyback_price=.08, export_price_now=.2, export_better=True,
                          grid_w=grid, day_plan=DayPlan([], .1, room_wh=0.0), **kw))
        return r.reasons.get("a") == "held: spare solar earns more going out now than stored"
    assert a_is(b("a", 2000.0, 300.0), b("c", 0.0, 2900.0), 0.0)                   # a takes in what c sends out: held
    assert a_is(b("a", 0.0, 300.0, True), b("c", 2000.0, 2900.0), 0.0)             # now c stores it: a stays held
    assert not a_is(b("a", 0.0, 300.0, True), b("c", 0.0, 2900.0), 300.0)          # the house takes all of it, and more
    assert not a_is(b("a", 0.0, 300.0), b("c", 2000.0, 2900.0), 0.0)               # not held yet, and nothing goes out: no reason to
    assert not a_is(b("a", 300.0, 300.0, True), b("c", 0.0, 2900.0), 200.0)        # (what it stores itself while held is not spare)
    small = replace(c := b("c", 2100.0, 2900.0), config=replace(c.config, caps=replace(c.config.caps, max_discharge_w=800)))
    assert not a_is(b("a", 0.0, 300.0, True), small, 200.0)                        # nor is what its inverter is too full to pass on (#1410)
    # c is charged by a schedule: that sun is not spare
    charge = ScheduleEntry("s", frozenset(["c"]), time(0), time(23), Desired(Mode.CHARGE, 2900), source="grid")
    assert not a_is(b("a", 0.0, 300.0, True), b("c", 2900.0, 2900.0, told=Mode.CHARGE), 600.0, schedules=[charge])


@pytest.mark.parametrize("first", ["a", "b"])
def test_a_schedule_keeps_its_room_under_a_total_limit_whichever_battery_was_added_first(first):
    """2,500 W for both: the schedule's 500 W, and what is left is sold (#1376). A lower priority number still goes before."""
    def orders(**prio):
        devs = [DevIn(DeviceConfig(k, k, "x", Capabilities(10000, 3000, 3000, 10, frozenset(Mode), True), extra={"control_enabled": True}, priority=prio.get(k, 0)),
                      Actual(online=True, soc=80, power_w=0.0), controllable=True) for k in ("a", "b")]
        s = ScheduleEntry("s", frozenset(["b"]), time(0), time(23), Desired(Mode.DISCHARGE, 500))
        r = compute(World(now=T0, devices=sorted(devs, key=lambda d: d.config.device_id != first), settings=Settings(export_discharge=True, discharge_cap_w=2500),
                          schedules=[s], price_now=.25, buyback_price=.08, export_price_now=.2, grid_w=300.0))
        return {k: (x.mode, x.power_w) for k, x in r.wants.items()}
    assert orders() == {"a": (Mode.DISCHARGE, 2000), "b": (Mode.DISCHARGE, 500)}
    assert orders(b=1) == {"a": (Mode.DISCHARGE, 2500), "b": (Mode.HOLD, None)}


@pytest.mark.parametrize("first", ["a", "b"])
def test_a_goal_keeps_its_room_under_the_charge_limit_beside_one_taking_in_spare_solar(first):
    devs = [DevIn(DeviceConfig(k, k, "x", Capabilities(10000, 3000, 3000, 10, frozenset(Mode), True), extra={"control_enabled": True}),
                  Actual(online=True, soc=30, power_w=0.0), controllable=True) for k in ("a", "b")]
    r = compute(World(now=T0, devices=sorted(devs, key=lambda d: d.config.device_id != first), settings=Settings(zero_import_device="a", charge_cap_w=2500),
                      goals=[Goal("g", frozenset(["b"]), 90, time(14))], rates=RateTable(PRICES, None, None), price_now=.25, grid_w=-2900.0))
    assert r.reasons["b"].startswith("goal 'g'") and r.wants["b"].mode is Mode.CHARGE and r.wants["b"].power_w >= 2400, r


@pytest.mark.parametrize("price,more", [(.38, True), (.15, False)])
def test_a_selling_battery_gives_the_house_what_it_uses_beyond_the_plan_at_a_dear_price(price, more):
    """1,500 W is planned: 500 for the house, 1,000 to sell. Then the oven goes on (#1382). Not where importing is cheaper than it sells."""
    gave, told = 1500.0, 1500
    for k, use in enumerate([500.0] * 3 + [3800.0] * 6 + [500.0] * 4):
        d = DevIn(DeviceConfig("a", "a", "x", Capabilities(10000, 5000, 5000, 10, frozenset(Mode), True), extra={"control_enabled": True}),
                  Actual(online=True, soc=80, power_w=-gave, mode=Mode.DISCHARGE, set_power_w=told), controllable=True, release_pending=True, commanded=Mode.DISCHARGE)
        r = compute(World(now=T0 + timedelta(seconds=10 * k), devices=[d], settings=Settings(export_discharge=True), price_now=price, buyback_price=.1, export_price_now=.28,
                          grid_w=use - gave, day_plan=DayPlan([], .12, export_now_w=1500)))
        assert r.wants["a"].mode is Mode.DISCHARGE
        told = r.wants["a"].power_w
        gave = float(told)
        assert gave == (3800 if more and use > 3000 else 1500), (k, gave)


def own_control(name, power, soc=50, commanded=None, most=5000):
    return DevIn(DeviceConfig(name, name, "x", Capabilities(10000, most, most, 10, frozenset(Mode), True), extra={"control_enabled": True}),
                 Actual(online=True, soc=soc, power_w=power, mode=commanded or Mode.AUTO), controllable=True, release_pending=commanded is not None, commanded=commanded)


def test_shaving_leaves_a_battery_that_gives_more_by_itself_than_it_may_be_told():
    """The house uses 10 kW, the battery gives 5 of it by itself, and the max total discharge is 2,500 W: told that, the peak got higher (#1380)."""
    limits = Settings(peak_shaving=True, import_limit_w=2500, discharge_cap_w=2500)
    r = compute(World(now=T0, devices=[own_control("a", -5000.0)], settings=limits, grid_w=5000.0))
    assert "a" not in r.wants
    r = compute(World(now=T0, devices=[own_control("a", -5000.0), own_control("b", 0.0)], settings=limits, grid_w=5000.0))
    assert "a" not in r.wants and r.wants["b"].mode is Mode.DISCHARGE and r.wants["b"].power_w == 2500      # the other helps with what it may
    r = compute(World(now=T0, devices=[own_control("a", -1000.0)], settings=limits, grid_w=9000.0))
    assert r.wants["a"].power_w == 2500                                                                     # it gives less by itself: told


@pytest.mark.parametrize("other", [0, 2500])
def test_batteries_held_for_selling_store_the_sun_by_themselves_where_the_charge_limit_is_too_low(other):
    """6,700 W of sun to sell, 3,600 W may go out, and no more than 2,500 W of charge may be told (or none: a schedule takes that, #1381)."""
    names, sun = ("a", "b", "c") if other else ("a", "b"), 6700.0 + other
    took, told, seen = dict.fromkeys(names, 0.0), dict.fromkeys(names, Mode.HOLD), []
    for k in range(12):
        out = sun - sum(took.values())
        sch = [ScheduleEntry("s", frozenset(["c"]), time(0), time(23), Desired(Mode.CHARGE, other))] if other else []
        r = compute(World(now=T0 + timedelta(seconds=10 * k), devices=[own_control(n, took[n], commanded=told[n]) for n in names], grid_w=-out, schedules=sch, price_now=.25,
                          settings=Settings(export_discharge=True, export_limit_w=3600, charge_cap_w=2500), buyback_price=.1, export_price_now=.3, export_better=True))
        told = {n: x.mode if (x := r.wants.get(n)) is not None and x.mode is not Mode.AUTO else None for n in names}
        took = {n: float(r.wants[n].power_w or 0) if told[n] is Mode.CHARGE else 0.0 for n in names}
        for n in names:
            if told[n] is None:
                took[n] = min(5000.0, max(0.0, sun - sum(took.values())))
        seen.append((round(sun - sum(took.values())), tuple(told.values()), dict(r.reasons)))
    assert all(x[0] <= 3600 for x in seen[2:]) and len({x[1] for x in seen[2:]}) == 1, seen


def no_discharge_order(name, power=0.0, soc=60, held=False, most=3000):
    return DevIn(DeviceConfig(name, name, "x", Capabilities(10000, most, most, 10, frozenset(Mode) - {Mode.DISCHARGE}, False), extra={"control_enabled": True}),
                 Actual(online=True, soc=soc, power_w=power, mode=Mode.HOLD if held else Mode.AUTO), controllable=True, release_pending=held, commanded=Mode.HOLD if held else None)


def test_shaving_lets_go_of_batteries_that_cannot_be_told_to_discharge():
    """Held to save their charge for dearer hours, they are let go while the house would be over its limit, one after the other, and no
    sooner held again (#1383). The steps follow a house that uses 2 kW, then 6, 9 and 2 again, from a limit of 4 kW."""
    use, held, gave, seen = [2000.0] * 3 + [6000.0] * 5 + [9000.0] * 5 + [2000.0] * 5, {"a": True, "b": True}, {"a": 0.0, "b": 0.0}, []
    for k, w in enumerate(use):
        r = compute(World(now=T0 + timedelta(seconds=10 * k), devices=[no_discharge_order(n, -gave[n], held=held[n]) for n in "ab"], grid_w=w - sum(gave.values()),
                          settings=Settings(peak_shaving=True, import_limit_w=4000, hold_for_dearer=True), price_now=.2, price_later_max=.45, buyback_price=.19))
        held = {n: n in r.wants and r.wants[n].mode is Mode.HOLD for n in "ab"}
        gave = {}
        for n in "ab":
            gave[n] = 0.0 if held[n] else min(3000.0, w - sum(gave.values()))
        seen.append(tuple(held.values()))
        assert all(held[n] or r.reasons.get(n, "peak shaving (own control)") == "peak shaving (own control)" for n in "ab"), r
    assert seen[:3] == [(True, True)] * 3 and seen[4:8] == [(False, True)] * 4 and seen[10:13] == [(False, False)] * 3 and seen[-3:] == [(True, True)] * 3, seen


@pytest.mark.parametrize("why", ["hold schedule", "load", "empty", "unread", "off"])
def test_shaving_leaves_those_held_that_have_to_stay(why):
    d = no_discharge_order("a", held=True, soc={"empty": 11, "unread": None}.get(why, 60))
    sch = [ScheduleEntry("s", frozenset(["a"]), time(0), time(23), Desired(Mode.HOLD))] if why in ("hold schedule", "empty", "unread") else []
    r = compute(World(now=T0, devices=[d], grid_w=6000.0, schedules=sch, load_blocks={"discharge"} if why == "load" else set(), price_now=.2, price_later_max=.45, buyback_price=.19,
                      settings=Settings(peak_shaving=why != "off", import_limit_w=4000, hold_for_dearer=True)))
    assert r.wants["a"].mode is Mode.HOLD, r


def test_shaving_uses_one_that_waits_for_the_sun():
    """A solar-only schedule without sun: it stands still, and helps as one charging from the grid does (#1383). Not one that is told to hold."""
    for mode, source, helps in ((Mode.CHARGE, "solar", True), (Mode.HOLD, "grid", False)):
        sch = [ScheduleEntry("s", frozenset(["a"]), time(0), time(23), Desired(mode, 2500 if mode is Mode.CHARGE else None), source=source)]
        r = compute(World(now=T0, devices=[own_control("a", 0.0, soc=60)], grid_w=6000.0, schedules=sch, settings=Settings(peak_shaving=True, import_limit_w=2500)))
        assert (r.wants["a"].mode is Mode.DISCHARGE and r.wants["a"].power_w >= 3500) is helps, r


def test_nothing_is_sold_while_the_house_is_over_its_limit_by_the_discharge_cap():
    """At most 2,500 W may be told: with 6 kW of use and a limit of 3 kW the house would stay over it, and the battery gives more by
    itself (#1383). A load only over the cap does not stop the selling, nor does any without peak shaving."""
    def sells(use, power, commanded=None, **more):
        r = compute(World(now=T0, devices=[own_control("a", -power, soc=80, commanded=commanded)], grid_w=use - power, price_now=.25, buyback_price=.1, export_price_now=.3, export_better=True,
                          settings=Settings(export_discharge=True, discharge_cap_w=2500, **{"import_limit_w": 3000, "peak_shaving": True, **more})))
        return "a" in r.wants and r.reasons["a"].startswith("paid export")
    assert sells(3000.0, 3000.0) and sells(5000.0, 5000.0) and not sells(6000.0, 5000.0)
    assert sells(5450.0, 2500.0, Mode.DISCHARGE) and not sells(5450.0, 5000.0) and not sells(5600.0, 2500.0, Mode.DISCHARGE)      # (goes on, is not started)
    assert sells(6000.0, 5000.0, peak_shaving=False) and sells(6000.0, 5000.0, import_limit_w=0)


@pytest.mark.parametrize("kind", ["peak", "export"])
@pytest.mark.parametrize("taken_over", [False, True])
def test_left_to_its_own_control_is_no_order_to_one_that_was_never_taken_over(kind, taken_over):
    """Told "auto", a battery running a schedule its owner set in its own app would be switched out of it."""
    if kind == "peak":
        d = no_discharge_order("a", -3000.0, held=False)
        w = World(now=T0, devices=[replace(d, release_pending=taken_over)], grid_w=3000.0, settings=Settings(peak_shaving=True, import_limit_w=4000, hold_for_dearer=True),
                  price_now=.2, price_later_max=.45, buyback_price=.19)
    else:
        w = World(now=T0, devices=[replace(own_control("a", 5000.0), release_pending=taken_over)], grid_w=-1100.0, settings=Settings(export_limit_w=100, charge_cap_w=2500, save_for_peak=True), cheap_now=True)
    r = compute(w)
    assert (r.wants["a"].mode is Mode.AUTO and r.reasons["a"].endswith("(own control)")) if taken_over else ("a" not in r.wants and "a" not in r.reasons), r


def test_shaving_lets_a_held_battery_go_where_the_cap_leaves_too_little_to_tell():
    """10 kW of use, a limit of 6 kW and at most 2,500 W to tell: held to save its charge, it was told 2,500 W, and would give 5,000 by
    itself (#1383). It goes back to being held once the house needs no more than may be told."""
    use, gives, held, told = [3000.0] * 2 + [10000.0] * 6 + [3000.0] * 4, 0.0, True, None
    seen = []
    for k, w in enumerate(use):
        r = compute(World(now=T0 + timedelta(seconds=10 * k), devices=[own_control("a", -gives, soc=60, commanded=Mode.HOLD if held else Mode.DISCHARGE if told else None)], grid_w=w - gives,
                          settings=Settings(peak_shaving=True, import_limit_w=6000, discharge_cap_w=2500, hold_for_dearer=True), price_now=.2, price_later_max=.45, buyback_price=.19))
        x = r.wants.get("a")
        held, told = x is not None and x.mode is Mode.HOLD, x.power_w if x is not None and x.mode is Mode.DISCHARGE else None
        gives = 0.0 if held else float(told) if told else min(5000.0, w)
        seen.append("hold" if held else told or "own")
    assert seen == ["hold"] * 2 + ["own"] * 6 + ["hold"] * 4, seen


@pytest.mark.parametrize("use, limit, pv, most, import_w, b_w", [
    (10000.0, 4000, 1500.0, 3000, 4000, 2300),         # a filled one gives what its sun leaves room for, and the other the rest
    (6000.0, 2500, 1500.0, 800, 2500, 800),            # no room at all beside its sun: its order stays as it is, and is not given and taken in turn
])
def test_shaving_with_one_whose_own_sun_fills_its_inverter(use, limit, pv, most, import_w, b_w):
    """Both were asked for the same, and the house stayed over its limit by what the sunny one could not give (#1383)."""
    told, seen = {"a": None, "b": None}, []
    for k in range(8):
        gives = {"a": float(min(3000, told["a"])) if told["a"] else 0.0, "b": max(0.0, min(most - pv, told["b"])) if told["b"] else 0.0}
        devs = [DevIn(DeviceConfig(n, n, "x", Capabilities(10000, m, m, 10, frozenset(Mode), True), extra={"control_enabled": True}),
                      Actual(online=True, soc=70, power_w=-gives[n], pv_w=pv if n == "b" else 0.0, mode=Mode.DISCHARGE if told[n] else Mode.HOLD, set_power_w=told[n]),
                      release_pending=True, commanded=Mode.DISCHARGE if told[n] else Mode.HOLD) for n, m in (("a", 3000), ("b", most))]
        r = compute(World(now=T0 + timedelta(seconds=10 * k), devices=devs, grid_w=use - min(pv, most) - sum(gives.values()), settings=Settings(peak_shaving=True, import_limit_w=limit)))
        told = {n: r.wants[n].power_w if n in r.wants and r.wants[n].mode is Mode.DISCHARGE else None for n in "ab"}
        seen.append((told["a"], told["b"]))
        grid = use - min(pv, most) - min(3000, told["a"]) - max(0.0, min(most - pv, told["b"]))
    assert len(set(seen[3:])) == 1 and grid <= import_w and abs(told["b"] - b_w) <= 100, (seen, grid)


def test_one_let_go_for_the_cap_stays_so_while_another_is_told_less_for_it():
    """What the other one gives less from now on counts: else the first was held again at once, and let go again after that (#1383)."""
    r = compute(World(now=T0, devices=[own_control("a", -2500.0, soc=60, commanded=Mode.DISCHARGE), own_control("b", -3000.0, soc=60)], grid_w=500.0, price_now=.2, price_later_max=.45, buyback_price=.19,
                      settings=Settings(peak_shaving=True, import_limit_w=2500, discharge_cap_w=2500, hold_for_dearer=True)))
    assert r.wants["a"].mode is Mode.DISCHARGE and 600 <= r.wants["a"].power_w <= 650 and "b" not in r.wants, r


@pytest.mark.parametrize("by_its_app", [False, True])
def test_a_selling_battery_does_not_give_more_for_one_that_charges_from_the_grid(by_its_app):
    """1,500 W is planned, and the house uses 500 W: what another battery charges is no use of the house (#1382)."""
    b = own_control("b", 3000.0, soc=40, commanded=None if by_its_app else Mode.CHARGE)
    sch = [] if by_its_app else [ScheduleEntry("s", frozenset(["b"]), time(0), time(23), Desired(Mode.CHARGE, 3000))]
    a = own_control("a", -1500.0, soc=80, commanded=Mode.DISCHARGE)
    r = compute(World(now=T0, devices=[replace(a, actual=replace(a.actual, set_power_w=1500)), replace(b, controllable=not by_its_app)], schedules=sch, settings=Settings(export_discharge=True),
                      price_now=.38, buyback_price=.1, export_price_now=.28, grid_w=2000.0, day_plan=DayPlan([], .12, export_now_w=1500)))
    assert r.wants["a"] == Desired(Mode.DISCHARGE, 1500, reserve_soc=r.wants["a"].reserve_soc), r


@pytest.mark.parametrize("held, grid", [(True, 2600.0), (False, 2000.0)])
def test_shaving_lets_none_go_for_what_another_charges_from_the_grid(held, grid):
    """The house uses 600 W of a limit of 2,500, another battery charges 2,000 W of it: that is cut to the room there is, and the one that
    is held beside it would only give it its own energy (#1383)."""
    a, b = own_control("a", 2000.0, soc=40, commanded=Mode.CHARGE), no_discharge_order("b", 0.0 if held else -600.0, held=held)
    r = compute(World(now=T0, devices=[a, b], grid_w=grid, schedules=[ScheduleEntry("s", frozenset(["a"]), time(0), time(23), Desired(Mode.CHARGE, 2000))],
                      price_now=.1, price_later_max=.45, buyback_price=.1, settings=Settings(peak_shaving=True, import_limit_w=2500, hold_for_dearer=True)))
    assert r.wants["b"].mode is Mode.HOLD and r.wants["a"].mode is Mode.CHARGE, r


@pytest.mark.parametrize("sun, is_held", [(50.0, True), (300.0, True), (1500.0, False)])
def test_one_without_a_power_setting_does_not_charge_from_what_another_sells(sun, is_held):
    """300 W of its own sun was enough to leave it alone, and it took 2,700 W of what the other one sold (#1385). Not with sun that is a good
    part of what it would take: Hold may waste that."""
    d = no_discharge_order("a", 3000.0)
    a = replace(d, actual=replace(d.actual, pv_w=sun))
    b = own_control("b", -3000.0, soc=80, commanded=Mode.DISCHARGE)
    r = compute(World(now=T0, devices=[a, b], grid_w=-300.0, settings=Settings(export_limit_w=3600), grid_event=True))
    assert ("a" in r.wants and r.wants["a"].mode is Mode.HOLD) is is_held, r


@pytest.mark.parametrize("on, price, is_held", [(True, .3, True), (True, .05, False), (False, .3, False)])
def test_what_a_discharge_schedule_sells_does_not_go_into_another_battery(on, price, is_held):
    """Where exporting pays; else it is better stored than given away (#1385)."""
    a, b = own_control("a", 2500.0, soc=11), own_control("b", -2800.0, soc=80, commanded=Mode.DISCHARGE)
    r = compute(World(now=T0, devices=[a, b], grid_w=0.0, schedules=[ScheduleEntry("s", frozenset(["b"]), time(0), time(23), Desired(Mode.DISCHARGE, 2800))],
                      price_now=.3, buyback_price=.1, export_price_now=price, export_better=price > .1, settings=Settings(export_discharge=on, export_limit_w=3600)))
    assert ("a" in r.wants and r.reasons["a"] == "held: another battery is selling, and it would charge from that") is is_held, r


def test_one_let_go_for_the_cap_is_held_and_told_again_once_the_cap_is_enough():
    """From 10 kW of use (4,300 W over, at most 2,500 may be told) down to 8 (2,300 over) (#1383)."""
    use, gives, mode, told, seen = [3000.0] + [10000.0] * 3 + [8000.0] * 4, 0.0, Mode.HOLD, None, []
    for k, w in enumerate(use):
        a = own_control("a", -gives, soc=60, commanded=mode)
        r = compute(World(now=T0 + timedelta(seconds=10 * k), devices=[replace(a, actual=replace(a.actual, set_power_w=told))], grid_w=w - gives, price_now=.2, price_later_max=.45, buyback_price=.19,
                          settings=Settings(peak_shaving=True, import_limit_w=6000, discharge_cap_w=2500, hold_for_dearer=True)))
        x = r.wants.get("a")
        mode, told = (None, None) if x is None or x.mode is Mode.AUTO else (x.mode, x.power_w)
        gives = min(5000.0, w) if mode is None else float(told or 0)
        seen.append("own" if mode is None else told or "hold")
    assert seen == ["hold"] + ["own"] * 3 + ["hold"] + [2300] * 3, seen


@pytest.mark.parametrize("change", [{"soc": 11}, {"online": False}, {"soc": None}])
def test_shaving_lets_none_go_that_is_all_but_empty_or_cannot_be_read(change):
    """Held in a car's cheap hours: with nothing to give, or nothing known of it, it stays as it is (#1383)."""
    for cap in (None, 2500):
        d = no_discharge_order("a", held=True) if cap is None else own_control("a", 0.0, commanded=Mode.HOLD)
        r = compute(World(now=T0, devices=[replace(d, actual=replace(d.actual, **change))], grid_w=9000.0, settings=Settings(peak_shaving=True, import_limit_w=4000, discharge_cap_w=cap),
                          dispatching=True, schedules=[]))
        assert "a" not in r.reasons or "own control" not in r.reasons["a"], (cap, r)


def test_a_sale_is_raised_by_what_the_others_do_not_bring():
    """8 kW of use, a limit of 4 kW: b gives the 2,000 W of its schedule already, c shaves, and a is to sell 1,000 W (#1347)."""
    sch = [ScheduleEntry("s", frozenset(["b"]), time(0), time(23), Desired(Mode.DISCHARGE, 2000))]
    def told(c_most, **limits):
        a, b = own_control("a", -1000.0, soc=80, commanded=Mode.DISCHARGE), own_control("b", -2000.0, soc=60, commanded=Mode.DISCHARGE)
        c = own_control("c", -500.0, soc=11 if c_most == 0 else 60, commanded=Mode.DISCHARGE, most=max(1, c_most))
        devs = [replace(d, actual=replace(d.actual, set_power_w=int(-d.actual.power_w))) for d in (a, b, c)]
        r = compute(World(now=T0, devices=devs, grid_w=4500.0, schedules=sch, price_now=.2, buyback_price=.1, export_price_now=.28, day_plan=DayPlan([], .12, export_now_w=1000),
                          settings=Settings(export_discharge=True, peak_shaving=True, import_limit_w=4000, **limits)))
        return {n: x.power_w for n, x in r.wants.items() if x.mode is Mode.DISCHARGE}
    w = told(5000)
    assert sum(w.values()) == pytest.approx(8000 - 3800, abs=5) and w["b"] == 2000, w
    w = told(5000, discharge_cap_w=3600)
    assert sum(w.values()) <= 3600 and w["b"] == 2000, w


def test_the_sun_is_not_let_go_by_the_charge_cap_while_that_is_enough():
    """4 kW goes out, 3 may: the 1,150 W over it is within a max total charge of 2,500 W, so the battery is told, not left to itself (#1379)."""
    a = own_control("a", 0.0, soc=30, commanded=Mode.HOLD)
    r = compute(World(now=T0, devices=[a], grid_w=-4000.0, settings=Settings(export_limit_w=3000, charge_cap_w=2500)))
    assert r.wants["a"].mode is Mode.CHARGE and r.reasons["a"] == "export limit", r


def test_in_a_grid_event_with_importing_paid_none_is_held_to_sell_its_sun():
    for price, held in ((-.05, False), (.1, True)):
        r = compute(World(now=T0, devices=[no_discharge_order("a", soc=90)], grid_w=-2000.0, settings=Settings(paid_import=True), grid_event=True, price_now=price))
        assert ("spare solar" in r.reasons.get("a", "")) is held, r


@pytest.mark.parametrize("asked, want", [(5000, 1500), (None, 1500), (1200, 1200)])
def test_one_whose_sun_fills_its_inverter_is_not_told_more_while_it_gives_less(asked, want):
    """It was trimmed to 1,500 W, and gives 1,000 W beside 3,900 W of sun: told 5,000 again, it would give all of that once the sun goes (#1377)."""
    a = own_control("a", -1000.0, soc=80, commanded=Mode.DISCHARGE)
    a = replace(a, actual=replace(a.actual, set_power_w=1500, pv_w=3900.0))
    sch = [ScheduleEntry("s", frozenset(["a"]), time(0), time(23), Desired(Mode.DISCHARGE, asked))]
    r = compute(World(now=T0, devices=[a], grid_w=-3000.0, schedules=sch, settings=Settings(export_limit_w=5000)))
    assert r.wants["a"].mode is Mode.DISCHARGE and r.wants["a"].power_w == want, r


@pytest.mark.parametrize("sold, house, most, is_held", [(3000, 300.0, 3000, True), (3000, 2500.0, 3000, False), (3000, 300.0, 800, False), (800, -1000.0, 3000, False)])
def test_what_it_would_take_of_a_sale_is_what_is_left_of_it(sold, house, most, is_held):
    """300 W of its own sun: held only where it would take over 900 W of what is sold (#1385)."""
    d = no_discharge_order("a", 300.0, most=most)
    a = replace(d, actual=replace(d.actual, pv_w=300.0))
    b = own_control("b", -float(sold), soc=80, commanded=Mode.DISCHARGE, most=sold)
    r = compute(World(now=T0, devices=[a, b], grid_w=house - sold, settings=Settings(), grid_event=True))
    assert ("a" in r.wants and r.wants["a"].mode is Mode.HOLD) is is_held, r


@pytest.mark.parametrize("grid, shaves", [(4600.0, True), (4200.0, False)])
def test_what_a_charging_battery_takes_from_its_own_panels_is_not_taken_from_the_house(grid, shaves):
    """2,000 W into it, 1,500 of that from its own panels: 500 W of the import is its charging, the rest is the house (#821)."""
    a = own_control("a", 2000.0, soc=40, commanded=Mode.CHARGE)
    a = replace(a, actual=replace(a.actual, pv_w=1500.0))
    sch = [ScheduleEntry("s", frozenset(["a"]), time(0), time(23), Desired(Mode.CHARGE, 2000))]
    r = compute(World(now=T0, devices=[a, own_control("b", 0.0, soc=80)], grid_w=grid, schedules=sch, settings=Settings(peak_shaving=True, import_limit_w=4000)))
    assert ("b" in r.wants and r.wants["b"].mode is Mode.DISCHARGE) is shaves, r


def test_what_others_are_told_to_give_is_part_of_the_cap():
    """b gives the 2,000 W of its schedule, so 500 W of 2,500 are left to tell a, which gives 3,000 by itself (#1380)."""
    sch = [ScheduleEntry("s", frozenset(["b"]), time(0), time(23), Desired(Mode.DISCHARGE, 2000))]
    r = compute(World(now=T0, devices=[own_control("a", -3000.0, soc=60, most=3000), own_control("b", -2000.0, soc=60, commanded=Mode.DISCHARGE)], grid_w=4000.0, schedules=sch,
                      settings=Settings(peak_shaving=True, import_limit_w=4000, discharge_cap_w=2500)))
    assert "a" not in r.wants and r.wants["b"].power_w == 2000, r


@pytest.mark.parametrize("power, pv, held", [(1000.0, 1000.0, True), (1500.0, 100.0, False)])
def test_sun_that_another_battery_stores_counts_as_going_out_for_one_held_to_sell_it(power, pv, held):
    """Only what comes from its own panels, not what it takes from the house (#1374)."""
    x = own_control("x", power, soc=30)
    x = replace(x, actual=replace(x.actual, pv_w=pv), controllable=False)
    d = own_control("d", 0.0, soc=80, commanded=Mode.HOLD)
    r = compute(World(now=T0, devices=[x, d], grid_w=300.0 + power - pv, price_now=.3, buyback_price=.1, export_price_now=.3, export_better=True,
                      day_plan=DayPlan([], .12, room_wh=0.0), settings=Settings(export_discharge=True)))
    assert ("a" not in r.wants) and (r.reasons.get("d", "") == "held: spare solar earns more going out now than stored") is held, r


@pytest.mark.parametrize("lately", [False, True])
def test_one_let_go_for_a_peak_is_not_held_again_at_once(lately):
    """A hob going on and off at the import limit would use up the daily commands of a battery in a cloud (#1383)."""
    def held(use, gives, **more):
        d = replace(no_discharge_order("a", -gives), lately_let_go=lately, **more)
        r = compute(World(now=T0, devices=[d], grid_w=use - gives, settings=Settings(peak_shaving=True, import_limit_w=4000, hold_for_dearer=True), price_now=.2, price_later_max=.45, buyback_price=.19))
        return "a" in r.wants and r.wants["a"].mode is Mode.HOLD, "a" in r.let_go
    assert held(5000.0, 3000.0) == (False, True)                    # needed: the time counts from now again
    assert held(2000.0, 2000.0) == (not lately, False)
    b = replace(own_control("a", -2000.0, soc=60), lately_let_go=lately)        # one that is told its watts has no such limit
    r = compute(World(now=T0, devices=[b], grid_w=0.0, settings=Settings(peak_shaving=True, import_limit_w=4000, discharge_cap_w=2500, hold_for_dearer=True), price_now=.2, price_later_max=.45, buyback_price=.19))
    assert r.wants["a"].mode is Mode.HOLD and not r.let_go, r


WHY = "held: another battery is selling, and it would charge from that"


@pytest.mark.parametrize("more, world, held", [
    ({}, {}, True), ({"flaps": False}, {}, False), ({"held_why": ""}, {}, False), ({"commanded": Mode.AUTO}, {}, False), ({"sun": 900.0}, {}, True),
    ({"sun": 1100.0}, {}, False), ({"controllable": False}, {}, False), ({}, {"grid_event": True}, False), ({}, {"backup_active": True}, False),
    ({}, {"settings": Settings(peak_shaving=True, import_limit_w=2000)}, False), ({}, {"settings": Settings(peak_shaving=True, import_limit_w=4000)}, True)])
def test_a_hold_that_comes_and_goes_stays_a_while(more, world, held):
    """A hob at the power another battery sells had it held and let go twice a minute: its commands for the day were gone in two hours (#1387)."""
    sun = more.pop("sun", 0.0) if "sun" in more else 0.0
    d = no_discharge_order("a", 0.0, held=True, most=3000)
    d = replace(d, actual=replace(d.actual, pv_w=sun), **{"flaps": True, "held_why": WHY, "release_pending": True, **more})
    r = compute(World(**{"now": T0, "devices": [d], "grid_w": 2500.0, "settings": Settings(), **world}))
    assert ("a" in r.wants and r.wants["a"].mode is Mode.HOLD and r.reasons["a"] == WHY) is held, r


@pytest.mark.parametrize("grid", [-1500.0, 0.0, 1500.0, None])
def test_a_zero_import_battery_without_a_power_setting_is_left_to_its_own_control(grid):
    """It can only be held or let go: held for spare solar, all of that went out, over the export limit as well (#1411). On its own control
    it stores that, and covers the house."""
    w = World(now=T0, devices=[no_discharge_order("a", 0.0)], grid_w=grid, settings=Settings(zero_import_device="a", export_limit_w=1000))
    assert compute(w).wants == {} and w.settings.zero_import_device == "a"
    r = compute(replace(w, devices=[no_discharge_order("a", 0.0, held=True)]))
    assert r.wants["a"].mode is Mode.AUTO and r.reasons["a"] == "handing back to the battery"
    d = no_discharge_order("a", 0.0)                                # one that takes a power is steered by the meter
    d = replace(d, config=replace(d.config, caps=replace(d.config.caps, power_control=True, supported_modes=frozenset(Mode))))
    assert compute(replace(w, devices=[d, no_discharge_order("b", 0.0)])).reasons.get("a") == "zero-import"


def cloud(name, power=0.0, told=None, **kw):
    return replace(no_discharge_order(name, power, held=told is Mode.HOLD, **kw), commanded=told)


@pytest.mark.parametrize("sale", [True, False])
def test_sun_over_the_export_limit_is_not_kept_from_a_battery_that_takes_no_power(sale):
    """Held so that the other one could sell, or because sun earns more going out, it let the house go over the limit (#1413)."""
    full = Capabilities(10000, 3000, 3000, 10, frozenset(Mode), True)

    def orders(sun, told=Mode.HOLD, takes=0.0, a_soc=100, limit=3600, b_soc=50, a_power=0.0, a_most=3000, a_told=None, b_sun=0.0, extra=()):
        a = DevIn(DeviceConfig("a", "a", "x", replace(full, max_charge_w=a_most), extra={"control_enabled": True}), Actual(online=True, soc=a_soc, power_w=a_power), controllable=True,
                  commanded=a_told, release_pending=a_told is not None)
        b = cloud("b", takes, told, soc=b_soc)
        b = replace(b, actual=replace(b.actual, pv_w=b_sun))
        return compute(World(now=T0, devices=[a, b, *extra], settings=Settings(export_discharge=True, export_limit_w=limit), price_now=.25, buyback_price=.08,
                             export_price_now=.2, export_better=True, grid_w=takes + a_power - sun, day_plan=None if sale else DayPlan([], .1, room_wh=0.0)))
    r = orders(3000.0)
    assert r.wants["b"].mode is Mode.HOLD and r.reasons["b"].startswith("held: another battery is selling" if sale else "held: spare solar earns more")
    assert (r.wants["a"].mode is Mode.DISCHARGE and r.wants["a"].power_w < 500) if sale else r.wants["a"].mode is Mode.HOLD
    r = orders(5000.0)                                                      # 1,400 W too much
    assert (r.wants["b"].mode, r.reasons["b"]) == (Mode.AUTO, "export limit (own control)")
    for taken in (1400.0, 3000.0):                                          # it takes that in, or all it can: it stays so, and nothing is sold into it
        r = orders(5000.0, None, taken)
        assert "b" not in r.wants and r.wants["a"].mode is Mode.HOLD
    assert "b" not in orders(3550.0, None, 1400.0).wants and orders(3450.0, None, 1400.0).wants["b"].mode is Mode.HOLD and orders(3550.0).wants["b"].mode is Mode.HOLD
    assert orders(5000.0, b_soc=100).wants["b"].mode is Mode.HOLD           # full: it takes nothing
    r = orders(5000.0, a_soc=60)                                            # the other one takes it in
    assert r.wants["b"].mode is Mode.HOLD and r.wants["a"].mode is Mode.CHARGE and r.reasons["a"] == "export limit"
    assert orders(5500.0, a_soc=60, a_most=1000, a_power=1000.0, a_told=Mode.CHARGE).wants["b"].mode is Mode.AUTO                     # not all of it
    r = orders(8000.0, extra=[cloud("c", told=Mode.HOLD)])                  # one after the other
    assert sorted(r.wants[x].mode is Mode.AUTO for x in "bc") == [False, True]
    r = orders(3800.0, None, 300.0, b_sun=300.0)                            # (its own sun, that no longer goes out, counts)
    assert "b" not in r.wants and r.wants["a"].mode is Mode.HOLD
    c = replace(cloud("c", 1500.0), controllable=False)                     # a third one takes some in already, by itself: enough, or not
    assert orders(3500.0, extra=[c]).wants["b"].mode is Mode.HOLD and orders(5000.0, extra=[c]).wants["b"].mode is Mode.AUTO


@pytest.mark.parametrize("takes, told, held", [(0.0, Mode.HOLD, False), (150.0, None, False), (0.0, None, False)])
def test_sun_over_the_limit_is_not_kept_from_it_beside_one_that_charges_either(takes, told, held):
    """Let go for the sun over the export limit, held in the next cycle because another battery charges, and so on (#1413)."""
    full = Capabilities(10000, 3000, 800, 10, frozenset(Mode), True)
    a = DevIn(DeviceConfig("a", "a", "x", full, extra={"control_enabled": True}), Actual(online=True, soc=60, power_w=2100.0, pv_w=2900.0), controllable=True, commanded=Mode.CHARGE, release_pending=True)
    job = ScheduleEntry("s", frozenset(["a"]), time(0), time(23), Desired(Mode.CHARGE, 800))
    w = World(now=T0, devices=[a, cloud("b", takes, told, soc=30)], schedules=[job], settings=Settings(export_limit_w=1), grid_w=takes - 150.0, price_now=.2, price_later_max=.45, buyback_price=.19)
    r = compute(w)
    assert ("b" in r.wants and r.wants["b"].mode is Mode.HOLD) is held
    r = compute(replace(w, settings=Settings(export_limit_w=1000)))         # (below it too: nothing is bought, the other one charges from its own panels, #1418;
    assert ("b" in r.wants and r.wants["b"].mode is Mode.HOLD) is (told is Mode.HOLD)           # one that is held waits for a little more sun)


def test_batteries_kept_in_reserve_help_peak_shaving_steadily_under_a_discharge_limit():
    """Two in reserve and one that runs the house; 2,000 W may be told, and that is too little. Let go and held again, every cycle (#1416)."""
    def caps(most):
        return Capabilities(10000, most, most, 10, frozenset(Mode), True)
    most, role, gave, told, seen = {"a": 3000, "b": 800, "c": 3000}, {"a": "reserve", "b": "normal", "c": "reserve"}, {"a": 3000.0, "b": 800.0, "c": 700.0}, dict.fromkeys("abc"), []
    for k in range(40):
        devs = [DevIn(DeviceConfig(n, n, "x", caps(most[n]), extra={"control_enabled": True, "role": role[n]}), Actual(online=True, soc=80, power_w=-gave[n], mode=told[n] or Mode.AUTO), controllable=True,
                      commanded=told[n], release_pending=told[n] is not None) for n in "abc"]
        r = compute(World(now=T0 + timedelta(seconds=10 * k), devices=devs, grid_w=4500.0 - sum(gave.values()), settings=Settings(peak_shaving=True, import_limit_w=2500, discharge_cap_w=2000)))
        left = 4500.0
        for n in "abc":
            x = r.wants.get(n)
            told[n] = x.mode if x is not None and x.mode is not Mode.AUTO else None
            gave[n] = 0.0 if told[n] is Mode.HOLD else float(x.power_w or 0) if told[n] is Mode.DISCHARGE else min(left, most[n])
            left -= gave[n]
        seen.append((tuple(told.values()), left))
    assert len(set(seen)) == 1 and seen[-1] == ((None, None, Mode.HOLD), 700.0), seen[-3:]       # one is enough


def test_one_the_discharge_limit_leaves_nothing_for_helps_by_itself_in_a_grid_event():
    """2,000 W may be told, and the first battery gives them: the second one stood still with the house 1,500 W over its import limit (#1417)."""
    def b(house, told=Mode.HOLD, gives=0.0, by_hand=False, **st):
        full = Capabilities(10000, 3000, 3000, 10, frozenset(Mode), True)
        devs = [DevIn(DeviceConfig(n, n, "x", full, extra={"control_enabled": True}), Actual(online=True, soc=80, power_w=-p, set_power_w=int(p), mode=m), controllable=True, commanded=m,
                      release_pending=m is not Mode.AUTO) for n, p, m in (("a", 2000.0, Mode.DISCHARGE), ("b", gives, told))]
        r = compute(World(now=T0, devices=devs, grid_w=house - 2000.0 - gives, grid_event=True, overrides={"b": Desired(Mode.DISCHARGE, 2500)} if by_hand else {},
                          settings=Settings(**{"peak_shaving": True, "import_limit_w": 2500, "discharge_cap_w": 2000, **st})))
        assert by_hand or (r.wants["a"].mode, r.wants["a"].power_w) == (Mode.DISCHARGE, 2000)
        return r.wants["b"].mode if "b" in r.wants else None
    assert b(6000.0) is Mode.AUTO and b(6000.0, Mode.AUTO, 3000.0) is None
    assert b(4000.0) is b(4000.0, Mode.AUTO, 2000.0) is b(6000.0, peak_shaving=False) is Mode.HOLD


def test_a_charge_with_no_room_gives_way_to_peak_shaving_where_no_power_can_be_told():
    """It stood still while the house went over its import limit (#1414)."""
    job = ScheduleEntry("s", frozenset(["a"]), time(0), time(23), Desired(Mode.CHARGE, None, 90))

    def a(house, told=Mode.HOLD, gives=0.0, shave=True, by_hand=False, soc=60, **kw):
        d = replace(cloud("a", -gives, told, soc=soc), **kw)
        r = compute(World(now=T0, devices=[d], grid_w=house - gives, schedules=[] if by_hand else [job], overrides={"a": Desired(Mode.CHARGE)} if by_hand else {},
                          settings=Settings(import_limit_w=5000, peak_shaving=shave)))
        return (r.wants["a"].mode if "a" in r.wants else None), r.reasons.get("a"), r.let_go
    assert a(1500.0)[0] is Mode.CHARGE and a(4000.0)[:2] == (Mode.HOLD, "schedule 's'" + NO_ROOM)
    assert a(6000.0) == (Mode.AUTO, "peak shaving (own control)", {"a"})
    assert a(6000.0, None, 3000.0)[0] is None and a(4000.0, None, 3000.0)[0] is Mode.HOLD
    assert a(6000.0, shave=False)[0] is a(6000.0, by_hand=True)[0] is a(6000.0, soc=11)[0] is Mode.HOLD
    # let go so lately that one more order would be one too many: it stays so, and is not charged at once either
    assert a(4000.0, None, 3000.0, lately_let_go=True)[0] is None and a(1500.0, None, 1500.0, lately_let_go=True)[0] is None
    assert a(1500.0, Mode.CHARGE, -3000.0, lately_let_go=True)[0] is Mode.CHARGE and a(1500.0, None, 1500.0)[0] is Mode.CHARGE


def test_sun_behind_a_full_inverter_is_no_room_to_buy_for_the_others():
    """An 800 W inverter, 2,900 W of sun: 2,100 W go into that battery whatever it is told. They were given to the other one on top of what
    the import limit leaves (#1415)."""
    full, small = Capabilities(10000, 3000, 3000, 10, frozenset(Mode), True), Capabilities(10000, 3000, 800, 10, frozenset(Mode), True)

    def told(order, house=3000.0, own=2100.0, sun=2900.0, b_now=0.0, a_set=None, **st):
        d = [DevIn(DeviceConfig("a", "a", "x", small, extra={"control_enabled": True}), Actual(online=True, soc=30, power_w=own, pv_w=sun, set_power_w=a_set), controllable=True, commanded=Mode.CHARGE,
                   release_pending=True),
             DevIn(DeviceConfig("b", "b", "x", full, extra={"control_enabled": True}), Actual(online=True, soc=30, power_w=b_now, set_power_w=int(b_now)), controllable=True, commanded=Mode.CHARGE, release_pending=True)]
        jobs = [ScheduleEntry("s", frozenset(["a"]), time(0), time(23), Desired(Mode.CHARGE, order)), ScheduleEntry("t", frozenset(["b"]), time(0), time(23), Desired(Mode.CHARGE, 2500))]
        r = compute(World(now=T0, devices=d, schedules=jobs, grid_w=house - (sun - own) + b_now, settings=Settings(**{"import_limit_w": 2500, **st})))
        return r.wants["a"].power_w, r.wants["b"].power_w if r.wants["b"].mode is Mode.CHARGE else 0
    assert told(1000, b_now=300.0, a_set=1000) == (1000, 300)                            # the house buys 2,200 W: 300 W are left
    assert told(2500, b_now=300.0, a_set=2100) == (2400, 0)                              # 400 W more than its sun gives it: they are for the first to ask
    assert told(None, b_now=300.0, a_set=2100) == (2400, 0) and told(None, house=1000.0, a_set=2100)[0] == 3000
    assert told(1000, b_now=0.0, own=1000.0, sun=1000.0, a_set=1000) == (500, 0)         # an inverter with room: the house gets what the limit does not leave
    assert told(1000, b_now=400.0, a_set=1000, import_limit_w=None, charge_cap_w=2500) == (1000, 1500)     # the total limit is about what they are told
    # one that takes no power charges at all of it or not at all: no room is no room
    d = replace(cloud("a", 2100.0, Mode.CHARGE), actual=Actual(online=True, soc=30, power_w=2100.0, pv_w=2900.0, mode=Mode.CHARGE))
    d = replace(d, config=replace(d.config, caps=replace(d.config.caps, max_discharge_w=800)))
    w = World(now=T0, devices=[d], schedules=[ScheduleEntry("s", frozenset(["a"]), time(0), time(23), Desired(Mode.CHARGE, None))], grid_w=1700.0, settings=Settings(import_limit_w=2500))
    assert compute(w).wants["a"].mode is Mode.HOLD and compute(replace(w, settings=Settings(import_limit_w=6000))).wants["a"].mode is Mode.CHARGE


@pytest.mark.parametrize("more, by_hand, held", [({}, False, True), ({"flaps": False}, False, False), ({"commanded": Mode.CHARGE}, False, False), ({"held_why": "goal 'g' (planned)" + NO_ROOM}, False, False),
                                                 ({"held_why": "schedule 's'"}, False, False), ({}, True, False)])
def test_a_charge_stopped_for_the_limits_again_and_again_waits_a_while(more, by_hand, held):
    """Charged and held in turn as a hob near the import limit goes on and off: a day's commands were gone in an hour (#1388). Not where it is another order."""
    d = replace(no_discharge_order("a", 0.0, held=True), **{"flaps": True, "held_why": "schedule 's'" + NO_ROOM, **more})
    sch = [] if by_hand else [ScheduleEntry("s", frozenset(["a"]), time(0), time(23), Desired(Mode.CHARGE, None, 90))]
    r = compute(World(now=T0, devices=[d], grid_w=500.0, schedules=sch, overrides={"a": Desired(Mode.CHARGE)} if by_hand else {}, settings=Settings(import_limit_w=6000)))
    assert r.wants["a"].mode is (Mode.HOLD if held else Mode.CHARGE) and (not held or r.wants["a"].target_soc == 90 and r.reasons["a"] == d.held_why), r


@pytest.mark.parametrize("follows, sun, most, told", [("zero-import", 1800.0, 3000, {"a": (Mode.CHARGE, 82), "b": (Mode.CHARGE, 1518)}), ("solar only", 1200.0, 800, {"a": (Mode.CHARGE, 699), "b": (Mode.HOLD, 0)})])
def test_spare_sun_is_left_to_the_battery_that_follows_it(follows, sun, most, told):
    """With an export limit near zero the other one was told to take in the same spare sun, by the same reading: 500 W bought, then 500 W
    out again, for good (#1420)."""
    full, told, seen = Capabilities(10000, 3000, 3000, 10, frozenset(Mode), True), dict(told), []
    jobs = [] if follows == "zero-import" else [ScheduleEntry("s", frozenset(["b"]), time(0), time(23, 59), Desired(Mode.CHARGE), source="solar")]
    for k in range(40):
        gave = {n: float(p) if m is Mode.CHARGE else -float(p) if m is Mode.DISCHARGE else 0.0 for n, (m, p) in told.items()}
        devs = [DevIn(DeviceConfig(n, n, "x", full if n == "a" else replace(full, max_charge_w=most, max_discharge_w=most), extra={"control_enabled": True}), Actual(online=True, soc=50, power_w=gave[n], mode=told[n][0], set_power_w=told[n][1] or None, pv_w=1500.0 if n == "a" else 0.0), controllable=True,
                      commanded=told[n][0], release_pending=True) for n in "ab"]
        r = compute(World(now=T0 + timedelta(seconds=10 * k), devices=devs, grid_w=sum(gave.values()) - sun, schedules=jobs,
                          settings=Settings(export_limit_w=1, zero_import_device="b" if follows == "zero-import" else None)))
        seen.append(round(sum(gave.values()) - sun))
        for n in "ab":
            x = r.wants.get(n)
            told[n] = (x.mode, int(x.power_w or 0)) if x is not None and x.mode in (Mode.CHARGE, Mode.DISCHARGE) else (Mode.HOLD, 0)
    assert all(abs(g) <= 60 for g in seen[-20:]), seen


def test_a_battery_without_hold_starts_to_sell_when_there_is_room_for_more_than_it_charges_with():
    """About 25 W of room: told to sell those, it stopped the 100 W it charges with in place of Hold, and was over the limit by that (#1419)."""
    none = Capabilities(10000, 3000, 3000, 10, frozenset(Mode) - {Mode.HOLD}, True)
    job = ScheduleEntry("s", frozenset(["a"]), time(0), time(23, 59), Desired(Mode.DISCHARGE, 2000))

    def order(room, stands=True):
        a = DevIn(DeviceConfig("a", "a", "x", none, extra={"control_enabled": True}), Actual(online=True, soc=60, power_w=100.0 if stands else 0.0, mode=Mode.CHARGE if stands else Mode.AUTO, set_power_w=100 if stands else None),
                  controllable=True, commanded=Mode.CHARGE if stands else None, release_pending=stands)
        r = compute(World(now=T0, devices=[a], schedules=[job], settings=Settings(export_limit_w=1000), grid_w=room - 950.0))
        return r.wants["a"].mode, r.wants["a"].power_w, r.reasons["a"]

    assert [order(w)[0] for w in (25, 175)] == [Mode.AUTO] * 2 and order(200)[:2] == (Mode.DISCHARGE, 200)
    assert order(25, False)[:2] == (Mode.DISCHARGE, 25)                 # (one that does not charge has nothing to stop)


def test_sun_that_a_full_inverter_has_no_room_for_goes_on_going_in():
    """The one that follows the meter stores 2,100 W of its 2,900 W of sun whatever it is told: told 800 W, the rest was not about to go
    out, and the other one is not told to charge for it (#1420)."""
    a, b = Capabilities(10000, 5000, 5000, 10, frozenset(Mode), True), Capabilities(10000, 800, 800, 10, frozenset(Mode), True)
    devs = [DevIn(DeviceConfig("a", "a", "x", a, extra={"control_enabled": True}), Actual(online=True, soc=80, power_w=-940.0, pv_w=2900.0), controllable=True),
            DevIn(DeviceConfig("b", "b", "x", b, extra={"control_enabled": True}), Actual(online=True, soc=60, power_w=2100.0, pv_w=2900.0, mode=Mode.DISCHARGE, set_power_w=139), controllable=True,
                  commanded=Mode.DISCHARGE, release_pending=True)]
    r = compute(World(now=T0, devices=devs, grid_w=0.0, settings=Settings(export_limit_w=1, zero_import_device="b")))
    assert r.wants["b"].mode is Mode.CHARGE and "a" not in r.wants, r


@pytest.mark.parametrize("limits, told, held", [({"import_limit_w": 3000}, Mode.HOLD, False), ({"import_limit_w": 3600}, Mode.HOLD, True), ({"import_limit_w": 3000}, Mode.CHARGE, True),
                                                ({"charge_cap_w": 2500}, Mode.HOLD, False), ({"charge_cap_w": 3000}, Mode.HOLD, True), ({}, Mode.HOLD, True)])
def test_no_battery_is_held_for_one_that_has_no_room_to_charge(limits, told, held):
    """It charges at 3,000 W or not at all, and with 500 W for the house that is over the limit: held itself, it had all others held too,
    "another battery is charging from the grid" (#1423)."""
    full = Capabilities(10000, 3000, 3000, 10, frozenset(Mode), True)
    job = ScheduleEntry("s", frozenset(["b"]), time(0), time(23, 59), Desired(Mode.CHARGE, 3000))
    for was in (None, Mode.HOLD):               # (whether it was held before makes no difference: it is not held and let go in turn)
        gives = 0.0 if was else 500.0
        a = DevIn(DeviceConfig("a", "a", "x", full, extra={"control_enabled": True}), Actual(online=True, soc=60, power_w=-gives, mode=was or Mode.AUTO), controllable=True, commanded=was, release_pending=was is not None)
        b = cloud("b", 3000.0 if told is Mode.CHARGE else 0.0, told, soc=30)
        r = compute(World(now=T0, devices=[a, b], schedules=[job], grid_w=500.0 - gives + (b.actual.power_w or 0.0), settings=Settings(**limits)))
        assert ("a" in r.wants and r.wants["a"].mode is Mode.HOLD) is held, (was, r.reasons)


def test_one_trimmed_to_nothing_is_not_charged_a_little_where_nobody_sells():
    """No Hold, and a grid event it has no room to sell in, with spare sun going out: on its own control it takes that in just so. Charged a
    little as if another one sold (#1404), it then was the export guard's, one reading behind."""
    none = Capabilities(10000, 3000, 3000, 10, frozenset(Mode) - {Mode.HOLD}, True)
    a = DevIn(DeviceConfig("a", "a", "x", none, extra={"control_enabled": True}), Actual(online=True, soc=60, power_w=-900.0, mode=Mode.DISCHARGE, set_power_w=900), controllable=True, commanded=Mode.DISCHARGE, release_pending=True)
    r = compute(World(now=T0, devices=[a], grid_w=-1100.0, grid_event=True, settings=Settings(export_limit_w=1, export_discharge=True), export_price_now=.15, buyback_price=.1))
    assert r.wants["a"].mode is Mode.AUTO and "trimmed for export limit" in r.reasons["a"], r


def _follower_beside(other, grid, power, set_w, sell_w=None, **settings):
    full = Capabilities(10000, 5000, 5000, 10, frozenset(Mode), True)
    z = DevIn(DeviceConfig("z", "z", "x", full, extra={"control_enabled": True}), Actual(online=True, soc=50, power_w=power, mode=Mode.CHARGE, set_power_w=set_w), controllable=True,
              commanded=Mode.CHARGE, release_pending=True)
    jobs = [] if sell_w is None else [ScheduleEntry("s", frozenset(["b"]), time(0), time(23, 59), Desired(Mode.DISCHARGE, sell_w))]
    return compute(World(now=T0, devices=[z, other], grid_w=grid, schedules=jobs, settings=Settings(zero_import_device="z", **settings), export_price_now=.3, buyback_price=.12))


def test_what_the_follower_takes_less_is_not_an_export_to_charge_for():
    """The zero-import battery is told to take in less, as the one on its own control runs the house: that one then has less to give. Taken for
    an export to come, it was told to charge for the export limit, from the grid (#1420)."""
    full = Capabilities(10000, 3000, 3000, 10, frozenset(Mode), True)
    b = DevIn(DeviceConfig("b", "b", "x", full, extra={"control_enabled": True}), Actual(online=True, soc=50, power_w=-900.0), controllable=True)
    r = _follower_beside(b, 0.0, 2500.0, 2500, export_limit_w=1)
    assert r.wants["z"].mode is Mode.CHARGE and r.wants["z"].power_w < 2000 and "b" not in r.wants, r


def test_what_the_follower_may_not_take_is_no_room_to_sell():
    """It wants 1,500 W more than the total charge limit leaves it: the other one sold that, over the export limit, every other cycle (#1420)."""
    none = Capabilities(10000, 3000, 3000, 10, frozenset(Mode) - {Mode.HOLD}, True)
    b = DevIn(DeviceConfig("b", "b", "x", none, extra={"control_enabled": True}), Actual(online=True, soc=60, power_w=2600.0), controllable=True)
    r = _follower_beside(b, 0.0, 2500.0, 2500, sell_w=2500, export_limit_w=1500, charge_cap_w=2500)
    assert r.wants["b"].mode is not Mode.DISCHARGE and "trimmed for export limit" in r.reasons["b"], r


@pytest.mark.parametrize("other", [Mode.DISCHARGE, Mode.CHARGE])
@pytest.mark.parametrize("temp, order", [(20.0, Desired(Mode.CHARGE, 100)), (3.0, Desired(Mode.CHARGE, 50)), (-5.0, Desired(Mode.AUTO))])
def test_one_that_cannot_hold_is_not_charged_a_little_below_zero(other, temp, order):
    """"Too cold to charge: held", and then charged with 100 W as it has no Hold, while another one sells (#1425)."""
    def dev(name, **caps):
        return DevIn(DeviceConfig(name, name, "x", Capabilities(10000, 3000, 3000, 10, frozenset(Mode) - caps.get("no", set()), True), extra={"control_enabled": True}),
                     Actual(online=True, soc=60, power_w=0.0, temp_c=temp if name == "a" else 20.0), controllable=True)
    job = ScheduleEntry("s", frozenset(["b"]), time(0), time(23, 59), Desired(other, 3000))
    r = compute(World(now=T0, devices=[dev("a", no={Mode.HOLD}), dev("b")], schedules=[job], grid_w=500.0, settings=Settings(export_discharge=True), export_price_now=.3, buyback_price=.1, export_keep_pct=70))
    assert r.wants["a"] == order and r.wants["b"].mode is other, r
