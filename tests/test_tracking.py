"""A battery's own counters against HomePower's, and how much of each day it could be read (core/tracking.py)."""
from core.tracking import Availability, OwnCounters


def test_readings_missed_are_found_from_the_batterys_own_counters():
    oc = OwnCounters()
    # two days: the battery says 6 kWh in and 5 out each day; HomePower counted only half of the discharging
    for day, base_own, base_hp in (("2026-11-28", 100.0, 10.0), ("2026-11-29", 111.0, 18.5)):
        oc.update(day, "x1", (base_own, base_own / 2), (base_hp, base_hp / 2))
        oc.update(day, "x1", (base_own + 6, base_own / 2 + 5), (base_hp + 6, base_hp / 2 + 2.5))
    rows = oc.rows("x1")
    assert rows[-1]["own_in"] == 6 and rows[-1]["own_out"] == 5 and rows[-1]["hp_out"] == 2.5 and rows[-1]["counted_pct"] == 77
    msg = oc.gap("x1", "2026-11-30")
    assert msg and "77%" in msg and "two days running" in msg
    assert oc.gap("x1", "2026-11-29") is None                     # only one whole day so far: not yet
    assert OwnCounters(oc.dump()).rows("x1") == rows              # kept over a restart


def test_matching_counters_a_quiet_day_and_a_counter_reset_are_not_a_gap():
    oc = OwnCounters()
    for day in ("2026-11-28", "2026-11-29"):
        oc.update(day, "a", (10.0, 9.0), (1.0, 1.0))
        oc.update(day, "a", (15.0, 13.0), (6.1, 4.9))              # HomePower within a few % of the battery
    assert oc.gap("a", "2026-11-30") is None and oc.rows("a")[-1]["counted_pct"] == 100
    oc.update("2026-11-30", "q", (5.0, 5.0), (0.0, 0.0))
    oc.update("2026-11-30", "q", (5.5, 5.4), (0.0, 0.0))           # under 2 kWh moved: not judged
    assert oc.rows("q")[-1]["counted_pct"] is None
    oc.update("2026-11-30", "r", (500.0, 400.0), (0.0, 0.0))
    oc.update("2026-11-30", "r", (5000.0, 400.0), (0.0, 0.0))      # x10: a firmware counting in other steps, a new start
    assert oc.rows("r")[-1]["own_in"] == 0
    oc.update("2026-11-30", "r", (5002.0, 401.0), (2.0, 1.0))
    assert oc.rows("r")[-1]["own_in"] == 2 and oc.rows("r")[-1]["counted_pct"] == 100
    oc.update("2026-11-30", "s", None, (1.0, 1.0))                 # it reports no counters: nothing kept
    assert oc.rows("s") == [] and oc.round_trip("s") is None
    oc.forget("a")
    assert oc.rows("a") == []
    assert OwnCounters("junk").days == {} and OwnCounters({"a": {"d": {"own0": "x"}}}).days == {}


def test_the_batterys_own_round_trip():
    oc = OwnCounters()
    oc.update("2026-11-28", "a", (100.0, 80.0), (0.0, 0.0))
    oc.update("2026-11-28", "a", (110.0, 89.0), (10.0, 9.0))
    assert oc.round_trip("a") == 90.0


def test_dropouts_and_time_readable():
    av = Availability()
    t = 1000.0
    for i in range(60):                                  # an hour, read every minute, offline from minute 20 to 30
        av.update("2026-11-30", "x1", not (20 <= i < 30), t + 60 * i)
    v = av.view("x1", t + 60 * 59)[-1]
    assert v["dropouts"] == 1 and v["longest_min"] == 10.0 and abs(v["online_pct"] - 83.1) < 0.2, v
    av.update("2026-11-30", "x1", False, t + 60 * 60)    # offline now: the dropout going on counts as it stands
    av.update("2026-11-30", "x1", False, t + 60 * 75)
    v = av.view("x1", t + 60 * 75)[-1]
    assert v["dropouts"] == 2 and v["longest_min"] == 15.0
    av.update("2026-11-30", "x1", True, t + 60 * 76 + 3600)  # Home Assistant paused an hour: that hour counts neither way
    assert Availability(av.dump()).view("x1", 0)[-1]["dropouts"] == 2
    av.forget("x1")
    assert av.view("x1", 0) == []


def test_what_the_daily_summary_says_about_a_batterys_day():
    from core.tracking import day_notes

    rough = {"online_pct": 83.1, "dropouts": 2, "longest_min": 95.0, "in_kwh": 4.0, "out_kwh": 3.0}
    assert day_notes("X1", rough, None) == ["X1 could be read only 83.1% of the day (2 dropouts, the longest 95 min)."]
    idle = {"online_pct": 100.0, "dropouts": 0, "longest_min": 0.0, "in_kwh": 6.5, "out_kwh": 0.0}
    assert day_notes("X1", idle, {"counted_pct": 61}) == ["X1 charged 6.5 kWh but did not discharge.",
                                                          "HomePower counted only 61% of what X1 itself counted."]
    fine = {"online_pct": 99.9, "dropouts": 1, "longest_min": 1.0, "in_kwh": 5.0, "out_kwh": 4.5}
    assert day_notes("X1", fine, {"counted_pct": 98}) == [] and day_notes("X1", None, None) == []
    av = Availability()
    av.update("2026-11-30", "a", True, 0.0, 0.5, 0.0)
    av.update("2026-11-30", "a", True, 60.0, 0.25, 0.1)
    assert av.view("a", 60.0)[-1]["in_kwh"] == 0.75 and av.view("a", 60.0)[-1]["out_kwh"] == 0.1


def test_only_charging_short_is_the_power_reading_not_missed_readings():
    oc = OwnCounters()
    for day, base in (("2026-11-28", 100.0), ("2026-11-29", 120.0)):
        oc.update(day, "x1", (base, base), (base, base))
        oc.update(day, "x1", (base + 8, base + 7), (base + 5, base + 6.9))   # charging 5 of 8 counted, discharging 6.9 of 7
    r = oc.rows("x1")[-1]
    assert (r["in_pct"], r["out_pct"]) == (62, 99)
    msg = oc.gap("x1", "2026-11-30")
    assert msg and "discharging matches" in msg and "firmware fault" in msg and "missed" not in msg, msg
