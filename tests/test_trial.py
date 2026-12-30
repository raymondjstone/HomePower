"""Guided first control with a trial period (core/trial.py)."""
from datetime import datetime, timedelta, timezone

from core import trial as tr
from core.models import Actual, Capabilities, Mode

T0 = datetime(2026, 12, 3, 10, tzinfo=timezone.utc)
ALL = frozenset({Mode.AUTO, Mode.CHARGE, Mode.DISCHARGE, Mode.HOLD})
CAPS = Capabilities(capacity_wh=10000, max_charge_w=3000, max_discharge_w=3000, min_soc=10, supported_modes=ALL)


def run(t, caps, minutes, power, online=True, start=None, pct=None):
    """Feed one reading a minute for `minutes` minutes; returns the events seen."""
    start = start or datetime.fromisoformat(t.stage_started)
    evs = []
    for m in range(1, minutes + 1):
        act = Actual(online=online, soc=50, power_w=power) if online is not None else None
        ev = tr.observe(t, start + timedelta(minutes=m), act, caps, pct)
        if ev:
            evs.append(ev)
    return evs


def test_start_picks_the_steps():
    t = tr.start("a", 7, T0, CAPS, 50)
    assert (t.stage, t.mode, t.power_w) == ("hold", "charge", 500) and tr.desired(t).mode is Mode.HOLD
    full = tr.start("a", 7, T0, CAPS, 95)
    assert full.mode == "discharge"
    empty_full = tr.start("a", 7, T0, Capabilities(capacity_wh=1, max_charge_w=100, max_discharge_w=100, min_soc=90,
                                                   supported_modes=ALL), 95)
    assert empty_full.mode == "" and empty_full.power_w == 0
    no_hold = tr.start("a", 1, T0, Capabilities(capacity_wh=1, max_charge_w=200, max_discharge_w=0,
                                                supported_modes=frozenset({Mode.AUTO, Mode.CHARGE})), None)
    assert no_hold.stage == "charge" and no_hold.power_w == 200
    nothing = tr.start("a", 1, T0, Capabilities(capacity_wh=1, max_charge_w=0, max_discharge_w=0,
                                                supported_modes=frozenset({Mode.AUTO, Mode.CHARGE})), 50)
    assert nothing.stage == "watch" and tr.desired(nothing) is None


def test_a_trial_that_passes():
    t = tr.start("a", 1, T0, CAPS, 50)
    assert run(t, CAPS, 60, 0.0) == ["next"] and t.stage == "charge"
    assert tr.desired(t).mode is Mode.CHARGE and tr.desired(t).power_w == 500
    assert run(t, CAPS, 60, 480.0) == ["next"] and t.stage == "watch" and tr.desired(t) is None
    assert run(t, CAPS, 60 * 24, 0.0, pct=90) == ["passed"] and t.stage == "passed" and not t.active
    assert [s["ok"] for s in t.steps] == [True, True, True] and "plan followed 90%" in t.steps[-1]["detail"]
    assert tr.observe(t, T0 + timedelta(days=3), None, CAPS) is None          # over: nothing more happens
    v = tr.view(t, T0 + timedelta(days=3))
    assert v["stage"] == "passed" and v["progress"] == 1.0 and v["ends"] is None


def test_a_step_not_followed_fails():
    t = tr.start("a", 7, T0, CAPS, 50)
    assert run(t, CAPS, 60, -800.0) == ["failed"] and t.stage == "failed" and "kept discharging" in t.reason
    t = tr.start("a", 7, T0, CAPS, 50)
    run(t, CAPS, 60, 0.0)
    assert run(t, CAPS, 60, 10.0) == ["failed"] and "did not charge" in t.reason
    t = tr.start("a", 7, T0, CAPS, 95)
    run(t, CAPS, 60, 0.0)
    assert run(t, CAPS, 60, -490.0) == ["next"]                                # the discharge step, followed
    t = tr.start("a", 7, T0, CAPS, 50)
    assert run(t, CAPS, 60, 0.0, online=False) == ["failed"] and "could not be read" in t.reason
    t = tr.start("a", 7, T0, CAPS, 50)
    assert run(t, CAPS, 60, 0.0, online=None) == ["failed"]                     # no reading at all


def test_a_battery_that_picks_its_own_rate_and_one_with_no_charge_step():
    cloud = Capabilities(capacity_wh=5000, max_charge_w=1200, max_discharge_w=800, supported_modes=ALL, power_control=False)
    t = tr.start("a", 7, T0, cloud, 50)
    run(t, cloud, 60, 0.0)
    assert run(t, cloud, 60, 60.0) == ["next"]                                  # it charges at its own rate: that is enough
    t = tr.start("a", 7, T0, CAPS, 95)
    t.mode = ""                                                                  # nothing safe to try after Hold
    assert run(t, CAPS, 60, 0.0) == ["next"] and t.stage == "watch"


