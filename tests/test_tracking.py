"""A battery's own counters against HomePower's, and how much of each day it could be read (core/tracking.py)."""
from core.tracking import Availability, OwnCounters, ReadingLog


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


def test_charging_alone_short_is_a_gap_even_with_most_of_the_energy_counted():
    oc = OwnCounters()
    # the battery: 10 kWh in, 9 out a day; HomePower: 6.5 in (an X1 under-reporting charging), 9 out: 82 % in all
    for day, b in (("2026-11-28", 0.0), ("2026-11-29", 20.0)):
        oc.update(day, "x1", (100 + b, 90 + b), (b, b))
        oc.update(day, "x1", (110 + b, 99 + b), (6.5 + b, 9 + b))
    assert oc.rows("x1")[-1]["counted_pct"] == 82 and oc.rows("x1")[-1]["in_pct"] == 65
    msg = oc.gap("x1", "2026-11-30")
    assert " on 29-11-2026 (" in msg                              # day first (#1033)
    assert msg and "power reading shows less charging" in msg and "only 65% of the charging" in msg and "6.5 of 10.0 kWh in" in msg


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
    # as last kept, however long ago, unless the battery has been read since without them (#695, #878)
    a, all_ = (15.0, 13.0), oc.latest("2026-12-05", {})
    assert all_ == {"a": a, "q": (5.5, 5.4), "r": (5002.0, 401.0)}
    assert oc.latest("2026-12-05", {"a": {"2026-12-03": {"ok_s": 0.0}}}) == all_                         # out of reach since
    assert "a" not in oc.latest("2026-12-05", {"a": {"2026-12-03": {"ok_s": 50.0}}})                       # it stopped reporting them
    assert oc.latest("2026-11-01", {"a": {"2026-12-03": {"ok_s": 50.0}}})["a"] == a                      # a day's gap says nothing
    oc.forget("a")
    assert oc.rows("a") == []
    assert OwnCounters("junk").days == {} and OwnCounters({"a": {"d": {"own0": "x"}}}).days == {}


def test_the_batterys_own_round_trip():
    oc = OwnCounters()
    oc.update("2026-11-28", "a", (100.0, 80.0), (0.0, 0.0))
    oc.update("2026-11-28", "a", (110.0, 89.0), (10.0, 9.0))
    assert oc.round_trip("a") == 90.0


def test_the_own_round_trip_counts_what_the_battery_holds():
    # 20 kWh, 90 % there and back: charged 10 kWh over the night and 2 kWh used so far: the other 7 are in it, not lost (#1319)
    oc = OwnCounters()
    oc.update("2026-11-28", "a", (100.0, 80.0), (0.0, 0.0), 4.0)
    oc.update("2026-11-28", "a", (110.0, 82.0), (10.0, 2.0), 11.0)
    assert oc.round_trip("a") == 90.0 == OwnCounters(oc.dump()).round_trip("a")       # kept over a restart
    oc.update("2026-11-28", "a", (110.0, 89.0), (10.0, 9.0), None)          # its level not read: as last known
    assert oc.days["a"]["2026-11-28"]["held"] == [4.0, 11.0]
    oc.update("2026-11-28", "a", (110.0, 89.0), (10.0, 9.0), 4.0)
    assert oc.round_trip("a") == 90.0
    oc.update("2026-11-28", "b", (100.0, 80.0), (0.0, 0.0), 19.0)
    oc.update("2026-11-28", "b", (106.0, 81.0), (6.0, 1.0), 1.0)            # (a level that fell without a word: never below 0)
    assert oc.round_trip("b") == 0.0
    oc.update("2026-11-28", "a", (1.0, 1.0), (10.0, 9.0), 4.0)              # a reset: both start again
    assert oc.days["a"]["2026-11-28"]["held"] == [4.0, 4.0]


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


def test_a_dropout_going_on_counts_after_more_than_a_week_of_records():
    av = Availability()
    for n in range(10):                                  # ten days kept (more than the seven shown)
        day = f"2026-11-{n + 1:02d}"
        av.update(day, "x1", True, n * 1000.0)
        av.update(day, "x1", True, n * 1000.0 + 100)
    av.update("2026-11-10", "x1", False, 9200.0)
    assert av.view("x1", 9200.0 + 1800)[-1]["longest_min"] == 30.0


