"""Battery warranty tracker (core/warranty.py, #291)."""
from datetime import date

import pytest

from core.settings import SettingsError, build, clean
from core.warranty import OutLog, Terms, has_line, line_who, parse, renamed, sample_line, status, without_samples


def test_parse():
    t = parse("X1: from 2026-01-15, 10 years, 6000 cycles, 30 MWh\n# note\n\nes: 3.5 MWh")
    assert t == [Terms("X1", date(2026, 1, 15), 10.0, 6000.0, 30.0), Terms("es", None, None, None, 3.5)]


@pytest.mark.parametrize("line, want", [
    # dates day first (any of - / .), the year in full; year-first (as lines were first written) still reads
    ("X1: from 15-01-2026, 10 years", Terms("X1", date(2026, 1, 15), 10.0)),
    ("X1: from 15/01/2026, 10 years", Terms("X1", date(2026, 1, 15), 10.0)),
    ("X1: from 5.1.2026, 10 years", Terms("X1", date(2026, 1, 5), 10.0)),
    ("X1: since 2026-01-15, 10 years", Terms("X1", date(2026, 1, 15), 10.0)),
    # written loosely: thousands commas, short units, kWh, no commas, words around, the order any, the capacity kept
    ("X1: from 15-01-2026, 10 years, 6,000 cycles", Terms("X1", date(2026, 1, 15), 10.0, 6000.0)),
    ("X1: 1,000,000 kWh", Terms("X1", mwh=1000.0)),
    ("X1: from 15-01-2026, 10 yrs", Terms("X1", date(2026, 1, 15), 10.0)),
    ("X1: 30000 kWh", Terms("X1", mwh=30.0)),
    ("X1: 10-year warranty from 15-01-2026", Terms("X1", date(2026, 1, 15), 10.0)),
    ("X1: from 15-01-2026 10 years 6000 cycles", Terms("X1", date(2026, 1, 15), 10.0, 6000.0)),
    ("X1: 6000 cycles or 10 years whichever first, from 15-01-2026, 70% capacity", Terms("X1", date(2026, 1, 15), 10.0, 6000.0)),
    # a decimal comma (#1084); three digits after it are thousands, and a date's year before a term is none of it
    ("X1: 6.000 cycles, 1.500.000 kWh", Terms("X1", None, None, 6000.0, 1500.0)),                     # a point for the thousands (#1245)
    ("X1: from 15.1.2026, 7.5 years, 30.000 MWh, 6.5 cycles", Terms("X1", date(2026, 1, 15), 7.5, 6.5, 30.0)),
    ("X1: from 15-01-2026, 7,5 years, 32,5 MWh, 70,5%", Terms("X1", date(2026, 1, 15), 7.5, None, 32.5)),
    ("X1: from 15-01-2026,10 years, 1,500 MWh", Terms("X1", date(2026, 1, 15), 10.0, None, 1500.0)),
    ("X1: from 15.1.2026,10 years", Terms("X1", date(2026, 1, 15), 10.0)),
])
def test_parse_reads_what_people_write(line, want):
    assert parse(line) == [want]


