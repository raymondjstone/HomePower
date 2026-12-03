"""The engine with the December 2026 additions: the rest level while away, the cold limit and wear-weighted sharing."""
from datetime import datetime, time, timedelta, timezone

from core.engine import DevIn, Settings, World, compute
from core.goals import Goal
from core.models import Actual, Capabilities, DeviceConfig, Mode
from core.rates import RateTable, Slot

T = datetime(2026, 11, 10, 22, 0, tzinfo=timezone.utc)
H = timedelta(minutes=30)
CAPS = Capabilities(10000, 3000, 3000, 10)


def dev(did="a", soc=30.0, temp=None, power=0.0):
    return DevIn(DeviceConfig(did, did, "x", CAPS, extra={}), Actual(online=True, soc=soc, power_w=power, mode=Mode.AUTO, temp_c=temp))


def world(devs, **kw):
    rates = RateTable([Slot(T, T + H, 0.08), Slot(T + H, T + 2 * H, 0.30)])
    return World(now=T, devices=devs, goals=[Goal("night", frozenset(), 90, time(7))], rates=rates, **kw)


def test_rest_level_while_away():
    res = compute(world([dev()], settings=Settings(import_limit_w=None, away_rest_pct=55), away=True))
    assert any("rest level, 55%" in n for n in res.notes)
    assert res.wants["a"].mode is Mode.CHARGE                                     # 30% is below the rest level: it still charges
    res = compute(world([dev()], settings=Settings(import_limit_w=None, away_rest_pct=55)))
    assert not any("rest level" in n for n in res.notes)                          # at home: the goal's own target
    res = compute(world([dev(soc=60.0)], settings=Settings(import_limit_w=None, away_rest_pct=55), away=True))
    assert "a" not in res.wants or res.wants["a"].mode is not Mode.CHARGE        # already above the rest level: no charging


def test_cold_battery_is_held_or_slowed():
    res = compute(world([dev(temp=-3)], settings=Settings(import_limit_w=None)))
    assert res.wants["a"].mode is Mode.HOLD and "too cold" in res.reasons["a"]
    res = compute(world([dev(temp=2)], settings=Settings(import_limit_w=None)))
    assert res.wants["a"].mode is Mode.CHARGE and res.wants["a"].power_w == 1500 and "half power" in res.reasons["a"]


def test_wear_shifts_the_shared_discharge():
    devs = [dev("a", soc=80.0), dev("b", soc=80.0)]
    w = World(now=T, devices=devs, settings=Settings(import_limit_w=3000, peak_shaving=True), grid_w=5000.0)
    even = compute(w)
    assert even.wants["a"].power_w == even.wants["b"].power_w
    w.wear = {"a": 1.5, "b": 0.5}
    tilted = compute(w)
    assert tilted.wants["a"].power_w > tilted.wants["b"].power_w


def test_cold_does_not_break_the_export_limit():
    w = World(now=T, devices=[dev(temp=2, soc=50.0)], settings=Settings(import_limit_w=None, export_limit_w=100), grid_w=-2100.0)
    res = compute(w)
    assert res.reasons["a"] == "export limit" and res.wants["a"].mode is Mode.CHARGE and res.wants["a"].power_w >= 1900, (res.wants, res.reasons)
