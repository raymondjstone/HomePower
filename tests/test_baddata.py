"""Bad-data periods (core/baddata.py, #285): typed lines, matched to batteries, left out of efficiency, capacity and losses."""
from datetime import datetime

import pytest

from core.advice import LossLog
from core.baddata import NONE, BadData, parse
from core.capacity import CapacityLog
from core.insights import Health
from core.settings import SettingsError, build, clean


def test_parse_lines():
    ps = parse("X1: 2026-11-20 to 2026-12-03 13:00 # faulty\n\n# a comment\nes: 2026-12-01T08:00 - 2026-12-01")
    assert [(p.who, p.start, p.end, p.note) for p in ps] == [
        ("X1", datetime(2026, 11, 20), datetime(2026, 12, 3, 13), "faulty"),
        ("es", datetime(2026, 12, 1, 8), datetime(2026, 12, 2), "")]
    assert parse("") == [] and parse(None) == []


@pytest.mark.parametrize("text, words", [
    ("X1 2026-11-20 to 2026-12-03", "line 1: write it as"),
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
    c.est["a"].append(("2026-12-07", 10000))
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
