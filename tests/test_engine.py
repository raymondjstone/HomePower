from dataclasses import replace
from datetime import datetime, time, timedelta, timezone

import pytest

from core.alerts import AlertTracker
from core.energy import EnergyMeter, Ledger
from core.engine import DevIn, Settings, World, compute
from core.goals import Goal, next_deadline
from core.grid import apply_load_rules, backup_desired, better_alone, export_guard, peak_shave, split_power
from core.models import Actual, Capabilities, Desired, DeviceConfig, Mode
from core.planner import Need, adjust_target_for_forecast, plan_charge, power_now
from core.preview import find_conflicts, preview
from core.rates import RateTable, Slot, parse_rates
from core.schedule import ScheduleEntry

UTC = timezone.utc
NOW = datetime(2026, 11, 10, 22, 0, tzinfo=UTC)   # a Tuesday


def dev(did="a", soc=50.0, power=0.0, cap=10000, mc=3000, md=3000, min_soc=10, modes=None, mode=Mode.AUTO,
        set_w=None, release=False, held=False, controllable=True, online=True, grid=None):
    caps = Capabilities(cap, mc, md, min_soc, frozenset(modes) if modes else frozenset(Mode))
    cfg = DeviceConfig(did, did, "x", caps, extra={"control_enabled": controllable})
    act = Actual(online=online, soc=soc if online else None, power_w=power, mode=mode, set_power_w=set_w, grid_w=grid)
    return DevIn(cfg, act, release_pending=release, guard_held=held, controllable=controllable)


def world(devs, **kw):
    st = kw.pop("settings", Settings(import_limit_w=None))
    return World(now=kw.pop("now", NOW), devices=devs, settings=st, **kw)


def sched(sid="s", mode=Mode.CHARGE, power=2000, start=time(21), end=time(23), prio=0, **kw):
    return ScheduleEntry(sid, frozenset(kw.pop("devs", ())), start, end, Desired(mode, power), priority=prio, **kw)


# ------------------------------------------------------------------ split_power
def test_split_power_proportional_and_capped():
    r = split_power(3000, [("a", 1, 5000), ("b", 2, 5000)])
    assert r == {"a": 1000, "b": 2000}
    r = split_power(5000, [("a", 1, 1000), ("b", 1, 5000)])      # a saturates, b takes the rest
    assert r == {"a": 1000, "b": 4000}
    assert split_power(9000, [("a", 1, 1000), ("b", 1, 2000)]) == {"a": 1000, "b": 2000}
    assert split_power(1000, []) == {} and split_power(0, [("a", 1, 100)]) == {"a": 0}
    assert split_power(1000, [("a", 0, 5000), ("b", 0, 5000)]) == {"a": 500, "b": 500}   # zero weights -> even


# ------------------------------------------------------------------ rates
def test_parse_rates_octopus_and_nordpool_shapes():
    octo = {"rates": [{"start": "2026-11-10T23:30:00+00:00", "end": "2026-11-11T00:00:00+00:00", "value_inc_vat": 7.5},
                      {"start": "2026-11-10T22:00:00Z", "end": "2026-11-10T22:30:00Z", "value_inc_vat": 24.1}]}
    s = parse_rates(octo)
    assert [x.price for x in s] == [24.1, 7.5] and s[0].start < s[1].start
    npool = {"raw_today": [{"start": "2026-11-10T00:00:00+00:00", "end": "2026-11-10T01:00:00+00:00", "value": 0.2}],
             "raw_tomorrow": [{"start": "2026-11-11T00:00:00+00:00", "end": "2026-11-11T01:00:00+00:00", "value": 0.1}]}
    assert [x.price for x in parse_rates(npool)] == [0.2, 0.1]
    assert parse_rates({"rates": [{"start": "garbage"}, "x", {"start": "2026-11-10T00:00:00Z", "value": "nan?"}]}) == []
    assert parse_rates(None) == []


def test_a_price_without_an_end_or_a_silly_one_never_stops_the_cycle():
    from datetime import datetime, timedelta, timezone
    west, east = timezone(timedelta(hours=-5)), timezone(timedelta(hours=13))
    for tz in (west, east):
        got = parse_rates({"rates": [{"start": "2026-11-10T00:00:00", "end": "9999-12-31T23:59:59", "value": 0.2},
                                     {"start": "0001-01-01T00:00:00", "end": "0001-01-01T00:30:00", "value": 9}]}, tz)
        now = datetime(2026, 12, 1, tzinfo=timezone.utc)
        assert [x.price for x in got if x.start <= now < x.end] == [0.2]                # open-ended: it holds
    assert parse_rates({"rates": [{"start": "2026-11-10T00:00:00", "value": 10 ** 400}]}) == []


def test_slots_are_cut_where_another_price_changes():
    """(#814) A half-hour or hour of import price beside quarter-hours of export prices: the plan sells in the best-paid quarters."""
    from datetime import datetime, timedelta, timezone
    from core.dayplan import plan_day
    from core.rates import RateTable, Slot, cut_at
    t, h, q = datetime(2026, 12, 1, 12, tzinfo=timezone.utc), timedelta(hours=1), timedelta(minutes=15)
    imp = [Slot(t, t + h, 0.3), Slot(t + h, t + 2 * h, 0.3), Slot(t + 2 * h, t + 3 * h, 0.05)]
    exp = [Slot(t + i * q, t + (i + 1) * q, 1.0 if i == 6 else 0.02) for i in range(8)]
    cut = cut_at(imp, exp)
    assert len(cut) == 9 and cut[0] == Slot(t, t + q, 0.3) and cut[-1] == imp[2]
    assert sum((x.end - x.start for x in cut), timedelta()) == 3 * h and cut_at(imp, []) == imp
    plan = plan_day(t, cut, RateTable(exp).price_at, lambda a, b: 0.0, 1000.0, 4000.0, 0.0)
    assert [(x.start, round(x.export_wh)) for x in plan.slots if x.export_wh > 0] == [(t + 6 * q, 1000)]


def test_hundredths_of_other_currencies_are_known():
    from core.rates import unit_kind
    for u in ("Rp./kWh", "Rp/kWh", "gr/kWh", "øre/kWh", "ct/kWh", "p/kWh"):
        assert unit_kind(u) == "pence", u
    assert unit_kind("GBp/kWh") == unit_kind(" GBp / kWh") == "pence" and unit_kind("GBP/kWh") == unit_kind("gbp/kWh") == "main"        # (#856)
    for u in ("CHF/kWh", "PLN/kWh", "zł/kWh", "kr/kWh", "Kr./kWh", "DKK/kWh", "Ft/kWh", "Kč/kWh", "EUR/MWh"):
        assert unit_kind(u) == "main", u


def test_parse_rates_reads_the_lists_of_other_price_integrations():
    """The shapes as their own code writes them (#805): starts only, at 15, 30 or 60 minutes; one list of the coming prices."""
    from datetime import datetime, timedelta, timezone
    t0 = datetime(2026, 11, 10, tzinfo=timezone(timedelta(hours=1)))

    def at(i, step, off=0):
        return t0 + timedelta(minutes=step * i, seconds=off)
    for step in (15, 30, 60):
        n = 1440 // step
        eds = {"raw_today": [{"hour": at(i, step), "price": i / 10} for i in range(n)], "raw_tomorrow": None}        # Energi Data Service
        entsoe = {"prices": [{"time": str(at(i, step)), "price": i / 10} for i in range(n)], "prices_today": [{"time": str(t0), "price": 9}]}
        frank = {"prices": [{"from": at(i, step), "till": at(i + 1, step), "price": i / 10} for i in range(n)]}
        epex = {"data": [{"start_time": at(i, step).isoformat(), "end_time": at(i + 1, step).isoformat(), "price_per_kwh": i / 10} for i in range(n)]}
        for a in (eds, entsoe, frank, epex):
            got = parse_rates(a)
            assert [(x.start, x.end, x.price) for x in got] == [(at(i, step), at(i + 1, step), i / 10) for i in range(n)], (step, list(a))
        amber = parse_rates({"forecasts": [{"start_time": at(i, step, 1).isoformat(), "end_time": at(i + 1, step).isoformat(), "per_kwh": i} for i in range(n)]})
        assert len(amber) == n and amber[-1].price == n - 1
    # starts only with a gap in them: no price is stretched over it
    gap = parse_rates({"prices": [{"time": str(at(i, 60)), "price": 1} for i in (0, 1, 5)]})
    assert [(x.end - x.start).total_seconds() / 60 for x in gap] == [60, 30, 30]
    assert parse_rates({"data": ["x", {"start_time": "junk"}], "forecasts": 5}) == []


def test_a_sensor_giving_the_same_half_hours_twice_prices_each_once():
    """#332: `rates` and `today`/`tomorrow` on one sensor: each half-hour once (the first list's), so the planner cannot book a
    half-hour's charging twice and leave the battery short."""
    t0 = datetime(2026, 12, 7, 0, 0, tzinfo=UTC)
    items = [{"start": (t0 + timedelta(minutes=30 * i)).isoformat(), "end": (t0 + timedelta(minutes=30 * (i + 1))).isoformat(),
              "value": 0.30 if i else 0.05} for i in range(8)]
    slots = parse_rates({"rates": items, "today": [{**x, "value": 9.9} for x in items]})
    assert len(slots) == 8 and slots[0].price == 0.05 and all(s.price != 9.9 for s in slots)
    allocs, unmet = plan_charge(t0, t0 + timedelta(hours=4), [Need("b", 50, 10000, 3000, 100, False, None)], slots)
    assert len({a.start for a in allocs}) == len(allocs)                     # no half-hour booked twice
    hourly = [{"start": "2026-12-07T00:00:00Z", "end": "2026-12-07T01:00:00Z", "value": 0.2}]
    assert [(s.price, s.end.minute) for s in parse_rates({"rates": hourly, "today": items[:2]})] == [(0.2, 0)]   # overlapping: the first's


def test_rate_table_fixed_tariff_window_crosses_midnight():
    rt = RateTable(peak=30.0, offpeak=7.5, offpeak_start=time(0, 30), offpeak_end=time(4, 30))
    assert rt.price_at(datetime(2026, 11, 11, 1, 0, tzinfo=UTC)) == 7.5
    assert rt.price_at(datetime(2026, 11, 11, 12, 0, tzinfo=UTC)) == 30.0
    rt2 = RateTable(peak=30.0, offpeak=7.5, offpeak_start=time(23, 30), offpeak_end=time(5, 30))
    assert rt2.price_at(datetime(2026, 11, 10, 23, 45, tzinfo=UTC)) == 7.5
    assert rt2.price_at(datetime(2026, 11, 11, 3, 0, tzinfo=UTC)) == 7.5
    sl = rt2.slots_between(NOW, NOW + timedelta(hours=4))
    assert sum((s.end - s.start).total_seconds() for s in sl) == 4 * 3600
    assert RateTable().price_at(NOW) is None and RateTable().slots_between(NOW, NOW + timedelta(hours=1)) == []


def cheap_night_rates():
    rt = RateTable(peak=30.0, offpeak=7.5, offpeak_start=time(23, 30), offpeak_end=time(5, 30))
    return rt


# ------------------------------------------------------------------ planner
def test_planner_picks_cheapest_slots_and_respects_power():
    now = datetime(2026, 11, 10, 18, 0, tzinfo=UTC)
    deadline = datetime(2026, 11, 11, 7, 0, tzinfo=UTC)
    slots = cheap_night_rates().slots_between(now, deadline)
    # 5 kWh needed (50% of 10 kWh) at up to 3 kW
    allocs, unmet = plan_charge(now, deadline, [Need("a", 50, 10000, 3000, 100)], slots)
    assert not unmet and allocs
    assert all(a.price == 7.5 for a in allocs)                    # only cheap slots used
    assert all(a.start >= datetime(2026, 11, 10, 23, 30, tzinfo=UTC) for a in allocs)
    got = sum(a.power_w * (a.end - a.start).total_seconds() / 3600 for a in allocs)
    assert got * 0.92 >= 5000 - 1                                  # enough energy after efficiency losses
    assert max(a.power_w for a in allocs) <= 3000


def test_planner_unmet_when_impossible_and_ceiling_shared():
    now = datetime(2026, 11, 10, 22, 0, tzinfo=UTC)
    deadline = now + timedelta(hours=1)
    slots = [Slot(now, deadline, 10.0)]
    allocs, unmet = plan_charge(now, deadline, [Need("a", 0, 10000, 3000, 100)], slots)
    assert "a" in unmet and unmet["a"] > 5000
    allocs, _ = plan_charge(now, deadline, [Need("a", 0, 10000, 3000, 100), Need("b", 0, 10000, 3000, 100)], slots, ceiling_w=4000)
    assert power_now(allocs, "a", now) + power_now(allocs, "b", now) <= 4000


def test_forecast_reduces_target_with_floor():
    assert adjust_target_for_forecast(100, None, 10) == 100
    assert adjust_target_for_forecast(100, 8.0, 10) == 60          # 8 kWh * 0.5 / 10 kWh = 40 points
    assert adjust_target_for_forecast(100, 100.0, 10) == 20        # never below the floor
    assert adjust_target_for_forecast(15, 50.0, 10) == 15          # floor never raises a low target


def test_next_deadline():
    g = Goal("g", frozenset(), 80, time(7), frozenset({1}))        # Tuesdays only
    assert next_deadline(g, datetime(2026, 11, 10, 22, 0, tzinfo=UTC)) is None   # next Tue is 6 days away
    g2 = Goal("g", frozenset(), 80, time(7))
    assert next_deadline(g2, datetime(2026, 11, 10, 22, 0, tzinfo=UTC)) == datetime(2026, 11, 11, 7, 0, tzinfo=UTC)
    assert next_deadline(g2, datetime(2026, 11, 10, 3, 0, tzinfo=UTC)) == datetime(2026, 11, 10, 7, 0, tzinfo=UTC)


# ------------------------------------------------------------------ grid policies
def test_peak_shave_discharges_only_the_excess_and_releases():
    cands = [("a", 0.0, 3000, 5000.0), ("b", 0.0, 3000, 5000.0)]
    r = peak_shave(8000, 7000, cands)                              # 8000 - 6650 target = 1350 over
    assert sum(r.values()) == 1350 and r["a"] == r["b"]
    assert peak_shave(6000, 7000, cands) == {}
    assert sum(peak_shave(9000, 7000, [("a", 0.0, 1000, 1.0)]).values()) == 1000   # capped by the battery


def test_export_guard_trims_discharge_then_charges():
    trims, charges = export_guard(-5200, 3000, {"a": 2000.0}, [("b", 0.0, 3000, 1.0)])
    # 5200 export vs 2850 target: excess 2350 -> trim a's 2000, then 350 charge on b
    assert trims == {"a": 0} and charges == {"b": 350}
    assert export_guard(-1000, 3000, {"a": 500.0}, []) == ({}, {})


def test_load_rules_and_backup():
    assert apply_load_rules(Desired(Mode.DISCHARGE, 1000), {"discharge"}).mode is Mode.HOLD
    assert apply_load_rules(Desired(Mode.CHARGE, 1000), {"discharge"}).mode is Mode.CHARGE
    caps = Capabilities(5000, 3000, 3000, 10)
    assert backup_desired(30, 50, caps).mode is Mode.CHARGE and backup_desired(60, 50, caps) is None
    hold_only = Capabilities(5000, 0, 0, 10, frozenset({Mode.AUTO, Mode.HOLD}))
    assert backup_desired(30, 50, hold_only).mode is Mode.HOLD                     # below the reserve and cannot charge: kept from going lower
    assert backup_desired(30, 50, Capabilities(5000, 0, 0, 10, frozenset({Mode.AUTO}))) is None


