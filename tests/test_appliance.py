"""Running an appliance at the cheapest time before a deadline (core/appliance.py)."""
from datetime import datetime, timedelta, timezone

import pytest

from core import appliance as ap
from core.appliance import Run, cheap_slots, cheapest_start, due, load, prune
from core.rates import Slot

T0 = datetime(2026, 12, 3, 20, 10, tzinfo=timezone.utc)


def slots(prices, start=datetime(2026, 12, 3, 20, 0, tzinfo=timezone.utc)):
    return [Slot(start + timedelta(minutes=30 * i), start + timedelta(minutes=30 * (i + 1)), p) for i, p in enumerate(prices)]


def test_picks_the_cheapest_run_before_the_deadline():
    sl = slots([0.30, 0.30, 0.30, 0.30, 0.10, 0.08, 0.09, 0.30, 0.30])
    start, price = cheapest_start(sl, T0, T0 + timedelta(hours=4), 60)
    assert start == datetime(2026, 12, 3, 22, 30, tzinfo=timezone.utc) and price == 0.085
    # the deadline cuts it short: the best run that still fits
    start, _ = cheapest_start(sl, T0, datetime(2026, 12, 3, 22, 45, tzinfo=timezone.utc), 60)
    assert start <= datetime(2026, 12, 3, 21, 45, tzinfo=timezone.utc)


def test_a_run_not_a_whole_number_of_slots_may_be_cheapest_ending_on_an_edge():
    """#325: 20 / 5 / 30 from 20:00: a 45-minute run is cheapest from 20:15 (ending as the cheap half-hour ends), not from
    either slot's start; and one that must end by a deadline inside a slot may end exactly at it."""
    sl = slots([0.20, 0.05, 0.30])
    start, price = cheapest_start(sl, T0.replace(minute=0), T0.replace(minute=0) + timedelta(hours=2), 45)
    assert start == T0.replace(minute=15) and price == 0.1
    sl = slots([0.30, 0.30, 0.05, 0.30])
    start, price = cheapest_start(sl, T0.replace(minute=0), T0.replace(hour=21, minute=20), 45)     # (ends 21:20 at the latest)
    assert start == T0.replace(hour=20, minute=35) and price == round((25 * 0.30 + 20 * 0.05) / 45, 4)


def test_what_a_run_costs_at_a_time():
    known = slots([.3, .1, .2])
    assert ap.run_price(known, known[1].start, 60) == pytest.approx(.15) and ap.run_price(known, known[1].start, 90) is None


def test_no_prices_and_no_time():
    assert cheapest_start([], T0, T0 + timedelta(hours=5), 60) == (T0, None)
    with pytest.raises(ValueError):
        cheapest_start([], T0, T0 + timedelta(minutes=30), 60)


def test_runs_go_on_off_and_are_pruned():
    r = Run("r", "switch.dw", 60, (T0 + timedelta(hours=5)).isoformat(), (T0 + timedelta(hours=1)).isoformat(), 0.1)
    assert due(r, T0) is None and due(r, T0 + timedelta(hours=1)) == "on"
    assert due(r, T0 + timedelta(hours=4, minutes=30)) == "missed"                  # too late to finish by the deadline
    r.state = "running"
    assert due(r, T0 + timedelta(hours=1, minutes=30)) is None and due(r, T0 + timedelta(hours=2)) == "off"
    r.switch_off = False
    assert due(r, T0 + timedelta(hours=3)) == "finish"                              # left on: just over
    runs = load({"r": r.dump(), "x": {**r.dump(), "id": "y"}, "z": {"id": "z"}, "w": {**r.dump(), "id": "w", "start": "bad"},
                 "v": {**r.dump(), "id": "v", "state": "odd"}, "n": {**r.dump(), "id": "n", "by": "2026-12-19T10:00:00"},
                 "m": {**r.dump(), "id": "m", "minutes": True}, "p": {**r.dump(), "id": "p", "price": "cheap"},
                 "q": {**r.dump(), "id": "q", "price": float("nan")}, "e": {**r.dump(), "id": "e", "entity_id": 5}})
    assert set(runs) == {"r"} and load(None) == {}
    runs["r"].state = "done"
    prune(runs, T0 + timedelta(hours=10))
    assert "r" in runs
    prune(runs, T0 + timedelta(hours=30))
    assert runs == {}


