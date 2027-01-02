from datetime import datetime, time, timedelta, timezone

import pytest
from core.engine import Settings, World, compute
from core.goals import Goal
from core.insights import (BatteryFigures, DailyStats, Health, LoadProfile, SceneError, auto_target_soc, clean_scene, combine)
from core.models import Mode
from core.rates import RateTable, Slot
from test_engine import dev

UTC = timezone.utc
TUE_22 = datetime(2026, 11, 10, 22, 0, tzinfo=UTC)


def test_load_profile_learns_and_refuses_until_known():
    p = LoadProfile()
    assert p.expected_wh(TUE_22, 2) is None
    t0 = datetime(2026, 11, 3, 0, 0, tzinfo=UTC)
    for day in range(3):
        for i in range(48):
            for s in range(25):
                p.record(t0 + timedelta(days=day, minutes=30 * i, seconds=s * 60 // 25), 500 + 100 * (i % 2))
    wh = p.expected_wh(datetime(2026, 11, 10, 7, 30, tzinfo=UTC), 2)
    assert wh is not None and 1000 < wh < 1300          # ~ 500+600+500+600 over two hours, in Wh/2
    assert LoadProfile(p.dump()).expected_wh(datetime(2026, 11, 10, 7, 30, tzinfo=UTC), 2) == wh
    assert p.expected_wh(datetime(2026, 11, 14, 7, 30, tzinfo=UTC), 2) is None   # weekend not learned yet


def test_time_away_is_no_usual_use():
    """#1336: after a fortnight away, goals charged for an empty house for days."""
    p, t0, noon = LoadProfile(), datetime(2026, 11, 2, tzinfo=UTC), datetime(2026, 11, 30, 12, tzinfo=UTC)       # (from a Monday to a Monday)
    for day in range(28):
        p.away = 14 <= day < 27
        if day in (14, 15, 16):                   # not learned yet: it goes by the usual use until two days are
            assert p.expected_wh(t0 + timedelta(days=day, hours=12), 4) == (2000 if day < 16 else 400)
        for m in range(0, 1440, 5):
            p.record(t0 + timedelta(days=day, minutes=m), 100 if p.away else 500)
        if day == 20:
            p = LoadProfile(p.dump())             # (kept over a restart, the half-hour under way too)
            assert p._cur is not None and p._cur[0][0] == "aw"
    assert not p.away and p.expected_wh(noon, 24) == 12000 and p.expected_wh(noon - timedelta(days=2), 24) == 12000
    p.away = True
    assert p.expected_wh(noon, 24) == 2400


def test_a_restart_inside_a_half_hour_counts_it_once():
    """#334: the half-hour under way is saved as it is and carried on after a restart: one visit, not two."""
    t = datetime(2026, 11, 3, 10, 0, tzinfo=UTC)
    p = LoadProfile()
    for s in range(10):
        p.record(t + timedelta(minutes=s), 400)
    saved = p.dump()
    assert sum(saved["n"]["wd"]) == 0 and saved["cur"] == ["wd", 20, "2026-11-03", 4000.0, 10]
    q = LoadProfile(saved)                                   # restarted at 10:10
    for s in range(10, 30):
        q.record(t + timedelta(minutes=s), 1000)
    q.record(t + timedelta(minutes=31), 300)                 # the next half-hour: the first is folded, once
    assert q.n["wd"][20] == 1 and q.avg["wd"][20] == (4000 + 20 * 1000) / 30
    for bad in (["wd", 99, "2026-11-03", 1, 1], ["xx", 1, "2026-11-03", 1, 1], ["wd", 1, "no date", 1, 1], ["wd", 1, "2026-11-03", -1, 3],
                ["wd", 1, "2026-11-03", 5, 0], "junk", ["wd", "a", "2026-11-03", 1, 1]):
        assert LoadProfile({**saved, "cur": bad})._cur is None, bad


def test_load_profile_ignores_nonsense():
    p = LoadProfile()
    for bad in (None, -5, 1e9):
        p.record(TUE_22, bad)
    assert sum(p.n["wd"]) == 0


def test_auto_target_soc():
    assert auto_target_soc(None, 10000, 10) is None
    assert auto_target_soc(3000, 10000, 10) == 45                      # 10 + 30 * 1.15
    assert auto_target_soc(3000, 10000, 10, given=0.75) == 56          # 10 + 30 * 1.15 / 0.75 (#877)
    assert auto_target_soc(50000, 10000, 10) == 100                    # capped
    assert auto_target_soc(0, 10000, 5) == 20                          # never below the lower bound


def _goal_world(use):
    rates = RateTable([Slot(TUE_22 + timedelta(minutes=30 * i), TUE_22 + timedelta(minutes=30 * (i + 1)), 0.1) for i in range(20)],
                      offpeak_start=time(23, 30), offpeak_end=time(7, 30))
    return World(now=TUE_22, devices=[dev("a", soc=20, cap=10000)], settings=Settings(import_limit_w=None),
                 goals=[Goal("g", frozenset(), 90, time(7, 30), auto_target=True)], rates=rates,
                 usage_wh=(lambda start, hours: use))


def test_goal_auto_target_follows_usage_and_is_capped_by_the_set_target():
    r = compute(_goal_world(2000))
    assert any("auto target" in n and "33%" in n for n in r.notes), r.notes       # 10 + 20 * 1.15 = 33
    assert r.wants["a"].mode is Mode.CHARGE and r.wants["a"].target_soc == 33
    lossy = _goal_world(2000)
    lossy.given = {"a": 0.8}                                                      # a fifth of what is stored is lost on the way out (#877)
    assert compute(lossy).wants["a"].target_soc == 39                             # 10 + 20 * 1.15 / 0.8 = 38.75
    w = _goal_world(2000)
    w.devices[0].kept_pct = 25                                                    # its own reserve keeps 25 % back (#790): 25 + 23
    assert compute(w).wants["a"].target_soc == 48
    r = compute(_goal_world(40000))
    assert r.wants["a"].target_soc == 90                                          # never above what the user set
    r = compute(_goal_world(None))
    assert any("still learning" in n for n in r.notes) and r.wants["a"].target_soc == 90


def test_daily_stats():
    d = DailyStats()
    d.add("2026-11-10", pv_kwh=10, export_kwh=2)
    d.add("2026-11-10", import_kwh=3, cheap=True)
    d.add("2026-11-10", import_kwh=1, cheap=False)
    assert d.self_consumption("2026-11-10") == 80.0
    assert d.cheap_share("2026-11-10") == 75.0
    assert d.self_consumption("2026-11-11") is None and DailyStats(d.dump()).cheap_share("2026-11-10") == 75.0


def test_solar_used_at_home_leaves_out_clipped_solar():
    d = DailyStats()
    # the panels report 4 kWh, but 1.5 kWh of it was weak solar the inverters could not start on; 0.5 kWh exported
    d.add("2026-12-02", import_kwh=0.3, pv_used_kwh=0.0)                     # (the day begins at night)
    d.add("2026-12-02", pv_kwh=4.0, export_kwh=0.5, pv_used_kwh=2.5)
    assert d.self_consumption("2026-12-02") == 80.0, d.days                  # 2 of the 2.5 kWh used: not 3.5 of 4
    assert DailyStats(d.dump()).self_consumption("2026-12-02") == 80.0       # kept over a restart
    # the day solar used began being counted (an update mid-day): that day stays on the panels' figure, not on a part
    old = DailyStats({"2026-12-01": {"pv": 3.0, "export": 0.3}})
    old.add("2026-12-01", pv_kwh=1.0, pv_used_kwh=0.2)
    assert "pv_used" not in old.days["2026-12-01"] and old.self_consumption("2026-12-01") == 92.5


def test_health_efficiency_and_degradation():
    h = Health()
    totals = {"a": (0.0, 0.0)}
    h.update("2026-W01", totals)
    c = o = 0.0
    for i, eff in enumerate((0.9, 0.9, 0.9, 0.9, 0.7), start=2):
        c += 10
        o += 10 * eff
        h.update(f"2026-W{i:02d}", {"a": (c, o)})
    assert [e for _, e in h.efficiency("a")] == [90.0, 90.0, 90.0, 90.0, 70.0]
    assert "fell to 70%" in (h.degraded("a") or "")
    assert Health(h.dump()).efficiency("a") == h.efficiency("a")
    assert Health().degraded("a") is None


def test_combine_totals_runtime_and_offline():
    a = BatteryFigures(10000, 50, True, -1000, 10)
    b = BatteryFigures(5000, 80, True, -500, 10)
    off = BatteryFigures(5000, None, False, None, 10)
    c = combine([a, b, off], load_w=2000)
    assert c["online"] == 2 and c["total"] == 3 and c["capacity_kwh"] == 15 and c["soc"] == 60.0
    assert c["stored_kwh"] == 9.0 and c["usable_kwh"] == 7.5 and c["flow_w"] == -1500
    assert c["runtime_h"] == round(7500 / 1500, 1)
    idle = combine([BatteryFigures(10000, 50, True, 0, 10)], load_w=800)
    assert idle["runtime_h"] == 5.0                                  # 4 kWh usable / 800 W load
    assert combine([off])["soc"] is None
    lossy = BatteryFigures(10000, 50, True, -1000, 10, one_way=0.8)     # 4 kWh above its minimum gives 3.2, and 5 kWh of room takes 6.25 (#877)
    assert combine([lossy])["runtime_h"] == 3.2 and combine([lossy])["usable_kwh"] == 4.0
    lossy.power_w = 2500
    assert combine([lossy])["full_in_h"] == 2.5
    chg = combine([BatteryFigures(10000, 50, True, 2000, 10)])
    assert chg["full_in_h"] == 2.5 and chg["runtime_h"] is None


def test_scenes_validate():
    s = clean_scene({"name": " Holiday ", "away": 1, "settings": {"import_limit_w": "6000", "peak_shaving": True, "junk": 1}})
    assert s == {"name": "Holiday", "backup": False, "away": True, "paused": False, "settings": {"import_limit_w": 6000, "peak_shaving": True}}
    for bad in ({}, {"name": "x", "settings": {"import_limit_w": "abc"}}):
        try:
            clean_scene(bad)
            assert False
        except SceneError:
            pass


# ---------------------------------------------------------------- hold back for peak, reserve batteries, windows, diverter
def _hold_world(devs, **kw):
    return World(now=TUE_22, devices=devs, settings=Settings(import_limit_w=None, save_for_peak=kw.pop("save", False)), **kw)


def test_save_for_peak_holds_only_in_cheap_hours_and_never_blocks_solar():
    r = compute(_hold_world([dev("a", soc=80)], save=True, cheap_now=True))
    assert r.wants["a"].mode is Mode.HOLD and "peak" in r.reasons["a"]
    assert "a" not in compute(_hold_world([dev("a", soc=80)], save=True, cheap_now=False)).wants
    assert "a" not in compute(_hold_world([dev("a", soc=80)], save=True, cheap_now=None)).wants      # flat tariff: unknown
    assert "a" not in compute(_hold_world([dev("a", soc=80)], save=False, cheap_now=True)).wants
    import dataclasses
    sunny = dev("a", soc=80)
    sunny.actual = dataclasses.replace(sunny.actual, pv_w=900)
    assert "a" not in compute(_hold_world([sunny], save=True, cheap_now=True)).wants
    mon = dev("a", soc=80, controllable=False)
    assert "a" not in compute(_hold_world([mon], save=True, cheap_now=True)).wants                    # monitor-only is never touched


def test_save_for_peak_does_not_override_a_schedule_or_goal():
    from test_engine import sched
    w = _hold_world([dev("a", soc=50)], save=True, cheap_now=True, schedules=[sched()])
    assert compute(w).wants["a"].mode is Mode.CHARGE


def test_reserve_battery_is_held_until_the_others_run_down():
    res = dev("r", soc=90)
    res.config.extra["role"] = "reserve"
    r = compute(_hold_world([dev("a", soc=60), res]))
    assert r.wants["r"].mode is Mode.HOLD and "reserve" in r.reasons["r"] and "a" not in r.wants
    r = compute(_hold_world([dev("a", soc=12), res]))                 # the daily battery is at its floor (10%): reserve released
    assert "r" not in r.wants
    r = compute(_hold_world([dev("a", soc=60, online=False), res]))   # nothing else available: reserve is free to work
    assert "r" not in r.wants
    held = dev("r", soc=90, release=True)
    held.config.extra["role"] = "reserve"
    r = compute(_hold_world([dev("a", soc=12), held]))
    assert r.wants["r"].mode is Mode.AUTO                             # and it is handed back, not left on hold


def test_rate_table_with_several_cheap_windows():
    rt = RateTable(peak=30, offpeak=10, offpeak_start=time(4), offpeak_end=time(7), extra_windows=[(time(13), time(16)), (time(22), time(0))])
    at = lambda h, m=0: datetime(2026, 11, 10, h, m, tzinfo=UTC)
    assert [rt.price_at(at(h)) for h in (3, 4, 6, 7, 13, 15, 16, 22, 23)] == [30, 10, 10, 30, 10, 10, 30, 10, 10]
    assert rt.price_at(datetime(2026, 11, 11, 0, 0, tzinfo=UTC)) == 30
    assert rt.minutes_to_cheap(time(12, 30)) == (30, time(13)) and rt.minutes_to_cheap(time(23)) == (300, time(4))
    assert RateTable(peak=30, offpeak=10).minutes_to_cheap(time(1)) is None


def test_settings_cheap_windows_parse_and_reject():
    from core.settings import SettingsError, build, clean, parse_windows
    assert parse_windows("13:00-16:00, 22:00 - 00:00") == [(time(13), time(16)), (time(22), time(0))]
    assert parse_windows("") == []
    # written as people write them: a dot in the time, "to", 24:00 for the end of the day
    assert parse_windows("13.00-16.00; 22:00 to 24:00, 01:00 TO 02:30") == [(time(13), time(16)), (time(22), time(0)), (time(1), time(2, 30))]
    for bad in ("13:00", "13:00-13:00", "x-y", "25:00-26:00", "-05:30"):
        try:
            clean({"offpeak_extra": bad})
            assert False, bad
        except SettingsError:
            pass
    assert clean({"weather_entity": "weather.home"})["weather_entity"] == "weather.home"
    try:
        clean({"weather_entity": "sensor.outside_temperature"})
        assert False
    except SettingsError as err:
        assert "weather entity (weather.*)" in str(err), err
    assert clean({"cooldown_s": "3600"})["cooldown_s"] == 3600
    try:
        clean({"cooldown_s": "1e6"})
        assert False
    except SettingsError as err:
        assert "cooldown_s must be 0-3600" in str(err), err
    try:
        parse_windows("13:00-13:00")
        assert False
    except SettingsError as err:
        assert "starts and ends at the same time" in str(err), err
    s = build(clean({"offpeak_extra": "13:00-16:00", "save_for_peak": True, "daily_summary_time": "07:45", "divert_entity": "switch.immersion"}))
    assert s.offpeak_extra == [(time(13), time(16))] and s.engine.save_for_peak and s.daily_summary_time == time(7, 45)


def test_diverter_waits_then_switches_and_releases():
    from core.insights import Diverter
    d = Diverter()
    assert d.decide(0, 97, -800, 500, 95) is None            # surplus seen: start timing
    assert d.decide(60, 97, -800, 500, 95) is None
    assert d.decide(130, 97, -900, 500, 95) == "on"
    assert d.decide(140, 97, -50, 500, 95) is None           # the load now uses the surplus: stays on
    assert d.decide(150, 97, 300, 500, 95) is None           # importing: start timing
    assert d.decide(200, 97, -100, 500, 95) is None          # recovered: timer cancelled
    assert d.decide(210, 97, 300, 500, 95) is None
    assert d.decide(340, 97, 300, 500, 95) == "off"
    assert d.decide(350, 60, -900, 500, 95) is None          # not full: never on
    d2 = Diverter()
    d2.on = True
    assert d2.decide(0, None, None, 500, 95) is None and d2.decide(130, None, None, 500, 95) == "off"   # no data: release the load


# ---------------------------------------------------------------- charge source: grid / solar only / grid + solar
def _src_world(devs, source, grid, power=2000, **kw):
    from test_engine import sched
    return World(now=TUE_22, devices=devs, settings=Settings(import_limit_w=None), grid_w=grid,
                 schedules=[sched(power=power, source=source)], **kw)


def test_grid_source_is_the_fixed_power_whatever_the_meter_says():
    for grid in (None, -3000, 0, 4000):
        r = compute(_src_world([dev("a")], "grid", grid))
        assert r.wants["a"].mode is Mode.CHARGE and r.wants["a"].power_w == 2000 and r.reasons["a"] == "schedule 's'"


def test_solar_only_follows_the_surplus_and_never_imports():
    r = compute(_src_world([dev("a", power=0)], "solar", -1500))
    assert r.wants["a"].mode is Mode.CHARGE and r.wants["a"].power_w == 1500 and "(solar only)" in r.reasons["a"]
    r = compute(_src_world([dev("a", power=1500)], "solar", 0))               # already taking the surplus, meter balanced: keep going
    assert r.wants["a"].power_w == 1500
    r = compute(_src_world([dev("a", power=1500)], "solar", 600))             # a cloud: charging now imports 600 W -> back off
    assert r.wants["a"].power_w == 900
    r = compute(_src_world([dev("a", power=0)], "solar", 800))                # importing, no surplus: wait, do not discharge either
    assert r.wants["a"].mode is Mode.HOLD
    r = compute(_src_world([dev("a", power=0)], "solar", -5000))              # the schedule's power is the ceiling
    assert r.wants["a"].power_w == 2000
    r = compute(_src_world([dev("a", power=0)], "solar", None))               # no meter: cannot know the surplus -> wait
    assert r.wants["a"].mode is Mode.HOLD and any("grid meter" in n for n in r.notes)


def test_grid_plus_solar_takes_the_fixed_power_and_any_extra_surplus():
    r = compute(_src_world([dev("a", power=2000)], "both", 0))
    assert r.wants["a"].power_w == 2000 and "(grid + solar)" in r.reasons["a"]
    r = compute(_src_world([dev("a", power=2000)], "both", -800))             # exporting 800 W while charging: soak it up too
    assert r.wants["a"].power_w == 2800
    r = compute(_src_world([dev("a", power=2000)], "both", -9000))            # never above the battery's own limit
    assert r.wants["a"].power_w == 3000
    r = compute(_src_world([dev("a", power=0)], "both", None))                # no meter: plain fixed power
    assert r.wants["a"].power_w == 2000


def test_solar_surplus_is_shared_and_ignores_deliberate_charging_elsewhere():
    r = compute(_src_world([dev("a", power=0), dev("b", power=0)], "solar", -2000))
    assert r.wants["a"].power_w == 1000 and r.wants["b"].power_w == 1000      # two batteries split the surplus, no overshoot
    from test_engine import sched
    w = World(now=TUE_22, devices=[dev("a", power=0), dev("g", power=2000)], settings=Settings(import_limit_w=None), grid_w=1500,
              schedules=[sched("sol", devs=("a",), power=3000, source="solar"), sched("grd", devs=("g",), power=2000)])
    r = compute(w)                                                             # 'g' charges 2000 W on purpose; import is only 1500 W
    assert r.wants["a"].power_w == 500 and r.wants["g"].power_w == 2000       # so 500 W of real surplus is left for 'a'


def test_solar_only_on_a_hold_only_battery_becomes_hold():
    eco = dev("e", soc=50, modes=[Mode.AUTO, Mode.HOLD], mc=0, md=0)
    r = compute(_src_world([eco], "solar", 300))
    assert r.wants["e"].mode is Mode.HOLD and "(solar only)" in r.reasons["e"]
    assert "e" not in compute(_src_world([eco], "solar", -1000)).wants         # spare solar: it takes that in on its own control (#1414)
    r = compute(_src_world([eco], "grid", -1000))                             # a grid charge it cannot do: left alone, with a note
    assert "e" not in r.wants and any("not supported" in n for n in r.notes)


def test_schedule_source_round_trips_and_validates():
    from core.serde import ValidationError, schedule_from_dict, schedule_to_dict
    base = {"id": "s", "start": "10:00", "end": "15:00", "mode": "charge", "power_w": 2000}
    assert schedule_to_dict(schedule_from_dict(base))["source"] == "grid"                      # old schedules behave as before
    assert schedule_to_dict(schedule_from_dict({**base, "source": "solar"}))["source"] == "solar"
    assert schedule_to_dict(schedule_from_dict({**base, "mode": "discharge", "source": "solar"}))["source"] == "grid"
    try:
        schedule_from_dict({**base, "source": "wind"})
        assert False
    except ValidationError:
        pass


# ---------------------------------------------------------------- goals: solar only / solar first then grid; panels; export price
def _goal_src_world(source, grid, soc=40, cheap_now_slot=False, **kw):
    # prices: a cheap slot either right now or only later, so the grid plan is or is not charging at this moment
    def slot(i, p):
        return Slot(TUE_22 + timedelta(minutes=30 * i), TUE_22 + timedelta(minutes=30 * (i + 1)), p)
    prices = [slot(i, (5 if (i == 0) == cheap_now_slot and (cheap_now_slot or i >= 12) else 30)) for i in range(18)]
    return World(now=TUE_22, devices=[dev("a", soc=soc, power=0)], settings=Settings(import_limit_w=None), grid_w=grid,
                 goals=[Goal("g", frozenset(), 90, time(7, 0), source=source)], rates=RateTable(prices), **kw)


def test_solar_goal_takes_only_surplus_and_leaves_the_battery_alone_otherwise():
    r = compute(_goal_src_world("solar", -1200))
    assert r.wants["a"].mode is Mode.CHARGE and r.wants["a"].power_w == 1200 and "(solar only)" in r.reasons["a"]
    assert not r.allocs                                                         # a solar goal never plans grid slots
    for grid in (500, None):                                                    # no surplus / no meter: no instruction at all (not Hold)
        assert "a" not in compute(_goal_src_world("solar", grid)).wants
    assert "a" not in compute(_goal_src_world("solar", -1200, soc=95)).wants    # already at the target
    w = World(now=TUE_22, devices=[dev("a", soc=40, power=0)], settings=Settings(import_limit_w=None), grid_w=-900,
              goals=[Goal("g", frozenset(), 90, time(7, 0), source="solar")], rates=None)
    r = compute(w)
    assert r.wants["a"].power_w == 900 and not any("price data" in n for n in r.notes)   # needs no prices at all


def test_solar_first_goal_uses_solar_now_and_the_cheap_slots_later():
    later = compute(_goal_src_world("both", -1000))                             # cheap slot is hours away: only solar for now
    assert later.wants["a"].power_w == 1000 and "(solar only)" in later.reasons["a"] and later.allocs
    assert "a" not in compute(_goal_src_world("both", 400)).wants               # no surplus, not a cheap slot: leave it be
    now = compute(_goal_src_world("both", 0, cheap_now_slot=True))              # in the cheap slot: grid charge
    assert now.wants["a"].mode is Mode.CHARGE and now.wants["a"].power_w >= 1000 and "(grid + solar)" in now.reasons["a"]
    plain = compute(_goal_src_world("grid", -1000))                             # the old behaviour is untouched
    assert "a" not in plain.wants and plain.allocs


def test_stale_grid_reading_is_not_used_to_steer_solar_charging():
    assert "a" not in compute(_goal_src_world("solar", -1200, grid_fresh=False)).wants
    r = compute(_src_world([dev("a", power=0)], "solar", -1500, grid_fresh=False))
    assert r.wants["a"].mode is Mode.HOLD and any("live grid" in n for n in r.notes)


def test_export_paying_more_than_storing_leaves_surplus_to_export():
    r = compute(_goal_src_world("solar", -1200, export_better=True))
    assert "a" not in r.wants and any("exporting pays more" in n for n in r.notes)
    r = compute(_src_world([dev("a", power=0)], "solar", -1500, export_better=True))
    assert r.wants["a"].power_w == 1500                                         # an explicit schedule is still obeyed


def test_hold_only_battery_without_panels_is_not_held_for_solar_only():
    no_panels = dev("e", soc=50, modes=[Mode.AUTO, Mode.HOLD], mc=0, md=0)
    no_panels.has_solar = False
    r = compute(_src_world([no_panels], "solar", -1000))
    assert "e" not in r.wants and any("without panels" in n for n in r.notes)
    for known in (True, None):                                                  # panels, or not known: Hold so its panels charge it
        d = dev("e", soc=50, modes=[Mode.AUTO, Mode.HOLD], mc=0, md=0)
        d.has_solar = known
        assert compute(_src_world([d], "solar", 300)).wants["e"].mode is Mode.HOLD


def test_goal_and_battery_fields_round_trip():
    from core.serde import ValidationError, device_from_dict, device_to_dict, goal_from_dict, goal_to_dict
    g = {"id": "g", "target_soc": 90, "by": "07:00"}
    assert goal_to_dict(goal_from_dict(g))["source"] == "grid" and goal_to_dict(goal_from_dict({**g, "source": "both"}))["source"] == "both"
    d = {"device_id": "a", "kind": "anker_e5000_pro", "connection": {"host": "10.0.0.2"}, "capacity_wh": 10000, "max_charge_w": 3000, "max_discharge_w": 3000}
    assert device_to_dict(device_from_dict(d))["solar"] == "auto" and device_to_dict(device_from_dict({**d, "solar": "yes"}))["solar"] == "yes"
    for bad in (lambda: goal_from_dict({**g, "source": "x"}), lambda: device_from_dict({**d, "solar": "maybe"})):
        try:
            bad()
            assert False
        except ValidationError:
            pass


def test_grid_order_setting_and_battery_meter_flag():
    from core.serde import ValidationError, device_from_dict, device_to_dict
    from core.settings import SettingsError, build, clean
    assert build({}).grid_order == ["sensor", "meter", "battery", "glow", "ihd", "cloud"]
    assert build(clean({"grid_order": " glow , sensor,glow"})).grid_order == ["glow", "ihd", "sensor", "meter"]   # order kept, duplicates dropped
    # an order saved before smart meters existed gets them after the sensor; one saved with the meter switched off keeps it off.
    # The IHD tab's meter readers likewise go in after the Glow, or (no Glow) last but the cloud figure, never first.
    assert build({"grid_order": "sensor,battery,glow,cloud"}).grid_order == ["sensor", "meter", "battery", "glow", "ihd", "cloud"]
    assert build({"grid_order": "battery,glow"}).grid_order == ["meter", "battery", "glow", "ihd"]
    assert build({"grid_order": "sensor,battery,cloud"}).grid_order == ["sensor", "meter", "battery", "ihd", "cloud"]
    assert build({"grid_order": "battery"}).grid_order == ["meter", "battery", "ihd"]
    assert clean({"grid_order": "battery,-meter,sensor,-glow"})["grid_order"] == "battery,sensor,-meter,-glow"
    assert build(clean({"grid_order": "battery,-meter,sensor,-ihd"})).grid_order == ["battery", "sensor"]
    # a smart meter by name in its own place (#634): "meter" (any other) goes after the named ones; one left out by name is
    # kept at the end with its "-", so that "meter" passes it by
    assert build(clean({"grid_order": "sensor,meter:x1m,glow,meter:anker,-meter:old"})).grid_order == [
        "sensor", "meter:x1m", "glow", "ihd", "meter:anker", "meter", "-meter:old"]
    assert clean({"grid_order": "Meter:x1m,-meter:anker,-meter,battery"})["grid_order"] == "meter:x1m,battery,-meter,-meter:anker"
    assert build({"grid_order": "battery,meter:a,-meter:a"}).grid_order == ["battery", "meter:a", "meter", "ihd"]   # (in use wins)
    for bad in ("", "wind", "sensor,x", "-meter", "-wind,sensor", "meter:", "meter:bad id", "-meter:a", "meter:a b"):
        try:
            clean({"grid_order": bad})
            assert False, bad
        except SettingsError:
            pass
    base = {"device_id": "a", "connection": {"host": "10.0.0.2"}, "capacity_wh": 10000, "max_charge_w": 3000, "max_discharge_w": 3000}
    plug = device_from_dict({**base, "kind": "anker_e5000_pro"})
    x1 = device_from_dict({**base, "kind": "anker_x1"})
    assert plug.extra["house_meter"] is False and x1.extra["house_meter"] is True                     # what 'auto' means per model
    assert device_to_dict(device_from_dict({**base, "kind": "anker_e5000_pro", "grid_meter": "yes"}))["grid_meter"] == "yes"
    try:
        device_from_dict({**base, "kind": "anker_x1", "grid_meter": "maybe"})
        assert False
    except ValidationError:
        pass


def test_grid_events_record_start_end_and_charge_and_survive_a_round_trip():
    from core.insights import GridEvents
    g, t = GridEvents(), datetime(2026, 11, 10, 3, 0, tzinfo=UTC)
    g.observe("a", "A", False, t, 80)
    assert g.events == []
    g.observe("a", "A", True, t, 80)
    g.observe("a", "A", True, t + timedelta(minutes=1), 79)
    assert len(g.events) == 1 and g.events[0]["end"] is None
    g.observe("a", "A", None, t + timedelta(minutes=2), 78)        # cannot tell: nothing changes
    assert g.events[0]["end"] is None
    g.observe("a", "A", False, t + timedelta(minutes=20), 60)
    e = GridEvents(g.dump()).view()[0]
    assert e["soc_start"] == 80 and e["soc_end"] == 60 and e["end"]


def test_health_trend_warns_when_packs_drift_apart_or_run_hot():
    from core.insights import HealthTrend
    h = HealthTrend()
    for i in range(7):
        h.update(f"2026-11-0{i + 1}", "a", 30.0, (500, 501, 500))
    assert h.warning("a") is None
    h.update("2026-11-08", "a", 31.0, (500, 520, 500))
    assert h.warning("a") is None                          # one day's highest reading: a moment at the end of a charge (#750)
    h.update("2026-11-09", "a", 31.0, (500, 501, 500))
    assert h.warning("a") is None                          # and gone the next day
    h.update("2026-11-10", "a", 31.0, (500, 520, 500))
    assert "drifted" in h.warning("a")                     # two of three days: it is not passing
    hot = HealthTrend()
    hot.update("2026-11-01", "a", 70.0, ())
    assert "70" in hot.warning("a") and "70" in hot.warning("a", "2026-11-01")
    assert hot.warning("a", "2026-11-04") is None          # quiet since that hot day: not "at 70 °C today" days later
    cool = HealthTrend()
    cool.update("2026-11-01", "a", 55.0, ())
    assert cool.warning("a") is None
    assert HealthTrend(h.dump()).series("a")[-1] == h.series("a")[-1]


def test_removing_a_battery_closes_its_open_outage():
    from core.insights import GridEvents
    g, t = GridEvents(), datetime(2026, 11, 10, 3, 0, tzinfo=UTC)
    g.observe("a", "A", True, t, 80)
    g.forget("a", t + timedelta(minutes=5))
    assert g.events[0]["end"] and g.view()[0]["end"] == g.events[0]["end"]


def test_damaged_saved_history_is_dropped_not_fatal():
    from core.insights import GridEvents, HealthTrend, UsageHistory
    u = UsageHistory({"2026-11-01": {"imp": [0.0] * 48, "exp": [0.0] * 48, "load": ["x"] * 48, "pv": [0.0] * 48}})
    assert "2026-11-01" in u.days and "load" not in u.days["2026-11-01"]
    assert GridEvents([{"start": "2026-11-01T00:00:00"}, "junk", None]).events == []
    h = HealthTrend({"a": {"2026-11-01": {}}, "b": "junk"})
    assert h.warning("a") is None and h.series("a") == [["2026-11-01", None, None]]


def test_plan_log_averages_per_slot_and_scores_how_closely_the_plan_was_followed():
    from datetime import datetime, timezone
    from hp.core.insights import PlanLog
    log = PlanLog()
    t0 = datetime(2026, 3, 1, 1, 0, tzinfo=timezone.utc)
    for k in range(8):                                           # four hours of half-hour slots, 2 samples each
        for j in range(2):
            t = t0.replace(hour=1 + k // 2, minute=30 * (k % 2))
            log.add(t, "e", 2000.0, 1800.0 if j else 2200.0)     # follows the plan on average
    log.add(t0.replace(hour=6), "e", None, -300.0)               # left to itself: an actual figure only
    now = datetime(2026, 3, 1, 8, 10, tzinfo=timezone.utc)
    v = log.view("e", now, hours=24)
    row = {r[0][11:16]: r for r in v["rows"]}
    assert row["01:00"][1:] == [2000, 2000] and row["06:00"][1:] == [None, -300]
    assert v["match_pct"] == 100
    off = PlanLog()
    for k in range(6):
        off.add(t0.replace(hour=1 + k // 2, minute=30 * (k % 2)), "e", 2000.0, 0.0)   # told to charge, did nothing
    assert off.view("e", now)["match_pct"] == 0


def test_plan_log_judges_only_the_minutes_the_battery_was_told_something():
    """Told to discharge for 10 minutes of each half-hour and on its own control for 20, charging from solar: it followed (#908)."""
    from datetime import datetime, timedelta, timezone
    from hp.core.confidence import charge_ratios
    from hp.core.insights import PlanLog
    log, t0 = PlanLog(), datetime(2026, 3, 1, 1, 0, tzinfo=timezone.utc)
    for m in range(0, 180, 5):
        told = m % 30 < 10
        log.add(t0 + timedelta(minutes=m), "e", -900.0 if told else None, -900.0 if told else 1500.0)
        log.add(t0 + timedelta(minutes=m), "c", 2000.0 if told else None, 1000.0 if told else 0.0)
    now = t0 + timedelta(hours=4)
    v = log.view("e", now)
    assert v["match_pct"] == 100 and all(p == a == 700 for _, p, a in v["rows"] if a is not None), v
    c = log.view("c", now)                                   # half of what it was told, for a third of each half-hour
    assert c["match_pct"] == 50 and {(p, a) for _, p, a in c["rows"] if a is not None} == {(667, 333)}, c
    assert charge_ratios(log.days, {"c"}) == [0.5] * 6
    raw = {"ps": [9000.0] * 48, "pn": [5] * 48, "as": [9000.0] * 48, "an": [10] * 48}
    assert charge_ratios({"d": {"c": raw}}, {"c"}) == [] and charge_ratios({"d": {"c": {**raw, "an": [5] * 48}}}, {"c"}) == [1.0] * 48
    few = PlanLog()
    for m in (0, 30, 60):
        few.add(t0 + timedelta(minutes=m), "e", 500.0, 500.0)
    assert few.view("e", now)["match_pct"] is None                   # three half-hours are too few to judge
    # saved before this was kept: a half-hour it was told for only part of cannot be judged, one told all along can
    old = {k: v for k, v in log.dump()["2026-03-01"]["e"].items() if k not in ("at", "nt")}
    assert PlanLog({"2026-03-01": {"e": old}}).view("e", now)["match_pct"] is None
    assert PlanLog({"2026-03-01": {"e": {**old, "pn": old["an"], "ps": old["as"]}}}).view("e", now)["match_pct"] == 100


def test_plan_log_survives_a_save_and_ignores_damaged_days():
    from datetime import datetime, timezone
    from hp.core.insights import PlanLog
    log = PlanLog()
    t = datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc)
    log.add(t, "e", 100.0, 90.0)
    again = PlanLog({**log.dump(), "2026-03-02": {"e": {"ps": [1]}}})       # a damaged day alongside a good one
    assert "2026-03-02" not in again.days and again.days["2026-03-01"]["e"]["ps"][24] == 100.0
    nan = {k: ["nan" if k == "as" else 0] * 48 for k in ("ps", "pn", "as", "an")}
    worse = PlanLog({**log.dump(), "2026-03-01": {**log.dump()["2026-03-01"], "f": nan}})   # NaN/inf: dropped, never a failed view
    assert "f" not in worse.days["2026-03-01"] and worse.view("e", t)["rows"]


def test_plan_chart_rows_stay_evenly_spaced_when_the_clocks_change():
    import pytest
    from datetime import datetime, timedelta, timezone
    from hp.core.insights import PlanLog
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo("Europe/London")
    except Exception:  # noqa: BLE001 - no time zone database on this machine
        pytest.skip("no tz database")
    for now in (datetime(2026, 10, 25, 12, 10, tzinfo=tz), datetime(2026, 3, 29, 12, 10, tzinfo=tz)):
        log = PlanLog()
        cur = now.astimezone(timezone.utc) - timedelta(hours=26)
        while cur < now.astimezone(timezone.utc):
            log.add(cur.astimezone(tz), "a", 1000.0, 900.0)
            cur += timedelta(minutes=30)
        rows = log.view("a", now)["rows"]
        inst = [datetime.fromisoformat(r[0]).astimezone(timezone.utc) for r in rows]
        assert len(rows) == 48 and {b - a for a, b in zip(inst, inst[1:])} == {timedelta(minutes=30)}, now


def test_outages_seen_by_two_batteries_are_counted_once():
    from datetime import datetime, timedelta, timezone
    from hp.core.insights import GridEvents
    t0 = datetime(2026, 11, 10, 12, 0, tzinfo=timezone.utc)
    g = GridEvents()
    for did in ("a", "b"):                                   # both batteries report the same 30-minute outage (a little apart)
        g.observe(did, did, True, t0 + (timedelta(seconds=20) if did == "b" else timedelta(0)), 50)
        g.observe(did, did, False, t0 + timedelta(minutes=30), 40)
    g.observe("a", "a", True, t0 + timedelta(days=2), 60)    # a second, separate outage (still open)
    count, mins = g.outages_since((t0 - timedelta(days=1)).isoformat(), t0 + timedelta(days=2, minutes=10))
    assert count == 2 and abs(mins - 40) < 0.5, (count, mins)


def test_a_slow_pack_drift_is_judged_against_where_it_began():
    from core.insights import HealthTrend
    # the user's X1: the pack voltage spread (%) each day, about 2.5 for a week, then creeping up to 5.06 on 29 November (a second day of it here, #750)
    spread = [2.49, 3.06, 2.5, 2.48, 2.28, 2.47, 2.85, 3.43, 2.85, 4.0, 4.0, 4.32, 4.31, 4.58, 5.06, 5.06]
    h = HealthTrend()
    for i, sp in enumerate(spread):
        h.update(f"2026-11-{15 + i}", "x1", 30.0, (100.0, 100.0 + sp))     # (packs 100 V and 100 + sp V: about sp % apart)
    assert "drifted apart" in (h.warning("x1") or ""), h.series("x1")      # 5 % against the 2.5 % it began at
    assert "(4.9% voltage spread, usually 2.5%)" in (h.warning("x1") or ""), h.warning("x1")     # (one decimal, as the panel shows)
    # back down to the usual for two days: no warning
    h.update("2026-12-01", "x1", 30.0, (100.0, 102.9))
    h.update("2026-12-02", "x1", 30.0, (100.0, 102.9))
    assert h.warning("x1") is None


def test_a_half_hour_barely_seen_is_not_learned():
    p = LoadProfile()
    t = datetime(2026, 11, 3, 10, 0, tzinfo=UTC)
    for s in range(LoadProfile.MIN_SAMPLES_PER_VISIT - 1):        # a restart in it: too few readings
        p.record(t + timedelta(seconds=10 * s), 900)
    p.record(t + timedelta(minutes=30), 100)                       # the next half-hour: the last one is over
    kind, i = LoadProfile._slot(t)
    assert p.n[kind][i] == 0


def test_backup_sockets_count_in_how_long_the_batteries_last_and_in_the_replay():
    """What the sockets on a backup port draw is fed by the batteries too, though the house's figure leaves it out (#784)."""
    from core.insights import UsageHistory
    from core.tariffs import parse_tariffs
    from core.whatif import simulate

    b = [BatteryFigures(10000, 50, True, 0, 10)]
    assert combine(b, 500)["runtime_h"] == 8.0 and combine(b, 500)["draw_w"] == 500
    c = combine(b, 500, 1000)
    assert c["runtime_h"] == 4.0 and c["load_w"] == 500 and c["draw_w"] == 1000
    h = UsageHistory()
    t = datetime(2026, 12, 1, 12, 0)
    h.add(t, 0, 0, 0.0, 0.0, 0.0)
    assert h.days == {}
    h.add(t, 0.5, 0, 0.2, 0.0)
    assert "port" not in h.days["2026-12-01"]
    h.add(t, 0, 0, 0.0, 0.0, 0.3)
    again = UsageHistory(h.dump())
    assert again.days["2026-12-01"]["port"][24] == 0.3 and again.dump() == h.dump()
    bad = h.dump()
    bad["2026-12-01"]["port"] = [1, 2]
    assert "port" not in UsageHistory(bad).days["2026-12-01"]
    got = simulate(again.days, parse_tariffs("Flat; peak=0.2")[0], 0.0, 0.0)
    assert abs(got["import_kwh"] - 0.5) < 1e-6, got


def test_expected_use_guessed_from_the_other_half_of_the_week():
    """The first weekend: the weekdays' use rather than nothing known (#902)."""
    from datetime import datetime, timedelta

    p = LoadProfile()
    mon = datetime(2026, 12, 7, 18, 0)
    for day in (0, 1):
        for m in range(10):
            p.record(mon + timedelta(days=day, minutes=m), 1500.0)
    sat = datetime(2026, 12, 12, 18, 0)
    p.record(sat, 0.0)                                                          # (folds the weekday's visit)
    assert p.expected_wh(sat, 0.5) is None and p.expected_wh(sat, 0.5, guess=True) == 750.0
    assert p.expected_wh(sat, 1.0, guess=True) is None                          # 18:30 was never seen at all
    p.n["we"][36], p.avg["we"][36] = 1, 600.0                                   # one visit of its own: two of the other's still count more
    assert p.expected_wh(sat, 0.5, guess=True) == 750.0
    p.n["wd"][36] = 1                                                           # as little known of either: its own
    assert p.expected_wh(sat, 0.5, guess=True) == 300.0
    p.n["we"][36] = 2
    assert p.expected_wh(sat, 0.5) == 300.0


def test_what_the_batteries_sell_is_not_solar_left_unused():
    """A day of paid export read "0% of your solar was used at home" (#905)."""
    from core.monthly import month_report
    from core.yearly import MonthArchive

    d = DailyStats()
    d.add("2026-12-01", pv_kwh=10.0, export_kwh=12.0, pv_used_kwh=10.0, battery_export_kwh=9.0)
    assert d.self_consumption("2026-12-01") == 70.0 == DailyStats(d.dump()).self_consumption("2026-12-01")
    r = month_report("2026-12", {}, d.days, 10000.0)
    assert (r["self_use_pct"], r["export_kwh"], r["solar_out_kwh"]) == (70, 12.0, 3.0)
    a = MonthArchive()
    a.update(["2026-12"], {}, d.days, 10000.0)
    assert MonthArchive(a.dump()).year("2026", "£")["self_use_pct"] == 70
    kept = a.dump()
    odd = MonthArchive({k: {**m, "solar_out_kwh": -5.0} for k, m in kept.items()})          # a damaged figure: never above 100 %
    assert odd.year("2026", "£")["self_use_pct"] == 100
    a.months["2026-12"].pop("solar_out_kwh")                                    # a month kept before this was counted: as it was
    assert a.year("2026", "£")["self_use_pct"] == 0


def test_round_trip_before_the_first_week_counts_what_the_battery_holds():
    """out / in alone took what it still held for lost (#906)."""
    h = Health()
    h.update("2026-W50", {"a": (0.0, 0.0, 2.0, False)})
    assert h.so_far("a", 0.0, 0.0, 2.0, 10.0) is None and h.so_far("a", 1.5, 1.2, 2.0, 10.0) is None and h.so_far("b", 9.0, 5.0, 1.0, 10.0) is None
    assert h.so_far("a", 8.0, 0.0, 9.3, 10.0) is None                       # charged only: nothing came out yet
    assert h.so_far("a", 10.0, 3.0, 7.5, 10.0) == 85.0                      # 3 out and 5.5 kept, of 10 in (30 % before)
    assert h.so_far("a", 5.0, 9.0, 2.0, 10.0) is None                       # more than went in: not believable
    h.update("2026-W50", {"o": (0.0, 0.0, 2.0, True)})                     # the battery's own totals: what it held then is another count
    assert h.so_far("o", 10.0, 3.0, 7.5, 10.0) is None
    assert h.so_far("a", 10.0, 3.0, None, 10.0) is None and h.so_far("a", 60.0, 50.4, None, 10.0) == 84.0


def test_until_full_stops_at_a_batterys_own_charge_limit():
    """90 % set in its own app: the last tenth is not room (#1046)."""
    a = BatteryFigures(10000, 50, True, 1000, 10, full_pct=90)
    assert combine([a])["full_in_h"] == 4.0
    assert combine([a, BatteryFigures(10000, 95, True, 0, 10, full_pct=90)])["full_in_h"] == 4.0      # (above its limit: no room, not less)
    assert combine([BatteryFigures(10000, 50, True, 1000, 10)])["full_in_h"] == 5.0


@pytest.mark.parametrize("source,why", [("grid", ""), ("both", "(solar only)")])
def test_a_charge_of_0_w_holds_a_battery_that_picks_its_own_rate(source, why):
    """#1344: told to charge with a power it cannot take, it charged from the grid at all of its own rate."""
    from core.engine import DevIn, World, compute
    from core.models import Actual, Capabilities, Desired, DeviceConfig, Mode
    from core.report import schedule_warnings
    from core.schedule import ScheduleEntry
    now = datetime(2026, 12, 2, 14, 0, tzinfo=timezone.utc)

    def run(power, modes=(Mode.AUTO, Mode.CHARGE, Mode.HOLD), rate=False, total=None):
        caps = Capabilities(5000, 1200, 1200, 10, frozenset(modes), rate)
        d = DevIn(DeviceConfig("a", "A", "x", caps), Actual(online=True, soc=40.0, power_w=0.0))
        e = ScheduleEntry("s", frozenset({"a"}), time(13), time(16), Desired(Mode.CHARGE, power, target_soc=80), source=source, total_power_w=total)
        return compute(World(now, [d], schedules=[e], grid_w=500.0))

    r = run(0)
    assert r.wants["a"].mode is Mode.HOLD and why in r.reasons["a"]
    assert run(800).wants["a"].mode is Mode.CHARGE and run(0, total=800).wants["a"].mode is Mode.CHARGE
    assert run(0, rate=True).wants["a"].power_w == 0                            # (one that is told its power: nothing, as asked)
    if source == "grid":
        assert "a" not in run(0, modes=(Mode.AUTO, Mode.HOLD)).wants            # (its message says that it does nothing to it)
    row = {"mode": "charge", "source": source, "power_w": 0, "device_ids": ["a"], "start": "13:00", "end": "16:00"}
    dev = {"device_id": "a", "name": "A", "supported_modes": ["auto", "charge", "hold"], "power_control": False}
    assert any("holds" in x for x in schedule_warnings(row, [dev]))
    assert any("cannot charge on command" in x for x in schedule_warnings(row, [{**dev, "power_control": True, "supported_modes": ["auto", "hold"]}]))
    assert source == "grid" or not any("spare solar" in x for x in schedule_warnings({**row, "total_power_w": 800}, [dev]) + schedule_warnings({**row, "power_w": 800}, [dev])
                                       + schedule_warnings(row, [{**dev, "power_control": True}]))
