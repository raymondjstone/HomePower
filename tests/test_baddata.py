"""Bad-data periods (core/baddata.py, #285): typed lines, matched to batteries, left out of efficiency, capacity and losses."""
from datetime import datetime

import pytest

from core.advice import LossLog
from core.baddata import NONE, BadData, parse, same_name, who_is
from core.capacity import CapacityLog
from core.insights import Health
from core.settings import SettingsError, build, clean


def test_parse_lines():
    ps = parse("X1: 2026-11-20 to 2026-12-03 13:00 # faulty\n\n# a comment\nes: 2026-12-01T08:00 - 2026-12-01")
    assert [(p.who, p.start, p.end, p.note) for p in ps] == [
        ("X1", datetime(2026, 11, 20), datetime(2026, 12, 3, 13), "faulty"),
        ("es", datetime(2026, 12, 1, 8), datetime(2026, 12, 2), "")]
    assert parse("") == [] and parse(None) == []


@pytest.mark.parametrize("line, start, end", [
    # day first (any of - / .), a time with : or .; year-first (as lines were first written) still reads
    ("X1: 20-11-2026 to 03-12-2026 13:00 # faulty", datetime(2026, 11, 20), datetime(2026, 12, 3, 13, 0)),
    ("X1: 20/11/2026 - 3/12/2026", datetime(2026, 11, 20), datetime(2026, 12, 4)),
    ("X1: 20.11.2026 13.30 to 21.11.2026", datetime(2026, 11, 20, 13, 30), datetime(2026, 11, 22)),
    ("X1: 2026-11-20-2026-12-03", datetime(2026, 11, 20), datetime(2026, 12, 4)),
])
def test_parse_day_first(line, start, end):
    p = parse(line)[0]
    assert (p.start, p.end) == (start, end)


@pytest.mark.parametrize("text, words", [
    ("X1 2026-11-20 to 2026-12-03", "line 1: write it as 'battery: 20-11-2026 to 03-12-2026 13:00'"),
    ("X1: 11-20-2026 to 12-03-2026", "not a real date: write it as 20-11-2026 \\(day, month, year\\), the day first"),
    ("X1: 31-02-2026 to 01-03-2026", "'31-02-2026' is not a real date"),
    ("X1: 20-11-2026 25:00 to 21-11-2026", "'25:00' is not a time of day"),
    ("X1: 31-02-2026 13:00 to 01-03-2026", "'31-02-2026' is not a real date"),      # a time with it: still the date that is wrong
    ("X1: 20-11-26 to 21-11-26", "the year in full"),
    ("X1: 2026-02-30 to 2026-03-01", "line 1:"),
    ("X1: 2026-01-01 to 9999-12-31", "line 1: date value out of range"),       # (its end runs to the next day)
    ("X1: 2026-12-03 to 2026-12-02", "the end must come after"),
    ("X1: 2026-12-03 10:00 to 2026-12-03 10:00", "the end must come after"),
    ("\n".join(["X1: 2026-12-01 to 2026-12-02"] * 51), "at most 50"),
])
def test_parse_refuses(text, words):
    with pytest.raises(ValueError, match=words):
        parse(text)


def test_matching_and_overlaps():
    bad = BadData(parse("x1: 2026-11-20 to 2026-12-03 13:00\nbat_2: 2026-12-01 to 2026-12-01\nnobody: 2026-12-01 to 2026-12-02"),
                  {"bat_1": "X1", "bat_2": "", "bat_3": "Ultra X"})
    assert bool(bad) and not bool(NONE)
    assert bad.unmatched == ["nobody"]
    assert bad.day("bat_1", "2026-12-03") and not bad.day("bat_1", "2026-12-04") and not bad.day("bat_1", "2026-11-19")
    assert bad.day("bat_2", "2026-12-01") and not bad.day("bat_2", "2026-12-02")
    assert not bad.day("bat_3", "2026-12-01") and not bad.day("bat_1", "not a day")
    assert bad.week("bat_1", "2026-W48") and bad.week("bat_1", "2026-W49") and not bad.week("bat_1", "2026-W50")
    assert not bad.week("bat_1", "2026W48") and not bad.week("bat_1", "2026-W99")
    v = bad.view({"bat_1": "X1"})
    assert v["periods"]["bat_1"] == [{"start": "2026-11-20T00:00", "end": "2026-12-03T13:00", "note": "", "name": "X1"}]
    assert v["periods"]["bat_2"][0]["name"] == "bat_2" and v["unmatched"] == ["nobody"]


