"""Summaries and checks in core/report.py, plus the engine and planner rules that use them."""
from datetime import datetime, time, timedelta, timezone

from hp.core.engine import DevIn, Settings, World, compute
from hp.core.models import Actual, Capabilities, DeviceConfig, Mode
from hp.core.planner import Need, plan_charge
from hp.core.rates import Slot
from hp.core.report import (charge_efficiency, ecoflow_report, goal_warnings, hold_for_dearer, schedule_warnings,
                            startup_summary, window_drift)
from hp.core.serde import schedule_from_dict
from hp.core.traces import CommandTrace

NOW = datetime(2026, 11, 10, 14, 0, tzinfo=timezone.utc)


def test_ecoflow_report_gives_a_plain_verdict():
    ok = [{"ok": True, "reaction_s": 40}] * 6
    r = ecoflow_report(ok, 90, 2800, "works")
    assert (r["sent"], r["worked"], r["avg_reaction_s"]) == (6, 6, 40) and "reliable" in r["advice"]
    assert "overriding" in ecoflow_report(ok, 30, 2800, "works")["advice"]
    assert "not working" in ecoflow_report([{"ok": False, "reaction_s": None}] * 4, None, None, "unreliable")["advice"]
    assert "Not enough" in ecoflow_report(ok[:2], None, None, "works")["advice"]
    assert "Monitor only" in ecoflow_report([], None, None, "unknown", control_on=False)["advice"]       # (#402)
    assert "Control looks reliable" in ecoflow_report(ok, 90, 2800, "works", control_on=False)["advice"]  # (commands from before)


DEVS = [{"device_id": "a", "name": "Anker", "supported_modes": ["auto", "charge", "discharge", "hold"], "min_soc": 10, "power_control": True},
        {"device_id": "e", "name": "Eco", "supported_modes": ["auto", "charge", "hold"], "min_soc": 10, "power_control": False}]


def test_schedule_warnings_name_what_will_not_work():
    w = schedule_warnings({"device_ids": ["e"], "mode": "discharge", "target_soc": 50}, DEVS)
    assert len(w) == 1 and "cannot discharge" in w[0]
    w = schedule_warnings({"device_ids": ["e"], "mode": "charge", "power_w": 1000, "target_soc": 5}, DEVS)
    assert any("own charge rate" in x for x in w) and any("minimum charge" in x for x in w)
    assert schedule_warnings({"device_ids": ["a"], "mode": "charge", "power_w": 1000, "target_soc": 80}, DEVS) == []
    # 0 W: it would only hold (not with a total shared out, nor grid + solar charging, which adds the spare solar)
    for mode in ("charge", "discharge"):
        assert any("0 W" in x for x in schedule_warnings({"device_ids": ["a"], "mode": mode, "power_w": 0}, DEVS)), mode
    assert any("0 W" in x for x in schedule_warnings({"device_ids": ["a"], "mode": "charge", "power_w": 0, "source": "solar"}, DEVS))
    assert schedule_warnings({"device_ids": ["a"], "mode": "charge", "power_w": 0, "source": "both"}, DEVS) == []
    assert schedule_warnings({"device_ids": ["a"], "mode": "charge", "power_w": 0, "total_power_w": 4000}, DEVS) == []
    assert schedule_warnings({"device_ids": ["a"], "mode": "hold", "power_w": 0}, DEVS) == []
    # its own backup reserve above the target (#790)
    kept = [{**DEVS[0], "kept_pct": 20}]
    for tgt, said in ((None, 1), (15, 1), (20, 0), (50, 0)):
        w = schedule_warnings({"device_ids": ["a"], "mode": "discharge", "power_w": 500, "reserve_soc": tgt}, kept)
        assert len(w) == said and all("keeps 20% back itself" in x for x in w), (tgt, w)


def test_goal_warnings():
    assert goal_warnings({"device_ids": ["a"], "target_soc": 80}, DEVS) == []
    assert "minimum charge" in goal_warnings({"device_ids": ["a"], "target_soc": 8}, DEVS)[0]
    assert goal_warnings({"device_ids": ["a"], "target_soc": 8, "auto_target": True}, DEVS) == []
    only_hold = [{"device_id": "h", "name": "H", "supported_modes": ["auto", "hold"], "min_soc": 10}]
    assert "cannot be met" in goal_warnings({"device_ids": ["h"], "target_soc": 80}, only_hold)[0]


