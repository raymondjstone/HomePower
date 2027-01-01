"""Batteries with panels of their own on a dull day: the house (and a battery charging from the grid) uses all of their sun, so Hold keeps
none from anybody, and left alone they would add their stored energy to it (#1371, #1372, #1373)."""
from dataclasses import replace
from datetime import datetime, time, timedelta, timezone

import pytest

from core.dayplan import DayPlan
from core.engine import DevIn, Settings, World, compute
from core.models import Actual, Capabilities, Desired, DeviceConfig, Mode
from core.schedule import ScheduleEntry

T0 = datetime(2026, 6, 2, 12, tzinfo=timezone.utc)
CAPS = Capabilities(10000, 3000, 3000, 10, frozenset(Mode), True)
CHARGE = ScheduleEntry("s", frozenset(["a"]), time(12), time(15), Desired(Mode.CHARGE, 2500))
DEARER = {"price_now": .20, "price_later_max": .45, "buyback_price": .19}


def bat(name, power=0.0, pv=0.0, held=False, soc=80, commanded=None, **extra):
    now = commanded or (Mode.HOLD if held else Mode.AUTO)
    return DevIn(DeviceConfig(name, name, "x", CAPS, extra={"control_enabled": True, **extra}),
                 Actual(online=True, soc=soc, power_w=power, mode=now, pv_w=pv), controllable=True, release_pending=now is not Mode.AUTO, commanded=now)


def plan(hold=True):
    return DayPlan([], .2, hold_now=hold, hold_on=hold)


def b_is(w):
    r = compute(w)
    return (r.wants["b"].mode if "b" in r.wants else Mode.AUTO), r.reasons.get("b", "")


@pytest.mark.parametrize("pv,held", [(0, True), (120, True), (300, True), (1500, True), (2600, True), (2800, False)])
def test_it_does_not_empty_itself_into_one_that_charges_from_the_grid(pv, held):
    """Two hours through time. Near its inverter's power (2,800 of 3,000 W) Hold may cut its panels back: left alone."""
    soc, b_w, b_mode, grid, gave = 90.0, 0.0, Mode.AUTO, 400.0, 0.0
    for k in range(720):
        a = bat("a", 2500.0 if k else 0.0, soc=30, commanded=Mode.CHARGE if k else Mode.AUTO)
        b = bat("b", b_w, pv, b_mode is Mode.HOLD, int(soc))
        b_mode, why = b_is(World(now=T0 + timedelta(seconds=10 * k), devices=[a, b], settings=Settings(), schedules=[CHARGE], grid_w=grid, **DEARER))
        need = 400 + 2500 - pv
        b_w = max(-3000.0, min(3000.0, -need)) if b_mode is Mode.AUTO else 0.0
        grid, soc, gave = need + b_w, soc + b_w / 360 / 100, gave + max(0.0, -b_w) / 360
        assert (b_mode is Mode.HOLD) is held, (k, why)
    assert gave == 0 if held else gave > 0


def test_left_alone_while_its_sun_is_more_than_all_of_them_take():
    """Charged at 300 W beside a house on 200 W: 1,000 W of sun has some to spare, and Hold would send that out."""
    slow = replace(CHARGE, desired=Desired(Mode.CHARGE, 300))
    w = World(now=T0, devices=[bat("a", 300.0, soc=30, commanded=Mode.CHARGE), bat("b", 500.0, 1000.0)], settings=Settings(), schedules=[slow], grid_w=0.0, **DEARER)
    assert b_is(w)[0] is Mode.AUTO
    assert b_is(replace(w, devices=[w.devices[0], bat("b", -400.0, 100.0)]))[0] is Mode.HOLD