def test_the_watch_ends_a_trial_that_stops_following_the_plan():
    t = tr.start("a", 7, T0, CAPS, 50)
    t.stage = "watch"
    assert run(t, CAPS, 60 * 5, 0.0, pct=10) == []                              # too early to judge
    assert run(t, CAPS, 60 * 2, 0.0, start=T0 + timedelta(hours=5), pct=40) == ["failed"]
    assert "only 40%" in t.reason
    t = tr.start("a", 1, T0, CAPS, 50)
    t.stage = "watch"
    assert run(t, CAPS, 60 * 24, 0.0) == ["passed"] and t.steps[-1]["detail"] == "1 day"


def test_stop_view_and_load():
    t = tr.start("a", 7, T0, CAPS, 50)
    run(t, CAPS, 30, 0.0)
    v = tr.view(t, T0 + timedelta(minutes=30))
    assert v["stage"] == "hold" and v["progress"] == 0.5 and v["followed_pct"] == 100
    tr.stop(t, T0 + timedelta(minutes=31), "ended early, handed back")
    assert t.stage == "stopped" and not t.active
    back = tr.load({"a": t.dump(), "b": {**t.dump(), "device_id": "x"}, "c": {"junk": 1}, "d": {**t.dump(), "device_id": "d", "started": "x"},
                    "e": {**t.dump(), "device_id": "e", "stage": "odd"}, "f": {**t.dump(), "device_id": "f", "stage_started": "2026-01-01T00:00:00"},
                    "g": {**t.dump(), "device_id": "g", "n": "3"}, "h": {**t.dump(), "device_id": "h", "days": 10**9},
                    "i": {**t.dump(), "device_id": "i", "mode": "up"}, "j": {**t.dump(), "device_id": "j", "steps": ["x"]},
                    "k": {**t.dump(), "device_id": "k", "ok": True}})
    assert set(back) == {"a"} and back["a"] == t
    assert tr.load(None) == {} and tr.load([1]) == {}


def test_a_paused_step_starts_again():
    t = tr.start("a", 7, T0, CAPS, 50)
    run(t, CAPS, 30, -900.0)                                                       # half an hour not followed...
    assert tr.hold_step(t, T0 + timedelta(hours=3)) and t.n == 0 and t.stage_started == (T0 + timedelta(hours=3)).isoformat()
    assert run(t, CAPS, 60, 0.0) == ["next"]                                       # ...then a whole hour that is
    t.stage = "watch"
    assert not tr.hold_step(t, T0)


def test_a_step_with_too_few_readings_starts_again():
    t = tr.start("a", 7, T0, CAPS, 50)
    act = Actual(online=True, soc=50, power_w=0.0)
    tr.observe(t, T0 + timedelta(minutes=10), act, CAPS)
    assert tr.observe(t, T0 + timedelta(hours=2), act, CAPS) is None              # Home Assistant was down: not judged
    assert t.stage == "hold" and t.n == 0 and t.stage_started == (T0 + timedelta(hours=2)).isoformat()


def test_judged_against_what_was_sent():
    t = tr.start("a", 7, T0, CAPS, 50)
    t.stage = "charge"
    act = Actual(online=True, soc=50, power_w=240.0)
    for m in range(1, 61):
        tr.observe(t, T0 + timedelta(minutes=m), act, CAPS, sent_w=250)          # a cold battery, sent half the power
    assert t.stage == "watch"
    t = tr.start("a", 7, T0, CAPS, 95)
    t.stage = "charge"
    for m in range(1, 61):
        tr.observe(t, T0 + timedelta(minutes=m), Actual(online=True, soc=95, power_w=-130.0), CAPS, sent_w=250)
    assert t.stage == "watch"                                                      # discharging at about what was sent


