"""A battery overdue a full charge charged to 100 % by itself, emptied first where asked (#1250)."""
import json
from dataclasses import replace
from datetime import datetime, time, timedelta, timezone

import pytest

from core.calibrate import CHARGE, EMPTY, EMPTY_MAX_S, FILL_MAX_S, STALL_CHARGE_S, STALL_EMPTY_S, Calibration
from core.engine import EMPTY_REASON, FILL_REASON, REFILL_REASON, Settings, compute
from core.events import GOAL_ID
from core.goals import Goal
from core.models import Desired, Mode
from core.rates import RateTable

from test_engine import dev, sched, world

DAY = "2026-12-31"
A, AB = {"a"}, {"a", "b"}
FLAT = RateTable(peak=0.30, offpeak=0.10, offpeak_start=time(23, 30), offpeak_end=time(5, 30))
NIGHT = datetime(2026, 11, 11, 0, 30, tzinfo=timezone.utc)
EVENING = datetime(2026, 11, 10, 19, 0, tzinfo=timezone.utc)


# ------------------------------------------------------------------ whose turn it is
def test_one_battery_at_a_time_and_back_to_normal_when_full():
    c = Calibration()
    assert c.step(0, DAY, [], AB, set(), 50, None) is None
    assert c.step(60, DAY, ["b", "a"], AB, set(), None, None) == ("b", "charging", None) and c.phase == CHARGE
    assert c.step(120, DAY, ["b", "a"], AB, set(), 60, "charge") is None and c.did == "b"
    assert c.step(180, DAY, ["b", "a"], A, set(), None, None) == ("a", "charging", None)      # it can no longer be charged: the next one
    assert c.step(240, DAY, ["a"], set(), set(), None, None) is None and c.did == "a"             # none can for now: it keeps its turn
    assert c.step(300, DAY, [], AB, set(), 100, "charge") == ("a", "full", 100) and c.did is None


def test_emptied_first_and_then_charged():
    c = Calibration()
    assert c.step(0, DAY, ["a"], A, A, 60, None) == ("a", "emptying", None) and c.phase == EMPTY
    assert c.step(60, DAY, ["a"], A, A, 30, "discharge") is None
    assert c.step(120, DAY, ["a"], A, A, 1, "discharge") == ("a", "empty", 1) and c.phase == CHARGE and c.emptied
    kept = Calibration(c.dump())                                      # over a restart
    assert (kept.did, kept.phase, kept.emptied) == ("a", CHARGE, True)
    # the choice taken back half way: charged as it is
    c = Calibration({"did": "a", "phase": EMPTY, "age": 0})
    assert c.step(60, DAY, ["a"], A, set(), 40, "discharge") == ("a", "charging", 40) and not c.emptied


def run(c, soc, told, hours, empty=()):
    """The same reading once a minute for so long: what came of it, and after how many hours."""
    for i in range(int(hours * 60) + 1):
        if out := c.step(1000.0 + 60 * i, DAY, ["a"], A, set(empty), soc, told):
            return out, i / 60
    return None, None


def test_emptying_ends_when_it_gives_no_more_or_after_two_days():
    start = {"did": "a", "phase": EMPTY, "age": 0}
    out, h = run(c := Calibration(start), 10, "discharge", 50, A)
    assert out == ("a", "empty", 10) and h == pytest.approx(STALL_EMPTY_S / 3600, abs=0.1) and c.emptied
    out, h = run(c := Calibration(start), 60, None, 50, A)          # never told to (a backup mode, a hold): not taken for empty
    assert out == ("a", "not_empty", 60) and h == EMPTY_MAX_S / 3600 and not c.emptied
    assert run(Calibration(start), None, "discharge", 47, A) == (None, None)      # its level not read: not known to be stuck


