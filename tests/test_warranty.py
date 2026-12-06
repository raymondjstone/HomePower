"""Battery warranty tracker (core/warranty.py, #291)."""
from datetime import date

import pytest

from core.settings import SettingsError, build, clean
from core.warranty import OutLog, Terms, parse, status


def test_parse():
    t = parse("X1: from 2026-01-15, 10 years, 6000 cycles, 30 MWh\n# note\n\nes: 3.5 MWh")
    assert t == [Terms("X1", date(2026, 1, 15), 10.0, 6000.0, 30.0), Terms("es", None, None, None, 3.5)]


@pytest.mark.parametrize("text, words", [
    ("X1 10 years", "write it as"), ("X1: from 2026-02-30, 10 years", "line 1:"), ("X1: 0 cycles", "more than 0"),
    ("X1: 10 weeks", "is not"), ("X1: from 2026-01-01", "at least one"), ("X1: 10 years", "need the date"),
    ("\n".join(["a: 1 MWh"] * 31), "at most 30"), ("X1: from 2026-01-01, 10000 years", "100 years at most"),
])
def test_parse_refuses(text, words):
    with pytest.raises(ValueError, match=words):
        parse(text)


def test_out_log_rate():
    log = OutLog({"2026-11-01": {"a": 100.0, "b": -1}, "junk": {"a": 1}, "2026-11-02": "x"})
    assert log.days == {"2026-11-01": {"a": 100.0}}
    log.add("2026-11-03", "a", 110.0)
    assert log.rate("a", "2026-11-03") is None                    # under a week
    log.add("2026-11-11", "a", 150.0)
    assert log.rate("a", "2026-11-11") == 5.0
    for i in range(70):
        log.add(f"2027-{1 + i // 28:02d}-{1 + i % 28:02d}", "a", 200.0 + i)
    assert len(log.days) == 60 and log.rate("a", "2027-03-14") == 1.0     # over the last 30 days only
    log.add("2027-03-15", "a", None)
    log.add("2027-03-15", "a", 10.0)
    assert log.rate("a", "2027-03-15") is None                    # the counter went back
    assert log.rate("zz", "2027-03-15") is None
    log.forget("a")
    assert all("a" not in d for d in log.dump().values())


def test_status():
    t = Terms("X1", date(2026, 1, 1), 10.0, 6000.0, 30.0)
    rows = status(t, date(2031, 1, 1), 15000.0, 5000, 10.0)
    yrs, cyc, mwh = rows
    assert yrs["kind"] == "years" and yrs["used_pct"] == 50.0 and yrs["reached"] == "2036-01-01"
    assert cyc["used_pct"] == 50.0 and cyc["reached"] == "2035-02-09"           # 15 MWh left at 10 kWh a day
    assert mwh["used_pct"] == 50.0 and mwh["reached"] == cyc["reached"]
    assert [r["reached"] for r in status(t, date(2031, 1, 1), 15000.0, 5000, None)[1:]] == [None, None]
    assert status(t, date(2031, 1, 1), 15000.0, 5000, 0.0001)[1]["reached"] is None      # a century away: not given
    assert status(t, date(2031, 1, 1), 40000.0, 5000, 1.0)[1]["reached"] == "2031-01-01"
    assert status(t, date(2031, 1, 1), None, 5000, 1.0)[1] == {"kind": "cycles", "limit": 6000.0, "used_pct": None, "reached": None}
    assert [r["kind"] for r in status(Terms("a", cycles=10.0), date(2031, 1, 1), 1.0, 0, 1.0)] == []


def test_setting():
    assert len(build({"warranty": "X1: 30 MWh"}).warranty) == 1 and build({"warranty": "bad"}).warranty == [] and build({}).warranty == []
    with pytest.raises(SettingsError, match="line 1"):
        clean({"warranty": "bad"})


def test_a_warranty_ending_past_the_year_9999_has_no_date_rather_than_failing():
    # (an error here took every advice section after the warranty off the Insights tab)
    rows = status(Terms("X1", start=date(9999, 6, 1), years=10), date(2026, 12, 6), None, 5000, None)
    assert rows[0]["kind"] == "years" and rows[0]["reached"] is None and rows[0]["used_pct"] == 0.0