# ------------------------------------------------------------------ engine
def test_priority_override_beats_schedule_beats_goal():
    d = dev()
    g = Goal("g", frozenset(), 100, time(7))
    w = world([d], schedules=[sched(power=2000)], goals=[g], rates=cheap_night_rates(),
              overrides={"a": Desired(Mode.DISCHARGE, 500)})
    r = compute(w)
    assert r.wants["a"].mode is Mode.DISCHARGE and r.reasons["a"] == "manual override"
    w.overrides.clear()
    r = compute(w)
    assert r.wants["a"].power_w == 2000 and r.reasons["a"].startswith("schedule")
    w.schedules.clear()
    r = compute(world([d], goals=[g], rates=cheap_night_rates(), now=datetime(2026, 11, 11, 0, 0, tzinfo=UTC)))
    assert r.reasons["a"].startswith("goal") and r.wants["a"].mode is Mode.CHARGE


def test_two_goals_on_one_battery_are_shown_and_counted_as_sent_not_added_up():
    """#313: each goal is planned on its own, so two on one battery can plan the same half-hour. Each planned half-hour carries
    its goal; the battery is sent the larger, and the look-ahead shows that, never the two added up."""
    from core.planner import Alloc
    now = datetime(2026, 11, 11, 0, 30, tzinfo=UTC)
    goals = [Goal("full", frozenset(), 100, time(7)), Goal("half", frozenset(), 60, time(6))]
    r = compute(world([dev(soc=20)], goals=goals, rates=cheap_night_rates(), now=now))
    assert {a.goal for a in r.allocs} == {"full", "half"}
    sent = r.wants["a"].power_w
    assert sent == max(a.power_w for a in r.allocs if a.start <= now < a.end) <= 3000
    a0 = [a for a in r.allocs if a.start <= now < a.end]
    assert len(a0) == 2 and sum(a.power_w for a in a0) > 3000, a0           # (the case: added up, more than it can take)
    seg = preview([], ["a"], now, hours=2, allocs=r.allocs)["a"][0]
    assert seg.power_w == sent, (seg, sent)
    one = Alloc("a", now, now + timedelta(hours=1), 2000, 0.1)
    assert preview([], ["a"], now, hours=1, allocs=[one])["a"][0].power_w == 2000 and one.goal == ""


def test_goal_waits_for_cheap_slot_then_charges():
    g = Goal("g", frozenset(), 100, time(7))
    r = compute(world([dev()], goals=[g], rates=cheap_night_rates()))                       # 22:00, peak price
    assert "a" not in r.wants
    r = compute(world([dev()], goals=[g], rates=cheap_night_rates(), now=datetime(2026, 11, 11, 0, 30, tzinfo=UTC)))
    assert r.wants["a"].mode is Mode.CHARGE and r.wants["a"].power_w > 0


def test_goal_without_prices_explains_itself():
    r = compute(world([dev()], goals=[Goal("g", frozenset(), 100, time(7))]))
    assert not r.wants and any("price data" in n for n in r.notes)


def test_goal_forecast_lowers_the_target():
    g = Goal("g", frozenset(), 100, time(7), use_forecast=True)
    r = compute(world([dev(soc=50)], goals=[g], rates=cheap_night_rates(), forecast_kwh=8.0,
                      now=datetime(2026, 11, 11, 0, 30, tzinfo=UTC)))
    assert r.wants["a"].target_soc == 60


def test_ecoflow_style_battery_never_gets_charge_instructions():
    d = dev(modes={Mode.AUTO, Mode.HOLD})
    r = compute(world([d], schedules=[sched()]))
    assert "a" not in r.wants and any("not supported" in n for n in r.notes)


def test_soc_target_in_schedule_holds_with_hysteresis():
    s = [sched(power=2000)]
    s[0] = ScheduleEntry("s", frozenset(), time(21), time(23), Desired(Mode.CHARGE, 2000, target_soc=80))
    r = compute(world([dev(soc=80)], schedules=s))
    assert r.wants["a"].mode is Mode.HOLD and r.guard_held["a"]
    r = compute(world([dev(soc=79, held=True)], schedules=s))
    assert r.wants["a"].mode is Mode.HOLD
    r = compute(world([dev(soc=77, held=True)], schedules=s))
    assert r.wants["a"].mode is Mode.CHARGE and not r.guard_held["a"]


def test_total_power_is_balanced_by_capacity_and_headroom():
    e = ScheduleEntry("s", frozenset(), time(21), time(23), Desired(Mode.CHARGE, 3000), total_power_w=4000)
    a, b = dev("a", soc=50, cap=10000, mc=5000), dev("b", soc=50, cap=5000, mc=5000)
    r = compute(world([a, b], schedules=[e]))
    assert r.wants["a"].power_w + r.wants["b"].power_w in (3999, 4000, 4001)
    assert r.wants["a"].power_w == pytest.approx(2 * r.wants["b"].power_w, abs=2)   # a has twice the room


def test_presence_filters_schedules():
    away = sched("away", power=1000, presence="away")
    home = sched("home", power=3000, presence="home")
    assert compute(world([dev()], schedules=[away, home], away=True)).wants["a"].power_w == 1000
    assert compute(world([dev()], schedules=[away, home], away=False)).wants["a"].power_w == 3000


def test_load_rule_blocks_discharge_but_not_override():
    s = [sched(mode=Mode.DISCHARGE, power=1000)]
    r = compute(world([dev()], schedules=s, load_blocks={"discharge"}))
    assert r.wants["a"].mode is Mode.HOLD
    r = compute(world([dev()], overrides={"a": Desired(Mode.DISCHARGE, 1000)}, load_blocks={"discharge"}))
    assert r.wants["a"].mode is Mode.DISCHARGE


def test_load_rule_holds_a_battery_on_its_own_control():
    """#843: self-use follows the house, the car included."""
    def mode(d, **kw):
        r = compute(world([d], load_blocks=kw.pop("blocks", {"discharge"}), **kw))
        return r.wants["a"].mode if "a" in r.wants else None
    feeding = dev(power=-3000.0)
    held = replace(dev(mode=Mode.HOLD, release=True), commanded=Mode.HOLD)
    assert mode(feeding, grid_w=4000.0) is mode(feeding) is mode(held, grid_w=7000.0) is mode(held) is Mode.HOLD
    assert mode(held, grid_w=7000.0, blocks=set()) is mode(held, grid_w=-500.0) is Mode.AUTO             # over, or solar to spare
    assert mode(held, grid_w=-100.0) is Mode.HOLD and mode(dev(), grid_w=-100.0) is None                 # (no switching around nothing)
    assert mode(feeding, grid_w=4000.0, blocks={"charge"}) is None
    assert mode(dev(power=2000.0), grid_w=9000.0) is None                                                # charging itself
    sunny = replace(held, actual=replace(held.actual, power_w=2500.0, pv_w=2500.0))
    assert mode(sunny, grid_w=7000.0) is Mode.HOLD                                                       # held, charged by its own panels
    assert mode(dev(power=-3000.0, controllable=False), grid_w=4000.0) is None
    assert mode(replace(feeding, actual=replace(feeding.actual, off_grid=True)), grid_w=None) is None    # it runs the house
    assert mode(feeding, grid_w=4000.0, schedules=[sched(mode=Mode.AUTO, power=None)]) is Mode.HOLD
    assert mode(feeding, grid_w=4000.0, overrides={"a": Desired(Mode.AUTO)}) is Mode.AUTO                # the user's own word


def test_a_dull_day_reserve_holds_a_battery_on_its_own_control():
    """#844: not only the discharging HomePower asked for stops at the reserve."""
    def told(soc, held=False, **kw):
        d = dev(soc=soc, power=0.0 if held else -800.0, mode=Mode.HOLD if held else Mode.AUTO, release=held)
        r = compute(world([replace(d, commanded=Mode.HOLD) if held else d], **{"reserve_floor_pct": 40, "grid_w": 0.0, **kw}))
        return (r.wants["a"].mode, r.reasons["a"]) if "a" in r.wants else None
    at = (Mode.HOLD, "held at the reserve of 40%")
    assert told(41) == told(20) == told(42.5, True, grid_w=800.0) == told(41, grid_w=None) == at
    assert told(43) is None and told(5, reserve_floor_pct=0) is None and told(None) is None
    assert told(41, True, grid_w=-900.0)[0] is Mode.AUTO and told(43.5, True, grid_w=800.0)[0] is Mode.AUTO    # solar to spare; charged
    assert told(12, reserve_floor_pct=10) is None                                   # (no higher than its own minimum)


def test_backup_mode_charges_to_reserve_and_raises_discharge_floor():
    st = Settings(import_limit_w=None, backup_pct=50)
    r = compute(world([dev(soc=30)], settings=st, backup_active=True))
    assert r.reasons["a"] == "backup reserve" and r.wants["a"].mode is Mode.CHARGE
    r = compute(world([dev(soc=55)], settings=st, backup_active=True, schedules=[sched(mode=Mode.DISCHARGE, power=1000)]))
    assert r.wants["a"].mode is Mode.DISCHARGE            # 55 > 50 + hysteresis not held
    r = compute(world([dev(soc=50)], settings=st, backup_active=True, schedules=[sched(mode=Mode.DISCHARGE, power=1000)]))
    assert r.wants["a"].mode is Mode.HOLD                  # never below the backup reserve


def test_peak_shaving_only_when_enabled_and_over_the_limit():
    d = dev(soc=80)
    st = Settings(import_limit_w=7000, peak_shaving=True)
    r = compute(world([d], settings=st, grid_w=9000))
    assert r.wants["a"].mode is Mode.DISCHARGE and r.reasons["a"] == "peak shaving"
    assert r.wants["a"].power_w == pytest.approx(9000 - 6650, abs=2)
    assert "a" not in compute(world([d], settings=st, grid_w=3000)).wants
    assert "a" not in compute(world([d], settings=Settings(import_limit_w=7000), grid_w=9000)).wants
    assert "a" not in compute(world([dev(soc=11)], settings=st, grid_w=9000)).wants        # at its floor already
    assert "a" not in compute(world([dev(soc=80, controllable=False)], settings=st, grid_w=9000)).wants


def test_peak_shaving_released_after_the_peak():
    d = replace(dev(soc=80, mode=Mode.DISCHARGE, set_w=2000, power=-2000, release=True), commanded=Mode.DISCHARGE)
    st = Settings(import_limit_w=7000, peak_shaving=True)
    r = compute(world([d], settings=st, grid_w=6500))        # 8500 W without the battery: still needs help
    assert r.wants["a"].mode is Mode.DISCHARGE and r.wants["a"].power_w == pytest.approx(2000 + (6500 - 6650), abs=2)
    r = compute(world([d], settings=st, grid_w=3000))        # 5000 W without the battery: peak is over
    assert r.wants["a"].mode is Mode.AUTO and r.reasons["a"].startswith("handing back")


def test_export_limit_charges_idle_battery_and_trims_scheduled_discharge():
    st = Settings(import_limit_w=None, export_limit_w=3000)
    r = compute(world([dev(soc=40)], settings=st, grid_w=-5000))
    assert r.wants["a"].mode is Mode.CHARGE and r.reasons["a"] == "export limit"
    assert r.wants["a"].power_w == pytest.approx(5000 - 2850, abs=2)
    s = [sched(mode=Mode.DISCHARGE, power=2500)]
    r = compute(world([dev(soc=80, power=-2500)], settings=st, schedules=s, grid_w=-4000))
    assert r.wants["a"].power_w == pytest.approx(2500 - (4000 - 2850), abs=2) and "trimmed" in r.reasons["a"]


def test_zero_import_battery_follows_grid_when_nothing_scheduled():
    st = Settings(import_limit_w=None, zero_import_device="a")
    r = compute(world([dev(soc=60)], settings=st, grid_w=800))
    assert r.wants["a"].mode is Mode.DISCHARGE and r.wants["a"].power_w == 800
    r = compute(world([dev(soc=60)], settings=st, grid_w=None))                  # fail safe
    assert r.wants["a"].mode is Mode.HOLD


def test_caps_and_import_limit_ceiling_apply_to_everything():
    a, b = dev("a", mc=3000), dev("b", mc=3000)
    r = compute(world([a, b], schedules=[sched(power=3000)], settings=Settings(charge_cap_w=4000, import_limit_w=None)))
    assert r.wants["a"].power_w + r.wants["b"].power_w == 4000
    r = compute(world([a, b], schedules=[sched(power=3000)], grid_w=5500, settings=Settings(import_limit_w=7000)))
    assert sum((x.power_w or 0) for x in r.wants.values()) <= 1500                # only 1500 W of headroom left


def test_offline_battery_is_not_used_by_goals_or_guards():
    st = Settings(import_limit_w=7000, peak_shaving=True)
    assert compute(world([dev(online=False)], settings=st, grid_w=9000)).wants == {}


# ------------------------------------------------------------------ energy, ledger, alerts
def test_energy_meter_integrates_and_ignores_gaps():
    m = EnergyMeter()
    m.add("bat:a", 0, 1000)
    d_in, d_out = m.add("bat:a", 120, 1000)
    assert d_in == pytest.approx(1000 * 120 / 3.6e6) and d_out == 0               # two minutes at 1 kW
    for t in range(240, 3601, 120):
        m.add("bat:a", t, 1000)
    assert m.get("bat:a_in") == pytest.approx(1.0, rel=1e-6)                       # an hour at 1 kW = 1 kWh
    m2 = EnergyMeter()
    m2.add("x", 0, -2000)
    assert m2.add("x", 1800, -2000)[1] == pytest.approx(0.0)                      # gap > 5 min: not integrated
    assert m2.add("x", 1860, -2000)[1] == pytest.approx(2000 * 60 / 3.6e6)
    # #1022: a moment without a reading, bridged for a battery (asked for) and left out for anything else
    for bridge, kwh in ((True, 1000 * 60 / 3.6e6), (False, 0.0)):
        m4 = EnergyMeter()
        m4.add("x", 0, 1000, bridge=bridge)
        for t in (10, 20, 30, 40, 50):
            assert m4.add("x", t, None, bridge=bridge) == (0.0, 0.0)
        assert m4.add("x", 60, 1000, bridge=bridge)[0] == pytest.approx(kwh)
        m4.add("x", 70, None, bridge=bridge)
        assert m4.add("x", 400, 1000, bridge=bridge) == (0.0, 0.0)                # too long: not bridged
    m3 = EnergyMeter({"k_in": 5})
    m3.add("k", 0, None)
    assert m3.get("k_in") == 5


def test_ledger_counts_savings_when_the_energy_is_used():
    L = Ledger()
    # night: an empty battery charges 10 kWh from the grid at 0.13
    L.add("2026-11-11", "a", 0.0, 1.0, 0.0, 0.0, 0.13, 0.0, 0.0, 0.13)
    L.add("2026-11-12", "a", 10.0, 1.0, 0.0, 0.0, 0.13, 0.0, 10.0)
    assert L.saved("2026-11-12") == pytest.approx(0.0)                      # charging alone is not a loss
    assert L.days["2026-11-12"]["bought"] == pytest.approx(1.3)
    assert L.stored_cost("a") == pytest.approx(0.13)
    # day: 2 kWh used in the house at 0.29 -> saves 2 x (0.29 - 0.13)
    L.add("2026-11-12", "a", 0.0, 0.0, 2.0, 0.0, 0.29, 0.0, 8.0)
    assert L.saved("2026-11-12") == pytest.approx(2 * (0.29 - 0.13))
    # discharging at the cheap rate it was bought at saves nothing
    L.add("2026-11-12", "a", 0.0, 0.0, 1.0, 0.0, 0.13, 0.0, 7.0)
    assert L.saved("2026-11-12") == pytest.approx(2 * 0.16)
    assert L.saved("2026-11") == pytest.approx(0.32)