@pytest.mark.parametrize("text, words", [
    ("X1 10 years", "the battery's name and a colon"), ("X1: from 2026-02-30, 10 years", "not a real date"),
    ("X1: from 31-02-2026, 10 years", "not a real date: write it as 15-01-2026"),
    ("X1: from 01-15-2026, 10 years", "the day first"), ("X1: from 15-01-26, 10 years", "the year in full"),
    ("X1: from 15-01-1900, 10 years", "not a date a warranty started on"),
    ("X1: from 15-01-2026, from 16-01-2026, 10 years", "one start date only"),
    ("X1: 10 years, 5 years, from 1-1-2026", "a second time"), ("X1: 5 MWh, 900 kWh", "energy a second time"),
    ("X1: 0 cycles", "more than 0"), ("X1: 10 weeks", "'10 weeks' is not understood"), ("X1: banana 6000 cycles", "'banana'"),
    ("X1: from 2026-01-01", "at least one"), ("X1: 10 years", "need the date"),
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
    assert status(t, date(2031, 1, 1), 40000.0, 5000, 1.0)[1]["passed"]
    nearly = status(Terms("a", mwh=10.0), date(2031, 1, 1), 9996.0, 5000, 1.0)[0]      # 100.0 % as rounded, but not there yet (#1032)
    assert nearly["used_pct"] == 100.0 and not nearly["passed"] and nearly["reached"] == "2031-01-05"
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


def test_a_line_of_spaces_is_refused_at_once():
    import time

    from core.baddata import parse as bad_parse
    t0 = time.monotonic()
    for f in (parse, bad_parse):
        with pytest.raises(ValueError):
            f(" " * 3000 + "x")
    assert parse("   My battery : 10 years, from 15-01-2026")[0].who == "My battery"
    assert time.monotonic() - t0 < 5          # (it took minutes: every way of splitting the spaces was tried, #879)


def test_sample_lines():
    # each battery's sample: a note (nothing tracked), with the day it was added and common terms, that reads once the # goes
    line = sample_line("Garage", date(2025, 6, 5))
    assert line == "# Garage: from 05-06-2025, 10 years, 6000 cycles" and parse(line) == []
    assert parse(line.lstrip("# ")) == [Terms("Garage", date(2025, 6, 5), 10.0, 6000.0)]
    assert line_who(line) == "garage" and line_who("  Shed : 1 MWh") == "shed" and line_who("# a note") is None and line_who("") is None
    text = "Garage: 1 MWh\n#   Shed: from 01-01-2026, 10 years\n# note: anything\nother"
    assert has_line(text, {"shed"}) and has_line(text, {"garage", "x"}) and not has_line(text, {"loft"}) and not has_line("", {"a"})
    # renamed: a line in use, and a note, both follow; others stay as written
    assert renamed(text, "SHED", "Barn") == "Garage: 1 MWh\n# Barn: from 01-01-2026, 10 years\n# note: anything\nother"
    assert renamed("  Garage: 1 MWh", "garage", "Loft") == "  Loft: 1 MWh"
    # a line naming it by part of its old name follows too, when the caller says it is that battery (#566)
    assert renamed("X1: 1 MWh\nY: 2 MWh", "Anker X1", "Garage", lambda who: who == "X1") == "Garage: 1 MWh\nY: 2 MWh"
    # removed: its notes go, a line in use stays (Insights then says no battery is called that)
    assert without_samples(text + "\n# Garage: 5 MWh", {"garage", "shed"}) == "Garage: 1 MWh\n# note: anything\nother"


def test_years_run_by_the_calendar():
    # 10 years from 27-11-2026 end on 27-11-2036, not a day early over three leap days
    yrs = status(Terms("X1", date(2026, 11, 27), 10.0), date(2031, 11, 27), None, 0, None)[0]
    assert yrs["reached"] == "2036-11-27" and yrs["used_pct"] == 50.0
    assert status(Terms("a", date(2024, 2, 29), 1.0), date(2024, 3, 1), None, 0, None)[0]["reached"] == "2025-02-28"
    assert status(Terms("a", date(2026, 1, 31), 2.5), date(2026, 2, 1), None, 0, None)[0]["reached"] == "2028-07-31"
    assert status(Terms("a", date(2026, 8, 31), 0.25), date(2026, 9, 1), None, 0, None)[0]["reached"] == "2026-11-30"


def test_day_first():
    from core.warranty import day_first
    assert day_first("X1: 2026-11-01 to 2026-12-03 13:00 # faulty") == "X1: 01-11-2026 to 03-12-2026 13:00 # faulty"
    assert day_first("a: from 2025-2-1, 10 years") == "a: from 01-02-2025, 10 years"
    # not a real date, part of a longer number, or already day first: left as it is
    assert day_first("a: 2026-13-01; 12026-01-01; 2026-01-01-5; 01-11-2026") == "a: 2026-13-01; 12026-01-01; 2026-01-01-5; 01-11-2026"
    assert day_first("") == ""