def test_part_of_a_name_matches_one_battery():
    """#566: 'X1' for a battery called 'Anker X1' (whole words, any case); a part two batteries have, or a part of a word, is none."""
    names = {"x1_a": "Anker X1", "e5": "Anker E5000 Pro", "es": "EcoFlow ES5000", "ux": "EcoFlow Ultra X", "blank": ""}
    assert who_is("X1", names) == "x1_a" and who_is(" anker x1 ", names) == "x1_a" and who_is("X1_A", names) == "x1_a"
    assert who_is("ultra x", names) == "ux" and who_is("E5000 Pro", names) == "e5"
    assert who_is("Anker", names) is None and who_is("EcoFlow", names) is None      # (two batteries)
    assert who_is("X", names) == "ux" and who_is("E500", names) is None and who_is("", names) is None and who_is("blank", names) == "blank"
    assert who_is("x1 (old)", {"a": "Anker x1 (old)", "b": "x1 old"}) == "a"                            # (typed text is not a pattern)
    # two of the same name: neither, and by their ids (#1326); a name is gone by before an id, unless two have it
    twins = {"x1": "Anker X1", "x1_2": " anker x1", "b": "Shed", "shed": "Barn"}
    assert who_is("Anker X1", twins) is None and who_is("x1_2", twins) == "x1_2" and who_is("x1", twins) == "x1" and who_is("shed", twins) == "b"
    assert who_is("garage", {"garage": "Garage", "garage_2": "Garage"}) == "garage"
    assert same_name(" shed", "Shed ") and not same_name("", " ") and not same_name(None, None)
    bad = BadData(parse("X1: 01-11-2026 to 03-12-2026 13:00\nAnker: 01-12-2026 to 02-12-2026"), names)
    assert bad.day("x1_a", "2026-11-20") and bad.unmatched == ["Anker"]


def test_health_leaves_bad_weeks_out():
    h = Health({"weeks": {w: {"a": {"in": 10.0, "out": e}, "b": {"in": 10.0, "out": 9.0}}
                          for w, e in (("2026-W46", 9.0), ("2026-W47", 6.0), ("2026-W48", 6.0), ("2026-W49", 9.0))}})
    assert [v for _w, v in h.efficiency("a")] == [90.0, 60.0, 60.0, 90.0] and h.left_out("a") == 0
    h.bad = BadData(parse("A: 2026-11-16 to 2026-11-29"), {"a": "A"})
    assert h.efficiency("a") == [("2026-W46", 90.0), ("2026-W49", 90.0)]
    assert h.left_out("a") == 2 and h.left_out("b") == 0 and len(h.efficiency("b")) == 4


def test_capacity_leaves_bad_days_out():
    c = CapacityLog({"a": [["2026-11-2%d" % i, 5000] for i in range(4)] + [["2026-12-05", 10000], ["2026-12-06", 10000]]})
    assert c.measured("a") == 5000.0
    c.bad = BadData(parse("a: 2026-11-20 to 2026-11-23"), {"a": "A"})
    assert c.measured("a") is None                     # two good runs left: not enough
    c.est["a"].append(("2026-12-07", 10000, 0))
    assert c.measured("a") == 10000.0


def test_losses_leave_bad_days_out():
    log = LossLog()
    for day, w in (("2026-12-01", 0.0), ("2026-12-02", 1000.0)):
        log.add(day, "a", w, 0.0, 0.0, 5.0, 0, None)
        log.add(day, "a", w + 60, 2.0, 1.0, 5.5, 0, 0.1)
    assert log.view("a", "2026-12-03")["left_out"] == 0
    log.bad = BadData(parse("a: 2026-12-01 to 2026-12-01"), {"a": "A"})
    v = log.view("a", "2026-12-03")
    assert [r["day"] for r in v["days"]] == ["2026-12-02"] and v["left_out"] == 1
    log.bad = BadData(parse("a: 2026-12-01 to 2026-12-02"), {"a": "A"})
    assert log.view("a", "2026-12-03") == {"days": [], "loss_kwh_day": None, "cost_day": None, "idle_kwh_day": None, "share": None,
                                           "left_out": 2}
    assert log.view("b", "2026-12-03") is None


def test_setting():
    assert clean({"bad_data": " X1: 2026-11-20 to 2026-12-03 "})["bad_data"] == "X1: 2026-11-20 to 2026-12-03"
    with pytest.raises(SettingsError, match="line 1"):
        clean({"bad_data": "nonsense"})
    s = build({"bad_data": "X1: 2026-11-20 to 2026-12-03"})
    assert s.bad_data.startswith("X1") and len(s.bad_periods) == 1
    assert build({"bad_data": "edited by hand, wrongly"}).bad_periods == [] and build({}).bad_periods == []
