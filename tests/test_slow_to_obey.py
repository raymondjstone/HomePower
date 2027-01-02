"""Batteries that carry out an order only a cycle later: with the same house use the orders settle, and do not take turns (#1384)."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, time

import pytest

from conftest import *  # noqa: F401,F403
from core.engine import DevIn, Settings, World, compute
from core.grid import export_guard
from core.models import Actual, Capabilities, Desired, DeviceConfig, Mode
from core.schedule import ScheduleEntry

T0 = datetime(2026, 1, 5, 12, 0)


class Slow:
    """Does what it was told the cycle before; on its own control it covers what the others leave."""

    def __init__(self, name: str, soc: int = 60, power: float = 0.0, told: float | None = None) -> None:
        self.name, self.soc, self.power, self.order, self.was = name, soc, power, told, told
        self.log: list[float] = []

    def dev(self, new: bool) -> DevIn:
        mode = Mode.AUTO if self.order is None else Mode.HOLD if self.order == 0 else Mode.DISCHARGE if self.order > 0 else Mode.CHARGE
        return DevIn(DeviceConfig(self.name, self.name, "x", Capabilities(10000, 3000, 3000, 10, frozenset(Mode), True), extra={"control_enabled": True}),
                     Actual(online=True, soc=self.soc, power_w=-self.power, mode=mode, set_power_w=abs(int(self.order or 0)) or None), release_pending=self.order is not None,
                     commanded=None if self.order is None else mode, due_w=None if self.order is None or not new else int(self.order))


def run(house: float, batteries: list[Slow], cycles: int, **world) -> None:
    for _ in range(cycles):
        need = house
        for b in sorted(batteries, key=lambda b: b.order is None):         # (those on their own control last)
            b.power = min(3000.0, max(-3000.0, need)) if b.was is None else b.was
            need, b.was = need - b.power, b.order
        r = compute(World(now=T0, devices=[b.dev(True) for b in batteries], grid_w=need, **world))
        for b in batteries:
            if (x := r.wants.get(b.name)) is not None:
                b.order = None if x.mode is Mode.AUTO else 0.0 if x.mode is Mode.HOLD else float(x.power_w or 3000) * (1 if x.mode is Mode.DISCHARGE else -1)
            b.log.append(b.order or 0.0)


def turns(log: list[float]) -> int:
    """How often an order is unlike the last one and like the one before that."""
    return sum(abs(c - b) > 60 and abs(c - a) < abs(c - b) * .6 for a, b, c in zip(log, log[1:], log[2:]))


def test_zero_import_settles_beside_one_on_its_own_control():
    a, b = Slow("a", power=700, told=150), Slow("b")
    a.was = 760.0
    run(2600.0, [a, b], 30, settings=Settings(zero_import_device="a"))
    assert turns(a.log[6:]) == 0 and max(a.log[-5:]) - min(a.log[-5:]) < 1, a.log


def test_zero_import_follows_the_house_at_once_where_nothing_else_covers_it():
    a = Slow("a", told=500.0, power=500)
    run(500.0, [a], 3, settings=Settings(zero_import_device="a"))
    run(2500.0, [a], 1, settings=Settings(zero_import_device="a"))
    assert a.order == 2500.0, a.log


@pytest.mark.parametrize("beside, half_way", [("own", True), ("held", False), ("offline", False), (None, False)])
def test_the_last_order_counts_only_beside_one_that_covers_the_rest(beside, half_way):
    a, b = Slow("a", power=500, told=1000.0), Slow("b", told=None if beside == "own" else 0.0)
    devs = [a.dev(True)] + ([b.dev(False)] if beside else [])
    if beside == "offline":
        devs[1] = replace(devs[1], commanded=None, actual=Actual(online=False))
    told = compute(World(now=T0, devices=devs, grid_w=20.0, settings=Settings(zero_import_device="a"))).wants["a"]
    assert told.power_w == (760 if half_way else 520), told


def test_two_that_sell_at_the_export_limit_do_not_take_turns():
    a, b = Slow("a", soc=64, told=258.0, power=0), Slow("b", soc=97, told=0.0, power=216)
    b.was, a.was = 216.0, 0.0
    run(-900.0, [a, b], 30, settings=Settings(export_discharge=True, export_limit_w=1500), price_now=.25, buyback_price=.1, export_price_now=.3, export_better=True)
    assert turns(a.log[6:]) == 0 == turns(b.log[6:]) and a.log[-1] + b.log[-1] > 400, (a.log, b.log)


@pytest.mark.parametrize("due, cut", [(None, "b"), ({"b": 500.0, "a": 0.0}, "a")])
def test_who_is_trimmed_goes_by_the_newest_orders(due, cut):
    trims, _ = export_guard(-1900.0, 1500, {"a": 500.0, "b": 0.0}, [], {"a": 1000.0, "b": 1000.0}, due=due)
    assert trims[cut] == 0, trims


def test_zero_import_keeps_charging_beside_one_that_gives_and_one_that_stores_its_own_sun():
    """What one gives was taken for what it charges with, as the other one stored the sun in its place: told to charge and let go in turn (#1427)."""
    def dev(name, power, told=None, **actual):
        mode = Mode.AUTO if told is None else Mode.DISCHARGE if told > 0 else Mode.CHARGE
        return DevIn(DeviceConfig(name, name, "x", Capabilities(10000, 3000, 3000, 10, frozenset(Mode), True), extra={"control_enabled": True}),
                     Actual(online=True, soc=60, power_w=power, mode=mode, set_power_w=abs(told) if told else None, **actual),
                     release_pending=told is not None, commanded=None if told is None else mode)
    job = ScheduleEntry("s", frozenset(["a"]), time(0), time(23, 59), Desired(Mode.DISCHARGE, 500))

    def zero(*devs):
        return compute(World(now=T0, devices=list(devs), schedules=[job], grid_w=0.0, settings=Settings(zero_import_device="z"))).wants["z"]
    gives = dev("a", -500, 500)
    assert zero(gives, dev("z", 860), dev("c", 0, pv_w=1500.0)) == Desired(Mode.CHARGE, 360, target_soc=100)      # only the sun, not what the other one gives
    assert zero(gives, dev("z", 360, -360), dev("c", 500, pv_w=1500.0)) == Desired(Mode.CHARGE, 360, target_soc=100)        # ... and it goes on with it
    assert zero(gives, dev("z", 360, -360), dev("c", 0, pv_w=0.0)).mode is not Mode.CHARGE         # no sun is stored: it is what the other one gives
