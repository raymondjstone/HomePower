"""What was last known before a restart (#852)."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from core import recent

NOW = datetime(2026, 12, 25, 12, tzinfo=timezone.utc)
CUT = (NOW + timedelta(hours=2), NOW + timedelta(hours=5), "Planned work")
NIGHT = {"night": "2026-12-25", "low": -3.0, "low_for": "weather.home"}
D = "binary_sensor.dispatching"


def _saved(**kw):
    return json.loads(json.dumps({**recent.dump(NOW, 1000.0, {("sensor.car", 1000.0): 990.0, ("switch.x", None): 400.0}, {"input_boolean.e": 1000.0},
                                                2800.0, {"outages": [CUT], "outages_for": "calendar.cuts", **NIGHT}, (D, [CUT[:2]])), **kw}))


def test_a_short_stop_keeps_what_was_known():
    loads, events, storm, w, disp = recent.load(_saved(), NOW + timedelta(minutes=5), 50.0)
    assert loads == {("sensor.car", 1000.0): 40.0, ("switch.x", None): -550.0} and events == {"input_boolean.e": 50.0}
    assert storm == 50 + 1800 - 300 and w == {"outages": [CUT], "outages_for": "calendar.cuts", **NIGHT} and disp == (D, [CUT[:2]])


def test_a_long_stop_keeps_only_the_planned_cuts():
    loads, events, storm, w, disp = recent.load(_saved(), NOW + timedelta(hours=3), 50.0)
    assert loads == {} == events and storm < 50 and w["outages"] == [CUT] and disp[1] == [CUT[:2]]


def test_nothing_or_damage_is_nothing_known():
    empty = ({}, {}, -1e18, {}, ("", []))
    for bad in (None, [], {}, _saved(at="x"), _saved(loads=[1]), _saved(events=None), _saved(storm_s="x"), _saved(storm_s="nan"), _saved(cuts=[["a", "b", "c"]]), _saved(at="2026-12-25"), _saved(night={}, dispatch=1), _saved(night={"low": 1})):
        assert recent.load(bad, NOW, 50.0) == empty
    assert recent.load(_saved(cuts=[["2026-12-26", "2026-12-26T10:00:00+00:00", "x"]]), NOW, 50.0)[3] == NIGHT
    none = recent.dump(NOW, 1000.0, {}, {}, -1e18, {}, ("", []))
    assert none["cuts"] == [] and none["storm_s"] == 0 and recent.load(none, NOW, 50.0)[3] == {}