def test_ledger_solar_losses_export_and_unknown_price():
    L = Ledger()
    L.add("d", "s", 0.0, 0.0, 0.0, 0.0, 0.29, 0.0, 0.0, 0.13)
    L.add("d", "s", 5.0, 0.0, 0.0, 0.0, 0.29, 0.0, 5.0)                   # 5 kWh of solar: costs nothing
    assert L.stored_cost("s") == pytest.approx(0.0)
    L.add("d", "s", 0.0, 0.0, 1.0, 0.0, 0.29, 0.0, 4.0)
    assert L.saved("d") == pytest.approx(0.29)                              # all of it is saving
    # half the discharge went out to the grid: that half earns the export price, not the import price
    L.add("d", "s", 0.0, 0.0, 2.0, 0.5, 0.29, 0.15, 2.0)
    assert L.saved("d") == pytest.approx(0.29 + 1.0 * 0.29 + 1.0 * 0.15)
    # losses: 10 kWh bought at 0.10 but only 9 kWh stored -> each stored kWh cost more
    M = Ledger()
    M.add("d", "b", 0.0, 1.0, 0.0, 0.0, 0.10, 0.0, 0.0, 0.10)
    M.add("d", "b", 10.0, 1.0, 0.0, 0.0, 0.10, 0.0, 9.0)
    assert M.stored_cost("b") == pytest.approx(1.0 / 9.0)
    # no price known: nothing booked, but the stored level is followed
    M.add("d", "b", 0.0, 0.0, 1.0, 0.0, None, 0.0, 8.0)
    assert M.days["d"]["discharged"] == 0.0 and M.stores["b"][0] == 8.0
    # a battery first seen part full: its energy is assumed to have cost the cheapest rate around
    N = Ledger()
    N.add("d", "c", 0.0, 0.0, 1.0, 0.0, 0.30, 0.0, 6.0, 0.12)
    assert N.saved("d") == pytest.approx(0.30 - 0.12)
    N.forget(set())
    assert N.stores == {}


def test_alert_tracker_debounces_and_clears():
    t = AlertTracker()
    assert t.observe("offline:a", True, 0, after_s=60) is None
    assert t.observe("offline:a", True, 30, after_s=60) is None
    assert t.observe("offline:a", True, 61, after_s=60) == "raised"
    assert t.observe("offline:a", True, 90, after_s=60) is None                   # raised once only
    assert t.observe("offline:a", False, 100) == "cleared"
    assert t.observe("offline:a", False, 110) is None
    assert t.observe("blip", True, 0, after_s=60) is None and t.observe("blip", False, 10) is None


# ------------------------------------------------------------------ preview
def test_preview_merges_segments_and_flags_conflicts():
    s1 = sched("s1", power=2000, start=time(23), end=time(2), prio=0)
    s2 = sched("s2", mode=Mode.DISCHARGE, power=1000, start=time(1), end=time(3), prio=0)
    pv = preview([s1], ["a"], NOW, hours=6)
    segs = pv["a"]
    assert len(segs) == 1 and segs[0].start == datetime(2026, 11, 10, 23, tzinfo=UTC) and segs[0].end == datetime(2026, 11, 11, 2, tzinfo=UTC)
    c = find_conflicts([s1, s2], ["a"], NOW, hours=6)
    assert len(c) == 1 and c[0]["schedules"] == ["s1", "s2"]
    assert c[0]["start"] == datetime(2026, 11, 11, 1, tzinfo=UTC) and c[0]["end"] == datetime(2026, 11, 11, 2, tzinfo=UTC)
    s2b = sched("s2", mode=Mode.DISCHARGE, power=1000, start=time(1), end=time(3), prio=5)
    assert find_conflicts([s1, s2b], ["a"], NOW, hours=6) == []                   # higher priority resolves it


def test_rate_units_auto_detect():
    from core.rates import to_main_units as u
    assert u(0.285) == 0.285 and u(28.5) == pytest.approx(0.285) and u(7.5) == pytest.approx(0.075)   # pounds vs pence
    assert u(0.285, "pence") == pytest.approx(0.00285) and u(28.5, "main") == 28.5


def test_settings_parse_and_validate():
    from core.settings import SettingsError, build, clean
    c = clean({"import_limit_w": "6000", "peak_shaving": 1, "price_peak": "28.5", "price_offpeak": "", "offpeak_start": "23:30",
               "load_rules": [{"entity": "sensor.ev", "above_w": "1000", "block": "discharge"}, {"entity": ""}], "bogus": 1})
    assert c["import_limit_w"] == 6000 and c["peak_shaving"] is True and c["price_offpeak"] is None and "bogus" not in c
    assert c["load_rules"] == [{"entity": "sensor.ev", "block": "discharge", "above_w": 1000.0}]
    a = build(c)
    assert a.engine.import_limit_w == 6000 and a.engine.peak_shaving and a.offpeak_start.hour == 23
    for bad in ({"offpeak_start": "25:99"}, {"backup_reserve_pct": 200}, {"forecast_share": 3}, {"notify_service": "nodot"}, {"rates_unit": "x"},
                {"load_rules": [{"entity": "sensor.x", "block": "sideways"}]}):
        with pytest.raises(SettingsError):
            clean(bad)
    assert build({}).engine.import_limit_w == 7000 and build({}).engine.backup_pct == 50


def test_naive_rate_timestamps_do_not_break_comparisons():
    naive = {"rates": [{"start": "2026-11-10T22:00:00", "end": "2026-11-10T22:30:00", "value_inc_vat": 7.5}]}
    s = parse_rates(naive)[0]
    assert s.start.tzinfo is not None and s.start <= NOW < s.end                    # read as UTC by default
    london = __import__("zoneinfo").ZoneInfo("Europe/London")
    assert parse_rates(naive, london)[0].start.utcoffset() == london.utcoffset(datetime(2026, 11, 10, 22))
    RateTable(parse_rates(naive)).slots_between(NOW, NOW + timedelta(hours=1))      # must not raise


def test_prices_not_out_yet_go_by_those_of_a_day_earlier():
    """09:00, prices known to midnight, a run by 07:00: the night to come by last night's. A goal goes by the known ones alone (#912)."""
    from zoneinfo import ZoneInfo
    tz = ZoneInfo("Europe/London")
    day = datetime(2026, 12, 3, tzinfo=tz)

    def price(t):
        h = t.astimezone(tz).hour
        return .10 if h < 6 else .17 if h == 13 else .25

    def table(hours, start=day):
        return RateTable([Slot(start + timedelta(minutes=30 * i), start + timedelta(minutes=30 * i + 30), price(start + timedelta(minutes=30 * i)))
                          for i in range(hours * 2)])
    now, by = day.replace(hour=9), day.replace(hour=7) + timedelta(days=1)
    slots, since = table(24).slots_to(now, by)
    assert since == day + timedelta(days=1) and slots[-1].end == by and all(a.end == b.start for a, b in zip(slots, slots[1:]))
    assert [s.price for s in slots if s.start >= since] == [.10] * 12 + [.25] * 2
    assert table(48).slots_to(now, by) == (table(48).slots_between(now, by), None)                     # all known
    assert RateTable([Slot(now, now + timedelta(minutes=30), .2)]).slots_to(now, now + timedelta(hours=25))[1] is None          # a price-now sensor: nothing to go by
    assert table(4).slots_to(now, by) == ([], None)                                                     # no price ahead: none made up
    late = table(15, now)                                                                              # only what is to come, no last night in it
    assert late.slots_to(now, by)[1] is None and late.slots_to(now, by)[0][-1].end == day + timedelta(days=1)
    # Agile: known to 23:00, and nothing said of 23:00 to midnight; clocks going back: the same times by the clock
    agile = table(23).slots_to(now, by)[0]
    assert not any(s.start <= day.replace(hour=23) < s.end for s in agile) and agile[-1].end == by
    back = datetime(2026, 10, 24, tzinfo=tz)
    got = table(24, back).slots_to(back.replace(hour=9), back.replace(hour=7) + timedelta(days=1))[0]
    assert [s for s in got if s.start.astimezone(tz).hour == 6 and s.start.astimezone(tz).day == 25][0].price == .25

    def goal(rates, at):
        d = DevIn(DeviceConfig("a", "a", "x", Capabilities(10000, 3000, 3000, 10, frozenset(Mode), True), extra={}), Actual(online=True, soc=50), controllable=True)
        return compute(World(now=at, devices=[d], rates=rates, goals=[Goal("g", frozenset(), 90, time(7))], settings=Settings(), grid_w=300.0))
    r = goal(table(24), day.replace(hour=13))
    assert r.wants["a"].mode is Mode.CHARGE and not any("yet" in n for n in r.notes), r.notes      # 0.17, the cheapest known


def test_what_is_sent_is_said_in_words():
    from core.reconcile import Diff, in_words
    d = [Diff("mode", Mode.HOLD, Mode.DISCHARGE), Diff("power_w", 904, 703), Diff("target_soc", 90, 80), Diff("mode", Mode.AUTO, "hold / charge")]
    assert in_words(d) == "hold (now discharge), 904 W (now 703 W), target 90% (now 80%), auto (now hold / charge)"      # (#909)
    assert in_words(d[:2], sending=False) == "discharge, not hold, 703 W, not 904 W" and in_words([]) == ""
    assert in_words([Diff("mode", Mode.HOLD, ""), Diff("power_w", 904, 703.4567)]) == "hold (now not known), 904 W (now 703 W)"      # (#918)
    assert in_words([Diff("power_w", 904, 0)]) == "904 W (now 0 W)"


def test_setpoint_rounding_is_not_a_mismatch():
    from core.reconcile import diff
    d = Desired(Mode.CHARGE, 1999)
    assert diff(d, Actual(True, mode=Mode.CHARGE, set_power_w=2000)) == []
    assert diff(Desired(Mode.CHARGE, 2000), Actual(True, mode=Mode.CHARGE, set_power_w=1500))   # a real difference is still one
    assert diff(Desired(Mode.CHARGE, 60), Actual(True, mode=Mode.CHARGE, set_power_w=100))


def test_goal_on_batteries_that_cannot_charge_explains_itself():
    g = Goal("g", frozenset(), 100, time(7))
    r = compute(world([dev(modes={Mode.AUTO, Mode.HOLD})], goals=[g], rates=cheap_night_rates(), now=datetime(2026, 11, 11, 0, 30, tzinfo=UTC)))
    assert not r.wants and any("can charge right now" in n for n in r.notes)


def test_dry_run_setting_round_trips_and_defaults_off():
    from core.settings import build, clean
    assert build({}).dry_run is False
    assert clean({"dry_run": True}) == {"dry_run": True} and build(clean({"dry_run": True})).dry_run is True


def test_tariff_comparison_parses_prices_and_ranks_tariffs():
    from core.tariffs import compare, parse_tariffs
    import pytest
    ts = parse_tariffs("Flat; peak=0.30; standing=0.50\nGo; peak=0.28; cheap=0.07; window=00:30-05:30; export=0.15")
    imp, exp = [0.0] * 48, [0.0] * 48
    imp[2] = 4.0          # 01:00, in the cheap window
    imp[20] = 2.0         # 10:00, outside it
    exp[24] = 3.0
    r = compare({"2026-11-10": {"imp": imp, "exp": exp}}, ts)
    by = {x["name"]: x for x in r["tariffs"]}
    assert by["Flat"]["total"] == round(6 * 0.30 + 0.50, 2)
    assert by["Go"]["import_cost"] == round(4 * 0.07 + 2 * 0.28, 2) and by["Go"]["export_earned"] == 0.45
    assert r["tariffs"][0]["name"] == "Go" and r["days"] == 1
    for bad in ("x; peak=abc", "x; cheap=0.1; peak=0.3", "x; speed=3; peak=1", "peak=1"):
        with pytest.raises(ValueError):
            parse_tariffs(bad)
    wrap = parse_tariffs("n; peak=0.3; cheap=0.1; window=23:30-07:30")
    assert compare({"d": {"imp": [1.0] * 48, "exp": [0.0] * 48}}, wrap)["tariffs"][0]["import_cost"] == round(16 * 0.1 + 32 * 0.3, 2)


def test_diverter_runs_in_cheap_hours_and_releases_afterwards():
    from core.insights import Diverter
    d = Diverter()
    assert d.decide(0, 50, 2000, 500, 95, cheap=True) is None          # must hold for HOLD_S first
    assert d.decide(Diverter.HOLD_S + 1, 50, 2000, 500, 95, cheap=True) == "on"      # importing, battery low: still on, it is cheap
    assert d.decide(500, 50, 2000, 500, 95, cheap=True) is None          # stays on while cheap
    assert d.decide(600, 50, 2000, 500, 95, cheap=False) is None         # cheap ended: the normal rule needs HOLD_S
    assert d.decide(600 + Diverter.HOLD_S + 1, 50, 2000, 500, 95, cheap=False) == "off"


def test_usage_history_records_half_hours_and_survives_a_round_trip():
    from datetime import datetime
    from core.insights import UsageHistory
    u = UsageHistory()
    u.add(datetime(2026, 11, 10, 1, 40), 0.2, 0.0)
    u.add(datetime(2026, 11, 10, 1, 50), 0.1, 0.05)
    u2 = UsageHistory(u.dump())
    assert round(u2.days["2026-11-10"]["imp"][3], 3) == 0.3 and round(u2.days["2026-11-10"]["exp"][3], 3) == 0.05


def test_forecast_reserve_floor_stops_discharge_below_it_but_not_above():
    sch = [sched(mode=Mode.DISCHARGE, power=2000)]
    assert compute(world([dev("a", soc=45)], schedules=sch)).wants["a"].mode is Mode.DISCHARGE
    assert compute(world([dev("a", soc=45)], schedules=sch, reserve_floor_pct=50)).wants["a"].mode is not Mode.DISCHARGE
    assert compute(world([dev("a", soc=80)], schedules=sch, reserve_floor_pct=50)).wants["a"].mode is Mode.DISCHARGE


def test_tariff_months_flag_a_tariff_cheaper_for_three_complete_months():
    from core.tariffs import compare, parse_tariffs
    ts = parse_tariffs("Now; peak=0.30\nGo; peak=0.28; cheap=0.07; window=00:30-05:30")
    usage = {}
    for m in ("2026-07", "2026-08", "2026-09", "2026-10", "2026-11"):
        imp = [0.0] * 48
        imp[2] = 2.0
        usage[m + "-01"] = {"imp": imp, "exp": [0.0] * 48}
    mo = compare(usage, ts)["monthly"]
    assert mo["months"][0] == "2026-07" and mo["totals"]["Now"][0] == 0.6 and mo["totals"]["Go"][0] == 0.14
    f = mo["cheaper_than_current"]
    assert f["tariff"] == "Go" and f["current"] == "Now" and f["months"] == 4 and f["saved"] == 1.84
    short = {k: v for k, v in usage.items() if k >= "2026-09"}
    assert compare(short, ts)["monthly"]["cheaper_than_current"] is None      # only two complete months: not enough
    assert compare(usage, parse_tariffs("Only; peak=0.3"))["monthly"]["cheaper_than_current"] is None
    # recording began on 30 August: August is a partial month and must not count as a complete one
    late = {("2026-08-30" if k == "2026-08-01" else k): v for k, v in usage.items() if k >= "2026-08"}
    assert compare(late, ts)["monthly"]["cheaper_than_current"] is None        # Sep and Oct only (Nov is in progress)


def test_forecast_reserve_settings_are_validated():
    from core.settings import SettingsError, build, clean
    assert build({}).forecast_reserve_kwh == 0
    assert build(clean({"forecast_reserve_kwh": 8, "forecast_reserve_pct": 60})).forecast_reserve_pct == 60
    with pytest.raises(SettingsError):
        clean({"forecast_reserve_pct": 150})


