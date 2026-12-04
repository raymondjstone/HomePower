"""Wear-aware sharing and the rest level while away (core/wear.py)."""
from core.wear import full_cycles, rest_target, wear_weights


def test_cycles():
    assert full_cycles(500, 10000) == 50 and full_cycles(5, 0) is None and full_cycles(-1, 10000) is None


def test_weights():
    w = wear_weights({"a": 400.0, "b": 100.0, "c": 100.0}, {})
    assert w["a"] < 1 and w["b"] == w["c"] == 1.0
    assert wear_weights({"a": 5000.0, "b": 0.0, "c": 0.0}, {})["a"] == 0.5                 # never under half
    e = wear_weights({}, {"a": 0.92, "b": 0.80, "c": None})
    assert e["a"] > 1 > e["b"] and e["c"] == 1.0
    assert wear_weights({"a": 300.0, "b": None}, {"a": 0.9}) == {"a": 1.0, "b": 1.0}   # one figure only: nothing to compare
    both = wear_weights({"a": 10.0, "b": 2000.0}, {"a": 0.95, "b": 0.7})
    assert both["a"] == 1.5 and both["b"] == 0.5


def test_rest():
    assert rest_target(90, True, 55) == 55 and rest_target(40, True, 55) == 40
    assert rest_target(90, False, 55) == 90 and rest_target(90, True, 0) == 90