def test_one_that_takes_no_more_is_said_once_and_left_for_a_week():
    out, h = run(c := Calibration({"did": "a", "phase": CHARGE}), 90, "charge", 5)
    assert out == ("a", "stopped", 90) and h == pytest.approx(STALL_CHARGE_S / 3600, abs=0.1)
    assert c.did is None and c.waiting("a", DAY) and Calibration(c.dump()).stopped == {"a": (DAY, 90.0, "stopped")}
    assert c.step(9e5, "2027-01-06", ["a"], A, set(), 80, None) is None
    assert c.step(9e5, "2027-01-07", ["a"], A, set(), 80, None) == ("a", "charging", None)
    c.step(9e5, "2027-01-07", [], A, set(), 100, None)               # full since: tried at once the next time
    assert c.stopped == {}
    # #1254: due at midday at 60 %, down to 14 % by the evening, then charged through the night: judged from 14, not from 60
    c = Calibration({"did": "a", "phase": CHARGE})
    levels = [(60 - i / 10, None) for i in range(460)] + [(14 + i / 15, "charge") for i in range(1290)]
    assert all(c.step(60.0 * i, DAY, ["a"], A, set(), int(x), told) is None for i, (x, told) in enumerate(levels))
    # #1258: four cheap hours, the first two and a half spent on getting to 90: found in the rest of one night
    c = Calibration({"did": "a", "phase": CHARGE})
    night = [(20 + i * 70 / 150, None) for i in range(150)] + [(90, "charge")] * 90
    assert [o[:2] for i, (x, told) in enumerate(night) if (o := c.step(60.0 * i, DAY, ["a"], A, set(), int(x), told))][0] == ("a", "stopped")
    # a level that rises starts the count again, and time apart (a restart) is not counted
    c = Calibration({"did": "a", "phase": CHARGE})
    assert all(c.step(3600.0 * i, DAY, ["a"], A, set(), 50, "charge") is None for i in range(20))
    assert run(Calibration({"did": "a", "phase": CHARGE}), 90, None, 5) == (None, None)


def test_down_at_the_reserve_in_its_own_settings_is_empty():
    c = Calibration({"did": "a", "phase": EMPTY, "age": 0})
    assert c.step(60, DAY, ["a"], A, A, 21, "discharge", 20) is None
    assert c.step(120, DAY, ["a"], A, A, 20, "discharge", 20) == ("a", "empty", 20) and c.emptied


def test_one_that_cannot_be_filled_in_its_hours_does_not_keep_the_others_waiting():
    """#1255: charged four hours a night and used up again by day, it kept its turn for good."""
    c, out = Calibration({"did": "a", "phase": CHARGE}), None
    for i in range(80 * 60):
        soc = 20 + (50 if i < 2 * 1440 else 40) * abs((i / 1440) % 1 - .5) * 2      # (the best night was not the last)
        if out := c.step(60.0 * i, DAY, ["a", "b"], AB, set(), int(soc), "charge" if (i / 1440) % 1 > .5 else None):
            break
    assert out == ("a", "short", 70) and i / 60 == pytest.approx(FILL_MAX_S / 3600, abs=0.1)
    kept = Calibration(json.loads(json.dumps(c.dump())))
    assert kept.stopped == {"a": (DAY, 70.0, "short")} and kept.waiting("a", DAY)
    # #1263: a restart on the last day does not forget how far it got
    c = Calibration({"did": "a", "phase": CHARGE, "age": FILL_MAX_S - 120})
    c.step(0.0, DAY, ["a"], AB, set(), 85, None)
    c = Calibration(json.loads(json.dumps(c.dump())))
    got = [o for i in range(5) if (o := c.step(60.0 * i, DAY, ["a"], AB, set(), 40, None))]
    assert got == [("a", "short", 85)]
    assert c.step(9e5, DAY, ["a", "b"], AB, set(), 50, None) == ("b", "charging", None)


def test_one_that_ran_out_of_time_is_not_emptied_first_the_next_time():
    """#1331: emptied again each week, its charging hours never filled it."""
    for why, first in (("short", "charging"), ("stopped", "emptying")):      # (stopped: at a limit, which emptying does not change)
        c = Calibration({"stopped": {"a": ["2026-12-20", 92, why][:3 if why == "short" else 2]}})
        assert c.step(0, DAY, ["a"], A, A, None, None) == ("a", first, None), why


def test_a_clock_put_right():
    c = Calibration({"did": "a", "phase": EMPTY, "age": 3600})
    assert c.step(9e9, DAY, ["a"], A, A, 60, None) is None and c.step(1000.0, DAY, ["a"], A, A, 60, None) is None and c.age == 3600
    assert not Calibration({"stopped": {"a": ["2030-01-01", 90]}}).waiting("a", DAY)


def test_forgotten_and_damaged():
    c = Calibration({"did": "a", "phase": CHARGE, "stopped": {"b": [DAY, 90], "x": 1, "y": ["junk", 1]}})
    assert c.stopped == {"b": (DAY, 90.0, "stopped")}
    c.forget("b")
    assert c.did == "a" and c.stopped == {}
    c.forget("a")
    assert c.did is None
    for bad in (None, [], {"did": 3, "phase": CHARGE}, {"did": "a", "phase": "x", "stopped": 4}):
        assert Calibration(bad).did is None


# ------------------------------------------------------------------ what the engine makes of it
def goal(**kw):
    return Goal(**{"id": "g", "device_ids": frozenset(), "target_soc": 90, "by": time(5, 30), **kw})