def test_usage_history_keeps_house_load_and_solar_only_for_days_that_have_them():
    from core.insights import UsageHistory
    u = UsageHistory({"2026-11-09": {"imp": [0.1] * 48, "exp": [0.0] * 48}})        # recorded before load was kept
    t = datetime(2026, 11, 9, 10, 10, tzinfo=UTC)
    u.add(t, 0.1, 0.0, 0.3, 0.2)
    assert "load" not in u.days["2026-11-09"]
    t2 = datetime(2026, 11, 10, 10, 10, tzinfo=UTC)
    u.add(t2, 0.1, 0.0, 0.3, 0.2)
    u.add(t2, 0.0, 0.0, 0.1, 0.0)
    again = UsageHistory(u.dump())
    assert "load" not in again.days["2026-11-09"] and round(again.days["2026-11-10"]["load"][20], 3) == 0.4 and again.days["2026-11-10"]["pv"][20] == 0.2


def test_whatif_battery_model_saves_with_cheap_top_up_and_never_goes_below_reserve():
    from core.tariffs import parse_tariffs
    from core.whatif import simulate
    t = parse_tariffs("Go; peak=0.30; cheap=0.10; window=00:30-05:30; export=0.05")[0]
    day = {"imp": [0.0] * 48, "exp": [0.0] * 48, "load": [0.4] * 48, "pv": [0.0] * 48}          # 19.2 kWh a day, no solar
    days = {f"2026-11-0{i}": day for i in range(1, 6)}
    none = simulate(days, t, 10, 5, reserve_pct=10, cheap_pct=0)
    topup = simulate(days, t, 10, 5, reserve_pct=10, cheap_pct=100)
    assert topup["cost"] < none["cost"]                                   # buying cheap and using it in the evening beats buying peak
    assert none["import_kwh"] >= 5 * 19.2 - 5 * 9 * 0.95 - 0.5            # at most the 9 usable kWh could ever come out of the battery per day
    sunny = {"imp": [0.0] * 48, "exp": [0.0] * 48, "load": [0.1] * 48, "pv": [0.5] * 48}
    s = simulate({"2026-11-01": sunny}, t, 10, 5, reserve_pct=10, cheap_pct=0)
    assert s["export_kwh"] > 0 and s["import_kwh"] == 0
    assert simulate(days, t, 10, 5, reserve_pct=100, cheap_pct=0)["import_kwh"] == round(19.2 * 5, 1)   # a full reserve: the battery is never used


def test_whatif_more_battery_and_more_solar():
    """#363: capacity added (with power in proportion) and the solar scaled."""
    from core.tariffs import parse_tariffs
    from core.whatif import simulate
    t = parse_tariffs("Go; peak=0.30; cheap=0.10; window=00:30-05:30; export=0.05")[0]
    day = {"imp": [0.0] * 48, "exp": [0.0] * 48, "load": [0.4] * 48, "pv": [0.2] * 48}
    days = {f"2026-11-0{i}": day for i in range(1, 4)}
    base = simulate(days, t, 5, 2.5, reserve_pct=10, cheap_pct=100)
    bigger = simulate(days, t, 5, 2.5, reserve_pct=10, cheap_pct=100, extra_kwh=10)
    assert bigger["cost"] < base["cost"]                                  # more cheap energy carried into the day
    sunnier = simulate(days, t, 5, 2.5, reserve_pct=10, cheap_pct=0, solar_pct=200)
    assert sunnier["import_kwh"] < simulate(days, t, 5, 2.5, reserve_pct=10, cheap_pct=0)["import_kwh"]
    assert simulate(days, t, 5, 2.5, solar_pct=0)["export_kwh"] == 0
    lossy = simulate(days, t, 5, 2.5, reserve_pct=10, cheap_pct=100, one_way=0.8)      # a battery that loses more saves less (#877)
    assert lossy["cost"] > base["cost"] and lossy["import_kwh"] > base["import_kwh"]
    assert simulate(days, t, 0, 2.5, extra_kwh=5) == simulate(days, t, 0, 2.5)    # no battery to grow from: nothing changes


def test_whatif_battery_never_moves_more_than_its_power_in_a_half_hour():
    from core.tariffs import parse_tariffs
    from core.whatif import simulate
    t = parse_tariffs("Go; peak=0.30; cheap=0.10; window=00:00-23:30")[0]       # cheap nearly all day
    day = {"imp": [0.0] * 48, "exp": [0.0] * 48, "load": [1.0] * 48, "pv": [0.0] * 48}
    r = simulate({"2026-11-01": day}, t, 10, 2, reserve_pct=0, cheap_pct=100)          # 2 kW = at most 1 kWh per half-hour, house wants 1 kWh
    assert r["import_kwh"] >= 48 * 1.0 - 1e-6 + 0.0 - 10 / 0.95          # imports ~ the whole load; the battery cannot beat its power limit by discharging and recharging at once


def test_whatif_battery_holds_in_cheap_hours_with_a_top_up_rather_than_cycling():
    """In a cheap period with a top-up level the house runs from the grid: the battery is not emptied into the house and
    bought back the same half-hour (a tenth lost each time)."""
    from core.tariffs import parse_tariffs
    from core.whatif import simulate
    t = parse_tariffs("Go; peak=0.30; cheap=0.10; window=00:00-23:30")[0]
    day = {"imp": [0.0] * 48, "exp": [0.0] * 48, "load": [0.4] * 48, "pv": [0.0] * 48}           # 19.2 kWh a day
    r = simulate({"2026-11-01": day}, t, 10, 5, reserve_pct=10, cheap_pct=100)
    assert r["import_kwh"] <= 19.2 + 9 / 0.95 + 0.05                    # the house's own use, and filling the battery once
    no_top_up = simulate({"2026-11-01": day}, t, 10, 5, reserve_pct=10, cheap_pct=0)
    assert no_top_up["import_kwh"] == 19.2                              # no top-up level: the battery (at its reserve) has nothing to give


def test_charge_without_power_control_never_follows_solar_or_meter():
    caps = Capabilities(5000, 2300, 2300, 10, frozenset({Mode.AUTO, Mode.CHARGE, Mode.HOLD}), power_control=False)
    d = DevIn(DeviceConfig("a", "a", "x", caps, extra={"control_enabled": True}), Actual(online=True, soc=50.0, power_w=0.0, mode=Mode.AUTO),
              release_pending=False, guard_held=False, controllable=True)
    s = ScheduleEntry("s", frozenset(), time(21), time(23), Desired(Mode.CHARGE, 2000), source="solar")
    r = compute(world([d], schedules=[s]))
    assert r.wants["a"].mode is Mode.HOLD
    g = ScheduleEntry("g", frozenset(), time(21), time(23), Desired(Mode.CHARGE, 2000))
    assert compute(world([d], schedules=[g])).wants["a"].mode is Mode.CHARGE



@pytest.mark.parametrize("apart", [False, True])
def test_a_battery_that_does_not_fit_under_the_limit_leaves_the_room_to_the_others(apart):
    """One that charges flat out or not at all has its place in the plan, but the house leaves it no room now: the other one got nothing
    either, all night (#1392)."""
    caps = Capabilities(5000, 3000, 3000, 10, frozenset({Mode.AUTO, Mode.CHARGE, Mode.HOLD}), power_control=False)
    cloud = DevIn(DeviceConfig("a", "a", "x", caps, extra={"control_enabled": True}), Actual(online=True, soc=10.0, power_w=0.0, mode=Mode.HOLD),
                  controllable=True, guard_held=True, commanded=Mode.HOLD)
    goals = [Goal("one", frozenset({"a"}), 90, time(5)), Goal("two", frozenset({"b"}), 90, time(5, 30))] if apart else [Goal("g", frozenset(), 90, time(5, 30))]
    rates = RateTable([Slot(NOW + timedelta(minutes=30 * k), NOW + timedelta(minutes=30 * k + 30), 0.07 if k < 15 else 0.3) for k in range(30)])

    def at(house, limit=3000, cap=2000, goals=goals):
        r = compute(world([cloud, dev("b", soc=26, cap=cap, mc=2000)], goals=goals, rates=rates, settings=Settings(import_limit_w=limit), grid_w=float(house), grid_fresh=True))
        later = {}
        for x in r.allocs:
            if x.start > NOW:
                later[x.start] = later.get(x.start, 0) + x.power_w
        assert max(later.values()) <= 3200, later                   # (in the half-hours to come the first still has its place)
        assert len(goals) > 1 or [x.start for x in r.allocs] == sorted(x.start for x in r.allocs)
        return r.wants["a"].mode, r.wants["b"].mode, r.wants["b"].power_w

    a, b, power = at(1600)
    assert a is Mode.HOLD and b is Mode.CHARGE and 1000 < power <= 1400, (a, b, power)
    a, b, power = at(400, limit=3600)               # room for the first: it has it, and the other what is left
    assert a is Mode.CHARGE and (b is not Mode.CHARGE or power <= 200), (a, b, power)
    a, b, _ = at(400, limit=3400)                   # (just enough)
    assert a is Mode.CHARGE and b is not Mode.CHARGE, (a, b)
    both = [Goal("one", frozenset({"a", "b"}), 32, time(5)), Goal("two", frozenset({"b"}), 90, time(5, 30))]      # two goals on the other one
    a, b, power = at(1600, goals=both)
    assert a is Mode.HOLD and b is Mode.CHARGE and 1000 < power <= 1400, (a, b, power)


def test_solar_only_charging_does_not_count_another_batterys_own_panel_charging_as_surplus():
    """Battery b charges from its own panels (never seen by the house meter) while the house imports 500 W: a solar-only
    schedule on battery a has no surplus and must not import to charge."""
    a = dev("a")
    b = dev("b", soc=50, power=1500)
    b = DevIn(b.config, Actual(online=True, soc=50, power_w=1500, mode=Mode.AUTO, pv_w=1500), controllable=True)
    sc = sched(devs=("a",), power=3000, source="solar", start=time(0), end=time(23, 59))
    r = compute(world([a, b], schedules=[sc], grid_w=500, grid_fresh=True, now=datetime(2026, 11, 10, 12, 0, tzinfo=UTC)))
    assert r.wants["a"].mode is not Mode.CHARGE, r.wants["a"]
    # the same charging seen at the meter (grid-fed, no panels) is deliberate and is not surplus either way, so a real surplus still works
    b2 = DevIn(b.config, Actual(online=True, soc=50, power_w=1500, mode=Mode.AUTO, pv_w=0), controllable=True)
    r2 = compute(world([a, b2], schedules=[sc], grid_w=-1000, grid_fresh=True, now=datetime(2026, 11, 10, 12, 0, tzinfo=UTC)))
    assert r2.wants["a"].mode is Mode.CHARGE and r2.wants["a"].power_w >= 2000, r2.wants["a"]


def test_sunset_decides_which_days_solar_a_goal_counts():
    from core.engine import _goal_solar_kwh
    at = lambda d, h: datetime(2026, 11, d, h, 0, tzinfo=UTC)
    w = world([dev(soc=50)], forecast_by_day={"2026-11-11": 3.0, "2026-11-12": 9.0},
              sunsets={"2026-11-11": at(11, 17), "2026-11-12": at(12, 17)})
    assert _goal_solar_kwh(w, at(12, 7)) == 9.0       # due tomorrow morning
    assert _goal_solar_kwh(w, at(11, 16)) == 3.0      # due before today's sunset
    assert _goal_solar_kwh(w, at(11, 22)) == 9.0      # due after it: the next day's
    assert _goal_solar_kwh(w, at(12, 22)) is None     # no forecast that far ahead


def test_export_limit_charging_carries_on_once_it_has_worked():
    from dataclasses import replace
    st = Settings(import_limit_w=None, export_limit_w=3000)
    d = replace(dev(soc=40, power=2150, mode=Mode.CHARGE, release=True), commanded=Mode.CHARGE)
    r = compute(world([d], settings=st, grid_w=-2850))        # at the limit only because it is charging
    assert r.wants["a"].mode is Mode.CHARGE and r.wants["a"].power_w == 2150
    r = compute(world([d], settings=st, grid_w=-1850))        # the surplus has shrunk: charge that much less
    assert r.wants["a"].power_w == 1150
    r = compute(world([d], settings=st, grid_w=0))            # and when it has gone, it is handed back
    assert r.wants["a"].mode is Mode.AUTO


def test_export_limit_trim_stays_while_it_is_needed():
    st = Settings(import_limit_w=None, export_limit_w=3000)
    s = [sched(mode=Mode.DISCHARGE, power=2500)]
    r = compute(world([dev(soc=80, power=-1350)], settings=st, schedules=s, grid_w=-2850))
    assert r.wants["a"].power_w == 1350 and "trimmed" in r.reasons["a"]
    r = compute(world([dev(soc=80, power=-1350)], settings=st, schedules=s, grid_w=-1000))   # more room: back up to the schedule,
    assert r.wants["a"].power_w == 2275                                                          # halfway to the room there is (3200 W) first (#823)
    r = compute(world([dev(soc=80, power=-2275)], settings=st, schedules=s, grid_w=-1925))
    assert r.wants["a"].power_w == 2500


def test_export_limit_leaves_a_discharge_alone_when_the_battery_reports_no_power():
    from dataclasses import replace
    st = Settings(import_limit_w=None, export_limit_w=3000)
    d = dev(soc=80)
    d.actual = replace(d.actual, power_w=None)
    r = compute(world([d], settings=st, schedules=[sched(mode=Mode.DISCHARGE, power=2500)], grid_w=-2500))
    assert r.wants["a"].power_w == 2500 and "trimmed" not in r.reasons["a"]      # not read as "doing nothing"


def test_surplus_a_battery_is_soaking_up_still_counts_as_solar_so_it_is_not_held():
    st = Settings(save_for_peak=True)
    # on its own control it takes the 1500 W the house has spare, so the meter reads 0
    r = compute(world([dev(power=1500)], settings=st, grid_w=0.0, cheap_now=True))
    assert "a" not in r.wants
    # charging from the grid on its own cheap-rate setting is not surplus, but it gives nothing either: left to it (#1409)
    assert "a" not in compute(world([dev(power=1500)], settings=st, grid_w=1900.0, cheap_now=True)).wants
    assert compute(world([dev(power=0)], settings=st, grid_w=400.0, cheap_now=True)).wants["a"].mode is Mode.HOLD
    r = compute(world([dev(power=1500)], settings=st, grid_w=300.0, cheap_now=True))      # still importing, so not surplus
    assert r.wants["a"].mode is Mode.HOLD
    # another battery's discharge going out is not solar either: this one is held rather than left to soak it up
    r = compute(world([dev(power=0), dev("b", power=-2500)], settings=st, grid_w=-2100.0, cheap_now=True))
    assert r.wants["a"].mode is Mode.HOLD


def test_preview_starts_and_ends_on_the_clock_whatever_minute_it_is_asked_for():
    asked = NOW.replace(hour=8, minute=8, second=10)
    s = sched(start=time(23, 30), end=time(5, 30))
    seg = preview([s], ["a"], asked, hours=24)["a"][0]
    assert (seg.start.hour, seg.start.minute, seg.end.hour, seg.end.minute) == (23, 30, 5, 30)
    clash = find_conflicts([s, sched("t", mode=Mode.DISCHARGE, start=time(23, 30), end=time(5, 30))], ["a"], asked, hours=24)[0]
    assert (clash["start"].minute, clash["end"].minute) == (30, 30)
    live = preview([sched(start=time(8), end=time(9))], ["a"], asked, hours=24)["a"][0]
    assert live.start == asked and (live.end.hour, live.end.minute) == (9, 0)       # already running: from now


def test_preview_does_not_give_each_battery_the_whole_of_a_shared_total():
    seg = preview([sched(power=3000, total_power_w=4000)], ["a", "b"], NOW, hours=1)["b"][0]
    assert seg.power_w is None and seg.shared_w == 4000
    assert preview([sched(power=3000)], ["a"], NOW, hours=1)["a"][0].power_w == 3000