def test_a_schedule_or_goal_for_a_battery_that_is_not_here_says_it_does_nothing():
    """#876: it was judged as if it were for every battery."""
    for ids, n in ((["gone"], 1), (["gone", "a"], 0), ([], 0)):
        w = schedule_warnings({"device_ids": ids, "mode": "charge", "power_w": 1000, "target_soc": 80}, DEVS[:1])
        assert len([x for x in w if "does nothing" in x]) == n and len(w) == n, (ids, w)
    w = goal_warnings({"device_ids": ["gone"], "target_soc": 5}, DEVS)
    assert w == ["None of the batteries this is for is in HomePower, so it does nothing."]


def test_window_drift_ignores_small_differences_and_wrap_around_midnight():
    t = lambda h, m=0: time(h, m)  # noqa: E731
    assert window_drift(t(23, 30), t(7, 30), t(23, 0), t(8, 0)) is None
    assert window_drift(t(23, 30), t(7, 30), t(0, 30), t(5, 30)) is not None          # clearly moved
    assert window_drift(t(23, 55), t(7, 0), t(0, 5), t(7, 10)) is None                # 10 minutes apart across midnight
    assert window_drift(None, None, t(1), t(5)) is None


def test_startup_summary():
    assert startup_summary({"a": 0}, []) == "Started. Nothing to restore (a fresh start)."
    s = startup_summary({"learned charge rates": 2, "x": 0}, ["Eco"])
    assert "2 learned charge rates" in s and "Could not reach: Eco" in s
    assert startup_summary({}, ["Eco"], ["X1", "Pro"]).endswith("Could not reach: Eco. X1, Pro did not answer at the start but have since.")


def test_hold_for_dearer_needs_a_clear_gap():
    assert hold_for_dearer(0.15, 0.35)
    assert not hold_for_dearer(0.30, 0.32)          # nearly equal: not worth it
    assert not hold_for_dearer(None, 0.35) and not hold_for_dearer(0.15, None)


def test_charge_efficiency_is_the_square_root_of_the_round_trip_and_bounded():
    assert charge_efficiency(81) == 0.9
    assert charge_efficiency(None) == 0.92 and charge_efficiency(30) == 0.75


def test_more_efficient_battery_gets_the_cheapest_slots_when_the_house_limit_is_tight():
    t0 = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
    slots = [Slot(t0 + timedelta(minutes=30 * i), t0 + timedelta(minutes=30 * (i + 1)), 0.05 if i == 0 else 0.30) for i in range(4)]
    needs = [Need("poor", 20, 5000, 3000, 60, efficiency=0.80), Need("good", 20, 5000, 3000, 60, efficiency=0.95)]
    allocs, _ = plan_charge(t0, t0 + timedelta(hours=2), needs, slots, ceiling_w=3000)
    cheapest = [a.device_id for a in allocs if a.price == 0.05]
    assert cheapest == ["good"]                      # only room for one: the efficient one


def test_a_battery_is_held_for_a_dearer_price_later_but_not_while_solar_charges_it():
    caps = Capabilities(10000, 3000, 3000, 10)
    cfg = DeviceConfig("a", "A", "x", caps, extra={"control_enabled": True})
    on = Settings(import_limit_w=None, hold_for_dearer=True)

    def run(pv, settings=on, now_p=0.15, later=0.40):
        d = DevIn(cfg, Actual(online=True, soc=60, power_w=-300, mode=Mode.AUTO, pv_w=pv))
        return compute(World(now=NOW, devices=[d], settings=settings, price_now=now_p, price_later_max=later))
    r = run(0)
    assert r.wants["a"].mode is Mode.HOLD and "dearer" in r.reasons["a"]
    assert "a" not in run(500).wants                                   # solar is charging it: leave it alone
    assert "a" not in run(0, Settings(import_limit_w=None)).wants        # off by default
    assert "a" not in run(0, later=0.16).wants                           # no clearly dearer price coming


def test_grace_for_a_slow_battery_follows_how_long_it_has_really_taken():
    t = CommandTrace()
    assert t.grace("e", 120) == 1                                        # no evidence yet
    for s in (30, 40, 50):
        t.start("e", "hold", 0, "t", 40, 0)
        t.observe("e", s, 40, 0, "hold")
    assert t.grace("e", 120) == 1
    for s in (300, 310, 330):
        t.start("e", "hold", 0, "t", 40, 0)
        t.observe("e", s, 40, 0, "hold")
    assert t.grace("e", 120) == 3                                        # up to 5.5 min to react: wait three retries
    assert t.grace("e", 0) == 1


