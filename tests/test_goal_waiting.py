"""A goal's battery that waits, or gets next to nothing, while the others are on their own control."""
from datetime import datetime, time, timezone

import pytest
from core.engine import DevIn, Settings, World, compute
from core.goals import Goal
from core.models import Actual, Capabilities, Desired, DeviceConfig, Mode
from core.rates import RateTable
from core.schedule import ScheduleEntry

NOON = datetime(2026, 6, 9, 12, tzinfo=timezone.utc)
CAPS = Capabilities(6000, 2000, 2000, 10)
FLAT = RateTable(peak=0.25, offpeak=0.25)


def bat(did, soc, told=None, power=0.0):
    return DevIn(DeviceConfig(did, did, "x", CAPS), Actual(True, soc=soc, power_w=power, mode=told or Mode.AUTO,
                 set_power_w=int(power) if told is Mode.CHARGE else None), commanded=told, release_pending=told is not None)


def told(devs, grid, goal, price=None, rates=FLAT, **settings):
    return compute(World(NOON, devs, Settings(**settings), goals=[goal], rates=rates, price_now=0.25, export_price_now=price, grid_w=grid,
                         load_blocks={"charge"} if goal.id == "blocked" else set()))


@pytest.mark.parametrize("goal_id,load,limits", [("blocked", 1500.0, {}), ("g", 3200.0, {"import_limit_w": 3000, "peak_shaving": True})])
def test_the_battery_held_until_charging_may_go_on_keeps_its_place(goal_id, load, limits):
    """The others run the house meanwhile and are soon the emptier ones: they took turns at being held (#1178)."""
    goal = Goal(goal_id, frozenset(), 100, time(14), max_power_w=1000)
    cheap_soon = RateTable(peak=0.30, offpeak=0.10, offpeak_start=time(13), offpeak_end=time(14))
    soc, mode, changes = {"a": 80.0, "b": 80.5, "c": 81.0}, dict.fromkeys("abc"), 0
    for _ in range(40):
        gives = [k for k in soc if mode[k] is None]
        power = {k: -load / len(gives) if k in gives else 0.0 for k in soc}
        wants = told([bat(k, float(int(soc[k])), mode[k], power[k]) for k in soc], 0.0 if gives else load, goal, rates=cheap_soon, **limits).wants
        for k in soc:
            now = wants[k].mode if k in wants and wants[k].mode is not Mode.AUTO else None
            changes += now is not mode[k]
            mode[k] = now
            soc[k] += power[k] / 60 / CAPS.capacity_wh * 100
    assert changes <= 3, changes


def test_a_goals_battery_takes_the_spare_sun_while_exporting_costs_money():
    """It was kept at the little its goal gave it, and the sun went out at a cost (#1179)."""
    goal = Goal("g", frozenset(), 90, time(18), max_power_w=300)
    devs = [bat("a", 60.0, Mode.CHARGE, 300.0)]
    r = told(devs, -1200.0, goal, price=-0.05, paid_import=True)
    assert r.wants["a"].mode is Mode.CHARGE and r.wants["a"].power_w == 1500, r.wants
    assert told(devs, -1200.0, goal, zero_import_device="a").wants["a"].power_w == 1500, "nor the one that keeps the grid at zero"
    assert told(devs, -1200.0, goal).wants["a"].power_w == 300, "else a goal for the grid's energy charges as it was planned"


@pytest.mark.parametrize("how", ["goal", "schedule"])
@pytest.mark.parametrize("sun", [300.0, 1000.0, 2500.0])
def test_solar_only_shares_the_sun_with_the_battery_that_keeps_the_grid_at_zero(how, sun):
    """Each took all of it, and as much again came from the grid (#1180)."""
    only = frozenset({"b"})
    kw = ({"goals": [Goal("g", only, 90, time(18), source="solar")], "rates": FLAT} if how == "goal" else
          {"schedules": [ScheduleEntry("s", only, time(0), time(23), Desired(Mode.CHARGE), source="solar")]})
    mode, power = dict.fromkeys("ab"), dict.fromkeys("ab", 0.0)
    for _ in range(12):
        grid = sum(power.values()) - sun
        wants = compute(World(NOON, [bat(k, 50.0, mode[k], power[k]) for k in "ab"], Settings(zero_import_device="a"), grid_w=grid, **kw)).wants
        for k in "ab":
            mode[k] = wants[k].mode if k in wants and wants[k].mode is not Mode.AUTO else None
            power[k] = float(wants[k].power_w or 0) if mode[k] is Mode.CHARGE else 0.0
    assert -100 <= sum(power.values()) - sun <= 50, power
    # without spare sun it waits, and does not keep the other from running the house
    wants = compute(World(NOON, [bat("a", 50.0), bat("b", 50.0)], Settings(zero_import_device="a"), grid_w=500.0, **kw)).wants
    assert wants["a"].mode is Mode.DISCHARGE
