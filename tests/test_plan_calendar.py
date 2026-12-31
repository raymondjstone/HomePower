"""The plan as calendar events (core/plan_calendar.py, #290)."""
from datetime import datetime, timedelta, timezone

from core.plan_calendar import CHEAP, EVENT, PlanEvent, between, carried, current, plan_events

T = datetime(2026, 12, 5, 23, 30, tzinfo=timezone.utc)


def iso(h):
    return (T + timedelta(minutes=30 * h)).isoformat()


PREVIEW = {
    "prices": [{"start": iso(i), "end": iso(i + 1), "cheap": i < 4} for i in range(6)] + [{"start": "junk", "end": iso(9), "cheap": True}],
    # as coord_reports.preview_view gives them: source names the schedule (or a goal), via a charge's energy
    "segments": {"a": [{"start": iso(0), "end": iso(1), "mode": "charge", "power_w": 900, "source": "goal plan", "via": "grid"},
                       {"start": iso(1), "end": iso(2), "mode": "charge", "power_w": 900, "source": "goal plan", "via": "grid"},
                       {"start": iso(2), "end": iso(3), "mode": "auto", "power_w": None, "source": ""},
                       {"start": iso(3), "end": iso(4), "mode": "hold", "power_w": None, "source": ""},
                       {"start": iso(4), "end": "x", "mode": "charge"}],
                 "b": [{"start": iso(0), "end": iso(2), "mode": "charge", "power_w": 0, "source": "schedule Sunny", "via": "solar"},
                       {"start": iso(2), "end": iso(3), "mode": "discharge", "power_w": None, "shared_w": 1500, "source": "schedule Evening", "via": ""},
                       {"start": iso(3), "end": iso(4), "mode": "charge", "power_w": 700, "source": "schedule Top-up", "via": "both"},
                       {"start": iso(7), "end": iso(8), "mode": "hold", "power_w": None, "source": "manual override", "via": ""},
                       {"start": iso(5), "end": iso(7), "mode": "discharge", "power_w": 2500, "source": "grid event", "via": ""}]},
    "events": [{"start": iso(5), "end": iso(6)}, {"start": iso(6), "end": iso(7)}, {"start": "?", "end": iso(7)}],
}


def test_events():
    ev = plan_events(PREVIEW, {"a": "A"})
    got = [(e.summary, e.start, e.end) for e in ev]
    assert (CHEAP, T, T + timedelta(hours=2)) in got
    assert ("A: charge", T, T + timedelta(hours=1)) in got and ("A: hold", T + timedelta(hours=1.5), T + timedelta(hours=2)) in got
    assert (EVENT, T + timedelta(hours=2.5), T + timedelta(hours=3.5)) in got
    d = {e.summary: e.description for e in ev}
    assert d["A: charge"] == "A is planned to charge at 900 W (for a goal)"
    assert d["b: discharge"] == "b is planned to discharge (its share of 1500 W) (schedule Evening)"
    b_charges = sorted(e.description for e in ev if e.summary == "b: charge")
    assert b_charges == ["b is planned to charge at 700 W from solar and the grid (schedule Top-up)",
                         "b is planned to charge from spare solar only (schedule Sunny)"], b_charges
    assert d["b: hold"] == "b is planned to hold (manual override)"
    assert len({e.uid for e in ev}) == len(ev) and ev == sorted(ev, key=lambda e: (e.start, e.summary))
    assert plan_events({}, {}) == []
    # a monitor-only battery's say that nothing is sent (#1241), and with no other no battery covers a grid event
    seen = plan_events(PREVIEW, {"a": "A", "b": "B"}, frozenset({"a"}))
    assert {e.summary for e in seen if not e.sent} == {"A: charge", "A: hold"}
    assert {e.summary: e.description for e in seen}["A: charge"] == "A is planned to charge at 900 W (for a goal): monitor-only, so it is sent nothing"
    assert all("cover the house" in e.description for e in seen if e.summary == EVENT)
    assert [e.description for e in plan_events(PREVIEW, {"a": "A"}, frozenset({"a"})) if e.summary == EVENT] == ["A grid event (saving session)"]


def test_between_and_current():
    ev = plan_events(PREVIEW, {})
    assert {e.summary for e in between(ev, T + timedelta(hours=2.5), T + timedelta(hours=3))} == {EVENT}
    assert current(ev, T + timedelta(minutes=10)).summary == "a: charge"          # the soonest to end of those running
    assert current(ev, T + timedelta(hours=2.2)).summary == EVENT                  # nothing running: the next one
    assert current(ev, T + timedelta(hours=9)) is None


def test_cheap_window_without_prices():
    # a "price now" sensor: one priced half-hour, but the cheap window's half-hours are known (#584); both run together
    pv = {"prices": [{"start": iso(0), "end": iso(1), "cheap": True}],
          "cheap": [{"start": iso(i), "end": iso(i + 1)} for i in range(0, 16)] + [{"start": "bad", "end": iso(1)}]}
    ev = [(e.summary, e.start, e.end) for e in plan_events(pv, {})]
    assert ev == [(CHEAP, T, T + timedelta(hours=8))], ev
    assert plan_events({"cheap": None}, {}) == []


def test_an_event_under_way_keeps_its_start_from_one_look_to_the_next():
    from datetime import datetime, timedelta

    t0 = datetime(2026, 12, 29, 1, 29, 6, 512561)
    end, later = t0.replace(hour=5, minute=0, second=0, microsecond=0), t0.replace(hour=5, minute=30)

    def look(now, w=1500, name="A: charge", to=end):
        return [PlanEvent(now, to, name, f"A is planned to charge at {w} W (for a goal)", f"a-charge-{now.isoformat()}"),
                PlanEvent(later, later + timedelta(hours=1), "A: charge", "A is planned to charge", "next")]
    first = look(t0)
    assert carried(first, [], t0) == first
    now = t0 + timedelta(minutes=1)
    assert carried(look(now, 1560), first, now) == first                              # nothing changed, whatever the watts to the last one
    other = carried(look(now, 3000), first, now)[0]
    assert other.start == t0 and "3000 W" in other.description                        # another power: said, still the same event
    assert carried(look(now, name="A: hold"), first, now)[0].start == now             # something else began
    # what followed on from the planned one: its planned start, not the time of the look
    after = end + timedelta(seconds=20)
    planned = [PlanEvent(t0, end, "A: charge", "at 1 W"), PlanEvent(end, end + timedelta(hours=1), "A: charge", "B", "second")]
    got = carried([PlanEvent(after, end + timedelta(hours=1), "A: charge", "B", "x")], planned, after)
    assert [(e.start, e.uid) for e in got] == [(end, "second")]
    # one that ended and began again after a gap is a new one
    again = end + timedelta(minutes=10)
    assert carried([PlanEvent(again, later, "A: charge", "C", "new")], first[:1], again)[0].uid == "new"