def test_a_discharge_down_to_the_minimum_is_not_warned_about():
    a = [{"device_id": "a", "name": "A", "supported_modes": ["auto", "charge", "discharge"], "min_soc": 10}]
    assert schedule_warnings({"device_ids": ["a"], "mode": "discharge", "reserve_soc": 10}, a) == []
    assert schedule_warnings({"device_ids": ["a"], "mode": "discharge", "target_soc": 5}, a) == []       # (a target stops only a charge, #939)
    w = schedule_warnings({"device_ids": ["a"], "mode": "discharge", "reserve_soc": 5}, a)
    assert len(w) == 1 and "stops at 10%" in w[0] and "charge past" not in w[0]


def test_a_charge_with_no_effect_when_nearly_full_is_not_counted_against_the_battery():
    from hp.core.traces import CommandTrace
    t = CommandTrace()
    for i in range(4):                                       # the battery stops at its own 90% limit
        t.cancel("e")                                        # (handed back since: another night)
        t.start("e", "charge", i * 1000.0, "x", 90, 0)
        rec = t.observe("e", i * 1000.0 + 700, 90, 0, "hold")
        assert rec["ok"] is False and rec["inconclusive"] == "nearly full"
    assert t.verdict("e") == "unknown" and t.results.get("e", []) == []
    for i in range(3):                                       # real failures, with room to charge, still count
        t.cancel("e")
        t.start("e", "charge", 9000.0 + i * 1000, "x", 40, 0)
        t.observe("e", 9700.0 + i * 1000, 40, 0, "hold")
    assert t.verdict("e") == "unreliable"


def test_the_note_says_a_schedule_does_nothing_exactly_when_the_engine_leaves_the_battery_alone():
    """#945: every set of modes, mode and source, against what the battery is then told."""
    from itertools import product
    from hp.core.models import Desired
    from hp.core.preview import carries_out
    from hp.core.schedule import ScheduleEntry
    for own, mode, source in product(product((True, False), repeat=3), (Mode.CHARGE, Mode.HOLD, Mode.DISCHARGE), ("grid", "solar", "both")):
        modes = frozenset({Mode.AUTO, *(m for m, on in zip((Mode.CHARGE, Mode.HOLD, Mode.DISCHARGE), own) if on)})
        e = ScheduleEntry("s", frozenset(), time(1), time(2), Desired(mode, 1000), source=source)
        said = schedule_warnings({"mode": mode.value, "power_w": 1000, "source": source}, [{"device_id": "a", "name": "A", "supported_modes": [m.value for m in modes]}])
        assert any("will not do anything" in x for x in said) == (not carries_out(Capabilities(5000, 2000, 2000, 10, modes), None, e)), (modes, mode, source, said)


def test_a_goal_that_does_nothing_to_a_battery_is_said_so():
    """#946: every set of modes, with and without a charging power to set, and each source, against what the engine then tells it."""
    from itertools import product
    from hp.core.goals import Goal
    from hp.core.rates import RateTable
    now = datetime(2026, 12, 23, 1, tzinfo=timezone.utc)
    rates = RateTable(peak=30.0, offpeak=7.0, offpeak_start=time(0), offpeak_end=time(5))
    for own, power, source in product(product((True, False), repeat=3), (True, False), ("grid", "solar", "both")):
        modes = frozenset({Mode.AUTO, *(m for m, on in zip((Mode.CHARGE, Mode.HOLD, Mode.DISCHARGE), own) if on)})
        dev = DevIn(DeviceConfig("a", "A", "x", Capabilities(5000, 2000, 2000, 10, modes, power_control=power)),
                    Actual(online=True, soc=30, power_w=0.0, mode=Mode.AUTO), has_solar=True)
        told = compute(World(now=now, devices=[dev], goals=[Goal("g", frozenset(), 80, time(3), source=source)], grid_w=-1500, rates=rates)).wants
        said = goal_warnings({"target_soc": 80, "source": source}, [{"device_id": "a", "name": "A", "supported_modes": [m.value for m in modes],
                                                                     "power_control": power, "control_enabled": True, "min_soc": 10}])
        assert bool(said) == (not told), (sorted(modes), power, source, told, said)


