"""More optional extras (core/extras.py, #359-#367) and their settings."""
from datetime import date, time

import pytest

from core.extras import (CarbonLog, CrossLog, FullCharge, VoltageLog, cross_w, divert_power, divert_scale, idle_risen, in_quiet, payback,
                         yearly)
from core.settings import DEFAULTS, SettingsError, build, clean


# ---------------------------------------------------------------- batteries charging from each other (#359)


def test_cross_charging_only_counts_what_no_sun_or_grid_covers():
    assert cross_w([(-800, 0), (800, 0)], None, 0) == 800                    # one empties into the other
    assert cross_w([(-800, 0), (800, 0)], None, None) == 0                   # no grid reading: could be from the grid
    assert cross_w([(-800, 0), (800, 900)], None, 0) == 0                 # the charging one runs on its own panels
    assert cross_w([(-800, 0), (800, 0)], 600, 0) == 200                  # other solar covers most of it
    assert cross_w([(-800, 0), (800, 0)], None, 800) == 0                    # imported: from the grid, not the other battery
    assert cross_w([(-30, 0), (30, 0)], None, 0) == 0                     # a few watts: noise
    assert cross_w([(None, None), (500, None)], None, -500) == 0             # nothing discharging
    assert cross_w([(-300, 0), (900, 0)], None, -50) == 300                 # never more than is given out


def test_cross_log_counts_energy_and_the_cost_of_what_is_lost():
    log = CrossLog()
    log.add("2026-12-01", 1000, 60, 0.30)
    log.add("2026-12-01", 1000, 300, 0.30)                                   # a gap: not counted
    log.add("2026-12-01", 0, 60, 0.30)
    log.add("2026-12-02", 600, 60, None)                                     # no price: energy still counted
    v = log.view("2026-12-02")
    assert v["days"][0] == {"day": "2026-12-01", "kwh": 0.02, "lost_kwh": 0.0, "cost": 0.001}
    assert v["today_kwh"] == 0.01 and v["days"][1]["cost"] == 0
    back = CrossLog(log.dump() | {"junk": {"kwh": 1}, "2026-12-03": "x"})
    assert set(back.days) == {"2026-12-01", "2026-12-02"}
    for i in range(70):
        back.add((date(2026, 1, 1).fromordinal(date(2026, 1, 1).toordinal() + i)).isoformat(), 500, 60, 0.2)
    assert len(back.days) == 62


# ---------------------------------------------------------------- full-charge reminder (#360)


def test_full_charge_days_since_and_overdue():
    f = FullCharge()
    assert f.days_since("a", "2026-12-10") is None and not f.overdue("a", "2026-12-10", 7)
    f.observe("a", 80, "2026-12-01")
    assert f.days_since("a", "2026-12-10") == 9 and f.overdue("a", "2026-12-10", 7)      # never full since first seen
    f.observe("a", 99.5, "2026-12-08")
    f.observe("a", None, "2026-12-09")
    assert f.days_since("a", "2026-12-10") == 2 and not f.overdue("a", "2026-12-10", 7)
    assert not f.overdue("a", "2026-12-30", 0)                                           # 0: off
    f.observe("b", 89.5, "2026-12-10", 90)                                               # capped at 90 % in its own app: full there
    f.observe("c", 99.2, "2026-12-10", 100)
    f.observe("d", 95, "2026-12-10", None)
    assert f.last.get("b") == "2026-12-10" and f.last.get("c") == "2026-12-10" and "d" not in f.last
    back = FullCharge(f.dump() | {"last": {"a": "2026-12-08", "b": "nope"}})
    assert back.last == {"a": "2026-12-08"} and back.first["a"] == "2026-12-01"
    back.forget("a")
    assert "a" not in back.dump()["first"] and back.dump()["last"] == {}
    assert FullCharge("junk").dump() == {"last": {}, "first": {}}
    assert FullCharge({"last": ["x"], "first": 5}).dump() == {"last": {}, "first": {}}     # damaged parts: read as empty, no failure


# ---------------------------------------------------------------- idle drain (#361)


