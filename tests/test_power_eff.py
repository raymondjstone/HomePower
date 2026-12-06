"""Efficiency by power level (core/advice.PowerEff, #287)."""
from core.advice import BANDS, PowerEff, band_of
from core.baddata import BadData, parse


def test_bands():
    assert [band_of(p) for p in (0, 999, 1000, -2500, 3000, 9000)] == [0, 0, 1, 2, 3, 3]


def test_records_charge_and_discharge_by_band():
    e = PowerEff()
    e.add("2026-12-01", "a", 0.0, 5.0, 800, 0.0, 0.0)          # first reading: only remembered
    for i in range(1, 21):                                        # 800 W charging: 0.1 kWh in, 0.09 stored each step
        e.add("2026-12-01", "a", 60.0 * i, 5.0 + 0.09 * i, 800, 0.1, 0.0)
    for i in range(1, 21):                                        # 2.5 kW discharging: 0.1 kWh out, 0.11 stored used each step
        e.add("2026-12-02", "a", 2000 + 60.0 * i, 6.8 - 0.11 * i, -2500, 0.0, 0.1)
    v = e.view("a")
    assert v["bands"] == [n for _l, _h, n in BANDS]
    assert v["charge"][0] == 90.0 and v["charge"][1:] == [None, None, None]
    assert v["discharge"][2] == 90.9 and v["kwh"]["discharge"][2] == 1.9   # (the first step after the gap is not one)
    assert e.discharge_at("a", -2600) == 90.9 and e.discharge_at("a", 500) is None and e.discharge_at("b", 500) is None
    e.bad = BadData(parse("a: 2026-12-02 to 2026-12-02"), {"a": "A"})
    assert e.view("a")["discharge"][2] is None
    e.bad = BadData(parse("a: 2026-12-01 to 2026-12-02"), {"a": "A"})
    assert e.view("a") is None


def test_skips_idle_gaps_unknown_and_nothing_moved():
    e = PowerEff()
    e.add("d", "a", 0.0, None, 800, 0.1, 0.0)                     # no level: nothing
    e.add("2026-12-01", "a", 0.0, 5.0, 800, 0.0, 0.0)
    e.add("2026-12-01", "a", 500.0, 5.5, 800, 0.4, 0.0)           # a gap: not a step
    e.add("2026-12-01", "a", 560.0, 5.5, 5, 0.0, 0.0)             # idle
    e.add("2026-12-01", "a", 620.0, 5.5, None, 0.0, 0.0)          # power unknown
    e.add("2026-12-01", "a", 680.0, 5.6, 800, 0.0, 0.0)           # no energy counted
    assert e.view("a") is None


def test_discharge_that_used_nothing_and_keep_load_forget():
    e = PowerEff()
    e.add("2026-12-01", "a", 0.0, 5.0, -800, 0.0, 0.0)
    for i in range(1, 12):
        e.add("2026-12-01", "a", 60.0 * i, 5.0, -800, 0.0, 0.1)     # the level never moved: 0 %, not a division by zero
    assert e.view("a")["discharge"][0] == 0.0
    e.days["2026-11-01"] = {}
    for i in range(40):
        e.days[f"2025-01-{i % 28 + 1:02d}"] = {}
    e.add("2026-12-01", "a", 720.0, 4.9, -800, 0.0, 0.1)
    assert len(e.days) <= PowerEff.KEEP_DAYS
    again = PowerEff({**e.dump(), "2026-12-03": {"a": {"c": [[1, 2]] * 4, "d": [[1, 2], "x", [1], [0, 0]]}, "b": "junk", "c": {"c": [1]}},
                      "junk": {}})
    assert again.days["2026-12-03"]["a"]["d"][1] == [0.0, 0.0] and "b" not in again.days["2026-12-03"]
    again.forget("a")
    assert all("a" not in d for d in again.days.values())
