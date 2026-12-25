"""An alert that comes and goes does not flood the phone (#855)."""
from __future__ import annotations

from core.alerts import KEEPS_ON, OFTEN_LASTS_S, Often


def test_a_few_then_that_it_keeps_on_then_only_one_that_lasts():
    o, told = Often(), []
    for i in range(6):
        told.append((o.raised("offline:a", "A is offline", i * 1000.0), o.ended("offline:a")))
    assert told == [("A is offline", True)] * 3 + [("A is offline." + KEEPS_ON, True)] + [(None, False)] * 2
    assert o.raised("offline:b", "B is offline", 6000.0) == "B is offline"           # each battery for itself
    assert o.raised("offline:a", "A is offline", 7000.0) is None and o.lasting(7000.0 + OFTEN_LASTS_S - 1) == []
    assert o.lasting(7000.0 + OFTEN_LASTS_S) == [("offline:a", "A is offline")] and o.lasting(1e6) == []
    assert o.ended("offline:a")                                                       # told by then: also that it is over
    assert o.raised("offline:a", "A is offline", 7000.0 + 2 * 86400) == "A is offline"          # a quiet day: from the start


def test_what_is_always_sent():
    o = Often()
    for key in ("grid:a", "alarm:a", "protect:a", "trial:a", "event_summary"):
        assert [o.raised(key, "m", float(i)) for i in range(9)] == ["m"] * 9 and o.ended(key)