def test_readings_the_step_cannot_be_judged_on():
    t = tr.start("a", 7, T0, CAPS, 85)
    t.stage = "charge"
    for m in range(1, 31):
        tr.observe(t, T0 + timedelta(minutes=m), Actual(online=True, soc=70, power_w=480.0), CAPS)
    for m in range(31, 61):
        tr.observe(t, T0 + timedelta(minutes=m), Actual(online=True, soc=99, power_w=0.0), CAPS)   # full: stopped by itself
    assert t.stage == "watch"
    t = tr.start("a", 7, T0, CAPS, 95)
    t.stage = "charge"
    for m in range(1, 61):
        tr.observe(t, T0 + timedelta(minutes=m), Actual(online=True, soc=11, power_w=0.0), CAPS)   # at its lowest: not judged
    # nothing to judge, and discharging again would only be left unjudged again: it turns round and charges (#326)
    assert t.stage == "charge" and t.n == 0 and t.mode == "charge" and t.power_w == 500 and tr.desired(t).mode is Mode.CHARGE
    t = tr.start("a", 7, T0, CAPS, 85)
    t.stage = "charge"
    for m in range(1, 61):
        tr.observe(t, T0 + timedelta(minutes=m), Actual(online=True, soc=99, power_w=0.0), CAPS)   # filled up in the Hold step
    assert t.stage == "charge" and t.mode == "discharge"                            # full: it discharges instead
    no_dis = Capabilities(capacity_wh=10000, max_charge_w=3000, max_discharge_w=0, min_soc=10,
                          supported_modes=frozenset({Mode.AUTO, Mode.HOLD, Mode.CHARGE}))       # it cannot be told to discharge
    t = tr.start("a", 7, T0, no_dis, 85)
    t.stage = "charge"
    ev = None
    for m in range(1, 61):
        ev = tr.observe(t, T0 + timedelta(minutes=m), Actual(online=True, soc=99, power_w=0.0), no_dis) or ev
    assert ev == "next" and t.stage == "watch" and t.steps[-1]["ok"] and "not judged" in t.steps[-1]["detail"]   # skipped
    t = tr.start("a", 7, T0, CAPS, 50)
    t.stage = "charge"
    for m in range(1, 61):
        tr.observe(t, T0 + timedelta(minutes=m), Actual(online=True, soc=50, power_w=0.0), CAPS, sent_w=0)   # held: too cold
    assert t.stage == "charge" and t.n == 0
    started = datetime.fromisoformat(t.stage_started)
    tr.observe(t, started + timedelta(minutes=20), Actual(online=True, soc=None, power_w=480.0), CAPS)
    assert t.n == 1                                                               # no charge level: judged on its power


def test_a_reading_without_a_power_figure_is_not_judged():
    # online, but this reading has no power figure: left out, never taken as 0 W (which fails a charge step, #546)
    t = tr.start("a", 7, T0, CAPS, 50)
    t.stage = "charge"
    for m in range(1, 31):
        tr.observe(t, T0 + timedelta(minutes=m), Actual(online=True, soc=50, power_w=480.0), CAPS)
    for m in range(31, 61):
        tr.observe(t, T0 + timedelta(minutes=m), Actual(online=True, soc=50, power_w=None), CAPS)
    assert t.stage == "watch" and t.steps[-1]["ok"], t.steps
    t = tr.start("a", 7, T0, CAPS, 50)
    t.stage = "charge"
    ev = None
    for m in range(1, 61):
        ev = tr.observe(t, T0 + timedelta(minutes=m), Actual(online=True, soc=50, power_w=None), CAPS) or ev
    assert ev is None and t.stage == "charge" and t.n == 0                         # nothing to judge: the step starts again


def test_time_nobody_watched_does_not_count_in_the_watch():
    """#842: Home Assistant off (or paused, or the battery offline) for most of the trial: it lasts that much longer."""
    now = datetime(2026, 6, 10, 9, tzinfo=timezone.utc)
    t = tr.Trial("b", 2, "watch", now.isoformat(), now.isoformat())
    caps, on = CAPS, Actual(online=True, soc=50, power_w=0.0)

    def watch(start, hours, act=on):
        for m in range(0, int(hours * 60) + 1, 5):
            if (ev := tr.observe(t, start + timedelta(minutes=m), act, caps)):
                return ev, start + timedelta(minutes=m)
        return None, start + timedelta(hours=hours)

    ev, at = watch(now, 3)
    t = tr.load({"b": t.dump()})["b"]                       # (kept over the restart)
    ev, at = watch(at + timedelta(hours=60), 20)
    assert ev is None
    ev, at = watch(at, 10, Actual(online=False))            # offline: not watched either
    assert ev is None
    ev, at = watch(at, 48)
    assert ev == "passed" and timedelta(hours=48) <= at - now - timedelta(hours=70) <= timedelta(hours=48.5)
    assert tr.load({"b": {**t.dump(), "seen": "2026-06-10T09:00:00"}}) == {}      # (a time with no zone: damaged)


def _tried(power, sent_w=None, hours=3, stage="charge"):
    t = tr.start("a", 7, T0, CAPS, 50)
    t.stage, evs = stage, []
    for m in range(1, 60 * hours + 1):
        ev = tr.observe(t, T0 + timedelta(minutes=m), Actual(online=True, soc=50, power_w=power), CAPS, sent_w=sent_w)
        evs += [(m, ev)] if ev else []
    return t, evs


