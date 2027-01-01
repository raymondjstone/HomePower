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


def test_outside_the_uk_no_british_tariff_is_named_or_priced():
    """#1312: with another currency their pound prices would be read as it, and always come out cheapest."""
    d = days(7, slots_of([("00:30", "05:30")]))
    assert guess(d)["name"] == "Octopus Go"
    got = guess(d, uk=False)
    assert got["name"] == "" and got["windows"] == [["00:30", "05:30"]]
    assert comparison_lines(7.5, 2.5, [("23:30", "07:30")], live={}, uk=False) == "My tariff; peak=7.5; cheap=2.5; window=23:30-07:30"
    assert comparison_lines(uk=False) == ""
