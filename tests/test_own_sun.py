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


@pytest.mark.parametrize("out, sun, spare", [(800, 2900.0, False), (1000, 2900.0, False), (3000, 2900.0, True), (2000, 2900.0, True)])
def test_sun_that_an_inverter_is_too_full_to_pass_on_is_not_spare(out, sun, spare):
    """Of 2,900 W of sun an 800 W inverter passes on 800 W, and the battery stores the rest: nobody else can have that. It counted as spare,
    and the next battery gave its charge to the one that buys (#1410)."""
    c = bat("c", 2100.0, sun)
    c = replace(c, config=replace(c.config, caps=replace(CAPS, max_discharge_w=out)))
    a = bat("a", 1500.0, soc=30, commanded=Mode.CHARGE)
    w = World(now=T0, devices=[a, bat("b", -700.0, 300.0), c], settings=Settings(), schedules=[replace(CHARGE, desired=Desired(Mode.CHARGE, 1500))],
              grid_w=400.0 + 1500.0 - 1000.0 - 800.0, **DEARER)
    assert (b_is(w)[0] is Mode.HOLD) is not spare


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


@pytest.mark.parametrize("first", ["a", "b"])
@pytest.mark.parametrize("beside", [False, True])
def test_a_sunny_battery_leaves_the_room_under_the_export_limit_it_cannot_use_to_another(beside, first):
    """Both are to sell all they can in a grid event, at most 3,000 W out of the house (#1377). One makes 2,000 W of sun, so its charge can
    only give 1,000 W (or, `beside`, its inverter does not mind: then that counts). The other gets what is left, never more."""
    gave, told, grid = {"a": 0.0, "b": 0.0}, {}, -1600.0
    for k in range(40):
        devs = [bat(n, -gave[n], pv=2000.0 if n == "a" else 0.0, commanded=told.get(n, (None,))[0], soc=90 if n == first else 60) for n in ("a", "b")]
        devs = [replace(d, actual=replace(d.actual, set_power_w=told.get(d.config.device_id, (None, None))[1])) for d in devs]
        r = compute(World(now=T0 + timedelta(seconds=10 * k), devices=devs, settings=Settings(export_limit_w=3000), grid_w=grid, grid_event=True))
        told = {n: (x.mode, x.power_w) for n, x in r.wants.items()}
        gave = {n: float(min(told[n][1] or 0, 1000 if n == "a" and not beside else 3000)) if told[n][0] is Mode.DISCHARGE else 0.0 for n in told}
        grid = 400.0 - 2000.0 - sum(gave.values())
        if k > 3:
            assert grid >= -3000, (k, grid, told)
    assert -3000 <= grid < -2700, (grid, told, r.reasons)


def test_shaving_does_not_wait_for_power_a_sunny_battery_cannot_give():
    """One is told to discharge at 3,000 W but makes 2,000 W of sun, so 1,000 W is all there is to come, and it gives that already. The
    house is still over its import limit: the one charging for a schedule gives way (#1377)."""
    a = bat("a", -1000.0, pv=2000.0, commanded=Mode.DISCHARGE)
    a = replace(a, actual=replace(a.actual, set_power_w=3000))
    give = ScheduleEntry("g", frozenset(["a"]), time(12), time(15), Desired(Mode.DISCHARGE, 3000))
    take = ScheduleEntry("s", frozenset(["b"]), time(12), time(15), Desired(Mode.CHARGE, 1000))
    b = bat("b", -500.0, commanded=Mode.DISCHARGE)
    r = compute(World(now=T0, devices=[a, b], settings=Settings(peak_shaving=True, import_limit_w=2500), schedules=[give, take], grid_w=3500.0))
    assert r.wants["a"].power_w == 3000 and r.wants["b"].mode is Mode.DISCHARGE and r.wants["b"].power_w >= 1400, r


def test_with_a_total_discharge_limit_the_orders_do_not_go_back_and_forth():
    """That limit is given out by what each is told: the room a sunny one cannot use stays with it, steadily (#1377)."""
    told, seen = {"a": (Mode.DISCHARGE, 1700), "b": (Mode.DISCHARGE, 800)}, []
    for k in range(12):
        gave = {n: min(told[n][1] or 0, 1000 if n == "a" else 3000) if told[n][0] is Mode.DISCHARGE else 0 for n in told}
        devs = [bat(n, -float(gave[n]), pv=2000.0 if n == "a" else 0.0, commanded=told[n][0]) for n in ("a", "b")]
        devs = [replace(d, actual=replace(d.actual, set_power_w=told[d.config.device_id][1])) for d in devs]
        r = compute(World(now=T0 + timedelta(seconds=10 * k), devices=devs, settings=Settings(export_limit_w=3000, discharge_cap_w=2500),
                          grid_w=400.0 - 2000.0 - sum(gave.values()), grid_event=True))
        told = {n: (x.mode, x.power_w) for n, x in r.wants.items()}
        seen.append(tuple(sorted((n, m.value) for n, (m, _w) in told.items())))
    assert len(set(seen[3:])) == 1 and sum(w or 0 for _m, w in told.values()) <= 2500, seen