def test_a_step_that_can_never_be_judged_ends():
    """#937: a battery with no power reading was kept on Hold for good, one too cold to charge until it was warm."""
    t, evs = _tried(None, stage="hold")
    assert evs == [(180, "failed")] and t.stage == "failed" and "no power reading" in t.reason
    t, evs = _tried(0.0, sent_w=0)
    assert evs == [(180, "next")] and t.stage == "watch" and t.steps[-1]["ok"] and "too cold" in t.steps[-1]["detail"]
    assert (t.skipped, t.tries) == (0, 0)
    assert _tried(None, hours=2)[0].stage == "charge"                             # tried three times first
    t = tr.start("a", 7, T0, CAPS, 50)                                            # not running (no readings): never counted
    for h in range(1, 9):
        assert tr.observe(t, T0 + timedelta(hours=2 * h), Actual(online=True, soc=50, power_w=0.0), CAPS) is None
    assert t.stage == "hold" and t.tries == 0
    # a pause starts the step's count afresh, and damaged counts drop a saved trial
    t = tr.start("a", 7, T0, CAPS, 50)
    for m in range(1, 60):
        tr.observe(t, T0 + timedelta(minutes=m), Actual(online=True, soc=50, power_w=None), CAPS)
    assert t.skipped >= 50 and tr.hold_step(t, T0 + timedelta(minutes=59)) and t.skipped == 0
    good = t.dump()
    assert tr.load({"a": good})["a"] == t
    assert tr.load({"a": {**good, "tries": "x"}}) == {} and tr.load({"a": {**good, "skipped": -1}}) == {}


def test_a_battery_at_its_own_charge_limit_is_full():
    """80 % set in its app (#1054): nothing to judge a charge on, so it is tested with a discharge; held there by HomePower or not."""
    def at(soc, power=0.0, low=10):
        return Actual(online=True, soc=soc, power_w=power, limits=(80, low, None, False))
    assert tr.own_range(at(50)) == (10.0, 80.0) and tr.own_range(Actual(online=True)) == (0.0, 100.0) == tr.own_range(Actual(online=True, limits=(None, None, None, False)))
    assert tr.start("a", 7, T0, CAPS, 75, tr.own_range(at(75))).mode == "discharge"
    assert tr.start("a", 7, T0, CAPS, 60, tr.own_range(at(60))).mode == "charge"
    assert tr.start("a", 7, T0, CAPS, 75, (70.0, 80.0)).mode == "", "neither way to go"
    for sent in (500, 0):
        t = tr.start("a", 7, T0, CAPS, 60)
        t.stage = "charge"
        for m in range(1, 61):
            tr.observe(t, T0 + timedelta(minutes=m), at(80), CAPS, sent_w=sent)
        assert t.mode == "discharge" and t.stage != "failed", sent
    # down at its own discharge limit it turns round to charge
    t = tr.start("a", 7, T0, CAPS, 95)
    t.stage = "charge"
    for m in range(1, 61):
        tr.observe(t, T0 + timedelta(minutes=m), at(31, low=30), CAPS, sent_w=500)
    assert t.mode == "charge"


def test_a_small_battery_that_fills_up_does_not_fail():
    """#1213: read all the hour but for a few misses, and slower near the top as every battery is."""
    def hour(readings, own_top=None):
        t = tr.start("a", 7, T0, CAPS, 80)
        t.stage = "charge"
        for m, (soc, p) in enumerate(readings, 1):
            tr.observe(t, T0 + timedelta(minutes=m), Actual(online=soc is not None, soc=soc, power_w=p, limits=(own_top, None)), CAPS)
        return t
    t = hour([(88, 480.0)] * 7 + [(None, None)] * 5 + [(100, 0.0)] * 48)
    assert t.stage == "charge" and t.mode == "discharge" and not t.steps          # full too soon to judge: it turns round
    assert hour([(88, 480.0)] * 25 + [(96, 180.0)] * 35).stage == "watch"         # slower near the top
    assert hour([(68, 480.0)] * 25 + [(76, 180.0)] * 35, 80).stage == "watch"     # ... of its own limit
    assert hour([(88, 480.0)] * 25 + [(88, 180.0)] * 35).stage == "failed"
    assert hour([(92, 10.0)] * 60).stage == "failed"                              # not charging at all
    assert hour([(92, 480.0)] * 25 + [(None, None)] * 35).reason == "it could not be read for most of the step"