def test_idle_drain_risen():
    rows = [{"idle_kwh": 0.1, "idle_h": 10}] * 4 + [{"idle_kwh": 0.4, "idle_h": 10}] * 3
    assert idle_risen(rows) == (40, 10)                                   # watts while idle
    assert idle_risen(rows[:5]) is None                                   # too few days
    assert idle_risen([{"idle_kwh": 0.1, "idle_h": 10}] * 7) is None      # steady
    assert idle_risen([{"idle_kwh": 0.01, "idle_h": 10}] * 4 + [{"idle_kwh": 0.05, "idle_h": 10}] * 3) is None    # five times, only 4 W more
    # idle four times as long (held full for a few days), at the same drain per hour: nothing has changed
    assert idle_risen([{"idle_kwh": 0.1, "idle_h": 5}] * 4 + [{"idle_kwh": 0.4, "idle_h": 20}] * 3) is None
    assert idle_risen([{"idle_kwh": 0.1}] * 4 + [{"idle_kwh": 0.4}] * 3) is None             # hours not recorded (older days): no figure
    assert idle_risen([{"idle_kwh": 0.1, "idle_h": 10}] * 4 + [{"idle_kwh": 0.4, "idle_h": 1}] * 3) is None   # too little idle lately
    assert yearly(0.2, 0.25) == 18.25 and yearly(None, 0.25) is None and yearly(0.2, None) is None


# ---------------------------------------------------------------- payback (#362)


def test_payback():
    today = date(2026, 12, 7)
    assert payback(None, 0, 100, 1, today) is None and payback(0, 0, 100, 1, today) is None
    p = payback(5000, 1000, 500, 2.0, today)
    assert p["saved"] == 1500 and p["pct"] == 30 and p["left"] == 3500 and p["date"] == "2031-09-22" and not p["paid_back"]
    assert payback(5000, None, 6000, 2.0, today)["paid_back"] and payback(5000, None, 6000, 2.0, today)["date"] is None
    assert payback(5000, None, 10, None, today)["date"] is None              # no rate yet
    assert payback(5000, None, 10, 0.0001, today)["date"] is None            # centuries away: not a date
    assert not p["year"] and payback(5000, 1000, 500, 2.0, today, True)["year"]
    assert payback(5000, -50, 10, -1, today)["saved"] == 10                  # (a negative 'before' is no savings)


# ---------------------------------------------------------------- CO2 avoided (#364)


def test_carbon_log():
    c = CarbonLog()
    c.add("2026-12-01", 1.0, 0.25, 200)                  # 0.75 kWh not imported at 200 g/kWh
    c.add("2026-12-01", 0.5, 1.5, 50)                    # charging from a green grid: counts against, a little
    c.add("2026-12-02", 1.0, 0.0, None)                  # no intensity: nothing
    c.add("2026-12-02", 1.0, 0.0, 5000)                  # nonsense: nothing
    v = c.view("2026-12-02")
    assert v["days"] == [{"day": "2026-12-01", "kg": 0.1}] and v["month_kg"] == 0.1 and v["year_kg"] == 0.1
    assert CarbonLog(c.dump() | {"x": 1}).days == c.days and CarbonLog([1]).days == {}
    for i in range(410):
        c.add(date.fromordinal(date(2025, 1, 1).toordinal() + i).isoformat(), 1, 0, 100)
    assert len(c.days) == 400


# ---------------------------------------------------------------- quiet hours (#365)


def test_in_quiet():
    assert in_quiet(time(23), time(22), time(7)) and in_quiet(time(3), time(22), time(7)) and not in_quiet(time(7), time(22), time(7))
    assert in_quiet(time(13), time(12), time(14)) and not in_quiet(time(14), time(12), time(14))
    assert not in_quiet(time(3), None, time(7)) and not in_quiet(time(3), time(7), time(7))


# ---------------------------------------------------------------- grid voltage (#366)


