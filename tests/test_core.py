from datetime import date, datetime, time

from core.models import Actual, Desired, Mode
from core.reconcile import Decision, clamp, decide, other_level
from core.schedule import WEEKDAYS, WEEKEND, ScheduleEntry, resolve

CHARGE = Desired(Mode.CHARGE, power_w=3000)
HOLD = Desired(Mode.HOLD)


def dt(y, m, d, h, mi=0):
    return datetime(y, m, d, h, mi)


# 2026-11-09 is a Monday
def test_overnight_window_crosses_midnight():
    e = ScheduleEntry("cheap", frozenset(), time(23, 30), time(7, 30), CHARGE)
    assert resolve([e], "x1", dt(2026, 11, 9, 23, 45)) == CHARGE
    assert resolve([e], "x1", dt(2026, 11, 10, 3)) == CHARGE
    assert resolve([e], "x1", dt(2026, 11, 10, 8)) is None


def test_morning_part_uses_start_day():
    # window starts on weekdays only; Saturday 02:00 belongs to Friday's window, Monday 02:00 to Sunday's (not active)
    e = ScheduleEntry("c", frozenset(), time(23, 30), time(7, 30), CHARGE, days=WEEKDAYS)
    assert resolve([e], "d", dt(2026, 11, 14, 2)) == CHARGE   # Sat 02:00 <- Fri
    assert resolve([e], "d", dt(2026, 11, 9, 2)) is None      # Mon 02:00 <- Sun


def test_priority_and_date_override():
    base = ScheduleEntry("a", frozenset(), time(0), time(23, 59), HOLD)
    over = ScheduleEntry("b", frozenset(), time(0), time(23, 59), CHARGE, on_date=date(2026, 11, 10))
    assert resolve([base, over], "d", dt(2026, 11, 10, 12)) == CHARGE
    assert resolve([base, over], "d", dt(2026, 11, 11, 12)) == HOLD


def test_device_filter_weekend_and_season():
    e = ScheduleEntry("w", frozenset({"e5000"}), time(0), time(23, 59), CHARGE,
                      days=WEEKEND, season_start=(11, 1), season_end=(2, 28))
    assert resolve([e], "e5000", dt(2026, 11, 14, 12)) == CHARGE   # Sat, in winter season
    assert resolve([e], "x1", dt(2026, 11, 14, 12)) is None
    assert resolve([e], "e5000", dt(2026, 11, 9, 12)) is None      # Monday
    assert resolve([e], "e5000", dt(2026, 7, 4, 12)) is None       # summer Saturday


def test_reconcile_decisions():
    want = Desired(Mode.CHARGE, power_w=3000, reserve_soc=20)
    ok = Actual(True, mode=Mode.CHARGE, set_power_w=3000, reserve_soc=20)
    assert decide(want, ok, now=0, last_apply=None)[0] is Decision.OK
    bad = Actual(True, mode=Mode.AUTO, set_power_w=3000, reserve_soc=20)
    assert decide(want, bad, now=0, last_apply=None)[0] is Decision.APPLY
    assert decide(want, bad, now=10, last_apply=0, cooldown_s=120)[0] is Decision.WAIT
    prot = Actual(True, mode=Mode.AUTO, protected=True)
    assert decide(want, prot, now=0, last_apply=None)[0] is Decision.SKIP_PROTECTED
    assert decide(want, Actual(False), now=0, last_apply=None)[0] is Decision.OFFLINE


def test_clamp_limits():
    d = clamp(Desired(Mode.CHARGE, 9000, reserve_soc=5), max_charge_w=4000, max_discharge_w=6000, min_soc=10)
    assert d.power_w == 4000 and d.reserve_soc == 10
    d = clamp(Desired(Mode.DISCHARGE, 9000), max_charge_w=4000, max_discharge_w=6000, min_soc=10)
    assert d.power_w == 6000


