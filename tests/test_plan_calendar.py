"""The plan as calendar events (core/plan_calendar.py, #290)."""
from datetime import datetime, timedelta, timezone

from core.plan_calendar import CHEAP, EVENT, between, current, plan_events

T = datetime(2026, 12, 5, 23, 30, tzinfo=timezone.utc)


def iso(h):
    return (T + timedelta(minutes=30 * h)).isoformat()


PREVIEW = {
    "prices": [{"start": iso(i), "end": iso(i + 1), "cheap": i < 4} for i in range(6)] + [{"start": "junk", "end": iso(9), "cheap": True}],
    "segments": {"a": [{"start": iso(0), "end": iso(1), "mode": "charge", "power_w": 900, "source": "grid"},
                       {"start": iso(1), "end": iso(2), "mode": "charge", "power_w": 900, "source": "grid"},
                       {"start": iso(2), "end": iso(3), "mode": "auto", "power_w": None, "source": ""},
                       {"start": iso(3), "end": iso(4), "mode": "hold", "power_w": None, "source": ""},
                       {"start": iso(4), "end": "x", "mode": "charge"}],
                 "b": [{"start": iso(0), "end": iso(2), "mode": "charge", "power_w": 0, "source": "solar"},
                       {"start": iso(2), "end": iso(3), "mode": "discharge", "power_w": 500, "source": "both"}]},
    "events": [{"start": iso(5), "end": iso(6)}, {"start": iso(6), "end": iso(7)}, {"start": "?", "end": iso(7)}],
}


def test_events():
    ev = plan_events(PREVIEW, {"a": "A"})
    got = [(e.summary, e.start, e.end) for e in ev]
    assert (CHEAP, T, T + timedelta(hours=2)) in got
    assert ("A: charge", T, T + timedelta(hours=1)) in got and ("A: hold", T + timedelta(hours=1.5), T + timedelta(hours=2)) in got
    assert (EVENT, T + timedelta(hours=2.5), T + timedelta(hours=3.5)) in got
    d = {e.summary: e.description for e in ev}
    assert d["A: charge"] == "A is planned to charge at 900 W" and d["b: charge"] == "b is planned to charge from solar"
    assert d["b: discharge"] == "b is planned to discharge at 500 W from solar and the grid"
    assert len({e.uid for e in ev}) == len(ev) and ev == sorted(ev, key=lambda e: (e.start, e.summary))
    assert plan_events({}, {}) == []


def test_between_and_current():
    ev = plan_events(PREVIEW, {})
    assert {e.summary for e in between(ev, T + timedelta(hours=2.5), T + timedelta(hours=3))} == {EVENT}
    assert current(ev, T + timedelta(minutes=10)).summary == "a: charge"          # the soonest to end of those running
    assert current(ev, T + timedelta(hours=2.2)).summary == EVENT                  # nothing running: the next one
    assert current(ev, T + timedelta(hours=9)) is None