def test_export_limit_keeps_a_held_battery_charging_from_its_whole_charge_not_just_what_passes_the_meter():
    # charging 900 W, all from its own panels (nothing through the house meter), 400 W going out, 500 W allowed:
    # the command sets the whole charge, so it must be about what it charges now, or its panels spill to the grid
    _, charges = export_guard(-400, 500, {}, [("a", 900.0, 3000.0, 1.0)], held={"a"})
    assert charges == {"a": 825}


def test_goal_with_no_deadline_in_the_next_36_hours_waits_quietly():
    # Tuesday 22:00: a goal for Friday mornings only is too far off to plan for yet (nothing done, nothing to say)
    g = Goal("fri", frozenset(), 100, time(7), days=frozenset({4}))
    r = compute(world([dev()], goals=[g], rates=cheap_night_rates(), now=datetime(2026, 11, 11, 0, 30, tzinfo=UTC)))
    assert "a" not in r.wants and not any("fri" in n for n in r.notes)


def test_goal_with_prices_only_after_its_deadline_says_so():
    # agile-style prices published only from the afternoon: none before the 07:00 deadline
    later = [Slot(datetime(2026, 11, 11, 12, 0, tzinfo=UTC) + timedelta(minutes=30 * i), datetime(2026, 11, 11, 12, 30, tzinfo=UTC) + timedelta(minutes=30 * i), 10.0)
             for i in range(4)]
    now = datetime(2026, 11, 11, 0, 30, tzinfo=UTC)
    r = compute(world([dev()], goals=[Goal("g", frozenset(), 100, time(7))], rates=RateTable(later), now=now))
    assert "a" not in r.wants and any("goal 'g': no price data before 07:00" in n for n in r.notes), r.notes
    # solar first, grid topping up: no prices for the grid part is said, and the solar part carries on (no grid charging)
    r = compute(world([dev()], goals=[Goal("s", frozenset(), 100, time(7), source="both")], rates=RateTable(later), now=now))
    assert any("goal 's': no price data" in n for n in r.notes) and not (r.wants.get("a") and r.wants["a"].mode is Mode.CHARGE and r.wants["a"].power_w)


def test_export_guard_spends_the_room_under_the_limit_once():
    # 600 W limit (570 aimed for); 500 W of solar out; "d" discharges 300 W and is about to be told 3000 W; "c" soaks 3000 W
    # because the guard told it to. Grid: importing 2200 W. The guard's own charging is let go first and the discharge gets the
    # rest of the room: never both batteries at 3 kW against each other (#819), and never over the limit
    trims, charges = export_guard(2200.0, 600, {"d": 300.0}, [("c", 3000.0, 3000, 1.0)], commanded={"d": 3000.0}, held={"c"})
    assert trims == {"d": 70} and charges == {}         # 500 + 70 = 570
    # the discharge going down instead: the same room, the same answer
    assert export_guard(-500.0, 600, {"d": 3000.0}, [("c", 3000.0, 3000, 1.0)], commanded={"d": 1000.0}, held={"c"}) == ({"d": 70}, {})
    # a trim rounded to whole watts never takes over a battery that is only charging on its own
    trims, charges = export_guard(-1500.0, 2000, {"a": 1640.0, "b": 2877.0}, [("c", 1752.0, 3000, 1.0)],
                                  commanded={"a": 3000.0, "b": 3000.0}, held=set())
    assert "c" not in charges


def test_a_goal_aims_no_higher_than_the_batterys_own_charge_limit():
    """A Solarbank set to stop at 90 % in the Anker app: a 100 % goal plans (and pays for) only what it will take."""
    from dataclasses import replace as _replace
    from core.engine import own_charge_limit
    g = Goal("g", frozenset(), 100, time(7))
    night = datetime(2026, 11, 11, 0, 30, tzinfo=UTC)
    d = dev(soc=90.0)
    d = DevIn(d.config, _replace(d.actual, limits=(90, 10, 10, False)), controllable=True)
    r = compute(world([d], goals=[g], rates=cheap_night_rates(), now=night))
    assert "a" not in r.wants or r.wants["a"].mode is not Mode.CHARGE, "already at its own limit: nothing to charge"
    assert compute(world([dev(soc=90.0)], goals=[g], rates=cheap_night_rates(), now=night)).wants["a"].mode is Mode.CHARGE
    # solar only (and the solar part of 'both'): neither asks it to charge past its own limit
    for src in ("solar", "both"):
        r = compute(world([d], goals=[Goal("s", frozenset(), 100, time(7), source=src)], rates=cheap_night_rates(),
                          now=datetime(2026, 11, 11, 12, 30, tzinfo=UTC), grid_w=-2000.0))
        assert "a" not in r.wants or r.wants["a"].mode is not Mode.CHARGE, (src, r.wants)
    d85 = DevIn(d.config, _replace(d.actual, soc=85.0), controllable=True)
    r = compute(world([d85], goals=[Goal("s", frozenset(), 100, time(7), source="solar")], rates=cheap_night_rates(),
                      now=datetime(2026, 11, 11, 12, 30, tzinfo=UTC), grid_w=-2000.0))
    assert r.wants["a"].mode is Mode.CHARGE and r.wants["a"].target_soc == 90, r.wants
    assert own_charge_limit(Actual(True, limits=(95, 5, 5, False))) == 95
    assert own_charge_limit(Actual(True, limits=(True, 5))) is None and own_charge_limit(Actual(True, limits=(0, 5))) is None and own_charge_limit(Actual(True)) is None


def test_a_schedule_does_not_discharge_a_battery_whose_charge_level_cannot_be_read():
    # (#300) read, but its charge level not: the floor cannot be kept, so the schedule's discharge waits; charging is unchanged
    d = dev(soc=None)
    r = compute(world([d], schedules=[sched(mode=Mode.DISCHARGE, power=1500)]))
    assert r.wants["a"].mode is Mode.HOLD and "charge level cannot be read" in r.reasons["a"]
    r = compute(world([d], schedules=[sched(mode=Mode.CHARGE, power=1500)]))
    assert r.wants["a"].mode is Mode.CHARGE
    r = compute(world([d], overrides={"a": Desired(Mode.DISCHARGE, 800)}))     # the user's own override still does
    assert r.wants["a"].mode is Mode.DISCHARGE
    assert compute(world([dev(soc=60)], schedules=[sched(mode=Mode.DISCHARGE, power=1500)])).wants["a"].mode is Mode.DISCHARGE


def test_a_shared_discharge_total_goes_to_the_batteries_that_can_give_it():
    # a battery whose charge level cannot be read is held (#300) and an offline one is sent nothing: neither takes a share of
    # the schedule's total, or the others would give less than it asks for
    e = ScheduleEntry("s", frozenset(), time(21), time(23), Desired(Mode.DISCHARGE, 3000), total_power_w=3000)
    for other in (dev("b", soc=None, md=5000), dev("b", soc=50, md=5000, online=False)):
        r = compute(world([dev("a", soc=50, md=5000), other], schedules=[e]))
        assert r.wants["a"].mode is Mode.DISCHARGE and r.wants["a"].power_w == 3000
        if other.actual.online:
            assert r.wants["b"].mode is Mode.HOLD


def test_a_shared_total_skips_a_battery_its_charge_level_stops():
    # one at its floor (discharge) or full (charge) is held by the charge-level guard: the other gives the whole total
    for mode, soc in ((Mode.DISCHARGE, 10), (Mode.CHARGE, 100)):
        e = ScheduleEntry("s", frozenset(), time(21), time(23), Desired(mode, 3000, target_soc=90), total_power_w=3000)
        r = compute(world([dev("a", soc=50, mc=5000, md=5000), dev("b", soc=soc, mc=5000, md=5000)], schedules=[e]))
        assert r.wants["a"].mode is mode and r.wants["a"].power_w == 3000
        assert r.wants["b"].mode is Mode.HOLD


def test_a_grid_reading_too_old_to_steer_by_is_not_chased():
    # a sensor stuck on its last value: on exporting, zero-import and the export guard would charge from the grid for good; on
    # importing, zero-import and peak shaving would run the batteries down to their floor
    zi = Settings(import_limit_w=None, zero_import_device="a")
    assert compute(world([dev(power=0)], settings=zi, grid_w=-2000, grid_fresh=False)).wants["a"].mode is Mode.HOLD
    assert compute(world([dev(power=0)], settings=zi, grid_w=1500, grid_fresh=False)).wants["a"].mode is Mode.HOLD
    assert compute(world([dev(power=0)], settings=zi, grid_w=-2000)).wants["a"].mode is Mode.CHARGE      # (fresh: followed)
    ps = Settings(import_limit_w=7000, peak_shaving=True)
    assert "a" not in compute(world([dev(soc=80)], settings=ps, grid_w=9000, grid_fresh=False)).wants
    eg = Settings(import_limit_w=None, export_limit_w=3000)
    assert "a" not in compute(world([dev(soc=50, power=0)], settings=eg, grid_w=-5000, grid_fresh=False)).wants
    assert compute(world([dev(soc=50, power=0)], settings=eg, grid_w=-5000)).wants["a"].mode is Mode.CHARGE


def test_preview_says_where_a_charge_takes_its_energy():
    """A charge schedule's energy (grid, spare solar only, or both) goes with its segment, so the plan calendar can say it."""
    assert preview([sched(source="solar")], ["a"], NOW, hours=24)["a"][0].via == "solar"
    assert preview([sched(source="both")], ["a"], NOW, hours=24)["a"][0].via == "both"
    assert preview([sched(mode=Mode.DISCHARGE)], ["a"], NOW, hours=24)["a"][0].via == ""
    from core.planner import Alloc
    one = Alloc("a", NOW, NOW + timedelta(hours=1), 1500, 0.1)
    assert preview([], ["a"], NOW, hours=1, allocs=[one])["a"][0].via == "grid"           # a goal's charging: from the grid


def test_a_goal_it_cannot_reach_names_the_battery_not_its_id():
    d = dev("a1b2", soc=10, cap=50000, mc=1000)
    d = DevIn(DeviceConfig("a1b2", "Garage", "x", d.config.caps, extra={}), d.actual, controllable=True)
    r = compute(world([d], goals=[Goal("night", frozenset(), 100, time(1))], rates=cheap_night_rates(),
                      now=datetime(2026, 11, 10, 23, 30, tzinfo=UTC)))
    notes = [n for n in r.notes if "cannot fully reach" in n]
    assert notes == ["goal 'night': cannot fully reach 100% by 01:00 on Garage"], r.notes
    d = dev("a1b2", modes={Mode.AUTO, Mode.CHARGE})
    d = DevIn(DeviceConfig("a1b2", "Garage", "x", d.config.caps, extra={}), d.actual, controllable=True)
    r = compute(world([d], schedules=[sched(mode=Mode.DISCHARGE, start=time(0), end=time(23, 59))]))
    assert "Garage: discharge is not supported by this battery; left alone" in r.notes, r.notes


def test_another_batterys_discharge_going_out_is_not_spare_solar():
    """#707: battery b gives 2000 W on a schedule and the house uses 500 W with no sun: a must not charge from b."""
    noon = datetime(2026, 11, 10, 12, 0, tzinfo=UTC)
    zi = Settings(import_limit_w=None, zero_import_device="a")
    assert compute(world([dev(), dev("b", power=-2000)], settings=zi, grid_w=-1500.0)).wants["a"].mode is Mode.HOLD
    # with the sun out too (3000 W), only what goes out beyond b's discharge is spare
    r = compute(world([dev(), dev("b", power=-2000)], settings=zi, grid_w=-4500.0)).wants["a"]
    assert (r.mode, r.power_w) == (Mode.CHARGE, 2500)
    # and b covering the house still leaves a real import to a
    r = compute(world([dev(), dev("b", power=-2000)], settings=zi, grid_w=400.0)).wants["a"]
    assert (r.mode, r.power_w) == (Mode.DISCHARGE, 400)
    sc = sched(devs=("a",), power=3000, source="solar", start=time(0), end=time(23, 59))
    r = compute(world([dev(), dev("b", power=-2000)], schedules=[sc], grid_w=-1500.0, now=noon))
    assert r.wants["a"].mode is Mode.HOLD, r.wants["a"]
    r = compute(world([dev(), dev("b", power=-2000)], schedules=[sc], grid_w=-4500.0, now=noon))
    assert (r.wants["a"].mode, r.wants["a"].power_w) == (Mode.CHARGE, 2500)


def test_slots_kept_in_a_file_come_back():
    """The prices known before a restart (#815): those still to come, and nothing that is no slot."""
    from core.rates import dump_slots, load_slots
    t = datetime(2026, 10, 25, 0, tzinfo=timezone.utc)
    slots = [Slot(t + timedelta(minutes=15 * i), t + timedelta(minutes=15 * i + 15), 0.1 * i) for i in range(8)]
    rows = dump_slots(slots, t + timedelta(minutes=30))
    assert load_slots(rows) == slots[2:]
    junk = [None, [1, 2], ["a", 2, 3], [5, 4, 1], [1, 2, float("nan")], [1, 1e30, 1], [0, 10**400, 1]]
    assert load_slots(junk) == [] and load_slots(None) == [] and load_slots(rows + junk) == slots[2:]


@pytest.mark.parametrize("step", (15, 30, 60))
@pytest.mark.parametrize("ends", (True, False))
def test_prices_given_as_times_with_a_zone_when_the_clocks_go_back(step, ends):
    """Nord Pool's custom integration publishes local times, not text: in the hour that comes twice an end can be earlier on the
    wall clock than its start, and two starts look the same (#817)."""
    from zoneinfo import ZoneInfo
    tz, d, n = ZoneInfo("Europe/Stockholm"), datetime(2026, 10, 24, 22, tzinfo=timezone.utc), 25 * 60 // step
    at = [d + timedelta(minutes=step * i) for i in range(n + 1)]
    rows = [{"start": at[i].astimezone(tz), **({"end": at[i + 1].astimezone(tz)} if ends else {}), "value": float(i)} for i in range(n)]
    table = RateTable(parse_rates({"raw_today": rows}, tz), None, None)
    assert [table.price_at(t.astimezone(tz)) for t in at[:-1]] == [float(i) for i in range(n)]
    assert [(x.start, x.end) for x in table.slots_between(d.astimezone(tz), at[-1].astimezone(tz))] == list(zip(at, at[1:]))


def test_a_goal_keeps_the_charging_power_while_it_is_enough_and_not_much_more():
    """#923: worked out again from a level in whole per cent, the power was sent up and down some fifteen times a night."""
    now = datetime(2026, 12, 1, 3, 0, tzinfo=timezone.utc)
    rates = RateTable([Slot(now, now + timedelta(minutes=30), 0.1)])

    def power(set_w, others=0, commanded=Mode.CHARGE, mode=Mode.CHARGE, limit=None, soc=75.0):
        def one(did, w):
            d = dev(did, soc=soc, cap=5000, mc=3000, mode=mode)
            return replace(d, commanded=commanded, actual=replace(d.actual, set_power_w=w))
        devs = [one("a", set_w)] + ([one("b", others)] if others else [])
        goal = Goal("g", frozenset(), 80, time(3, 30), max_power_w=limit)
        return compute(world(devs, now=now, rates=rates, goals=[goal])).wants["a"].power_w

    need = power(None)
    assert 400 < need < 700
    assert power(need + 100) == need + 100                                  # enough, and not much more: left as it is
    assert power(need - 100) == need                                        # too little: raised
    assert power(2 * need) == need                                          # far more than needed: lowered
    assert power(need + 100, commanded=Mode.AUTO) == need                   # not HomePower's own charge
    assert power(need + 100, mode=Mode.HOLD) == need
    assert power(need + 100, others=need + 100, limit=2 * need + 200) == need + 100
    assert power(need + 100, others=need + 100, limit=2 * need + 150) == need      # together over the goal's own limit
    assert power(4000, soc=48.0) == 3000                                    # never above what the battery can take