def test_condition_entity_and_all_day():
    from core.schedule import ScheduleEntry
    e = ScheduleEntry("tariff", frozenset(), time(0, 0), time(23, 59), CHARGE, all_day=True, condition_entity="binary_sensor.cheap")
    on = lambda ent: ent == "binary_sensor.cheap"
    off = lambda ent: False
    assert resolve([e], "d", dt(2026, 11, 10, 14), on) == CHARGE
    assert resolve([e], "d", dt(2026, 11, 10, 14), off) is None
    # windowed schedule + condition: both must hold
    w = ScheduleEntry("w", frozenset(), time(1, 0), time(2, 0), CHARGE, condition_entity="binary_sensor.cheap")
    assert resolve([w], "d", dt(2026, 11, 10, 3), on) is None
    assert resolve([w], "d", dt(2026, 11, 10, 1, 30), on) == CHARGE
    assert resolve([w], "d", dt(2026, 11, 10, 1, 30), off) is None


def test_materially_different_bypasses_cooldown_only_for_real_changes():
    from core.reconcile import materially_different as md
    a = Desired(Mode.CHARGE, 2000)
    assert md(None, a) and md(a, Desired(Mode.DISCHARGE, 2000)) and md(a, Desired(Mode.HOLD))
    assert not md(a, Desired(Mode.CHARGE, 2050))          # noise: wait out the cooldown
    assert md(a, Desired(Mode.CHARGE, 1000)) and md(a, Desired(Mode.CHARGE, 2500))
    assert not md(Desired(Mode.AUTO), Desired(Mode.AUTO))
    assert md(Desired(Mode.CHARGE, None), Desired(Mode.CHARGE, 500))


def test_a_change_that_brings_a_limit_back_does_not_wait_however_small():
    """(over the import limit, the export limit, all batteries' charging, all batteries' discharging: #1402)"""
    from core.reconcile import relieves
    names = ("import", "export", "charge", "discharge")

    def helps(prev, new):
        return {n for i, n in enumerate(names) if relieves(prev, new, *(i == k for k in range(4)))}
    more, less = Desired(Mode.CHARGE, 2000), Desired(Mode.CHARGE, 1900)
    assert helps(more, less) == {"import", "charge"} and helps(less, more) == {"export"}
    more, less = Desired(Mode.DISCHARGE, 2000), Desired(Mode.DISCHARGE, 1900)
    assert helps(more, less) == {"export", "discharge"} and helps(less, more) == {"import"}
    assert not helps(Desired(Mode.CHARGE, 500), Desired(Mode.CHARGE, 500))
    assert not helps(more, more) and not helps(less, less) and not relieves(more, less, False, False, False, False)
    assert not helps(None, less) and not helps(Desired(Mode.HOLD), Desired(Mode.HOLD))


def test_schedules_and_goals_naming_a_monitor_only_battery_say_it_does_nothing_to_it():
    from core.report import goal_warnings, schedule_warnings
    devs = [{"device_id": "a", "name": "Garage", "min_soc": 10, "supported_modes": ["charge", "hold"]},
            {"device_id": "b", "name": "Shed", "min_soc": 10, "supported_modes": ["charge", "hold"], "control_enabled": False}]
    w = schedule_warnings({"mode": "charge", "device_ids": ["b"], "target_soc": 5}, devs)
    assert w == ["Shed is monitor-only (control is off in its battery settings), so this does nothing to it until you turn control on."]
    assert schedule_warnings({"mode": "charge", "device_ids": []}, devs) == []           # "all batteries": monitor-only ones are expected
    g = goal_warnings({"target_soc": 80, "device_ids": ["b"]}, devs)
    assert len(g) == 1 and "Shed is monitor-only" in g[0]                               # not also "none can charge on command"
    assert goal_warnings({"target_soc": 80, "device_ids": ["a"]}, devs) == []


