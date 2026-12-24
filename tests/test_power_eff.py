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
    assert v["discharge"][2] == 90.9 and v["kwh"]["discharge"][2] == 1.8   # (counted from the first change of level after the gap)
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


def test_a_level_that_updates_late_is_set_against_all_the_energy_since_the_last_change():
    """#751: 10 kWh, whole points, refreshed every five minutes; 90 % at 800 W, 80 % at 2.5 kW, taking turns."""
    e, stored, shown, t = PowerEff(), 2.0, 2.0, 0.0
    for i in range(1, 6000):
        w = 800 if i // 500 % 2 else 2500
        kwh = w * 20 / 3.6e6
        stored = stored + kwh * (0.9 if w == 800 else 0.8)
        if i % 15 == 0:
            shown = int(stored * 10) / 10
        t += 20.0
        e.add("2026-12-01", "a", t, shown, w, kwh, 0.0)
    v = e.view("a")["charge"]
    assert abs(v[0] - 90) < 2 and abs(v[2] - 80) < 2 and v[1] is None and v[3] is None, v


def test_a_stretch_of_both_ways_two_powers_or_long_idle_is_left_out():
    def steps(rows):
        e = PowerEff()
        e.add("2026-12-01", "a", 0.0, 5.0, 800, 0.0, 0.0)
        e.add("2026-12-01", "a", 60.0, 5.1, 800, 0.1, 0.0)           # the first change: counting starts
        for i, (level, w, a, b) in enumerate(rows, 2):
            e.add("2026-12-01", "a", 60.0 * i, level, w, a, b)
        return e.days
    assert steps([(5.1, 800, 0.6, 0.0), (5.6, 800, 0.6, 0.0)])["2026-12-01"]["a"]["c"][0][0] == 1.2
    assert steps([(5.1, 800, 0.6, 0.0), (5.1, -800, 0.0, 0.1), (5.6, 800, 0.6, 0.0)]) == {}       # both ways
    assert steps([(5.1, 800, 0.6, 0.0), (5.6, 2500, 0.6, 0.0)]) == {}                              # half at each power
    assert steps([(5.1, 800, 0.6, 0.0)] + [(5.1, 0, 0.0, 0.0)] * 11 + [(5.6, 800, 0.6, 0.0)]) == {}  # idle for eleven minutes


def test_discharge_that_used_nothing_and_keep_load_forget():
    e = PowerEff()
    e.add("2026-12-01", "a", 0.0, 5.0, -800, 0.0, 0.0)
    for i in range(1, 12):
        e.add("2026-12-01", "a", 60.0 * i, 5.0, -800, 0.0, 0.1)     # the level never moved: nothing to go by yet
    assert e.view("a") is None
    e.days["2026-12-01"] = {"a": {"d": [[2.0, 0.0]] + [[0.0, 0.0]] * 3}}      # (a saved day where none was used: no division by zero)
    assert e.view("a")["discharge"][0] == 0.0
    e.days["2026-11-01"] = {}
    for i in range(40):
        e.days[f"2025-01-{i % 28 + 1:02d}"] = {}
    e.add("2026-12-01", "a", 720.0, 4.9, -800, 0.0, 0.1)
    e.add("2026-12-01", "a", 780.0, 4.8, -800, 0.0, 0.1)
    assert len(e.days) <= PowerEff.KEEP_DAYS
    kept = {**e.dump()["days"], "2026-12-03": {"a": {"c": [[1, 2]] * 4, "d": [[1, 2], "x", [1], [0, 0]]}, "b": "junk", "c": {"c": [1]}},
            "junk": {}}
    assert not PowerEff(kept).days and not PowerEff({"way": 1, "days": kept}).days and not PowerEff("junk").days    # measured the old way (#777)
    again = PowerEff({"way": PowerEff.WAY, "days": kept})
    assert again.days["2026-12-03"]["a"]["d"][1] == [0.0, 0.0] and "b" not in again.days["2026-12-03"]
    again.forget("a")
    assert all("a" not in d for d in again.days.values())