def test_a_one_off_schedule_whose_date_has_passed():
    """Saved, it never runs: said (#1044). One whose window runs past midnight, or that is under way, still does."""
    from datetime import datetime, timedelta, timezone
    s = {"device_ids": ["a"], "mode": "hold", "start": "17:00", "end": "20:00", "on_date": "2026-12-28"}
    now = datetime(2026, 12, 28, 19, 59, tzinfo=timezone.utc)
    assert schedule_warnings(s, DEVS, now) == [] == schedule_warnings(s, DEVS)
    assert "(28-12-2026) has passed" in schedule_warnings(s, DEVS, now + timedelta(minutes=1))[0]
    night, later = {**s, "start": "23:30", "end": "05:30"}, now + timedelta(hours=9)         # (04:59 the next morning)
    assert schedule_warnings(night, DEVS, later) == [] and schedule_warnings(night, DEVS, later + timedelta(hours=1))
    whole = {**s, "all_day": True}
    assert schedule_warnings(whole, DEVS, now + timedelta(hours=4)) == [] and schedule_warnings(whole, DEVS, now + timedelta(hours=5))
    assert schedule_warnings({**s, "on_date": None}, DEVS, now) == [] == schedule_warnings({**s, "on_date": "someday"}, DEVS, now)


def test_a_goal_names_each_battery_that_cannot_charge():
    """Beside one that can, it was left out without a word (#1045)."""
    can = {"device_id": "a", "name": "A", "supported_modes": ["auto", "charge", "hold"], "control_enabled": True, "power_control": True, "min_soc": 10}
    cannot, watched = {**can, "device_id": "b", "name": "B", "supported_modes": ["auto", "hold"]}, {**can, "device_id": "c", "name": "C", "control_enabled": False}
    goal = {"device_ids": [], "target_soc": 80, "source": "grid"}
    assert goal_warnings(goal, [can, cannot, watched]) == ["B cannot charge on command, so this goal does nothing to it."]
    assert len(goal_warnings(goal, [cannot])) == 1 and goal_warnings({**goal, "device_ids": ["a"]}, [can, cannot]) == []


def test_the_note_on_a_solar_only_schedule_matches_what_the_battery_is_told():
    """#1235: one that cannot follow the spare solar is held (or, without panels, left alone), never charged up to the target."""
    for modes, power, solar, watts in (("ach", False, "auto", 1000), ("ach", False, "auto", None), ("ach", False, "no", None), ("ah", True, "auto", None),
                                       ("ah", True, "no", 1000), ("achd", True, "auto", 1000)):
        own = frozenset(m for m in Mode if m.value[0] in modes)
        said = " ".join(schedule_warnings({"mode": "charge", "source": "solar", "power_w": watts}, [
            {"device_id": "a", "name": "A", "supported_modes": [m.value for m in own], "power_control": power, "solar": solar}]))
        dev = DevIn(DeviceConfig("a", "A", "x", Capabilities(5000, 2000, 2000, 10, own, power)), Actual(online=True, soc=50, power_w=0),
                    has_solar=False if solar == "no" else None)
        entry = schedule_from_dict({"id": "s", "start": "13:00", "end": "15:00", "mode": "charge", "source": "solar", "power_w": watts})
        want = compute(World(now=NOW, devices=[dev], settings=Settings(), schedules=[entry], grid_w=-1500.0 if "c" in modes and power else 300.0)).wants.get("a")
        assert ("holds it" in said) == (want is not None and want.mode is Mode.HOLD), (modes, solar, said, want)
        assert ("will not do anything" in said) == (want is None), (modes, solar, said, want)
        assert "stops at the target" not in said


def test_the_reserve_a_battery_keeps_itself_is_named_before_a_lower_minimum():
    """#1235: "stops at 10%" was said of one that keeps 20% back by itself."""
    row = {"device_ids": ["a"], "mode": "discharge", "power_w": 500, "reserve_soc": 5}
    assert ["keeps 20% back itself" in x for x in schedule_warnings(row, [{**DEVS[0], "kept_pct": 20}])] == [True]
    assert ["stops at 10% instead" in x for x in schedule_warnings(row, DEVS[:1])] == [True]