def test_a_monitor_only_battery_takes_none_of_the_charge_limit_or_a_goals_power():
    from zoneinfo import ZoneInfo
    from datetime import timedelta, timezone
    from core.engine import DevIn, Settings, World, compute
    from core.goals import Goal
    from core.models import Capabilities, DeviceConfig
    from core.rates import RateTable, Slot

    c = Capabilities(capacity_wh=10000, max_charge_w=3000, max_discharge_w=3000, min_soc=10, supported_modes=frozenset(Mode), power_control=True)

    def dev(i: int, ctl: bool, held: bool = False) -> DevIn:
        return DevIn(DeviceConfig(f"b{i}", f"B{i}", "x", c, priority=i), Actual(online=True, soc=40.0, power_w=0.0, mode=Mode.AUTO),
                     release_pending=held, controllable=ctl)
    now = datetime(2026, 12, 1, 2, 0, tzinfo=ZoneInfo("Europe/London"))
    night = [ScheduleEntry("night", frozenset(), time(0, 30), time(5, 30), Desired(Mode.CHARGE, 3000, 100))]
    # the total charge limit: the controlled battery gets it, not the monitor-only one that is never sent anything
    r = compute(World(now=now, devices=[dev(0, False), dev(1, True)], settings=Settings(charge_cap_w=3000), schedules=night, grid_w=500.0))
    assert (r.wants["b1"].mode, r.wants["b1"].power_w) == (Mode.CHARGE, 3000), r.wants
    assert r.wants["b0"].mode is Mode.CHARGE and r.reasons["b0"] == "schedule 'night'"     # what it would do, shown
    # one HomePower was holding is still handed back
    r = compute(World(now=now, devices=[dev(0, False, held=True), dev(1, True)], schedules=night, grid_w=500.0))
    assert r.wants["b0"].mode is Mode.AUTO
    # a goal's power cap is not shared with it
    t0 = now.astimezone(timezone.utc)
    rates = RateTable([Slot(t0 + timedelta(minutes=30 * k), t0 + timedelta(minutes=30 * k + 30), 0.07) for k in range(10)])
    goal = [Goal("am", frozenset(), 90, time(7, 0), max_power_w=3000)]
    r = compute(World(now=now, devices=[dev(0, False), dev(1, True)], goals=goal, rates=rates, grid_w=500.0))
    assert r.wants["b1"].power_w == 3000, r.wants


def test_a_stop_level_that_moves_a_little_can_wait():
    c, d = Mode.CHARGE, Mode.DISCHARGE
    assert other_level(60, 60, c, 60) is None and other_level(None, 60, c) is None and other_level(60, None, c) is None
    assert other_level(60, 61, c) == "to stop at 61% (now 60%)"                 # its charge level is not known: sent
    for told, want in ((60, 62), (62, 60), (61, 60)):                           # wobbling, far from full (#1216)
        assert other_level(told, want, c, 50) is None and other_level(told, want, d, 80) is None
    assert other_level(60, 63, c, 50) and other_level(63, 60, c, 50) and other_level(20, 17, d, 50)      # a real change: at once
    assert other_level(60, 62, c, 59) and other_level(60, 62, c, 58) is None      # it would stop too early: told in time
    assert other_level(62, 60, c, 62) is None                                     # and never too late by more than this little
    assert other_level(22, 20, d, 23) and other_level(22, 20, d, 24) is None and other_level(20, 22, d, 20) is None


def test_power_change_tells_a_lower_power_from_a_higher_one():
    from core.reconcile import power_change as pc
    a, full = Desired(Mode.CHARGE, 2000), Desired(Mode.CHARGE)
    assert [pc(a, Desired(Mode.CHARGE, w)) for w in (1999, 2000, 2001, None)] == [-1, 0, 1, 1]
    assert pc(full, a) == -1 and pc(full, full) == 0 and pc(Desired(Mode.DISCHARGE, 5), Desired(Mode.DISCHARGE, 4)) == -1
    assert not any((pc(None, a), pc(a, Desired(Mode.DISCHARGE, 9)), pc(Desired(Mode.HOLD, 1), Desired(Mode.HOLD, 2))))
