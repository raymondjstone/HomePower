"""Below-zero prices (#121): charging while paid to import, soaking up solar while exporting costs money."""
from datetime import datetime, time, timedelta, timezone

from core.engine import PAID_REASON, SOAK_REASON, DevIn, Settings, World, compute
from core.goals import Goal
from core.insights import Diverter
from core.models import Actual, Capabilities, Desired, DeviceConfig, Mode
from core.rates import RateTable
from core.schedule import ScheduleEntry
from core.settings import build, clean

UTC = timezone.utc
NOW = datetime(2026, 11, 10, 13, 0, tzinfo=UTC)


def dev(did="a", soc=50.0, power=0.0, modes=None, power_control=True, online=True, controllable=True, mc=3000):
    caps = Capabilities(10000, mc, 3000, 10, frozenset(modes) if modes else frozenset(Mode), power_control)
    return DevIn(DeviceConfig(did, did, "x", caps, extra={"control_enabled": controllable}),
                 Actual(online=online, soc=soc if online else None, power_w=power, mode=Mode.AUTO), controllable=controllable)


def world(devs, paid=True, **kw):
    return World(now=NOW, devices=devs, settings=Settings(import_limit_w=None, paid_import=paid), **kw)


def test_paid_to_import_charges_every_battery_to_full_whatever_the_goals_say():
    goal = Goal("g", frozenset(), 60, time(7))     # a goal would stop at 60 %
    w = world([dev("a"), dev("b", soc=100.0), dev("c", modes=[Mode.AUTO, Mode.HOLD]), dev("d", online=False)],
              price_now=-0.05, goals=[goal], rates=RateTable(peak=0.3))
    res = compute(w)
    assert res.wants["a"] == Desired(Mode.CHARGE, 3000, target_soc=100)
    assert res.reasons["a"].startswith(PAID_REASON) and "-0.050" in res.reasons["a"]
    assert "b" not in res.wants            # already full
    assert "c" not in res.wants            # cannot be told to charge
    assert "d" not in res.wants            # offline


def test_paid_to_import_is_off_by_default_and_never_beats_an_override_or_schedule():
    assert "a" not in compute(world([dev("a")], paid=False, price_now=-0.05)).wants
    sch = ScheduleEntry("s", frozenset(), time(12), time(14), Desired(Mode.HOLD))
    res = compute(world([dev("a"), dev("b")], price_now=-0.05, schedules=[sch], overrides={"b": Desired(Mode.DISCHARGE, 500)}))
    assert res.wants["a"].mode is Mode.HOLD and res.reasons["a"] == "schedule 's'"
    assert res.wants["b"].mode is Mode.DISCHARGE
    assert "a" not in compute(world([dev("a")], price_now=0.0)).wants        # zero is not paid


def test_costly_export_soaks_up_the_surplus_and_nothing_from_the_grid():
    # exporting 1500 W at a below-zero price: the battery takes it (solar only, so nothing is imported to charge)
    res = compute(world([dev("a")], price_now=0.10, export_price_now=-0.02, grid_w=-1500.0))
    assert res.wants["a"].mode is Mode.CHARGE and res.wants["a"].power_w == 1500
    assert res.reasons["a"].startswith(SOAK_REASON) and res.reasons["a"].endswith("(solar only)")
    # no surplus: left to its own control (not held, so it can still run the house)
    assert "a" not in compute(world([dev("a")], price_now=0.10, export_price_now=-0.02, grid_w=300.0)).wants
    # a battery that picks its own rate cannot follow the surplus: left alone
    assert "a" not in compute(world([dev("a", power_control=False)], price_now=0.10, export_price_now=-0.02, grid_w=-1500.0)).wants
    # off, or exporting pays: nothing
    assert "a" not in compute(world([dev("a")], paid=False, export_price_now=-0.02, grid_w=-1500.0)).wants
    assert "a" not in compute(world([dev("a")], export_price_now=0.05, grid_w=-1500.0)).wants
    # paid to import as well: that comes first (charge at full power from the grid)
    res = compute(world([dev("a")], price_now=-0.01, export_price_now=-0.02, grid_w=-1500.0))
    assert res.wants["a"].power_w == 3000 and res.reasons["a"].startswith(PAID_REASON)


def test_costly_export_leaves_the_zero_import_battery_and_a_goal_alone():
    w = World(now=NOW, devices=[dev("a"), dev("b")], grid_w=-800.0, export_price_now=-0.02, price_now=0.1,
              settings=Settings(import_limit_w=None, paid_import=True, zero_import_device="a"))
    res = compute(w)
    assert res.reasons["a"] == "zero-import"
    assert res.reasons["b"].startswith(SOAK_REASON)


def test_paid_to_import_is_a_setting_and_runs_the_surplus_load():
    assert clean({"paid_import": "on"}) == {"paid_import": True}
    assert build({"paid_import": True}).engine.paid_import is True and build({}).engine.paid_import is False
    d = Diverter()
    assert d.decide(0, 40.0, 500.0, 500, 95, cheap=True) is None      # waits HOLD_S first
    assert d.decide(d.HOLD_S + 1, 40.0, 500.0, 500, 95, cheap=True) == "on"
    assert timedelta(seconds=d.HOLD_S)