@pytest.mark.parametrize("settings,cheap", [(Settings(hold_for_dearer=True), False), (Settings(save_for_peak=True), True)])
def test_its_charge_is_kept_for_dear_hours_on_a_dull_day(settings, cheap):
    def w(b, grid, day=None):
        return World(now=T0, devices=[b], settings=settings, cheap_now=cheap, grid_w=grid, day_plan=day, **DEARER)
    dull = bat("b", -700.0, 300.0)                         # the house takes 1,000 W
    mode, why = b_is(w(dull, 0.0, plan()))
    assert mode is Mode.HOLD and why.startswith("saving charge for ")
    assert b_is(w(dull, 0.0))[0] is Mode.AUTO              # without a plan nobody knows of the sun still to come
    # held: its sun goes out, or (one held through its reserve) into the battery; either way it stays held ...
    assert b_is(w(bat("b", 0.0, 300.0, True), 700.0, plan()))[0] is Mode.HOLD
    assert b_is(w(bat("b", 300.0, 300.0, True), 1000.0, plan()))[0] is Mode.HOLD
    # ... a little past the point where the sun covers the house, and no further
    for sun, want in ((1050.0, Mode.HOLD), (1150.0, Mode.AUTO)):
        assert b_is(w(bat("b", 0.0, sun, True), 1000.0 - sun, plan()))[0] is want, sun
        assert b_is(w(bat("b", sun, sun, True), 1000.0, plan()))[0] is want, sun
    # not held yet: only with clearly more use than sun
    assert b_is(w(bat("b", -50.0, 950.0), 0.0, plan()))[0] is Mode.AUTO
    assert b_is(w(bat("b", -150.0, 850.0), 0.0, plan()))[0] is Mode.HOLD


def test_the_zero_import_battery_saves_its_charge_on_a_dull_day_too():
    def w(b, grid, day):
        return World(now=T0, devices=[b], settings=Settings(save_for_peak=True, zero_import_device="b"), cheap_now=True, grid_w=grid, day_plan=day, **DEARER)
    assert b_is(w(bat("b", -700.0, 300.0), 0.0, plan())) == (Mode.HOLD, "saving charge for peak-rate hours")
    assert b_is(w(bat("b", 0.0, 300.0, True), 700.0, plan()))[0] is Mode.HOLD
    assert b_is(w(bat("b", -700.0, 300.0), 0.0, None))[0] is Mode.DISCHARGE                       # without a plan it follows the meter
    assert b_is(w(bat("b", 0.0, 1500.0, True), -500.0, plan()))[0] is Mode.CHARGE                 # more sun than the house takes


def test_a_battery_kept_in_reserve_is_kept_with_some_sun_too():
    a, b = bat("a", -500.0), bat("b", -200.0, 300.0, role="reserve")
    w = World(now=T0, devices=[a, b], settings=Settings(), grid_w=0.0)
    assert b_is(w) == (Mode.HOLD, "kept in reserve while other batteries have charge")
    assert b_is(replace(w, devices=[bat("a", 0.0), bat("b", 400.0, 900.0, role="reserve")]))[0] is Mode.AUTO      # (charging from its panels)


@pytest.mark.parametrize("held,pv,want", [(False, 45, Mode.HOLD), (False, 55, Mode.AUTO), (True, 55, Mode.HOLD), (True, 95, Mode.HOLD), (True, 105, Mode.AUTO)])
def test_sun_around_50_w_does_not_hold_and_release_it_in_turn(held, pv, want):
    w = World(now=T0, devices=[bat("b", 0.0 if held else -500.0, pv, held)], settings=Settings(save_for_peak=True), cheap_now=True, grid_w=500.0 if held else 0.0)
    assert b_is(w)[0] is want


def test_without_a_grid_meter_it_is_left_alone():
    """Nobody knows then whether all of its sun is used."""
    for b in (bat("b", -700.0, 300.0), bat("b", 0.0, 300.0, True)):
        assert b_is(World(now=T0, devices=[b], settings=Settings(hold_for_dearer=True), day_plan=plan(), **DEARER))[0] is Mode.AUTO
