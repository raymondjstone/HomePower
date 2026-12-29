"""One simulated home whose true flows are known, written into each make's registers: the house's use HomePower works out from the
battery's reading and the grid must be the true one. Registers read with the wrong sign, a part of the solar left out or counted
twice all show here, whatever the driver's own tests take for granted (#995-#997)."""
from __future__ import annotations

import itertools

import pytest
from test_vendor_modbus import FakeModbus, make, run, to_f32, words32
from test_vendor_http import FakeSessy, cfg
from hp.core.models import battery_ac_w
from hp.drivers.alphaess import AlphaEssDriver
from hp.drivers.foxess import FoxEssDriver
from hp.drivers.huawei import HuaweiDriver
from hp.drivers.sessy import SessyDriver
from hp.drivers.sigenergy import SigenergyDriver
from hp.drivers.solaredge import SolarEdgeDriver
from hp.drivers.solax import SolaxDriver
from hp.drivers.solis import SolisDriver
from hp.drivers.sungrow import SungrowDriver
from hp.drivers.sunsynk import MAPS, SunsynkDriver
from hp.drivers.victron import VictronDriver


def le(v):
    return words32(v, "little")


def u16(v):
    return v & 0xFFFF


def regs(cls, bank_values, conn=None, **kw):
    f = FakeModbus()
    for bank, addr, vals in bank_values:
        f.put(bank, addr, vals)
    d, _, _ = make(cls, f, conn, **kw)
    return d


# each: (pv on the battery's inverter, charge (+), another inverter's solar, grid (+ import), house) -> a driver to read
def alpha(pv, bat, ext, grid, house):
    b = [0] * 46
    b[2], b[0x26] = 500, u16(-bat)
    s = [0] * 24
    s[2:4], s[6:8] = words32(pv // 2), words32(pv - pv // 2)
    return regs(AlphaEssDriver, [("h", 0x100, b), ("h", 0x400, [0] * 12 + words32(pv - bat)), ("h", 0x41D, s), ("h", 0xA1, words32(ext))])


def fox(pv, bat, ext, grid, house):
    d = regs(FoxEssDriver, [("h", 31036, [u16(-bat), 200, 50]), ("h", 31002, [pv - 100 if pv else 0, 0, 0, 100 if pv else 0])], {"model": "h3"})
    return d


def huawei(pv, bat, ext, grid, house):
    return regs(HuaweiDriver, [("h", 37000, [2, *words32(bat), 0, 500]), ("h", 32064, words32(pv)), ("h", 37113, words32(-grid))])


def solis(pv, bat, ext, grid, house):
    return regs(SolisDriver, [("i", 33133, [520, 0, 0 if bat >= 0 else 1, 0, 0, 0, 60, 97]), ("i", 33149, words32(abs(bat))), ("i", 33057, words32(pv)),
                              ("i", 33300, [0x0300, 0, 2300, *[0] * 11, *words32(ext)])])


def solaredge(pv, bat, ext, grid, house):
    b = [0] * 26
    b[0:2], b[8:10], b[22:24], b[24:26] = to_f32(23.0), to_f32(float(bat)), to_f32(97.0), to_f32(50.0)
    return regs(SolarEdgeDriver, [("h", 57708, b), ("h", 40100, [u16(pv - bat), 0])])


def sigenergy(pv, bat, ext, grid, house):
    a, b = [0] * 12, [0] * 17
    a[2:4], a[11], b[0:2], b[2:4], b[16] = words32(grid), 500, words32(pv), words32(bat), 1
    return regs(SigenergyDriver, [("i", 30003, a), ("i", 30035, b), ("i", 30194, words32(ext))])


def solax(pv, bat, ext, grid, house):
    return regs(SolaxDriver, [("i", 0x0A, [pv // 2, pv - pv // 2]), ("i", 0x16, [u16(bat), 0, 24, 0, 0, 0, 50]), ("i", 0x46, le(-grid))])


def sungrow(pv, bat, ext, grid, house):
    return regs(SungrowDriver, [("i", 13022, [500, 990, 230]), ("i", 5213, le(-bat)), ("i", 13007, [*le(house), *le(-grid)]), ("i", 5016, le(pv))])


def sunsynk(pv, bat, ext, grid, house):
    m = MAPS["single"]
    return regs(SunsynkDriver, [("h", 0, [2]), ("h", m["soc"], [50]), ("h", m["power"], [u16(-bat)]), ("h", m["volt"], [5200]), ("h", m["temp"], [1250]),
                                ("h", m["grid"], [u16(grid)]), ("h", m["load"], [house]), ("h", m["pv"][0], [pv, 0, 0, 0])])


def victron(pv, bat, ext, grid, house):
    f = regs(SolisDriver, []).client
    for addr, vals in ((808, [ext // 2, 0, 0]), (811, [ext - ext // 2, 0, 0]), (817, [house, 0, 0, u16(grid), 0, 0]), (842, [u16(bat), 50]), (850, [pv]), (2902, [1])):
        f.put("h", addr, vals)
    return VictronDriver(cfg("victron", {}), client=f, vebus=FakeModbus())


def sessy(pv, bat, ext, grid, house):
    s, was = FakeSessy(), FakeSessy.handle

    def handle(method, path, query, body):
        if path == "/api/v1/power/status":
            return 200, {"sessy": {"state_of_charge": 0.5, "power": -bat, "power_setpoint": 0}, "renewable_energy_phase1": {"power": ext}}
        return was(s, method, path, query, body)
    s.handle = handle
    return SessyDriver(cfg("sessy"), s)


# (make, has panels of its own, says what another inverter makes)
MAKES = [(alpha, True, True), (fox, True, False), (huawei, True, False), (solis, True, True), (solaredge, True, False), (sigenergy, True, True),
         (solax, True, False), (sungrow, True, False), (sunsynk, True, False), (victron, True, True), (sessy, False, True)]


@pytest.mark.parametrize("make_it,own,sees", MAKES, ids=lambda v: getattr(v, "__name__", ""))
def test_the_house_figure_is_the_true_one(make_it, own, sees):
    for pv, bat, ext, house in itertools.product((0, 3200), (-1800, 0, 1500), (0, 900), (300, 2600)):
        if (pv and not own) or (ext and not sees):
            continue
        grid = house + bat - pv - ext
        a = run(make_it(pv, bat, ext, grid, house).read())
        case = (pv, bat, ext, house)
        assert a.online and a.power_w == bat and (a.pv_w or 0) == pv and (a.pv_ext_w or 0) == ext, case
        assert a.grid_w in (None, grid) and a.load_w in (None, house), case
        assert grid + battery_ac_w(a) + (a.pv_ext_w or 0) == house, case
