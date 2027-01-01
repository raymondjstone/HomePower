"""What control of a monitor-only battery would have done (core/shadow.py)."""
from datetime import datetime, timezone

from core.shadow import ShadowLog

NOW = datetime(2026, 12, 3, 12, tzinfo=timezone.utc)
DAY = "2026-12-03"


def feed(log, n, want, actual=0.0, soc=50.0, price=0.30, exp=0.15, grid=500.0, did="a", step=10.0, start=0.0, cap=10000, day=DAY):
    for i in range(n + 1):
        log.add(day, did, start + i * step, want, actual, soc, cap, 10, price, exp, grid)


def test_charging_more_costs_and_holds_more():
    log = ShadowLog()
    feed(log, 360, 1000.0)                                         # an hour charging 1 kW more than it did, at 30p
    v = log.view("a", NOW)
    assert v["cost"] == 0.3 and v["kwh"] == 1.0 and v["held_kwh"] == 1.0 and v["hours"] == 1.0
    assert v["days"] == [[DAY, 0.3, 1.0]]


def test_discharging_while_exporting_is_priced_at_export():
    log = ShadowLog()
    feed(log, 360, -1000.0, grid=-200.0)                            # already exporting: more discharge goes out at 15p
    assert log.view("a", NOW)["cost"] == -0.15
    log = ShadowLog()
    feed(log, 360, -1000.0, grid=-200.0, exp=None)                  # no export price: the import price stands in
    assert log.view("a", NOW)["cost"] == -0.3


def test_kept_within_the_battery():
    log = ShadowLog()
    feed(log, 3600, 5000.0, soc=95.0)                               # room for only 0.5 kWh more
    v = log.view("a", NOW)
    assert v["held_kwh"] == 0.5 and v["kwh"] == 0.5
    feed(log, 10, None, soc=100.0, start=40000.0)                   # the real one filled up: the extra no longer fits
    assert log.offset["a"] == 0.0


def test_what_is_not_counted():
    log = ShadowLog()
    feed(log, 10, 1000.0, price=None)                               # no price
    feed(log, 10, 1000.0, soc=None, start=500)                      # no charge level
    feed(log, 3, 1000.0, step=120, start=1000)                      # readings too far apart
    log.add(DAY, "a", 0.0, 1000.0, None, 50, 10000, 10, 0.3, 0.1, 0)   # no power reading
    log.add(DAY, "b", 5.0, 1000.0, 0.0, 50, 0, 10, 0.3, 0.1, 0)       # capacity unknown
    log.add(DAY, "b", 10.0, 1000.0, 0.0, 50, 0, 10, 0.3, 0.1, 0)
    assert log.view("a", NOW) is None and log.view("b", NOW) is None
    feed(log, 400, None, start=5000)                                 # left to its own control: no difference, but time counted
    assert log.view("a", NOW)["cost"] == 0 and log.view("a", NOW)["hours"] > 0


def test_saved_restored_pruned_and_forgotten():
    log = ShadowLog()
    for d in range(16):
        feed(log, 2, 1000.0, day=f"2026-11-{d + 1:02d}", start=d * 1000.0)
    assert len(log.days) == ShadowLog.KEEP_DAYS
    back = ShadowLog(log.dump())
    assert back.days == log.days and back.offset == log.offset
    junk = ShadowLog({"days": {"2026-11-20": {"a": {"c": "x"}, "b": {"c": "nan", "e": 1, "s": 1}, "d": {"c": 1, "e": "inf", "s": 1}}, "nonsense": {"a": {"c": 1, "e": 1, "s": 1}}, "2026-11-21": "x"},
                      "offset": {"a": float("nan"), "b": 1.5, "c": "x"}})
    assert junk.days == {} and junk.offset == {"b": 1.5}
    assert ShadowLog({"days": [], "offset": []}).days == {} and ShadowLog("x").offset == {}
    back.forget("a")
    assert all("a" not in v for v in back.days.values()) and "a" not in back.offset


def test_below_its_lowest_charge_nothing_is_made_up():
    log = ShadowLog()
    feed(log, 10, None, soc=5.0)                                    # below the 10% set in HomePower: the would-be one is not lifted
    assert log.offset["a"] == 0.0
    feed(log, 10, -1000.0, soc=5.0, start=500)                      # and cannot go lower than where it is either
    assert log.offset["a"] == 0.0


def test_the_would_be_battery_stops_at_the_battery_s_own_charge_limit():
    """80 % set in its app (#1059): one at 78 % has 0.2 kWh of room, not 2.2."""
    log = ShadowLog()
    for i in range(361):
        log.add(DAY, "a", i * 10.0, 2000.0, 0.0, 78.0, 10000, 10, 0.30, 0.15, 500.0, 80.0)
    assert log.view("a", NOW)["held_kwh"] == 0.2


def test_a_difference_ends_when_its_own_control_fills_or_empties_the_battery():
    """The would-be battery stayed 2 kWh behind for weeks, although the real one was filled up every night (#1297)."""
    log = ShadowLog()
    feed(log, 720, -1000.0, grid=2000.0)                                    # two hours at 1 kW out that the real one did not give: 60p saved
    assert log.view("a", NOW)["held_kwh"] == -2.0 and log.view("a", NOW)["cost"] == -0.6
    feed(log, 10, None, soc=90.0, start=20000)                      # left alone and filling: still behind
    assert log.view("a", NOW)["held_kwh"] == -2.0
    feed(log, 10, None, soc=100.0, start=30000, price=0.10)         # full: the would-be one filled up too, at the night's price
    v = log.view("a", NOW)
    assert v["held_kwh"] == 0.0 and v["cost"] == -0.4 and v["kwh"] == 4.0
    feed(log, 360, 1000.0, start=50000)                             # 1 kWh more than the real one, which its own control then empties
    feed(log, 10, None, soc=10.0, start=60000)
    v = log.view("a", NOW)
    assert v["held_kwh"] == 0.0 and v["cost"] == -0.4 and v["kwh"] == 6.0
    feed(log, 360, -1000.0, start=70000)
    feed(log, 10, 0.0, soc=100.0, start=80000)                      # full while HomePower would have held it: it would not have filled
    assert log.view("a", NOW)["held_kwh"] == -1.0


def test_each_part_is_priced_by_what_it_changes():
    """Aiming for a grid of 0 and ending a few watts into export priced the whole 500 W at the export price (#1313)."""
    for grid, want, cost in ((500.0, -520.0, -(0.5 * 0.30 + 0.02 * 0.15)),             # the house's 500 W no longer bought, 20 W sold
                             (-2000.0, 2100.0, 2.0 * 0.15 + 0.1 * 0.30),               # 2 kW of spare solar kept, 100 W bought
                             (500.0, -400.0, -0.4 * 0.30), (-2000.0, 1500.0, 1.5 * 0.15), (0.0, 1000.0, 0.30), (0.0, -1000.0, -0.15)):
        log = ShadowLog()
        feed(log, 360, want, grid=grid)
        assert abs(log.days[DAY]["a"]["c"] - cost) < 1e-9, (grid, want, log.days[DAY]["a"]["c"], cost)