def test_voltage_log():
    v = VoltageLog()
    assert v.add("2026-12-01", None, 10, 253, 1000, 0) is False and v.add("2026-12-01", 20, 10, 253, 1000, 0) is False
    assert v.add("2026-12-01", 245, 10, 253, 2000, 0) is False         # (solar remembered)
    assert v.add("2026-12-01", 256, 60, 253, 2100, 30) is False        # high, solar still up
    assert v.add("2026-12-01", 258, 60, 253, 100, 60) is True          # high and the solar dropped out
    assert v.add("2026-12-01", 258, 600, 253, 100, 700) is False       # a long gap: no minutes
    row = v.view("2026-12-01")[0]
    assert row == {"day": "2026-12-01", "max_v": 258, "min_v": 245, "mins_high": 2, "trips": 1}
    assert VoltageLog(v.dump() | {"bad": {}}).days == v.days
    assert v.add("2026-12-01", 254, 10, 253, 3000, 1000) is False
    assert v.add("2026-12-01", 250, 10, 253, 0, 1010) is True          # the solar stopping brought it down: it was high (#1317)
    assert v.high == (254, 1000) and v.view("2026-12-01")[0]["trips"] == 2
    assert v.add("2026-12-01", 250, 10, 253, 3000, 1100) is False
    assert v.add("2026-12-01", 250, 10, 253, 0, 1110) is False         # not high for a while: a cloud
    for i in range(70):
        v.add(date.fromordinal(date(2026, 1, 1).toordinal() + i).isoformat(), 240, 10, 253, None, i)
    assert len(v.days) == 62


# ---------------------------------------------------------------- a diverter's power (#367)


def test_divert_power_follows_the_spare_solar():
    assert divert_power(0, 800, 0, 3000, 100) == 800
    assert divert_power(2900, 800, 0, 3000, 100) == 3000                 # no higher than its range
    assert divert_power(1000, -400, 0, 3000, 100) == 600                 # importing: down
    assert divert_power(500, -900, 0, 3000, None) == 0
    assert divert_power(None, 300, 0, 3000, 1) == 300                    # its value unknown: from the bottom
    assert divert_power(1000, 30, 0, 3000, 100) is None                  # rounds to the same: nothing sent
    assert divert_power(1000, 60, 0, 3000, 100) is None                  # rounded down: never more than is spare (no import)
    assert divert_power(1000, -40, 0, 3000, 100) == 900                  # importing a little: down a step, not left importing
    assert divert_power(1000, 0.5, 0, 3000, None) is None
    assert divert_power(10, 5, 10, 10, 1) is None                        # no range


# ---------------------------------------------------------------- settings


def test_extra_settings_default_off_and_validate():
    s = build({})
    assert (s.cross_charge_watch, s.full_charge_days, s.full_charge_lift, s.idle_drain_notify, s.carbon_report, s.solar_at_export) == (False, 0, False, False, False, False)
    assert (s.full_charge_now, s.full_charge_empty) == (False, False)
    assert s.payback_cost is None and s.quiet_start is None and s.voltage_entity == "" and s.voltage_high == 253 and s.divert_power_entity == ""
    assert all(k in DEFAULTS for k in ("cross_charge_watch", "quiet_end", "divert_power_entity"))
    ok = clean({"quiet_start": "22:00", "quiet_end": "07:00", "voltage_entity": "sensor.v", "voltage_high": "", "full_charge_days": 14,
                "divert_power_entity": "number.diverter", "payback_cost": "6000", "payback_before": 0})
    assert ok["voltage_high"] == 253 and ok["payback_cost"] == 6000
    b = build(ok)
    assert b.quiet_start == time(22) and b.quiet_end == time(7) and b.full_charge_days == 14 and b.payback_cost == 6000
    for bad, msg in (({"quiet_start": "22:00", "quiet_end": ""}, "both"), ({"quiet_start": "07:00", "quiet_end": "07:00"}, "different"),
                     ({"full_charge_days": 400}, "0-365"), ({"voltage_high": 190}, "200-300"), ({"voltage_entity": "switch.v"}, "sensor"),
                     ({"divert_power_entity": "switch.d"}, "number"), ({"payback_cost": -1}, "negative"), ({"quiet_start": "x"}, "time")):
        with pytest.raises(SettingsError, match=msg):
            clean(bad)
    assert build({"quiet_start": "22:00"}).quiet_start is None                # one end alone (a hand-edited save): no quiet hours
    assert build({"quiet_start": "nonsense", "quiet_end": "07:00"}).quiet_end is None


def test_divert_scale_works_the_number_out_in_watts():
    assert divert_scale("W") == 1.0 and divert_scale(None) == 1.0 and divert_scale(" kW ") == 1000.0
    assert divert_scale("%") is None and divert_scale("A") is None
