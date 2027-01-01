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
    res = compute(world([dev()], settings=Settings(import_limit_w=None, away_rest_pct=55), away=True, away_long=False))
    assert not any("rest level" in n for n in res.notes)                          # away, but not for long yet (#608): its own target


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


def cheap_night(soc, at, *, price=(0.07, 0.29), told=None, **kw):
    """The zero-import battery in the cheap hours with the house drawing 800 W, and a goal of 95% by 05:30."""
    slots = [Slot(T + i * H, T + (i + 1) * H, price[0] if 3 <= i < 15 else price[1]) for i in range(30)]
    st = {k: kw.pop(k) for k in ("save_for_peak", "peak_shaving", "import_limit_w") if k in kw}
    d = dev(soc=soc, power=kw.pop("power", 0.0))
    d.controllable, d.commanded = kw.pop("controllable", True), told
    w = World(now=at, devices=[d], grid_w=kw.pop("grid_w", 800.0), rates=RateTable(slots, 0.29, 0.07, None, None),
              settings=Settings(**{"import_limit_w": None, "zero_import_device": "a", **st}), **kw)
    return compute(w)


GOAL = [Goal(id="g", device_ids=frozenset(), target_soc=95, by=time(5, 30))]


def test_the_zero_import_battery_keeps_its_charge_for_the_peak_hours_too():
    """'Save the battery for peak hours' is for every battery (#725)."""
    at = T + 6 * H
    assert cheap_night(80, at, cheap_now=True).wants["a"].mode is Mode.DISCHARGE                      # the option off: as ever
    r = cheap_night(80, at, cheap_now=True, save_for_peak=True)
    assert r.wants["a"].mode is Mode.HOLD and r.reasons["a"] == "saving charge for peak-rate hours"
    r = cheap_night(80, at, cheap_now=True, save_for_peak=True, controllable=False)                  # control off: what it would do
    assert r.wants["a"].mode is Mode.HOLD and "saving charge" in r.reasons["a"]
    assert cheap_night(80, at, cheap_now=False, save_for_peak=True).wants["a"].mode is Mode.DISCHARGE
    r = cheap_night(80, at, cheap_now=True, save_for_peak=True, peak_shaving=True, import_limit_w=5000, grid_w=6000.0)
    assert r.wants["a"].mode is Mode.DISCHARGE and r.reasons["a"] == "peak shaving"                   # still there to keep under the limit
    r = compute(World(now=at, devices=[dev(soc=50, power=0.0)], grid_w=-900.0, cheap_now=True,
                      settings=Settings(import_limit_w=None, zero_import_device="a", save_for_peak=True)))
    assert r.wants["a"].mode is Mode.CHARGE                                                           # and it still takes up spare solar


def test_the_zero_import_battery_held_for_its_goal_goes_on_shaving():
    """It shaved one cycle and was held the next, every minute of the peak: the house was over the limit half the time (#1348)."""
    def run(grid_w, now_w, told, **kw):
        return cheap_night(94.6, T + 6 * H, goals=GOAL, cheap_now=True, grid_w=grid_w, power=now_w, told=told, **{"peak_shaving": True, "import_limit_w": 4000, **kw})
    r = run(500.0, 0.0, Mode.HOLD)
    assert r.wants["a"].mode is Mode.HOLD and r.reasons["a"].startswith("zero-import, held: its goal")         # no peak: held
    r = run(6500.0, 0.0, Mode.HOLD)
    assert r.reasons["a"] == "peak shaving" and r.wants["a"].power_w == 2700                                    # 6500 - 95 % of 4000
    r = run(3800.0, -2700.0, Mode.DISCHARGE)                          # under the limit only because it shaves: it goes on
    assert r.reasons["a"] == "peak shaving" and r.wants["a"].power_w == 2700
    assert run(500.0, -2700.0, Mode.DISCHARGE).wants["a"].mode is Mode.HOLD                                     # the peak is over
    assert run(6500.0, 0.0, Mode.HOLD, peak_shaving=False).wants["a"].mode is Mode.HOLD


def test_the_zero_import_battery_does_not_swing_between_its_goal_and_the_house():
    """At its goal, with nothing cheaper before the deadline, it holds: what it gave away would be bought straight back (#725)."""
    r = cheap_night(94.6, T + 6 * H, goals=GOAL, cheap_now=True)
    assert r.wants["a"].mode is Mode.HOLD and r.reasons["a"].startswith("zero-import, held: its goal")
    assert cheap_night(98, T + 6 * H, goals=GOAL, cheap_now=True).wants["a"].mode is Mode.DISCHARGE   # above its goal: that part is spare
    assert cheap_night(94.6, T, goals=GOAL, cheap_now=False).wants["a"].mode is Mode.DISCHARGE        # dear now, cheap hours to come