def test_paid_export_keeps_its_power_while_it_is_near_the_planned_one():
    """#925: as #923 for selling: the planned power moved every other minute, and each move was a command."""
    from core.dayplan import DayPlan
    now = datetime(2026, 12, 1, 17, 0, tzinfo=timezone.utc)

    class Plan(DayPlan):
        to_sell_wh = 3000.0

    def sold(planned, *set_w, commanded=Mode.DISCHARGE, mode=Mode.DISCHARGE):
        plan = Plan(until=now, budget_wh=5000.0)
        plan.export_now_w = planned
        devs = []
        for i, w in enumerate(set_w):
            d = dev("ab"[i], soc=80.0, cap=10000, md=3000, mode=mode)
            devs.append(replace(d, commanded=commanded, actual=replace(d.actual, set_power_w=w)))
        wants = compute(world(devs, now=now, settings=Settings(export_discharge=True), export_price_now=0.3, buyback_price=0.1, day_plan=plan)).wants
        return [wants[k].power_w for k in sorted(wants)]

    assert sold(1000, None) == [1000]
    assert sold(1000, 1400) == [1400] and sold(1000, 810) == [810]         # near enough: left as it is
    assert sold(1000, 1600) == [1000] and sold(1000, 700) == [1000]
    assert sold(1000, 1400, commanded=Mode.AUTO) == [1000] and sold(1000, 1400, mode=Mode.AUTO) == [1000]
    assert sold(1000, 700, 500) == [700, 500]                              # judged together
    assert sold(1000, 1100, None) == [500, 500]                            # one that does not sell yet gets its share


def test_an_override_comes_first_under_the_power_limits_and_what_they_cut_is_said():
    """#926: a charge asked for by hand got nothing while a goal took all the room, and the reason still said only "manual override"."""
    now = datetime(2026, 12, 1, 1, 0, tzinfo=timezone.utc)
    devs = [dev("a", soc=20.0), dev("b", soc=40.0)]

    def run(cap, over=None, scheds=()):
        r = compute(world(devs, now=now, rates=RateTable([Slot(now, now + timedelta(hours=2), 0.1)]), settings=Settings(charge_cap_w=cap),
                          goals=[Goal("g", frozenset(["a"]), 100, time(3, 0))], overrides=over or {}, schedules=list(scheds)))
        return {k: (x.mode, x.power_w, r.reasons[k]) for k, x in r.wants.items()}

    by_hand = {"b": Desired(Mode.CHARGE, 800)}
    got = run(3000, by_hand)
    assert got["b"] == (Mode.CHARGE, 800, "manual override") and got["a"] == (Mode.CHARGE, 2200, "goal 'g'")
    got = run(500, by_hand)
    assert got["b"] == (Mode.CHARGE, 500, "manual override (less than asked: the power limits in Settings)")
    assert got["a"][0] is Mode.HOLD and got["a"][2] == "goal 'g' (held: the power limits in Settings leave no room for it)"
    assert run(1000, {"b": Desired(Mode.CHARGE)})["b"][2].endswith("(less than asked: the power limits in Settings)")
    assert run(1000, scheds=[sched(start=time(0), end=time(4), devs=["b"])])["b"][0] is Mode.HOLD                # the goal's battery is first in the list
    assert run(4000, scheds=[sched(start=time(0), end=time(4), devs=["b"])])["b"][1:] == (
        1000, "schedule 's' (less than asked: the power limits in Settings)")


def test_a_batterys_own_sun_is_not_taken_off_the_import_limit():
    """House 3,000 W, 2,000 W of sun, 3,000 W of charging: the grid gives 4,000 W, the limit. The same whether the panels are on
    the battery's own inverter or on another one (#1035)."""
    lim, sc = Settings(import_limit_w=4000), [sched(power=3000, devs=("a",))]
    for pv in (None, 2000.0):
        a = dev(power=3000.0, mode=Mode.CHARGE, set_w=3000)
        a = replace(a, actual=replace(a.actual, pv_w=pv), commanded=Mode.CHARGE)
        assert compute(world([a], settings=lim, schedules=sc, grid_w=4000.0)).wants["a"].power_w == 3000
        # 500 W over: 500 W less, however much of it is its own sun
        assert compute(world([a], settings=lim, schedules=sc, grid_w=4500.0)).wants["a"].power_w == 2500, pv
    # one that charges from its panels by itself is not shared under the limit: it gives the others no room
    b = dev("b", power=2500.0)
    b = replace(b, actual=replace(b.actual, pv_w=2500.0))
    assert compute(world([dev(power=0.0), b], settings=lim, schedules=sc, grid_w=3000.0)).wants["a"].power_w == 1000


def test_a_battery_at_its_own_charge_limit_leaves_its_share_to_the_others():
    """Limited to 90 % in its own app and at it: nothing of a total, the import limit, the sun or the export limit is kept for it (#1047)."""
    from dataclasses import replace as _replace
    now = datetime(2026, 6, 9, 21, 30, tzinfo=UTC)

    def limited(soc: float, **kw):
        d = dev(soc=soc, cap=5000, **kw)
        return DevIn(d.config, _replace(d.actual, limits=(90, 10, 10, False)), guard_held=d.guard_held, controllable=True)

    def told(devs, **kw):
        return {k: (v.mode, v.power_w) for k, v in compute(world(devs, now=now, **kw)).wants.items()}
    full, other = limited(90.0), dev("b", soc=40.0, cap=5000)
    assert told([full, other], schedules=[sched(power=None, total_power_w=3000)]) == {"a": (Mode.HOLD, None), "b": (Mode.CHARGE, 3000)}
    assert told([full, other], schedules=[sched(power=3000)], settings=Settings(import_limit_w=3500), grid_w=300.0)["b"] == (Mode.CHARGE, 3000)
    assert told([full, other], schedules=[sched(power=None, source="solar")], grid_w=-2000.0) == {"a": (Mode.HOLD, None), "b": (Mode.CHARGE, 2000)}
    assert "a" not in told([full, other], settings=Settings(export_limit_w=1000), grid_w=-3500.0)
    # full without a limit: the same
    assert told([dev(soc=100.0), other], schedules=[sched(power=2500)], settings=Settings(charge_cap_w=3000)) == {"a": (Mode.HOLD, None), "b": (Mode.CHARGE, 2500)}
    assert told([dev(soc=99.0, held=True)], schedules=[sched(power=2500)])["a"][0] is Mode.HOLD
    assert told([dev(soc=99.0)], schedules=[sched(power=2500)])["a"] == (Mode.CHARGE, 2500)
    # with room below its limit it takes its part, and stops at the limit; the same battery without a limit goes on
    r = compute(world([limited(60.0), other], now=now, schedules=[sched(power=2000)]))
    assert (r.wants["a"].mode, r.wants["a"].target_soc, r.wants["b"].target_soc) == (Mode.CHARGE, 90, None)
    # stopped there, it does not start again for a point lost
    assert told([limited(89.0, held=True)], schedules=[sched(power=2000)])["a"][0] is Mode.HOLD
    assert told([limited(88.0, held=True)], schedules=[sched(power=2000)])["a"][0] is Mode.CHARGE
    # nor is the sun kept for one that is not answering
    assert told([dev(online=False), other], schedules=[sched(power=None, source="solar")], grid_w=-2000.0)["b"] == (Mode.CHARGE, 2000)


def test_shares_go_by_the_room_below_each_batterys_limit():
    """Of a total, and of what is over the export limit: by the room left, up to a battery's own limit (#1047)."""
    from dataclasses import replace as _replace
    now = datetime(2026, 6, 9, 21, 30, tzinfo=UTC)

    def at(did: str, soc: float, limit=None):
        d = dev(did, soc=soc, cap=10000)
        return DevIn(d.config, _replace(d.actual, limits=(limit, 10, 10, False) if limit else None), controllable=True)

    def told(devs, **kw):
        return {k: v.power_w for k, v in compute(world(devs, now=now, **kw)).wants.items()}
    total = {"schedules": [sched(power=None, total_power_w=4000)]}
    assert told([at("a", 80.0), at("b", 40.0)], **total) == {"a": 1000, "b": 3000}
    assert told([at("a", 70.0, 90), at("b", 40.0)], **total) == {"a": 1000, "b": 3000}
    over = {"settings": Settings(export_limit_w=1000), "grid_w": -3500.0}
    shares = told([at("a", 70.0, 90), at("b", 40.0)], **over)
    assert abs(shares["b"] - 3 * shares["a"]) < 10 and shares["a"] > 500, shares
    # every one of them full, and the sun out: all wait, nothing is divided by none
    solar = compute(world([at("a", 90.0, 90), at("b", 100.0)], now=now, schedules=[sched(power=None, source="solar")], grid_w=-2000.0))
    assert solar.wants["a"].mode is Mode.HOLD


def test_importing_that_pays_asks_nothing_of_a_battery_at_its_limit():
    from dataclasses import replace as _replace
    d = dev(soc=90.0)
    for limit, soc, charges in ((90, 90.0, False), (90, 89.0, True), (None, 90.0, True), (None, None, False)):
        x = DevIn(d.config, _replace(d.actual, soc=soc, limits=(limit, 10, 10, False) if limit else None), controllable=True)
        r = compute(world([x], settings=Settings(paid_import=True), price_now=-0.05, rates=RateTable(peak=-0.05, offpeak=-0.05)))
        assert ("a" in r.wants and r.wants["a"].mode is Mode.CHARGE) is charges, (limit, soc, r.wants)


def test_a_battery_down_at_its_own_reserve_leaves_its_share_to_the_others():
    """20 % kept back in its own app, 10 % its minimum here: at 20 % it gives nothing, so another gives its share (#1050)."""
    def told(low, high=60.0, off=False, **kw):
        a = replace(dev(soc=low, cap=5000, held=kw.pop("held", False)), kept_pct=20)
        return {k: (v.mode, v.power_w) for k, v in compute(world([a, dev("b", soc=high, cap=5000, online=not off)], **kw)).wants.items()}
    now = datetime(2026, 6, 9, 21, 30, tzinfo=UTC)
    total = {"now": now, "schedules": [sched(mode=Mode.DISCHARGE, power=None, total_power_w=3000)]}
    assert told(20.0, **total) == {"a": (Mode.HOLD, None), "b": (Mode.DISCHARGE, 3000)}
    assert told(21.0, **total)["a"][0] is Mode.DISCHARGE and told(21.0, held=True, **total)["a"][0] is Mode.HOLD
    assert told(22.0, held=True, **total)["a"][0] is Mode.DISCHARGE
    assert told(20.0, 10.0, **total)["a"][0] is Mode.DISCHARGE, "no other to give it: told as before"
    assert told(20.0, off=True, **total)["a"][0] is Mode.DISCHARGE
    each = {"now": now, "schedules": [sched(mode=Mode.DISCHARGE, power=3000)], "settings": Settings(discharge_cap_w=3000)}
    assert told(20.0, **each)["b"] == (Mode.DISCHARGE, 3000)
    shave = {"settings": Settings(import_limit_w=3000, peak_shaving=True), "grid_w": 5500.0}
    assert "a" not in told(20.0, **shave) and told(20.0, **shave)["b"][1] > 2500
    assert told(20.0, 10.0, **shave)["a"][1] > 2500, "the only one there is"


def test_at_its_reserve_a_battery_on_hold_or_told_by_hand():
    now, a, b = datetime(2026, 6, 9, 21, 30, tzinfo=UTC), replace(dev(soc=21.0), kept_pct=20), dev("b")
    shave = {"settings": Settings(import_limit_w=3000, peak_shaving=True), "grid_w": 8500.0}
    assert "a" in compute(world([a, b], **shave)).wants
    assert "a" not in compute(world([replace(a, commanded=Mode.HOLD), b], **shave)).wants       # held there: used again a little higher
    by_hand = {d: Desired(Mode.DISCHARGE, 1000) for d in "ab"}
    r = compute(world([replace(a, actual=replace(a.actual, soc=20.0)), b], now=now, overrides=by_hand))
    assert r.wants["a"].mode is Mode.DISCHARGE and r.wants["a"].reserve_soc is None, "the user's own order goes out as it is"


def test_told_to_discharge_at_its_reserve_it_leaves_the_limit_to_one_that_shaves():
    """A schedule has only the empty one: beside a battery that shaves the peak it kept most of the discharge limit (#1174)."""
    def told(soc=20.0, by_hand=False, other=60.0):
        order = {"overrides": {"a": Desired(Mode.DISCHARGE, 2000)}} if by_hand else {"schedules": [replace(sched(mode=Mode.DISCHARGE, power=2000), device_ids=frozenset("a"))]}
        return compute(world([replace(dev(soc=soc), kept_pct=20), dev("b", soc=other)], now=datetime(2026, 6, 9, 21, 30, tzinfo=UTC), grid_w=5500.0,
                             settings=Settings(import_limit_w=3000, peak_shaving=True, discharge_cap_w=2500), **order))
    r = told()
    assert r.wants["a"].mode is Mode.HOLD and r.reasons["a"].endswith("(held: down at its own reserve of 20%)") and r.wants["b"].power_w == 2500
    assert told(soc=50.0).wants["a"].power_w == told(by_hand=True).wants["a"].power_w == 2000
    assert told(other=10.0).wants["a"].power_w == 2000, "no other to give it"


def test_one_that_gives_nothing_does_not_hold_the_others():
    """At its own reserve it sells nothing and has no charge to give; one that discharges all the same does (#1152)."""
    now = datetime(2026, 6, 9, 21, 30, tzinfo=UTC)
    spent = replace(dev(soc=20.0), kept_pct=20)
    gives = replace(spent, actual=replace(spent.actual, power_w=-900.0))
    own = dev("b")                                              # runs the house by itself: cannot be told to discharge
    own = replace(own, config=replace(own.config, caps=replace(own.config.caps, supported_modes=frozenset({Mode.AUTO, Mode.HOLD}))))
    event = {"now": now, "grid_event": True, "grid_w": 0.0}
    assert "b" not in compute(world([spent, own], **event)).wants
    assert compute(world([gives, own], **event)).wants["b"].mode is Mode.HOLD, "it gives: the other would charge from that"
    kept = dev("b")
    kept = replace(kept, config=replace(kept.config, extra={"role": "reserve"}))
    for other, held in ((replace(spent, actual=replace(spent.actual, soc=22.0)), False), (dev(soc=60.0), True), (replace(dev(soc=60.0), out=True), False)):
        assert ("b" in compute(world([other, kept], now=now)).wants) is held, other
    # paid export planned for 2000 W: all of it from the one that has something to sell
    from core.dayplan import DayPlan

    class Plan(DayPlan):
        to_sell_wh = 5000.0
    sell = {"now": now, "settings": Settings(export_discharge=True), "day_plan": Plan(export_now_w=2000), "export_price_now": 0.4, "buyback_price": 0.1}
    r = compute(world([spent, dev("b")], **sell))
    assert r.wants["b"].power_w == 2000 and r.wants.get("a", Desired(Mode.HOLD)).mode is not Mode.DISCHARGE, r.wants


def test_beside_a_battery_that_takes_no_orders_nothing_is_said_or_planned_twice():
    now, rates = datetime(2026, 6, 9, 21, 30, tzinfo=UTC), RateTable(peak=0.3, offpeak=0.1)
    off, b = replace(dev(online=False), out=True), dev("b")
    r = compute(world([off, replace(b, actual=replace(b.actual, online=False, soc=None), controllable=False)], now=now, rates=rates,
                      goals=[Goal("g", frozenset({"c"}), 100, time(23, 30))]))
    assert not r.notes, r.notes                                 # a goal for neither of them says nothing
    busy = replace(dev(), out=True)
    r = compute(world([busy, b], now=now, rates=rates, goals=[Goal("g", frozenset({"a", "b"}), 100, time(6, 0))]))
    keys = [(x.device_id, x.start) for x in r.allocs]
    assert {"a", "b"} == {k[0] for k in keys} and len(keys) == len(set(keys)), keys


