"""A goal's finish as a range (core/confidence.py)."""
from core.confidence import charge_ratios, goal_range


def day(ps, pn, a, an):
    return {"ps": [ps] * 48, "pn": [pn] * 48, "as": [a] * 48, "an": [an] * 48}


def test_ratios_from_charging_half_hours_only():
    plan = {"2026-12-01": {"a": day(2000.0, 2, 1800.0, 2), "b": day(1000.0, 1, 1000.0, 1)},
            "2026-12-02": {"a": {"ps": [0.0] * 48, "pn": [0] * 48, "as": [5.0] * 48, "an": [1] * 48}}}
    r = charge_ratios(plan, {"a"})
    assert len(r) == 48 and all(x == 0.9 for x in r)
    assert charge_ratios({"d": {"a": day(50.0, 1, 50.0, 1)}}, {"a"}) == []            # holding (under 100 W): not charging
    assert charge_ratios({"d": {"a": day(1000.0, 1, 5000.0, 1)}}, {"a"})[0] == 1.5     # capped


def test_range():
    ratios, no_time = [0.6, 0.8, 0.9, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0], [(5000, 5000)]
    r = goal_range(40, 10000, no_time, 90, ratios)
    assert r["high"] == 90 and r["mid"] == 90 and r["low"] < 90 and r["slots"] == 10 and not r["short"]
    short = goal_range(40, 10000, no_time, 90, [0.5] * 6)
    assert short["mid"] == 65 and short["short"]
    assert goal_range(95, 10000, no_time, 100, [1.0] * 5)["high"] == 100                 # never over full
    assert goal_range(40, 10000, no_time, 90, [1.0] * 3) is None                          # still learning
    assert not goal_range(40, 10000, no_time, 92, [1.0] * 5)["short"] and goal_range(40, 10000, no_time, 93, [1.0] * 5)["short"], "a point or two is on target"
    assert goal_range(40, 0, no_time, 90, [1.0] * 5) is None


def test_what_is_missing_is_made_up_for_in_the_time_left():
    """#1333: said to end short, with hours left to charge the rest in."""
    slow = [0.9] * 6
    assert goal_range(40, 10000, [(5000, 9000)], 90, slow) == {"low": 90, "mid": 90, "high": 90, "target": 90, "slots": 6, "short": False}
    assert goal_range(40, 10000, [(5000, 5200)], 93, slow)["mid"] == 87                     # not all of it
    assert goal_range(40, 10000, [(5000, 9000)], 90, [1.3] * 6)["high"] == 90               # faster than told: it still stops there
    assert goal_range(40, 10000, [(5000, 1000)], 90, [1.0] * 5)["mid"] == 90                # (what is planned can be done, whatever the limits are guessed to leave)
    assert goal_range(40, 10000, [(3000, 3000), (2000, 9000)], 90, slow)["mid"] == 87       # one's time is no use to the other