@pytest.mark.parametrize("limit", [{"charge_cap_w": 1000}, {"import_limit_w": 1}])
@pytest.mark.parametrize("role", [{}, {"role": "reserve"}])
def test_spare_sun_goes_into_the_other_battery_when_a_limit_cuts_the_charge(limit, role):
    """2,450 W of spare sun from the roof; the schedule asks for 2,500 W, a limit leaves less (#1378)."""
    a_w, b_w, told = 0.0, 0.0, {"a": None, "b": None}
    for k in range(30):
        devs = [bat("a", a_w, soc=30, commanded=told["a"]), bat("b", b_w, soc=50, commanded=told["b"], **role)]
        r = compute(World(now=T0 + timedelta(seconds=10 * k), devices=devs, settings=Settings(**limit), schedules=[CHARGE], grid_w=a_w + b_w - 2450.0, **DEARER))
        told = {n: x.mode if (x := r.wants.get(n)) is not None and x.mode is not Mode.AUTO else None for n in "ab"}
        a_w = float(r.wants["a"].power_w or 0)
        b_w = 0.0 if told["b"] is Mode.HOLD else max(0.0, 2450.0 - a_w)
        assert k < 2 or a_w + b_w >= 2350, (k, a_w, told, r.reasons)


@pytest.mark.parametrize("roof, kept", [(4000.0, False), (1400.0, True)])
def test_what_it_charges_with_from_its_own_panels_is_not_bought(roof, kept):
    """3,000 W for a goal, 2,900 W of them from its own panels, and 2.4 kW from the roof went out past the other one, that was held (#1418)."""
    full = Capabilities(10000, 3000, 3000, 10, frozenset(Mode), True)
    for b_takes in (0.0, max(0.0, roof - 1600.0)):
        a = DevIn(DeviceConfig("a", "a", "x", full, extra={"control_enabled": True}), Actual(online=True, soc=60, power_w=3000.0, pv_w=2900.0, set_power_w=3000, mode=Mode.CHARGE), controllable=True,
                  commanded=Mode.CHARGE, release_pending=True)
        b = DevIn(DeviceConfig("b", "b", "x", full, extra={"control_enabled": True}), Actual(online=True, soc=60, power_w=b_takes), controllable=True, commanded=None if b_takes else Mode.HOLD, release_pending=not b_takes)
        job = ScheduleEntry("s", frozenset(["a"]), time(0), time(23, 59), Desired(Mode.CHARGE, 3000))
        r = compute(World(now=datetime(2026, 7, 1, 12, tzinfo=timezone.utc), devices=[a, b], schedules=[job], grid_w=1500.0 - roof + 100.0 + b_takes, settings=Settings()))
        x = r.wants.get("b")
        assert (x is not None and x.mode is Mode.HOLD) is kept, (b_takes, x, r.reasons.get("b"))


def test_spare_sun_is_not_kept_for_a_battery_the_limit_has_no_room_for():
    """One that cannot be given a power charges at its full 3,000 W or not at all: under a limit of 2,000 W it is told nothing (#1378), and
    takes in spare sun by itself, as the other one does (#1414)."""
    a = bat("a", soc=30)
    a = replace(a, config=replace(a.config, caps=replace(CAPS, power_control=False)))
    w = World(now=T0, devices=[a, bat("b", held=True, soc=50)], settings=Settings(charge_cap_w=2000), schedules=[CHARGE], grid_w=-1500.0, **DEARER)
    r = compute(w)
    assert "a" not in r.wants and r.wants["b"].mode is Mode.AUTO, r
    # held for want of room, it is let go with enough sun to spare, its own included, and stays so down to next to none
    def a_is(now, grid, power=0.0, pv=0.0, soc=30, **kw):
        x = bat("a", power, pv, soc=soc, commanded=now)
        r = compute(replace(w, devices=[replace(x, config=a.config, **kw)], grid_w=grid))
        return r.wants["a"].mode if "a" in r.wants else None, r.reasons.get("a", "")
    no_room = "schedule 's' (held: the power limits in Settings leave no room for it)"
    assert a_is(Mode.HOLD, -60.0) == (Mode.HOLD, no_room) == a_is(Mode.AUTO, 0.0) == a_is(Mode.HOLD, None)
    want, why = a_is(Mode.HOLD, -150.0)
    assert want is Mode.AUTO and why.startswith("schedule 's' (from spare solar, on its own control")
    assert a_is(Mode.AUTO, -60.0)[0] is None and a_is(Mode.AUTO, 0.0, 500.0, 800.0)[0] is None                        # (500 W of its own sun go into it)
    assert a_is(Mode.HOLD, -150.0, soc=100)[0] is Mode.HOLD                                                          # full
    # the same for a schedule that charges it from solar only, limit or not
    w = replace(w, schedules=[replace(CHARGE, source="solar")], settings=Settings())
    assert a_is(Mode.HOLD, -60.0)[0] is a_is(Mode.AUTO, 300.0)[0] is a_is(Mode.HOLD, -150.0, soc=100)[0] is Mode.HOLD and a_is(Mode.AUTO, -60.0)[0] is None
    assert a_is(Mode.HOLD, -150.0) == (Mode.AUTO, "schedule 's' (solar only) (on its own control while there is some to spare)")