def test_the_others_are_decided_without_a_battery_that_takes_no_orders():
    """Offline for a while, or protecting itself, it is sent nothing: its share of the limits goes to the others, and its own orders
    are what they would be, for when it is back (#1051)."""
    now = datetime(2026, 6, 9, 21, 30, tzinfo=UTC)
    off, busy = replace(dev(online=False), out=True), dev()
    busy = replace(busy, actual=replace(busy.actual, protected=True), out=True)
    missed = dev(online=False)                                  # one reading missed: it may still be charging as it was told
    b = dev("b")
    for kw in ({"schedules": [sched(power=2500)], "settings": Settings(charge_cap_w=3000)}, {"schedules": [sched(power=2500)], "settings": Settings(import_limit_w=3000), "grid_w": 0.0},
               {"schedules": [sched(mode=Mode.DISCHARGE, power=2500)], "settings": Settings(discharge_cap_w=3000)},
               {"schedules": [sched(power=None, total_power_w=3000)]}, {"schedules": [sched(power=None, source="solar")], "grid_w": -2000.0},
               {"settings": Settings(import_limit_w=3000, peak_shaving=True), "grid_w": 5500.0}, {"settings": Settings(export_limit_w=1000), "grid_w": -3000.0}):
        alone = compute(world([b], now=now, **kw)).wants["b"]
        for a in (off, busy):
            r = compute(world([a, b], now=now, **kw))
            assert r.wants["b"] == alone, (kw, r.wants)
            had = compute(world([replace(a, out=False), b], now=now, **kw))
            assert (r.wants.get("a"), r.reasons.get("a")) == (had.wants.get("a"), had.reasons.get("a")), kw
    kw = {"schedules": [sched(power=2500)], "settings": Settings(charge_cap_w=3000)}
    assert compute(world([missed, b], now=now, **kw)).wants["b"].power_w == 500
    # a goal for it alone still says why nothing happens, beside another battery or not
    for devs in ([off, b], [off]):
        r = compute(world(devs, now=now, goals=[Goal("g", frozenset({"a"}), 100, time(23, 30))], rates=RateTable(peak=0.3, offpeak=0.1)))
        assert any("none of its batteries can charge right now" in n for n in r.notes), r.notes


def test_a_full_battery_is_held_while_importing_pays():
    """On its own control it ran the house from its charge and was filled again a minute later, over and over (#1177)."""
    def told(*xs, load=500.0, pv=0.0):
        # (what the meter reads: the house less the sun, with the batteries as they are)
        kw = {"grid_w": load - pv + sum(x.actual.power_w or 0.0 for x in xs), "rates": RateTable(peak=-0.05, offpeak=-0.05)}
        return compute(world(list(xs), settings=Settings(paid_import=True), price_now=-0.05, **kw))
    full = dev(soc=100.0, mode=Mode.CHARGE, set_w=3000, release=True)
    r = told(full)
    assert r.wants["a"].mode is Mode.HOLD and "importing" not in r.reasons["a"] and r.reasons["a"].startswith("paid to import: full")
    held = replace(dev(soc=98.5, release=True), commanded=Mode.HOLD)
    assert told(held).wants["a"].mode is Mode.HOLD, "not topped up for a trifle"
    assert told(replace(held, commanded=Mode.CHARGE)).wants["a"].mode is Mode.CHARGE
    assert told(replace(held, actual=replace(held.actual, soc=97.0))).wants["a"].mode is Mode.CHARGE
    # its own sun: held where the house and the others take more than that, else left to give what the battery cannot store
    sunny = replace(full, actual=replace(full.actual, pv_w=2000.0), has_solar=True)
    assert told(sunny, load=4000.0, pv=2000.0).wants["a"].mode is Mode.HOLD
    assert told(sunny, load=500.0, pv=2000.0).wants["a"].mode is Mode.AUTO
    r = told(sunny, dev("b", soc=40.0), load=500.0, pv=2000.0)
    assert (r.wants["a"].mode, r.wants["b"].mode) == (Mode.HOLD, Mode.CHARGE)
    # one that cannot be held is let go, and filled again only once that is worth starting
    modes = (Mode.CHARGE, Mode.AUTO, Mode.DISCHARGE)
    assert told(dev(soc=100.0, modes=modes, release=True)).wants["a"].mode is Mode.AUTO
    assert "a" not in told(dev(soc=96.0, modes=modes)).wants and told(dev(soc=94.0, modes=modes)).wants["a"].mode is Mode.CHARGE
    assert told(replace(dev(soc=96.0, modes=modes), commanded=Mode.CHARGE)).wants["a"].mode is Mode.CHARGE, "one that charges goes on to full"
    assert "a" not in told(replace(dev(soc=99.0, modes=modes), commanded=Mode.AUTO)).wants, "just handed back: not for a trifle either (#1356)"
    # over the import limit it goes on giving: to charge there is no room, and it stood still every other minute (#1356)
    def over(soc, commanded, gives):
        a = replace(dev(soc=soc, power=-gives, mode=commanded, set_w=gives or None, release=True), commanded=commanded)
        return compute(world([a], settings=Settings(paid_import=True, peak_shaving=True, import_limit_w=4000), price_now=-0.05,
                             rates=RateTable(peak=-0.05, offpeak=-0.05), grid_w=4200.0 - gives)).wants["a"]
    for soc in (98.5, 99.0, 100.0):
        assert over(soc, Mode.HOLD, 0).mode is over(soc, Mode.DISCHARGE, 400).mode is Mode.DISCHARGE, soc


def test_a_battery_that_cannot_be_held_is_charged_a_little_above_the_backup_reserve():
    """Let go at the reserve it gave the house a point, was charged again, and so on for as long as the reserve was kept (#1183)."""
    def told(soc, commanded=None, modes=(Mode.CHARGE, Mode.AUTO, Mode.DISCHARGE), pct=60):
        x = replace(dev(soc=soc, modes=modes, release=commanded is not None), commanded=commanded)
        return compute(world([x], settings=Settings(backup_pct=pct), backup_active=True)).wants.get("a")
    assert told(59.0).mode is Mode.CHARGE and told(60.0) is None and told(62.0) is None
    assert (told(61.0, Mode.CHARGE).mode, told(61.0, Mode.CHARGE).target_soc) == (Mode.CHARGE, 63)
    assert told(63.0, Mode.CHARGE).mode is Mode.AUTO and told(99.0, Mode.CHARGE, pct=100).target_soc == 100
    assert told(61.0, Mode.CHARGE, tuple(Mode)).mode is Mode.HOLD, "one that can be held is"


NO_HOLD = (Mode.AUTO, Mode.CHARGE, Mode.DISCHARGE)


def test_a_battery_that_cannot_be_held_does_not_empty_itself_into_one_that_charges():
    """A Solis has no Hold: left to its own control it gave all it had to the battery that bought (#1403)."""
    def told(soc=60.0, modes=NO_HOLD, both=False, online=True, price=.07, control=True, **kw):
        other = replace(dev("b", soc=soc, modes=modes, online=online), commanded=kw.pop("commanded", None))
        if not control:
            other = replace(other, config=replace(other.config, caps=replace(other.config.caps, power_control=False)))
        if kw.pop("no_level", False):
            other = replace(other, actual=replace(other.actual, soc=None))
        job = replace(sched(devs=() if both else ("a",), power=None), desired=Desired(Mode.CHARGE, None, target_soc=kw.pop("target", 90)))
        r = compute(world([dev("a", soc=20.0), other], schedules=[job] if kw.pop("job", True) else [], settings=Settings(**kw.pop("limits", {})),
                          rates=RateTable(peak=.3, offpeak=price), price_now=price, price_later_max=.3, buyback_price=.07, grid_w=300.0, **kw))
        return r.wants.get("b"), r.reasons.get("b", ""), r.wants.get("a")
    want, why, other = told()                                    # only the other one is told to charge
    assert want == Desired(Mode.CHARGE, 100) and "it cannot hold" in why and other.power_w is None
    assert told(modes=tuple(Mode))[0].mode is Mode.HOLD, "one that can be held is"
    want, why, other = told(soc=92.0, both=True)                 # its schedule is done
    assert want == Desired(Mode.CHARGE, 100) and why.startswith("schedule 's'") and "it cannot hold" in why and other.mode is Mode.CHARGE
    want, why, other = told(both=True, limits={"charge_cap_w": 3000})             # the limit leaves it nothing
    assert (want.mode, want.power_w, other.power_w) == (Mode.CHARGE, 100, 2900) and "less than asked" in why
    # left to its own control, as before: nothing bought, no level read, no power it can be told, empty, or dear now; a grid event uses it
    assert told(job=False)[0] is None and told(grid_event=True)[0].mode is Mode.DISCHARGE and told(no_level=True)[0] is None and told(online=False)[0] is None
    assert told(control=False)[0] is None and told(soc=10.0)[0] is None and told(price=.29)[0] is None
    assert told(soc=92.0, both=True, grid_event=True)[0].mode is not Mode.CHARGE and told(control=False, soc=92.0, both=True)[0].mode is Mode.AUTO


def test_a_battery_charged_a_little_instead_of_held_is_not_let_go_for_that_charging():
    """Those 100 W were taken for a battery that charges by itself, which a dispatch leaves alone: started and let go every 10 seconds (#1408)."""
    def b(ours, grid=300.0, power=None, pv=None, set_w=100, soc=60.0, **kw):
        p = (100.0 if ours else 0.0) if power is None else power
        other = replace(dev("b", soc=soc, modes=NO_HOLD, power=p, mode=Mode.CHARGE if ours else Mode.AUTO, set_w=set_w if ours else None),
                        commanded=Mode.CHARGE if ours else None, release_pending=ours)
        other = replace(other, actual=replace(other.actual, pv_w=pv))
        r = compute(world([dev("a", soc=20.0, modes=tuple(Mode), power=3000.0), other], schedules=[sched(devs=("a",), power=3000)], price_now=.25, price_later_max=.3,
                          buyback_price=.07, grid_w=grid + 3000.0 + p, **kw))
        assert "b" not in r.wants or r.wants["b"] in (Desired(Mode.CHARGE, 100), Desired(Mode.AUTO))
        return r.wants["b"].mode is Mode.CHARGE if "b" in r.wants else None
    for sun in (None, 80.0, 300.0):
        assert b(False, dispatching=True, pv=sun) and b(True, dispatching=True, pv=sun)
        assert b(False, dispatching=True, pv=sun, soc=10.0) and b(True, dispatching=True, pv=sun, soc=10.0)      # (empty: only the dispatch's own rule)
    assert b(True, dispatching=True, soc=10.0, set_w=None) is False                 # it does not say what it is set to: that may be a charge of its own
    assert b(False, dispatching=True, power=2000.0) is None                        # it does charge by itself
    assert b(True, dispatching=True, power=2000.0, set_w=2000)                     # one that was asked for, and is over: a little from now on
    # its own sun is all used while the other one buys: what started it is asked with a margin, and what ends it with another
    assert [(b(False, grid=g, pv=300.0), b(True, grid=g, pv=300.0)) for g in (-2700.0, -2950.0, -3200.0)] == [(True, True), (None, True), (None, False)]


@pytest.mark.parametrize("st, kw", [({"save_for_peak": True}, {}), ({"save_for_peak": True}, {"dispatching": True}), ({"hold_for_dearer": True}, {}),
                                    ({}, {"role": "reserve"}), ({}, {"jobs": True})])
def test_a_battery_that_charges_from_a_plan_in_its_own_app_is_left_to_it(st, kw):
    """Hold, there to keep it from giving any, ended its charge (#1409)."""
    role, jobs = kw.pop("role", "normal"), kw.pop("jobs", False)

    def b(power, commanded=None, pv=None, grid=300.0):
        x = replace(dev("b", soc=40.0, modes=tuple(Mode), power=power), commanded=commanded, release_pending=commanded not in (None, Mode.AUTO))
        x = replace(x, actual=replace(x.actual, pv_w=pv), config=replace(x.config, extra={**x.config.extra, "role": role}))
        r = compute(world([dev("a", soc=80.0, modes=tuple(Mode), power=3000.0 if jobs else 0.0), x], schedules=[sched(devs=("a",), power=3000)] if jobs else [], price_now=.07,
                          price_later_max=.3, buyback_price=.07, cheap_now=True, grid_w=None if grid is None else grid + power + (3000.0 if jobs else 0.0), settings=Settings(**st), **kw))
        return r.wants["b"].mode if "b" in r.wants else None
    assert b(2000.0) is b(2000.0, Mode.AUTO) is b(2000.0, grid=None) is None
    assert b(0.0) is b(-300.0) is Mode.HOLD                                 # it stands still, or gives
    assert b(2000.0, Mode.CHARGE) is b(2000.0, Mode.DISCHARGE) is Mode.HOLD  # HomePower's own charge, just over; a reading from before the last order
    assert b(40.0, pv=40.0) is b(90.0, pv=45.0) is Mode.HOLD                # only its own bit of sun goes in


def test_a_fast_battery_keeps_no_power_that_a_slow_one_needs_under_the_limit():
    """#1338: the fast one kept 3000 W where its plan had come down to 2100 W, and the limit cut the slow one to 70 W: it ended short."""
    now = datetime(2026, 12, 1, 19, 50, tzinfo=UTC)
    slots = [Slot(now.replace(hour=19, minute=30) + timedelta(minutes=30 * i), now.replace(hour=20, minute=0) + timedelta(minutes=30 * i), .07) for i in range(6)]

    def sent(limit, fast_cap=15000):
        devs = [dev("fast", soc=81, power=3000, cap=fast_cap, mc=3000, mode=Mode.CHARGE, set_w=3000), dev("slow", soc=78, power=70, cap=5000, mc=1000, mode=Mode.CHARGE, set_w=70)]
        r = compute(world([replace(d, commanded=Mode.CHARGE) for d in devs], now=now, settings=Settings(import_limit_w=limit), rates=RateTable(slots),
                          goals=[Goal("g", frozenset(), 90, time(20, 30))], grid_w=3600.0, usage_wh=lambda t, h: 530.0 * h))
        return r.wants["fast"].power_w, r.wants["slow"].power_w
    fast, slow = sent(3600)
    assert slow >= 800 and fast + slow <= 3100, (fast, slow)
    assert sent(9000)[0] == 3000                                # room for both: kept as it is (#923)