def test_a_goal_goes_to_100_for_the_one_whose_turn_it_is():
    devs = [dev("a", soc=89), dev("b", soc=50)]
    kw = dict(now=NIGHT, rates=FLAT, goals=[goal()], solar_ceiling={"a": 70})
    assert compute(world(devs, **kw)).wants["a"].mode is Mode.HOLD
    res = compute(world(devs, fill="a", **kw))
    assert res.wants["a"].mode is Mode.CHARGE and res.wants["a"].target_soc == 100 and res.wants["b"].target_soc == 90
    # away, with the batteries kept at rest: not now
    rest = compute(world(devs, fill="a", away=True, settings=Settings(away_rest_pct=60), **kw))
    assert rest.wants["a"].mode is Mode.HOLD
    # no time to get there: said of the level the user set
    late = compute(world([dev("a", soc=20)], fill="a", now=NIGHT + timedelta(hours=4), rates=FLAT, goals=[goal()]))
    assert any("cannot fully reach 90%" in n for n in late.notes), late.notes


def test_the_extra_charge_is_not_bought_at_the_day_rate():
    """#1256: with more to charge than the cheap hours hold, the rest was bought by day, a point at a time, and used up again."""
    slow = dev("a", soc=60, cap=20000, mc=800)                         # 4 % an hour: 6 cheap hours make 22 points
    kw = dict(now=datetime(2026, 11, 10, 13, 0, tzinfo=timezone.utc), rates=FLAT, fill="a", grid_w=400.0)
    for g in (goal(target_soc=80), goal(id="full charge", target_soc=100, device_ids=frozenset({"a"}))):
        res = compute(world([slow], goals=[g], **kw))
        assert res.allocs and all(x.price == 0.10 for x in res.allocs) and res.wants.get("a", Desired(Mode.HOLD)).mode is not Mode.CHARGE, (g, res.allocs)
        assert not any("room for the solar" in n for n in res.notes)
    # #1262: nor when the goal's time is after the cheap hours, with only the day rate left before it
    late = {**kw, "now": datetime(2026, 11, 10, 6, 0, tzinfo=timezone.utc)}
    assert not compute(world([slow], goals=[goal(target_soc=50, by=time(8))], **late)).allocs
    # the user's own level is still reached, at any price
    assert any(x.price == 0.30 for x in compute(world([slow], goals=[goal(target_soc=95)], **kw)).allocs)
    # one price all day: nothing to wait for
    one = RateTable(peak=0.2, offpeak=0.2, offpeak_start=time(23, 30), offpeak_end=time(5, 30))
    assert compute(world([dev("a", soc=95)], goals=[goal()], **{**kw, "rates": one})).allocs


def test_a_solar_goal_fills_it_too():
    kw = dict(now=datetime(2026, 6, 10, 12, tzinfo=timezone.utc), goals=[goal(source="solar", by=time(18))], grid_w=-1500.0)
    assert "a" not in compute(world([dev("a", soc=90)], **kw)).wants
    assert compute(world([dev("a", soc=90)], fill="a", **kw)).wants["a"].target_soc == 100


def test_a_schedule_goes_to_100():
    s = replace(sched(), desired=Desired(Mode.CHARGE, 2000, target_soc=90))
    assert compute(world([dev("a", soc=90)], schedules=[s])).wants["a"].mode is Mode.HOLD
    res = compute(world([dev("a", soc=90)], schedules=[s], fill="a"))
    assert res.wants["a"].mode is Mode.CHARGE and res.wants["a"].target_soc == 100 and FILL_REASON in res.reasons["a"]


def empties(soc=40.0, d=None, **kw):
    kw = {"now": EVENING, "rates": FLAT, "grid_w": 600.0, "goals": [goal()], "empty": "a", **kw}
    res = compute(world([d or dev("a", soc=soc)], **kw))
    return res.wants.get("a"), res.reasons.get("a", "")


def test_emptied_into_the_house_below_its_minimum_and_never_exported():
    want, why = empties(soc=5)
    assert want.mode is Mode.DISCHARGE and 0 < want.power_w <= 700 and want.reserve_soc == 0 and why == EMPTY_REASON
    assert empties(soc=0)[0].mode is Mode.HOLD
    assert empties(grid_w=-900.0)[0].mode is Mode.HOLD              # solar to spare: neither exported nor taken in
    assert empties(cheap_now=True, now=NIGHT)[0].mode is Mode.HOLD   # cheap hours: the house runs from the grid
    s = replace(sched(start=time(18), end=time(23)), desired=Desired(Mode.CHARGE, 2000))
    assert empties(schedules=[s])[1] == EMPTY_REASON                   # over its normal schedule


