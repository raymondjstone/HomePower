"""Running an appliance at the cheapest time before a deadline (core/appliance.py)."""
from datetime import datetime, timedelta, timezone

import pytest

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
                 "v": {**r.dump(), "id": "v", "state": "odd"}})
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