def test_peak_shaving_is_helped_by_a_battery_whose_charging_has_no_room():
    """#1339: it was to charge for a goal, and only stood still while the house went over the import limit."""
    slots = RateTable([Slot(NOW + timedelta(minutes=30 * i), NOW + timedelta(minutes=30 * i + 30), .07) for i in range(8)])
    goal = [Goal("g", frozenset({"a"}), 95, time(1, 0))]

    def run(mode=Mode.HOLD, power=0.0, grid=5000, extra=(), shave=True, **kw):
        d = replace(dev(soc=60, mode=mode, power=power), commanded=mode, **kw.pop("state", {}))
        args = {"goals": goal, "rates": slots, **kw}
        return compute(world([d, *extra], settings=Settings(import_limit_w=3000, peak_shaving=shave), grid_w=grid, **args))
    r = run()
    assert r.wants["a"].mode is Mode.DISCHARGE and r.reasons["a"] == "peak shaving" and r.wants["a"].power_w == pytest.approx(5000 - 2850, abs=2)
    assert run(goals=[], schedules=[sched()]).wants["a"].mode is Mode.DISCHARGE                      # a schedule's too
    assert run(shave=False).wants["a"].mode is Mode.HOLD                                             # not asked to shave
    assert run(Mode.CHARGE, 2000, 8000).wants["a"].mode is Mode.HOLD                                 # first it stops, then it gives
    assert run(grid=2900).wants["a"].mode is not Mode.DISCHARGE                                      # not over the limit
    assert run(Mode.DISCHARGE, -3000, 2900).wants["a"].mode is Mode.DISCHARGE                        # goes on while it is needed
    assert run(Mode.DISCHARGE, -500, 200).wants["a"].mode is Mode.CHARGE                             # and charges again after
    assert run(state={"controllable": False}).wants.get("a", Desired(Mode.HOLD)).mode is not Mode.DISCHARGE
    assert run(overrides={"a": Desired(Mode.CHARGE, 2000)}).wants["a"].mode is Mode.HOLD              # by hand: left alone
    assert run(backup_active=True).wants["a"].mode is not Mode.DISCHARGE                             # a power cut is coming
    # one with nothing else to do gives first, and this one only what that leaves
    r = run(grid=5000, extra=[dev("b", soc=80, md=5000)])
    assert r.wants["b"].power_w == pytest.approx(5000 - 2850, abs=2) and r.wants["a"].mode is Mode.HOLD
    r = run(grid=5000, extra=[dev("b", soc=80, md=1000)])
    assert r.wants["b"].power_w == 1000 and r.wants["a"].power_w == pytest.approx(5000 - 2850 - 1000, abs=2)
    # (what that one gives already is in the meter's figure)
    r = run(grid=4000, extra=[replace(dev("b", soc=80, md=1000, mode=Mode.DISCHARGE, power=-1000), commanded=Mode.DISCHARGE)])
    assert r.wants["b"].power_w == 1000 and r.wants["a"].power_w == pytest.approx(5000 - 2850 - 1000, abs=2)
    # a schedule's own reserve is kept
    assert run(goals=[], schedules=[replace(sched(), desired=Desired(Mode.CHARGE, 2000, reserve_soc=30))]).wants["a"].reserve_soc == 30
    assert run(goals=[], schedules=[replace(sched(), desired=Desired(Mode.CHARGE, 2000, reserve_soc=60))]).wants["a"].mode is Mode.HOLD
    # one that a schedule discharges comes first: what it is still to give, and its part of the discharge limit
    sells = {"extra": [dev("b", soc=80, md=2500, power=-500)], "schedules": [sched(mode=Mode.DISCHARGE, power=1500, devs=["b"])]}
    assert run(grid=5000, **sells).wants["a"].power_w == pytest.approx(5000 - 1000 - 2850, abs=2)
    assert run(grid=3800, **sells).wants["a"].mode is Mode.HOLD
    for cap, mode in ((1500, Mode.HOLD), (2000, Mode.DISCHARGE)):
        r = compute(world([replace(dev(soc=60, mode=Mode.HOLD), commanded=Mode.HOLD), *sells["extra"]], grid_w=6000, goals=goal, rates=slots, schedules=sells["schedules"],
                          settings=Settings(import_limit_w=3000, peak_shaving=True, discharge_cap_w=cap)))
        assert r.wants["b"].power_w == 1500 and r.wants["a"].mode is mode and r.wants["a"].power_w in (None, cap - 1500), cap
    idle = [replace(dev(k, soc=60, mode=Mode.HOLD), commanded=Mode.HOLD) for k in ("a", "c")]
    r = compute(world([*idle, *sells["extra"]], grid_w=9000, goals=[Goal("g", frozenset({"a", "c"}), 95, time(1, 0))], rates=slots, schedules=sells["schedules"],
                      settings=Settings(import_limit_w=3000, peak_shaving=True, discharge_cap_w=2000)))
    assert r.wants["b"].power_w == 1500 and sum(r.wants[k].power_w or 0 for k in ("a", "c")) == 500      # (two of them share what is left)


def test_peak_shaving_raises_a_battery_that_is_selling():
    """#1347: it went on at the power it was selling at while the house imported over the limit."""
    from core.dayplan import DayPlan, PlanSlot

    def run(grid, *devs, sell=2000, cap=None, **kw):
        plan = DayPlan([PlanSlot(NOW, NOW + timedelta(hours=4), 0.3, 0.3, 1200.0, export_wh=8000.0)], export_now_w=sell)
        return compute(world(list(devs), settings=Settings(import_limit_w=3000, peak_shaving=kw.pop("shave", True), export_discharge=True, discharge_cap_w=cap),
                             grid_w=grid, day_plan=plan, export_price_now=.3, price_now=.3, buyback_price=.07, **kw))

    def sells(did="a", w=-2000, soc=60, md=3000, **kw):
        return replace(dev(did, soc=soc, mode=Mode.DISCHARGE, power=w, set_w=-w or None, md=md), commanded=Mode.DISCHARGE, **kw)
    r = run(3500, sells())
    assert r.wants["a"].power_w == pytest.approx(2000 + 3500 - 2850, abs=2) and r.reasons["a"].startswith("paid export")
    assert run(3500, sells(), shave=False).wants["a"].power_w == 2000
    assert run(2000, sells()).wants["a"].power_w == 2000                                             # under the limit: what it sells
    assert run(-1000, sells()).wants["a"].power_w == 2000
    assert run(9000, sells()).wants["a"].power_w == 3000                                             # (no more than it can)
    assert run(9000, sells(), cap=2400).wants["a"].power_w == 2400                                   # ... or than the discharge limit
    # what it is still to give counts as given: the meter does not show it yet
    assert run(4500, sells(w=0)).wants["a"].power_w == 2000
    # so does what another is to give for its schedule
    r = run(4000, sells(), dev("b", soc=80), schedules=[sched(devs={"b"}, mode=Mode.DISCHARGE, power=800)])
    assert r.wants["b"].power_w == 800 and r.wants["a"].power_w == pytest.approx(2000 + 4000 - 2850 - 800, abs=2)
    r = run(9000, sells(), dev("b", soc=80), schedules=[sched(devs={"b"}, mode=Mode.DISCHARGE, power=800)], cap=2800)       # (and keeps its part of the limit)
    assert r.wants["b"].power_w == 800 and r.wants["a"].power_w == 2000
    # and what one that is to charge for a goal gives while there is no room for that (#1339)
    r = run(6000, sells(md=2500), dev("b", soc=60, mode=Mode.HOLD), goals=[Goal("g", frozenset({"b"}), 95, time(1, 0))],
            rates=RateTable([Slot(NOW + timedelta(minutes=30 * i), NOW + timedelta(minutes=30 * i + 30), .07) for i in range(8)]))
    assert r.reasons["b"] == "peak shaving" and r.wants["a"].power_w + r.wants["b"].power_w == pytest.approx(2000 + 6000 - 2850, abs=3), r.wants


def test_raising_a_seller_never_cuts_another_battery():
    """#1347: the raise used up what the export limit lets more be given at a time, and the battery beside it was cut for it."""
    from core.dayplan import DayPlan, PlanSlot

    def run(grid, *devs, export=2000, **kw):
        plan = DayPlan([PlanSlot(NOW, NOW + timedelta(hours=4), 0.3, 0.3, 1200.0, export_wh=8000.0)], export_now_w=1000)
        return compute(world(list(devs), settings=Settings(import_limit_w=2000, export_limit_w=export, peak_shaving=True, export_discharge=True),
                             grid_w=grid, day_plan=plan, export_price_now=.3, price_now=.3, buyback_price=.07, **kw))
    seller = replace(dev("a", soc=80, mode=Mode.DISCHARGE, power=-300, set_w=300, md=5000), commanded=Mode.DISCHARGE)
    beside = {"schedules": [sched(devs={"b"}, mode=Mode.DISCHARGE, power=4000)]}
    # room = 9000 + 1900 + 300 given - 1000 that b stops taking = 10200; from the 300 told last, half of it at a time = 5250
    r = run(9000, seller, dev("b", soc=80, power=1000, md=5000), **beside)
    assert r.wants["b"].power_w == 4000 and "trimmed" not in r.reasons["b"], (r.wants, r.reasons)
    assert r.wants["a"].power_w == pytest.approx(1250, abs=2)
    # with no export limit it gives all the house needs: 9000 - 1000 that b stops taking - 4000 that b gives - 1900, above its own 300
    r = run(9000, seller, dev("b", soc=80, power=1000, md=5000), export=None, **beside)
    assert r.wants["b"].power_w == 4000 and r.wants["a"].power_w == pytest.approx(2400, abs=2)
    # where even the sale itself does not fit, the guard trims as it always did
    r = run(-2500, seller, dev("b", soc=80, md=5000), **beside)
    assert any("trimmed" in x for x in r.reasons.values())


def test_shaving_counts_the_charging_that_stops():
    """#1347: a battery told to discharge stops taking power in too; one that is to charge for a goal was sent to shave for that as well."""
    rates = RateTable([Slot(NOW + timedelta(minutes=30 * i), NOW + timedelta(minutes=30 * i + 30), .07) for i in range(8)])
    r = compute(world([dev("a", soc=80, power=1500, md=3000), dev("b", soc=60, mode=Mode.HOLD)], settings=Settings(import_limit_w=3000, peak_shaving=True), grid_w=5000,
                      schedules=[sched(devs={"a"}, mode=Mode.DISCHARGE, power=1000)], goals=[Goal("g", frozenset({"b"}), 95, time(1, 0))], rates=rates))
    assert r.wants["a"].power_w == 1000 and r.reasons["b"] != "peak shaving", (r.wants, r.reasons)      # 5000 - 1500 - 1000 = 2500


def test_what_others_charge_under_the_shared_limit_is_no_room_to_buy_back_in():
    """#1350: it sold at 0.14 what could only be bought back at 0.22, as the cheap half-hours were full with the other battery."""
    half = timedelta(minutes=30)
    rates = RateTable([Slot(NOW + half * i, NOW + half * (i + 1), p) for i, p in enumerate((.219, .219, .07, .07, .07, .07))])

    def run(limit, other=5, goal_w=None):
        from core.dayplan import DayPlan, PlanSlot
        plan = DayPlan([PlanSlot(NOW, NOW + timedelta(hours=4), 0.2, 0.2, 1200.0, export_wh=8000.0)], export_now_w=2000)
        return compute(world([dev("a", soc=60, cap=10000, md=3000, mc=3000), dev("b", soc=other, cap=10000, md=3000, mc=3000)],
                             settings=Settings(charge_cap_w=limit, export_discharge=True), grid_w=300, day_plan=plan, export_price_now=.14, price_now=.219, buyback_price=.07,
                             goals=[Goal("g", frozenset(), 60, (NOW + timedelta(hours=3)).time(), max_power_w=goal_w)], rates=rates))
    assert "a" not in run(None, goal_w=3000).wants, run(None, goal_w=3000).reasons       # (the goal's own limit, shared alike)
    assert "a" not in run(3000).wants, run(3000).reasons                                 # b needs the cheap half-hours whole
    assert run(3000, other=10).reasons["a"].startswith("paid export")                    # (half a kWh left: enough)
    assert run(None).reasons["a"].startswith("paid export")                              # no limit to share: room for both
    assert run(3000, other=60).reasons["a"].startswith("paid export")                    # nothing for b to charge


def test_one_held_until_there_is_room_stays_held_to_the_end_of_the_half_hour():
    """#1351: in its last minutes it was let go one cycle and held the next, and the house went from the batteries to the grid and back."""
    half, start = timedelta(minutes=30), NOW.replace(hour=4, minute=0)
    rates = RateTable([Slot(start + half * i, start + half * (i + 1), p) for i, p in enumerate((.077, .056, .2, .209))])
    told, seen = {"a": None, "b": None}, []
    for m in range(20, 30):
        devs = [replace(dev(k, soc=s, cap=c, release=told[k] not in (None, Mode.AUTO), mode=told[k] or Mode.AUTO), commanded=told[k])
                for k, s, c in (("a", 12, 10000), ("b", 10, 5000))]
        r = compute(replace(world(devs, settings=Settings(import_limit_w=3000), grid_w=6500, goals=[Goal("g", frozenset(), 90, time(6, 0))], rates=rates,
                                  usage_wh=lambda _t, h: 1000.0 * h), now=start + timedelta(minutes=m)))
        told = {k: r.wants[k].mode if k in r.wants else None for k in told}
        seen.append(told["a"])
    assert set(seen) == {Mode.HOLD}, seen
    # held for another reason, with room to charge: 50 Wh due at the dear price is not worth starting for
    rates = RateTable([Slot(start, start + half, .2), Slot(start + half, start + 2 * half, .07)])
    d = replace(dev("a", soc=57, cap=5000, mc=2943, mode=Mode.HOLD), commanded=Mode.HOLD)
    r = compute(replace(world([d], grid_w=300, goals=[Goal("g", frozenset(), 85, time(5, 0), source="grid")], rates=rates), now=start + timedelta(minutes=10)))
    assert "a" not in r.wants or r.wants["a"].mode is not Mode.CHARGE, r.wants
    assert [(a.start.hour, a.start.minute, a.power_w) for a in r.allocs][0] == (4, 10, 150), r.allocs        # (planned it is)


def test_zero_import_goes_half_way_while_its_own_reading_is_older_than_its_order():
    """Else two answers take turns for good beside a battery that follows the meter by itself (#1352)."""
    zi = Settings(import_limit_w=None, zero_import_device="a")
    a = dev("a", power=-1000)

    def asked(told):
        return compute(world([replace(a, told_w=told)], settings=zi, grid_w=1000)).wants["a"]
    assert asked(None).power_w == 2000 and asked(0).power_w == 1000 and asked(-2000).mode is Mode.HOLD
    assert compute(world([replace(a, told_w=500)], settings=zi)).wants["a"].mode is Mode.HOLD            # no meter reading: held


def test_a_battery_that_follows_the_meter_is_not_taken_over_for_a_few_watts():
    """A limit of 1 W, where no export is allowed: it was told to charge 7 W, and could not run the house meanwhile (#1357)."""
    def told(grid, limit=1, charging=0.0):
        a = dev("a", power=charging or -800, mode=Mode.CHARGE if charging else Mode.AUTO, set_w=int(charging) or None, release=bool(charging))
        a = replace(a, commanded=Mode.CHARGE if charging else None)
        x = compute(world([a], settings=Settings(import_limit_w=None, export_limit_w=limit), grid_w=grid)).wants.get("a")
        return x and (x.mode, x.power_w)
    assert told(-9.0) is None and told(-45.0) is None and told(-100.0) == (Mode.CHARGE, 99) and told(-300.0) == (Mode.CHARGE, 299)
    assert told(-1.0, charging=300.0) == (Mode.CHARGE, 300) and told(270.0, charging=300.0)[0] is Mode.AUTO
    assert told(-3600.0, limit=3680) is None and told(-3900.0, limit=3680) == (Mode.CHARGE, 404)


def test_which_batteries_do_more_by_themselves_than_a_total_limit_lets_them_be_told():
    """#1379, #1380: of 2,500 W in all, one that takes in 5,000 W of sun by itself was told 2,500, and the rest went out too."""
    a, b = ("a", 5000.0, 5000.0, 1.0), ("b", 0.0, 3000.0, 1.0)
    assert better_alone(6100, 2500, [a], set()) == {"a"} and better_alone(6100, 2500, [a, b], set()) == {"a"}
    assert better_alone(2400, 2500, [a], set()) == set()                                   # there is room for all that is wanted
    assert better_alone(6100, 2500, [("a", 500.0, 5000.0, 1.0), b], set()) == set()        # both do less than their part: told
    assert better_alone(6100, 2500, [a, b], {"a"}) == set()                                # a does what it was told already: goes on
    assert better_alone(6100, 0, [b], set()) == {"b"}                                      # nothing left to tell it
    # those held are let go when the others cannot do it, and only then
    assert better_alone(6100, 2500, [a, b], set(), {"b"}) == {"a"} and better_alone(9000, 2500, [a, b], set(), {"b"}) == {"a", "b"}