def test_the_reading_log_carries_on_after_the_clock_goes_back():
    log = ReadingLog()
    log.add("t0", 1e9, 1.0, {})
    log.add("t1", 1e6, 2.0, {})                          # the clock set back (a Pi without a clock chip): not stuck for years
    assert len(log.rows) == 2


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


def test_only_two_weeks_are_kept_and_damaged_days_are_left_out():
    oc, av = OwnCounters({"a": {"2026-11-01": {"own0": [1, 1], "hp0": [1, 1], "own": [1, 1], "hp": [1, 1]}, "bad": "junk",
                                "2026-11-02": {"own0": "x"}}}), Availability()
    assert list(oc.days["a"]) == ["2026-11-01"]
    for n in range(20):
        day = f"2026-11-{n + 1:02d}"
        oc.update(day, "b", (float(n), 0.0), (float(n), 0.0))
        av.update(day, "b", True, float(n))
    assert len(oc.days["b"]) == 14 and len(av.days["b"]) == 14 and min(av.days["b"]) == "2026-11-07"


def test_the_reading_log_keeps_one_row_per_step_for_a_day():
    log = ReadingLog()
    log.add("t0", 0.0, 1234.56, {"a": (1, 55.55, -300.04, None, 12)})
    assert log.rows == [{"t": "t0", "grid_w": 1234.6, "b": {"a": [True, 55.5, -300.0, None, 12.0]}}]
    log.add("t1", ReadingLog.STEP_S - 1, 99.0, {})                 # too soon after the last row: not kept
    assert len(log.rows) == 1
    log.add("t2", ReadingLog.STEP_S, None, {"a": (0, None, None, None, None)})
    assert log.rows[-1] == {"t": "t2", "grid_w": None, "b": {"a": [False, None, None, None, None]}}
    for i in range(3, ReadingLog.KEEP + 10):                       # only the last day is kept
        log.add(f"t{i}", i * ReadingLog.STEP_S, 1.0, {})
    assert len(log.rows) == ReadingLog.KEEP and log.rows[-1]["t"] == f"t{ReadingLog.KEEP + 9}"
    d = log.dump()
    assert d["step_s"] == ReadingLog.STEP_S and d["columns"][0] == "online" and d["rows"] == log.rows and d["rows"] is not log.rows


def test_a_dropout_over_midnight_is_part_of_both_days():
    """20:00 to 06:00: four hours yesterday and six today, one dropout in each, not "0 min" and "0 dropouts" (#734)."""
    from core.tracking import Availability

    av, t = Availability(), 0.0
    for i in range(36 * 360):
        t = i * 10.0
        av.update("2026-05-01" if t < 86400 else "2026-05-02", "x", not 20 <= t / 3600 < 30, t)
    one, two = av.view("x", t)
    assert (one["dropouts"], round(one["longest_min"])) == (1, 240) and (two["dropouts"], round(two["longest_min"])) == (1, 360)
    av.forget("x")
    assert av.view("x", t) == [] and not av._day


def test_a_misread_lifetime_counter_does_not_change_the_warranty_rate():
    from core.warranty import OutLog

    log = OutLog()
    log.add("2026-05-01", "x", 0.0)                       # a new battery: nothing out yet
    for d in range(2, 22):
        log.add(f"2026-05-{d:02d}", "x", 5.0 * d)
        log.add(f"2026-05-{d:02d}", "x", 0.0)             # a misread, the last of the day
    assert log.days["2026-05-01"] == {"x": 0.0} and log.days["2026-05-21"] == {"x": 105.0}


def test_the_longest_dropout_outlives_a_restart_in_the_middle_of_it():
    """Noted down as it grows, not only once the battery is back (#1308)."""
    from core.tracking import Availability

    a = Availability()
    for t in range(0, 7200, 60):
        a.update("2027-01-01", "b", t < 600, float(t))
    a = Availability(a.dump())                               # Home Assistant restarts, the battery still away
    for t in range(0, 1800, 60):
        a.update("2027-01-01", "b", t >= 1200, float(t))
    v = a.view("b", 1740.0)[0]
    assert v["longest_min"] == 109.0 and v["dropouts"] == 2