@pytest.mark.parametrize("kw", [
    {"backup_active": True}, {"backup_active": True, "soc": 90}, {"grid_event": True}, {"load_blocks": {"discharge"}}, {"reserve_floor_pct": 50}, {"grid_w": None}, {"grid_fresh": False},
    {"price_now": -0.01, "settings": Settings(paid_import=True)}, {"away": True, "settings": Settings(away_rest_pct=60)},
    {"goals": [goal(id=GOAL_ID)]}, {"overrides": {"a": Desired(Mode.CHARGE, 500)}},
    {"d": dev("a", soc=40, modes={Mode.CHARGE, Mode.HOLD, Mode.AUTO})}, {"d": dev("a", online=False)},
])
def test_what_comes_before_emptying(kw):
    assert empties(**kw)[1] != EMPTY_REASON


def test_beside_other_batteries_it_covers_the_house_alone():
    """#1251: two that follow the meter each covered the whole house, half of it going out; and beside one on its own control,
    which leaves nothing at the meter to see, it never emptied."""
    def pair(b, **kw):
        a = kw.pop("a", None) or dev("a", soc=60, mode=Mode.HOLD)
        return compute(world([a, b], **{"now": EVENING, "rates": FLAT, "grid_w": 0.0, "empty": "a", **kw}))
    own = pair(dev("b", soc=60, power=-600.0))
    assert own.wants["a"].mode is Mode.DISCHARGE and own.wants["a"].power_w == 600 and "b" not in own.wants
    told = replace(dev("b", soc=60, power=-600.0, mode=Mode.DISCHARGE), commanded=Mode.DISCHARGE)       # by a schedule: its own to give
    assert pair(told).wants["a"].mode is Mode.HOLD
    zero = Settings(zero_import_device="b")
    res = pair(replace(told, actual=replace(told.actual, set_power_w=600)), settings=zero)
    assert res.wants["a"].power_w == 600 and res.wants["b"].mode is Mode.HOLD and "emptied" in res.reasons["b"]
    # more than the one can give: the other gives the rest; and in cheap hours, with the one held, it is as ever
    both = pair(dev("b", soc=60), a=dev("a", soc=60, power=-1000.0, md=1000, mode=Mode.DISCHARGE, set_w=1000), grid_w=800.0, settings=zero)
    assert both.wants["a"].power_w == 1000 and both.wants["b"].mode is Mode.DISCHARGE and both.wants["b"].power_w == 800
    assert pair(dev("b", soc=60), grid_w=800.0, settings=zero, cheap_now=True).wants["b"].mode is Mode.DISCHARGE
    # sun to spare still goes into the other one
    assert pair(dev("b", soc=60), grid_w=-900.0, settings=zero).wants["b"].mode is Mode.CHARGE
    # a monitor-only one is told nothing, so the other still follows the meter
    assert pair(dev("b", soc=60), a=replace(dev("a", soc=60), controllable=False), grid_w=800.0, settings=zero).wants["b"].mode is Mode.DISCHARGE
    # told something else by hand: neither emptied, nor counted on
    hand = pair(dev("b", soc=60), grid_w=800.0, settings=zero, overrides={"a": Desired(Mode.HOLD)})
    assert hand.wants["b"].mode is Mode.DISCHARGE


def test_not_left_flat_once_emptied():
    kw = dict(now=EVENING, rates=FLAT, grid_w=300.0, fill="a", refill=True)
    res = compute(world([dev("a", soc=1)], **kw))
    assert res.wants["a"].mode is Mode.CHARGE and res.wants["a"].target_soc == 10 and res.reasons["a"].startswith(REFILL_REASON)
    assert compute(world([dev("a", soc=1, min_soc=0)], **kw)).wants["a"].target_soc == 5
    assert "a" not in compute(world([dev("a", soc=9)], **kw)).wants      # near enough: not started for a point
    assert "a" not in compute(world([dev("a", soc=1)], **{**kw, "refill": False})).wants
    assert "a" not in compute(world([dev("a", soc=1)], load_blocks={"charge"}, **kw)).wants
    night = compute(world([dev("a", soc=1)], goals=[goal()], **{**kw, "now": NIGHT}))
    assert night.wants["a"].target_soc == 100                          # its goal charges it: straight on to full


def test_the_other_batteries_go_on_as_they_are():
    devs = [dev("a", soc=40), dev("b", soc=40)]
    plain = compute(world(devs, now=NIGHT, rates=FLAT, goals=[goal()], grid_w=500.0))
    res = compute(world(devs, now=NIGHT, rates=FLAT, goals=[goal()], grid_w=500.0, empty="a"))
    assert res.wants["b"] == plain.wants["b"] and res.reasons["a"] == EMPTY_REASON
    assert {x.device_id for x in plain.allocs} == {"a", "b"} and {x.device_id for x in res.allocs} == {"b"}     # not in the plan either