def test_no_prices_but_cheap_hours():
    cheap = lambda t: t.hour < 5 or t.hour >= 23                                    # 23:00-05:00 cheap
    sl = cheap_slots(T0, T0 + timedelta(hours=10), cheap)
    assert sl[0].start == T0 and sl[0].end == T0.replace(minute=30) and sl[-1].end == T0 + timedelta(hours=10)
    start, price = cheapest_start(sl, T0, T0 + timedelta(hours=10), 60)
    assert start == T0.replace(hour=23, minute=0) and price == 0.0


def test_a_run_on_the_nights_the_clocks_change_lasts_as_long_as_it_says():
    from datetime import datetime, time, timedelta, timezone
    from zoneinfo import ZoneInfo
    from core.appliance import Run, cheap_slots, cheapest_start, due

    L, utc = ZoneInfo("Europe/London"), timezone.utc
    for month, day, real_h in ((3, 28, 2.8333), (10, 31, 4.8333)):      # 00:10-04:00 local: 1 h shorter, 1 h longer in real time
        now, by = datetime(2027, month, day, 0, 10, tzinfo=L), datetime(2027, month, day, 4, 0, tzinfo=L)
        sl = cheap_slots(now, by, lambda t: time(0, 30) <= t < time(3, 30))
        spans = [(s.end.astimezone(utc) - s.start.astimezone(utc)).total_seconds() for s in sl]
        assert all(x > 0 for x in spans) and abs(sum(spans) / 3600 - real_h) < 1e-3, (month, spans)
        assert all(s.start.tzinfo is L for s in sl), "slots in local time"
        start, price = cheapest_start(sl, now, by, 120)
        assert start == datetime(2027, month, day, 0, 30, tzinfo=L) and price == 0.0, (start, price)
        run = Run(id="r", entity_id="switch.dw", minutes=120, by=by.isoformat(), start=start.isoformat(), price=0.0, state="running")
        off_at = start.astimezone(utc) + timedelta(minutes=120)          # two real hours after it started
        assert due(run, (off_at - timedelta(minutes=1)).astimezone(L)) is None, "still running an hour of wall clock 'later'"
        assert due(run, off_at.astimezone(L)) == "off"
    # spring: a 3-hour run from 00:30 cannot end by 03:00 local (only 1.5 real hours away)
    import pytest
    with pytest.raises(ValueError):
        cheapest_start([], datetime(2027, 3, 28, 0, 30, tzinfo=L), datetime(2027, 3, 28, 3, 0, tzinfo=L), 180)


def test_a_switch_that_will_not_go_off_is_tried_again_then_given_up():
    r = Run("r", "switch.immersion", 60, (T0 + timedelta(hours=5)).isoformat(), (T0 + timedelta(hours=1)).isoformat(), 0.1,
            state="stopping")
    assert due(r, T0 + timedelta(hours=1, minutes=10)) == "off"                    # cancelled early: still to go off
    assert due(r, T0 + timedelta(hours=16)) == "off"                               # within 12 hours of the deadline
    assert due(r, T0 + timedelta(hours=17, minutes=1)) == "give_up"
    assert load({"r": r.dump()})["r"].state == "stopping"                           # kept over a restart


def test_a_run_switched_on_late_still_runs_its_whole_length():
    from datetime import datetime, timedelta, timezone
    t0 = datetime(2026, 12, 4, 2, 0, tzinfo=timezone.utc)
    run = ap.Run("r1", "switch.dw", 60, (t0 + timedelta(minutes=90)).isoformat(), t0.isoformat(), 0.1)
    late = t0 + timedelta(minutes=35)                          # Home Assistant was restarting at 02:00
    assert ap.due(run, late) == "on"
    ap.started(run, late)
    assert run.state == "running" and ap.due(run, t0 + timedelta(minutes=60)) is None    # not cut short at 03:00
    assert ap.due(run, late + timedelta(minutes=60)) == "off"
    on_time = ap.Run("r2", "switch.dw", 60, run.by, t0.isoformat(), 0.1)
    ap.started(on_time, t0 - timedelta(seconds=5))              # (a cycle a moment early never moves the start back)
    assert on_time.start == t0.isoformat()


def test_only_the_newest_finished_runs_are_kept():
    """An automation that cancels and plans again every few minutes must not fill the page (#1278). Runs still to come all stay."""
    by = (T0 + timedelta(hours=9)).isoformat()
    runs = {str(n): Run(str(n), "switch.x", 60, by, T0.isoformat(), None, state="waiting" if n % 10 == 0 else "failed" if n % 3 else "done") for n in range(100)}
    prune(runs, T0)
    over = [k for k, r in runs.items() if r.state != "waiting"]
    assert over == [str(n) for n in range(100) if n % 10][-20:] and sum(r.state == "waiting" for r in runs.values()) == 10
