"""Guessing the tariff from when the house imports (core/tariff_guess.py), and the ready-made comparison lines."""
from core.tariff_guess import KNOWN, comparison_lines, guess, slots_of
from core.tariffs import parse_tariffs


def days(n, hot, base=0.02, peak=1.0):
    """n days whose import is `peak` kWh in each half-hour of `hot` and `base` elsewhere."""
    return {f"2026-11-{i + 1:02d}": {"imp": [peak if s in hot else base for s in range(48)], "exp": [0.0] * 48} for i in range(n)}


def test_slots_cross_midnight_and_whole_day():
    assert slots_of([("23:30", "01:00")]) == {47, 0, 1}
    assert len(slots_of([("00:00", "00:00")])) == 48


def test_named_tariffs_are_told_apart():
    for k in KNOWN:
        g = guess(days(7, slots_of(k.windows)))
        assert g["name"] == k.name and g["share"] > 80 and g["days"] == 7, (k.name, g)


def test_unnamed_window_and_too_little():
    g = guess(days(5, slots_of([("10:00", "14:00")])))
    assert g == {"name": "", "windows": [["10:00", "14:00"]], "share": g["share"], "days": 5} and g["share"] > 80
    assert guess(days(2, slots_of([("00:30", "05:30")]))) is None            # two days: too little
    assert guess(days(7, set(), base=0.3)) is None                             # spread evenly: no cheap window
    assert guess({}) is None
    assert guess({"2026-11-01": {"imp": [0.0] * 48}, "2026-11-02": {"imp": [1.0]}}) is None    # nothing usable


def test_comparison_lines_parse():
    text = comparison_lines(0.2886, 0.07, [("23:30", "07:30")])
    rows = parse_tariffs(text)
    assert rows[0]["name"] == "My tariff" and rows[0]["cheap"] == 0.07 and len(rows) == len(KNOWN) + 1
    assert parse_tariffs(comparison_lines(0.25))[0] == {"name": "My tariff", "peak": 0.25, "cheap": None, "windows": [], "dear": None, "dear_windows": [],
                                                     "export": 0.0, "standing": 0.0}
    assert len(parse_tariffs(comparison_lines())) == len(KNOWN)


def test_today_is_left_out():
    d = days(3, slots_of([("00:30", "05:30")]))
    assert guess(d)["days"] == 3
    assert guess(d, today="2026-11-03") is None                                  # two whole days: too little


def test_an_empty_battery_in_the_evening_is_not_the_cheap_rate():
    """#1330: on the grid from 19:00, when the battery is empty, and charging 00:30-02:30; the house is held on it to 05:30."""
    cheap, evening = slots_of([("00:30", "05:30")]), slots_of([("19:00", "00:30")])
    load = [0.4] * 48
    imp = [0.4 + (1.2 if i in (1, 2, 3, 4) else 0) if i in cheap | evening else 0.0 for i in range(48)]
    imp[38] = 0.1
    d = {f"2026-11-{i + 1:02d}": {"imp": list(imp), "exp": [0.0] * 48, "load": list(load), "pv": [0.0] * 48} for i in range(6)}
    g = guess(d)
    assert g["name"] == "Octopus Go" and g["share"] == round(100 * 8.8 / sum(imp)), g
    assert guess(d, uk=False)["windows"] == [["00:30", "05:30"]]
    for v in d.values():
        del v["load"]
    assert guess(d)["windows"][0][0] != "00:30"                                  # no use recorded: the import is all there is
    flat = {k: {"imp": [1.0 if i in cheap else 0.1 for i in range(48)], "load": [1.0 if i in cheap else 0.1 for i in range(48)]} for k in d}
    assert guess(flat)["name"] == "Octopus Go"                                   # no charging from the grid: the import, as before


def test_where_the_charging_starts_and_the_cheap_hours_end():
    """#1330: cheap 23:30-05:30 and charging from 23:30 alone, slower at first; part of the use bought after it, and a day away."""
    cheap, evening = slots_of([("23:30", "05:30")]), slots_of([("19:00", "23:30")])
    imp = [0.8 if i in cheap | evening else 0.0 for i in range(48)]
    for i in range(11, 18):
        imp[i] = 0.39                                          # the batteries run most of the house again
    late, slow = list(imp), list(imp)
    late[47] += 4.0                                            # full again by midnight
    slow[47], slow[0], slow[1] = 0.8 + 1.0, 0.8 + 4.0, 0.8 + 4.0
    for got in (late, slow):
        d = {f"2026-11-{i + 1:02d}": {"imp": list(got), "load": [0.8] * 48} for i in range(6)}
        d["2026-11-07"] = {"imp": [0.0] * 48, "load": [9.0] * 48}
        g = guess(d, uk=False)
        assert g["windows"] == [["23:30", "05:30"]] and g["share"] == round(100 * sum(got[i] for i in cheap) / sum(got)), g


def test_outside_the_uk_no_british_tariff_is_named_or_priced():
    """#1312: with another currency their pound prices would be read as it, and always come out cheapest."""
    d = days(7, slots_of([("00:30", "05:30")]))
    assert guess(d)["name"] == "Octopus Go"
    got = guess(d, uk=False)
    assert got["name"] == "" and got["windows"] == [["00:30", "05:30"]]
    assert comparison_lines(7.5, 2.5, [("23:30", "07:30")], live={}, uk=False) == "My tariff; peak=7.5; cheap=2.5; window=23:30-07:30"
    assert comparison_lines(uk=False) == ""
