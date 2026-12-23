"""The vendor Modbus TCP drivers (#455, #458-#461, #463-#465, #467, #468) against a fake device: two register banks (holding
and input), every write logged, and failures by address (an exception reply, or the link dropping)."""
import asyncio

import pytest

from core.models import Capabilities, Desired, DeviceConfig, Mode
from core.reconcile import clamp, diff
from hp.drivers import modbus as modbus_mod
from hp.drivers.modbus import ModbusError, ModbusTcpClient
from hp.drivers.vendor_modbus import VendorModbusDriver, pct, s32, text, u32, words32
from hp.drivers.alphaess import AlphaEssDriver, dispatch_block
from hp.drivers.huawei import HuaweiDriver
from hp.drivers.marstek import MarstekDriver
from hp.drivers.solis import SolisDriver
from hp.drivers.sungrow import SungrowDriver
from hp.drivers.solax import SolaxDriver
from hp.drivers.foxess import FoxEssDriver
from hp.drivers.victron import VictronDriver
from hp.drivers.sunsynk import MAPS, SunsynkDriver, slot_now
from hp.drivers.sigenergy import SigenergyDriver
from hp.drivers.solaredge import SolarEdgeDriver, f32, to_f32, u64

ALL = frozenset(Mode)


def run(c):
    return asyncio.run(c)


class FakeModbus:
    def __init__(self):
        self.h, self.i = {}, {}
        self.writes = []
        self.fail = {}                      # (bank, addr) -> exception code (int) or None (the link drops)
        self.closed = False

    def _get(self, bank, regs, addr, n):
        if (bank, addr) in self.fail:
            code = self.fail[(bank, addr)]
            raise ModbusError("exception" if code else "dropped", code=code, reason=None if code else "no_reply")
        return [regs.get(addr + k, 0) & 0xFFFF for k in range(n)]

    async def read_holding(self, addr, n):
        return self._get("h", self.h, addr, n)

    async def read_input(self, addr, n):
        return self._get("i", self.i, addr, n)

    async def write_multiple(self, addr, values):
        if ("w", addr) in self.fail:
            raise ModbusError("refused", code=self.fail[("w", addr)])
        self.writes.append((addr, list(values)))
        for k, v in enumerate(values):
            self.h[addr + k] = v & 0xFFFF

    async def write_register(self, addr, value):
        await self.write_multiple(addr, [value])

    async def close(self):
        self.closed = True

    def put(self, bank, addr, values):
        regs = self.h if bank == "h" else self.i
        for k, v in enumerate(values):
            regs[addr + k] = v & 0xFFFF


def cfg(driver, conn=None, modes=ALL, max_c=3000, max_d=3000, min_soc=10):
    return DeviceConfig("b", "Battery", driver, Capabilities(10000, max_c, max_d, min_soc, supported_modes=modes),
                        extra={"driver": driver, "connection": {"host": "10.0.0.5", "port": 502, **(conn or {})}})


def make(cls, fake=None, conn=None, modes=ALL, kept=None, vebus=None, **kw):
    fake = fake or FakeModbus()
    saved = []
    d = cls(cfg("x", conn, modes, **kw), client=fake, orig=kept, on_orig=saved.append, **({"vebus": vebus} if vebus else {}))
    return d, fake, saved


# ---------------------------------------------------------------- every driver: what it was told reads back as asked
ROUND_TRIP = [(AlphaEssDriver, {}), (FoxEssDriver, {"model": "h1"}), (FoxEssDriver, {"model": "h3"}), (HuaweiDriver, {}),
              (MarstekDriver, {"model": "e_v3"}), (MarstekDriver, {"model": "e_v12"}), (SigenergyDriver, {}), (SolarEdgeDriver, {}),
              (SolaxDriver, {}), (SolisDriver, {}), (SungrowDriver, {}), (SunsynkDriver, {"model": "single"}),
              (SunsynkDriver, {"model": "three"}), (VictronDriver, {})]


@pytest.mark.parametrize("cls,conn", ROUND_TRIP, ids=lambda x: x.__name__ if isinstance(x, type) else x.get("model", ""))
def test_a_command_is_not_sent_again_for_nothing(cls, conn):
    """#760: whatever the limits set for a battery, a command it took reads back as no difference."""
    for cap in (333, 800, 3680, 10600, 60000):
        fake = FakeModbus()
        fake.put("i", 5627, [50])                                                  # (Sungrow: rated 5 kW)
        fake.put("i", 30003, [7])                                                  # (Sigenergy: remote EMS)
        fake.put("h", MAPS[conn["model"]]["time"] if cls is SunsynkDriver else 60000, [0, 400, 800, 1200, 1600, 2000])
        d, _, _ = make(cls, fake, conn, max_c=cap, max_d=cap, **({"vebus": FakeModbus()} if cls is VictronDriver else {}))
        assert run(d.read()).online
        for mode, w in ((Mode.CHARGE, cap), (Mode.CHARGE, 457), (Mode.CHARGE, None), (Mode.DISCHARGE, cap * 2), (Mode.DISCHARGE, 503),
                        (Mode.HOLD, None), (Mode.AUTO, None)):
            if cls is SolisDriver and mode is Mode.HOLD:
                continue
            want = clamp(Desired(mode, w), max_charge_w=cap, max_discharge_w=cap, min_soc=10)
            run(d.apply(want))
            a = run(d.read())
            assert a.online and diff(want, a) == [], (cls.__name__, cap, mode, w, a.set_power_w)


# ---------------------------------------------------------------- the shared base
def test_helpers():
    assert u32([1, 2]) == 65538 and u32([2, 1], 0, "little") == 65538
    assert s32([0xFFFF, 0xFFFF]) == -1 and words32(-1) == [0xFFFF, 0xFFFF] and words32(65538, "little") == [2, 1]
    assert pct(101) is None and pct(None) is None and pct(50) == 50
    assert text([0x4142, 0]) == "AB" and text([0, 0]) is None


def test_base_contract_and_failures():
    d, fake, saved = make(VendorModbusDriver)
    with pytest.raises(NotImplementedError):
        run(d._read())
    with pytest.raises(NotImplementedError):
        run(d._probe())
    with pytest.raises(NotImplementedError):
        run(d._command(Desired(Mode.AUTO)))
    run(d.close())
    assert fake.closed
    d.remember({"a": 1})
    assert saved == [{"a": 1}] and d.orig == {"a": 1}

    def boom(v):
        raise RuntimeError("disk full")
    d._on_orig = boom
    d.remember(None)                            # a failing save never stops a command
    assert d.orig is None
    with pytest.raises(ValueError):
        run(SolisDriver(cfg("solis", modes=frozenset({Mode.AUTO})), client=fake).apply(Desired(Mode.CHARGE, 100)))


def test_base_builds_its_own_client_with_the_settle_time():
    h = HuaweiDriver(cfg("huawei", {"unit_id": 16}))
    assert isinstance(h.client, ModbusTcpClient) and h.client.settle == 1.5 and h.client.unit == 16
    a = AlphaEssDriver(DeviceConfig("b", "B", "alphaess", Capabilities(1, 1, 1, 0), extra={"connection": {"host": "h"}}))
    assert a.client.unit == 85 and a.client.port == 502


def test_modbus_client_waits_after_connecting_when_asked(monkeypatch):
    slept = []

    class W:
        def write(self, b): pass
        async def drain(self): pass
        def close(self): pass
        async def wait_closed(self): pass

    async def opener(host, port):
        return object(), W()

    async def fake_sleep(s):
        slept.append(s)

    monkeypatch.setattr(modbus_mod.asyncio, "open_connection", opener)
    monkeypatch.setattr(modbus_mod.asyncio, "sleep", fake_sleep)
    c = ModbusTcpClient("h", 502, 1, settle=1.5)

    async def go():
        try:
            await c._txn(b"\x03\x00\x00\x00\x01")
        except Exception:  # noqa: BLE001 - the fake reader answers nothing: only the wait matters here
            pass
    run(go())
    assert 1.5 in slept


def test_optional_and_offline():
    d, fake, _ = make(SolisDriver)
    fake.fail[("i", 33079)] = 2                  # an exception reply: that block is missing on this model
    fake.put("i", 33133, [520, 0, 0, 0, 0, 0, 55, 99])
    a = run(d.read())
    assert a.online and "active_power" not in d.last_quota
    fake.fail[("i", 33079)] = None               # the link drops: the read fails
    a = run(d.read())
    assert not a.online and d.last_error


def test_probe_adds_the_hint():
    d, fake, _ = make(SolisDriver)
    fake.fail[("i", 33133)] = None
    with pytest.raises(ModbusError) as e:
        run(d.probe())
    assert "Zonneplan" in str(e.value)


def test_held_command_is_sent_again(monkeypatch):
    d, fake, _ = make(SolisDriver)
    fake.put("i", 33133, [0] * 8)
    run(d.apply(Desired(Mode.CHARGE, 1000)))
    n = len(fake.writes)
    run(d.renew())
    assert len(fake.writes) == n                      # (not due yet)
    d._sent_at -= 61
    run(d.read())
    assert len(fake.writes) == n                      # reading never writes (#492): the controller renews
    run(d.renew())
    assert len(fake.writes) == n + 3                  # force mode, power, timeout again
    run(d.apply(Desired(Mode.AUTO)))
    assert d._held is None


# ---------------------------------------------------------------- AlphaESS
def test_alphaess():
    d, fake, _ = make(AlphaEssDriver)
    b = [0] * 46
    b[0x02], b[0x1B], b[0x26], b[0x10], b[0x19] = 655, 980, (-1200) & 0xFFFF, 215, 101
    b[0x20:0x24] = [0, 1234, 0, 1000]
    b[0x2C], b[0x2D] = 5000, 5000
    fake.put("h", 0x0100, b)
    fake.put("h", 0x0400, [0] * 12 + [0xFFFF, 0xFE0C])          # -500 W
    a = run(d.read())
    assert a.soc == 65.5 and a.power_w == 1200 and a.ac_w == -500 and a.soh == 98 and a.temp_c == 21.5
    assert a.own_kwh == (123.4, 100.0) and a.mode is Mode.AUTO and a.avail_charge_w == 5000
    run(d.apply(Desired(Mode.CHARGE, 2000, target_soc=90)))
    assert fake.writes[-1] == (0x0880, dispatch_block(-2000, 90, 300))
    a = run(d.read())
    assert a.mode is Mode.CHARGE and a.set_power_w == 2000
    run(d.apply(Desired(Mode.DISCHARGE, 1500)))
    assert run(d.read()).mode is Mode.DISCHARGE
    run(d.apply(Desired(Mode.DISCHARGE, 1500, reserve_soc=30)))
    run(d.apply(Desired(Mode.HOLD)))
    a = run(d.read())
    assert a.mode is Mode.HOLD and a.set_power_w == 0
    run(d.apply(Desired(Mode.AUTO)))
    assert fake.writes[-1] == (0x0880, [0])
    fake.fail[("h", 0x0880)] = 2
    assert run(d.read()).mode is None
    fake.put("h", 0x0743, [0x414C, 0x5048, 0])
    p = run(d.probe())
    assert p["serial"] == "ALPH" and p["capacity_wh"] == 10100 and p["max_charge_w"] == 5000
    b[0x1B] = 0
    fake.put("h", 0x0100, b)
    assert run(d.read()).soh is None
    fake.fail[("h", 0x0743)] = 2
    assert run(d.probe())["serial"] is None


# ---------------------------------------------------------------- Huawei
def test_a_failed_command_never_has_the_old_one_renewed():
    """#491: a hand-back that fails part-way (the stop written, the tidy-up refused) must not leave the forced charge being
    sent again by the renewal: the battery's own timeout ends it, and the controller retries."""
    d, fake, _ = make(HuaweiDriver)
    run(d.apply(Desired(Mode.CHARGE, 2000)))
    fake.fail[("w", 47249)] = 4
    with pytest.raises(ModbusError):
        run(d.apply(Desired(Mode.AUTO)))
    assert fake.h[47100] == 0 and d._held is None
    d._sent_at -= 999
    n = len(fake.writes)
    run(d.renew())
    assert len(fake.writes) == n and fake.h[47100] == 0


def test_huawei():
    d, fake, _ = make(HuaweiDriver)
    fake.put("h", 37000, [2, *words32(800), 0, 512])
    fake.put("h", 37022, [251])
    fake.put("h", 37046, [*words32(5000), *words32(4500)])
    fake.put("h", 37066, [*words32(12345), *words32(10000)])
    fake.put("h", 32064, words32(3200))
    fake.put("h", 37113, words32(-700))
    a = run(d.read())
    assert a.soc == 51.2 and a.power_w == 800 and a.grid_w == 700 and a.pv_w == 3200 and a.temp_c == 25.1
    assert a.mode is Mode.AUTO and a.status == "running" and a.own_kwh == (123.45, 100.0) and a.avail_discharge_w == 4500
    run(d.apply(Desired(Mode.CHARGE, 2000)))
    assert fake.writes[-4:] == [(47247, words32(2000)), (47083, [10]), (47246, [0]), (47100, [1])]
    assert run(d.read()).mode is Mode.CHARGE
    run(d.apply(Desired(Mode.HOLD)))
    a = run(d.read())
    assert a.mode is Mode.HOLD and a.set_power_w == 0
    run(d.apply(Desired(Mode.DISCHARGE, 1500)))
    a = run(d.read())
    assert a.mode is Mode.DISCHARGE and a.set_power_w == 1500
    run(d.apply(Desired(Mode.AUTO)))
    assert fake.writes[-3:] == [(47100, [0]), (47249, [0, 0]), (47083, [0])]
    fake.fail[("h", 37113)] = 2
    assert run(d.read()).grid_w is None
    # two LUNA2000 stacks: the two together, not the first alone (#755)
    fake.put("h", 37760, [430, 0, 2, 0, 0, *words32(-4000)])
    fake.put("h", 37780, [*words32(30000), *words32(20000)])
    a = run(d.read())
    assert a.soc == 43 and a.power_w == -4000 and a.own_kwh == (300, 200) and a.status == "running"
    assert run(d.probe())["power_w"] == -4000
    fake.fail[("h", 37780)] = 2
    assert run(d.read()).own_kwh == (123.45, 100.0)
    fake.fail[("h", 37760)] = 2
    assert run(d.read()).soc == 51.2
    fake.put("h", 37758, words32(10000))
    fake.put("h", 30000, [0x5355, 0x4E32] + [0] * 13 + [0x4142] + [0] * 9)
    p = run(d.probe())
    assert p["model"] == "SUN2" and p["serial"] == "AB" and p["capacity_wh"] == 10000
    fake.fail[("h", 37758)] = fake.fail[("h", 30000)] = 2
    p = run(d.probe())
    assert p["model"] == "SUN2000" and p["serial"] is None and p["capacity_wh"] is None


# ---------------------------------------------------------------- Marstek
@pytest.mark.parametrize("model", ["e_v12", "e_v3", "a", "bogus"])
def test_marstek(model):
    d, fake, _ = make(MarstekDriver, conn={"model": model})
    fake.put("h", 32104, [60])
    fake.put("h", 32102, words32(-400))
    fake.put("h", 32202, words32(380))
    fake.put("h", 34002, [600])
    fake.put("h", 30001, [(-400) & 0xFFFF])
    fake.put("h", 30006, [380])
    fake.put("h", 33000, [*words32(12000), *words32(9000)])
    fake.put("h", 35000, [312])
    a = run(d.read())
    assert a.soc == 60 and a.power_w == -400 and a.ac_w == 380 and a.temp_c == 31.2 and a.own_kwh == (120, 90)
    assert a.mode is Mode.AUTO
    run(d.apply(Desired(Mode.CHARGE, 3000)))
    assert fake.writes[-4:] == [(42000, [0x55AA]), (42021, [0]), (42020, [2500]), (42010, [1])]
    assert (run(d.read()).mode, d.last_quota["rs485_control"]) == (Mode.CHARGE, "on")
    run(d.apply(Desired(Mode.DISCHARGE, 800)))
    assert run(d.read()).set_power_w == 800
    run(d.apply(Desired(Mode.HOLD)))
    assert run(d.read()).mode is Mode.HOLD
    run(d.apply(Desired(Mode.AUTO)))
    assert fake.writes[-2:] == [(42010, [0]), (42000, [0x55BB])]
    fake.fail[("h", 35000)] = 2
    assert run(d.read()).temp_c is None
    fake.put("h", 31000, [0x5645, 0])
    fake.put("h", 32105, [5120])
    p = run(d.probe())
    assert p["serial"] == "VE" and p["capacity_wh"] == 5120 and p["max_charge_w"] == 2500 and "Marstek" in p["model"]
    fake.fail[("h", 31000)] = fake.fail[("h", 32105)] = 2
    assert run(d.probe())["capacity_wh"] is None


def test_marstek_lifetime_counters_are_unsigned():
    """#484: both lifetime counters are unsigned (the discharged one was read signed: a large count showed negative)."""
    d, fake, _ = make(MarstekDriver, conn={"model": "e_v3"})
    fake.put("h", 33000, [0x8000, 0, 0x8000, 0])
    a = run(d.read())
    assert a.own_kwh == (0x80000000 / 100, 0x80000000 / 100) and d.last_quota["discharged"] > 0


# ---------------------------------------------------------------- Solis
def test_solis():
    d, fake, _ = make(SolisDriver, modes=frozenset({Mode.AUTO, Mode.CHARGE, Mode.DISCHARGE}))
    fake.put("i", 33133, [520, (-35) & 0xFFFF, 1, 0, 0, 0, 70, 97])
    fake.put("i", 33149, words32(1800))
    fake.put("i", 33079, words32(-2000))
    fake.put("i", 34351, [405])
    a = run(d.read())
    assert a.soc == 70 and a.power_w == -1800 and a.soh == 97 and a.temp_c == 40.5 and a.mode is Mode.AUTO
    assert d.last_quota["direction"] == "discharging" and d.last_quota["active_power"] == -2000
    fake.put("i", 33133, [520, 35, 0, 0, 0, 0, 70, 0])
    a = run(d.read())
    assert a.power_w == 1800 and a.soh is None
    fake.put("i", 33133, [520, 35, 7, 0, 0, 0, 70, 0])
    assert run(d.read()).power_w is None
    run(d.apply(Desired(Mode.CHARGE, 2345)))
    assert fake.writes[-3:] == [(43135, [1]), (43136, [234]), (43282, [5])]
    a = run(d.read())
    assert a.mode is Mode.CHARGE and a.set_power_w == 2340
    run(d.apply(Desired(Mode.DISCHARGE, 1000)))
    a = run(d.read())
    assert a.mode is Mode.DISCHARGE and a.set_power_w == 1000
    run(d.apply(Desired(Mode.AUTO)))
    assert fake.writes[-1] == (43135, [0])
    fake.fail[("i", 34351)] = 2
    assert run(d.read()).temp_c is None
    p = run(d.probe())
    assert p["model"] == "Solis hybrid" and p["power_w"] is None
    fake.put("i", 33133, [0, 0, 1, 0, 0, 0, 70, 0])
    assert run(d.probe())["power_w"] == -1800
    fake.put("i", 33133, [0, 0, 0, 0, 0, 0, 70, 0])
    assert run(d.probe())["power_w"] == 1800


# ---------------------------------------------------------------- Sungrow
def test_sungrow():
    d, fake, saved = make(SungrowDriver)
    fake.put("i", 13022, [555, 990, 231])
    fake.put("i", 5213, words32(-1500, "little"))
    fake.put("i", 13007, [*words32(900, "little"), *words32(-300, "little")])
    fake.put("i", 5016, words32(4000, "little"))
    fake.put("i", 13040, words32(1234, "little"))
    fake.put("i", 13026, words32(1000, "little"))
    fake.put("h", 13049, [0, 0xCC, 0])
    a = run(d.read())
    assert a.soc == 55.5 and a.power_w == 1500 and a.grid_w == 300 and a.load_w == 900 and a.pv_w == 4000
    assert a.soh == 99 and a.temp_c == 23.1 and a.own_kwh == (123.4, 100) and a.mode is Mode.AUTO
    run(d.apply(Desired(Mode.CHARGE, 2000)))
    assert saved[-1] == {"ems": 0} and fake.writes[-3:] == [(13051, [2000]), (13050, [0xAA]), (13049, [2])]
    a = run(d.read())
    assert a.mode is Mode.CHARGE and a.set_power_w == 2000
    run(d.apply(Desired(Mode.HOLD)))
    assert run(d.read()).mode is Mode.HOLD
    run(d.apply(Desired(Mode.DISCHARGE, 900)))
    assert run(d.read()).mode is Mode.DISCHARGE
    run(d.apply(Desired(Mode.AUTO)))
    assert fake.writes[-2:] == [(13050, [0xCC]), (13049, [0])] and saved[-1] is None
    # forced already when HomePower starts (left over): nothing remembered, Auto goes to self-consumption
    fake.put("h", 13049, [2])
    d2, _, saved2 = make(SungrowDriver, fake)
    run(d2.apply(Desired(Mode.HOLD)))
    assert saved2 == []
    d3, _, _ = make(SungrowDriver, fake, kept={"ems": 3})
    run(d3.apply(Desired(Mode.AUTO)))
    assert fake.writes[-1] == (13049, [3])
    # Auto with nothing remembered and not forced: the user's own EMS mode (external EMS here) is left alone
    n = len(fake.writes)
    d4, _, _ = make(SungrowDriver, fake)
    run(d4.apply(Desired(Mode.AUTO)))
    assert len(fake.writes) == n and fake.h[13049] == 3
    fake.fail[("i", 5213)] = 2
    a = run(d.read())
    assert a.power_w is None
    fake.put("i", 13022, [555, 0, 231])
    assert run(d.read()).soh is None
    fake.put("i", 4989, [0x5341, 0])
    fake.put("h", 33046, [500, 600])
    p = run(d.probe())
    assert p["serial"] == "SA" and p["max_charge_w"] == 5000 and p["max_discharge_w"] == 6000
    fake.fail[("i", 4989)] = fake.fail[("h", 33046)] = 2
    p = run(d.probe())
    assert p["serial"] is None and p["max_charge_w"] is None


# ---------------------------------------------------------------- SolaX
def test_solax():
    d, fake, _ = make(SolaxDriver)
    fake.put("i", 0x0A, [1200, 800])
    fake.put("i", 0x16, [(-600) & 0xFFFF, 0, 24, 0, 0, 0, 77])
    fake.put("i", 0x46, words32(500, "little"))
    a = run(d.read())
    assert a.soc == 77 and a.power_w == -600 and a.pv_w == 2000 and a.grid_w == -500 and a.temp_c == 24 and a.mode is Mode.AUTO
    run(d.apply(Desired(Mode.CHARGE, 2500, target_soc=90)))
    assert fake.writes[-1] == (0x7C, [1, 1, 2500, 0, 0, 0, 180, 90, 0, 0, 0, 0, 0])
    a = run(d.read())
    assert a.mode is Mode.CHARGE and a.set_power_w == 2500
    run(d.apply(Desired(Mode.DISCHARGE, 1000)))
    assert fake.writes[-1][1][2:4] == words32(-1000, "little")
    run(d.apply(Desired(Mode.HOLD)))
    assert run(d.read()).set_power_w == 0
    run(d.apply(Desired(Mode.AUTO)))
    assert fake.writes[-1] == (0x7C, [0] * 13) and run(d.read()).mode is Mode.AUTO
    assert run(d.probe())["model"] == "SolaX Hybrid"


# ---------------------------------------------------------------- FoxESS
@pytest.mark.parametrize("model", ["h1", "h3", "odd"])
def test_foxess(model):
    d, fake, _ = make(FoxEssDriver, conn={"model": model})
    base = 31036 if model == "h3" else 31022
    fake.put("h", base, [(-900) & 0xFFFF, 0, 48])
    a = run(d.read())
    assert a.soc == 48 and a.power_w == 900 and a.mode is Mode.AUTO
    run(d.apply(Desired(Mode.CHARGE, 1500)))
    want = [(-1500) & 0xFFFF] if model != "h3" else words32(-1500)
    assert fake.writes[-3:] == [(44001, [300]), (44002, want), (44000, [1])]
    a = run(d.read())
    assert a.mode is Mode.CHARGE and a.set_power_w == 1500
    run(d.apply(Desired(Mode.DISCHARGE, 700)))
    assert run(d.read()).mode is Mode.DISCHARGE
    run(d.apply(Desired(Mode.HOLD)))
    assert run(d.read()).mode is Mode.HOLD
    run(d.apply(Desired(Mode.AUTO)))
    assert fake.writes[-1] == (44000, [0])
    fake.fail[("h", 44000)] = 2
    assert run(d.read()).mode is None
    assert run(d.probe())["model"].startswith("FoxESS")


def test_sungrow_no_value_and_rated_power():
    """#754: 0x7FFFFFFF is no reading; a forced power above the inverter's rating would be refused."""
    d, fake, _ = make(SungrowDriver, max_c=10600, max_d=10600)
    none = [0xFFFF, 0x7FFF]
    fake.put("i", 13022, [555, 990, 231])
    fake.put("i", 5213, none)
    fake.put("i", 13007, none + none)
    a = run(d.read())
    assert a.online and a.power_w is None and a.grid_w is None and a.load_w is None and a.soc == 55.5
    fake.put("i", 5627, [100])
    run(d.apply(Desired(Mode.CHARGE, 10600)))
    assert (13051, [10000]) in fake.writes
    a = run(d.read())
    assert a.set_power_w == a.set_power_top_w == 10000 and diff(Desired(Mode.CHARGE, 10600), a) == []        # (#760)
    assert [x.field for x in diff(Desired(Mode.CHARGE, 4000), a)] == ["power_w"]
    d2, fake2, _ = make(SungrowDriver, max_c=10600)
    fake2.fail[("i", 5627)] = 2
    run(d2.apply(Desired(Mode.CHARGE, 10600)))
    assert (13051, [10600]) in fake2.writes


# ---------------------------------------------------------------- Victron
def test_victron():
    fake, vebus, saved = FakeModbus(), FakeModbus(), []
    d = VictronDriver(cfg("victron", {"phases": "3"}), client=fake, vebus=vebus, orig=None, on_orig=saved.append)
    fake.put("h", 808, [100, 100, 100])
    fake.put("h", 817, [400, 400, 400, (-50) & 0xFFFF, 0, 0])
    fake.put("h", 842, [(-300) & 0xFFFF, 66])
    fake.put("h", 850, [200])
    fake.put("h", 2902, [1])
    vebus.fail[("h", 23)] = 2                         # no output power from this Multi: every load taken as being on it
    a = run(d.read())
    assert a.soc == 66 and a.power_w == -300 and a.grid_w == -50 and a.pv_w == 500 and a.load_w == 1200 and a.mode is Mode.AUTO
    run(d.apply(Desired(Mode.CHARGE, 1500)))
    assert saved[-1] == {"ess_mode": 1}
    assert vebus.writes == [(37, [733]), (40, [733]), (41, [733])] and fake.writes[-1] == (2902, [3])
    a = run(d.read())
    assert a.mode is Mode.CHARGE and a.set_power_w == 1500 and d.last_quota["setpoint"] == 2199
    run(d.apply(Desired(Mode.HOLD)))
    assert run(d.read()).set_power_w == 0
    run(d.apply(Desired(Mode.DISCHARGE, 3000)))
    assert vebus.writes[-1] == (41, [(-766) & 0xFFFF])        # (-3000 + 1200 load - 500 solar) / 3
    d._held = None
    assert run(d.read()).mode is Mode.HOLD            # left over from before a restart: HomePower's, so handed back
    kept, d.orig = d.orig, None
    assert run(d.read()).mode is None                 # external, but not by HomePower: unknown
    d.orig = kept
    run(d.apply(Desired(Mode.AUTO)))
    assert vebus.writes[-3:] == [(37, [0]), (40, [0]), (41, [0])] and fake.writes[-1] == (2902, [1]) and saved[-1] is None
    # Auto with nothing remembered: external control goes to mode 1; a mode HomePower never changed is left as it is
    fake.put("h", 2902, [3])
    n = len(fake.writes)
    run(d.apply(Desired(Mode.AUTO)))
    assert fake.writes[n:] == [(2902, [1])]
    fake.put("h", 2902, [2])
    n = len(fake.writes)
    run(d.apply(Desired(Mode.AUTO)))
    assert len(fake.writes) == n and fake.h[2902] == 2
    fake.fail[("h", 850)] = 2
    p = run(d.probe())
    assert p["pv_w"] == 300 and p["model"] == "Victron ESS (GX)"
    run(d.close())
    assert vebus.closed and fake.closed
    v1 = VictronDriver(cfg("victron", {"vebus_unit": 228}))
    assert v1.phases == 1 and v1.vebus.unit == 228


def test_victron_leaves_what_is_on_the_grid_side_out_of_the_setpoint():
    """#753: loads and solar wired before the Multi do not go through it; solar there still counts as solar."""
    fake, vebus = FakeModbus(), FakeModbus()
    d = VictronDriver(cfg("victron", {}), client=fake, vebus=vebus)
    fake.put("h", 811, [1000, 0, 0])
    fake.put("h", 817, [1800, 0, 0, 500, 0, 0])       # 1500 W of it on the grid side, 300 W on the output
    fake.put("h", 842, [0, 50])
    fake.put("h", 850, [200])
    fake.put("h", 2902, [1])
    vebus.put("h", 23, [30, 0, 0])
    assert run(d.read()).pv_w == 1200 and d.last_quota["pv_grid"] == 1000
    run(d.apply(Desired(Mode.CHARGE, 2000)))
    assert vebus.writes[-1] == (37, [2100])           # 2000 + 300 - 200
    vebus.put("h", 23, [(-40) & 0xFFFF, 0, 0])        # solar on the output gives 400 W more than its loads take
    run(d.apply(Desired(Mode.DISCHARGE, 1000)))
    assert vebus.writes[-1] == (37, [(-1600) & 0xFFFF])


# ---------------------------------------------------------------- SolarEdge
def _se_battery(fake, soe=55.0, power=-800.0):
    b = [0] * 26
    b[0:2], b[8:10], b[22:24], b[24:26] = to_f32(23.5), to_f32(power), to_f32(97.0), to_f32(soe)
    b[10:14] = [*words32(120000, "little"), 0, 0]
    b[14:18] = [*words32(150000, "little"), 0, 0]
    fake.put("h", 57708, b)


def test_solaredge_two_batteries_are_one():
    """#755: storage control steers every battery of the inverter, so all of them are read."""
    d, fake, _ = make(SolarEdgeDriver)
    fake.fail[("h", 57666 + 768)] = 2                    # no third
    _se_battery(fake, soe=40.0, power=-1000.0)
    first = [fake.h[57708 + k] for k in range(26)]
    _se_battery(fake, soe=70.0, power=-500.0)
    fake.put("h", 57708 + 256, [fake.h[57708 + k] for k in range(26)])
    fake.put("h", 57708, first)
    info = [0] * 56
    info[50:52], info[52:54], info[54:56] = to_f32(10000.0), to_f32(5000.0), to_f32(5000.0)
    fake.put("h", 57616, info)
    fake.put("h", 57666 + 256, [*to_f32(5000.0), *to_f32(2500.0), *to_f32(2500.0)])
    p = run(d.probe())
    assert p["capacity_wh"] == 15000 and p["max_charge_w"] == 7500 and p["max_discharge_w"] == 7500 and p["power_w"] == -1500
    a = run(d.read())
    assert a.soc == 50 and a.power_w == -1500 and a.own_kwh == (300, 240)       # (40 % of 10 kWh + 70 % of 5 kWh) / 15
    fake.fail[("h", 57708 + 256)] = 2                    # the second not answering for a moment
    a = run(d.read())
    assert a.soc == 40 and a.own_kwh is None


def test_solaredge_float_helpers():
    assert f32(to_f32(1.5)) == 1.5 and f32([0, 0x7FC0]) is None
    assert u64([1, 0, 1, 0]) == (1 << 32) + 1


def test_solaredge():
    d, fake, saved = make(SolarEdgeDriver)
    _se_battery(fake)
    fake.put("h", 57348, [1, 0, 0, 0, 0, 0, 7, *words32(60, "little"), 0])
    a = run(d.read())
    assert a.soc == 55 and a.power_w == -800 and a.temp_c == 23.5 and a.soh == 97 and a.own_kwh == (150, 120) and a.mode is Mode.AUTO
    run(d.apply(Desired(Mode.CHARGE, 2000)))
    assert saved[-1] == {"control": 1, "policy": 0, "default": 7, "timeout": 60}
    assert (57349, [1]) in fake.writes and fake.writes[-1] == (57357, [3])
    assert fake.writes.index((57348, [4])) < fake.writes.index((57357, [3]))          # remote control first
    a = run(d.read())
    assert a.mode is Mode.CHARGE and a.set_power_w == 2000
    n = len(fake.writes)
    run(d.apply(Desired(Mode.CHARGE, 2000)))              # nothing changed: only the timeout (it restarts the clock)
    assert fake.writes[n:] == [(57355, words32(3600, "little"))]
    run(d.apply(Desired(Mode.DISCHARGE, 1500)))
    a = run(d.read())
    assert a.mode is Mode.DISCHARGE and a.set_power_w == 1500
    run(d.apply(Desired(Mode.HOLD)))
    a = run(d.read())
    assert a.mode is Mode.HOLD and a.set_power_w == 0
    fake.put("h", 57357, [5])
    assert run(d.read()).mode is Mode.AUTO              # a command mode HomePower does not use
    run(d.apply(Desired(Mode.AUTO)))
    assert fake.writes[-1] == (57348, [1]) and (57349, [0]) in fake.writes and saved[-1] is None
    n = len(fake.writes)
    run(d.apply(Desired(Mode.AUTO)))                     # not in remote control: nothing to undo
    assert len(fake.writes) == n
    d2, _, _ = make(SolarEdgeDriver, fake, kept={"control": 4})
    fake.put("h", 57348, [4])
    run(d2.apply(Desired(Mode.AUTO)))
    assert fake.writes[-1] == (57348, [1])              # (never back into remote control)
    _se_battery(fake, soe=55.0)
    b = fake.h
    for k, v in enumerate(to_f32(0.0)):
        b[57730 + k] = v
    assert run(d.read()).soh is None
    info = [0] * 56
    info[0:2] = [0x4C47, 0]
    info[32:34] = [0x5331, 0]
    info[50:52], info[52:54], info[54:56] = to_f32(9700.0), to_f32(5000.0), to_f32(5000.0)
    fake.put("h", 57616, info)
    p = run(d.probe())
    assert p["model"] == "LG" and p["serial"] == "S1" and p["capacity_wh"] == 9700 and p["max_discharge_w"] == 5000
    fake.put("h", 57616, [0] * 56)
    p = run(d.probe())
    assert p["model"] == "SolarEdge battery" and p["capacity_wh"] is None
    fake.fail[("h", 57616)] = 2
    assert run(d.probe())["model"] == "SolarEdge battery"


# ---------------------------------------------------------------- Sunsynk / Deye
def _ss(fake, fam="single", soc=50, hhmm=(10, 30)):
    m = MAPS[fam]
    fake.put("h", 0, [0x0003 if fam == "single" else 0x0005])
    fake.put("h", m["soc"], [soc])
    fake.put("h", m["power"], [(-500) & 0xFFFF])
    fake.put("h", m["volt"], [5200])
    fake.put("h", m["temp"], [1250])
    fake.put("h", m["grid"], [300])
    fake.put("h", m["load"], [900])
    fake.put("h", m["pv"][0], [400])
    fake.put("h", m["pv"][1], [100])
    fake.put("h", m["charged"], words32(1234, "little"))
    fake.put("h", m["discharged"], words32(1000, "little"))
    fake.put("h", m["time"], [0, 600, 1000, 1600, 2000, 2300])
    fake.put("h", m["pcap"], [20] * 6)
    fake.put("h", m["ppow"], [5000] * 6)
    fake.put("h", 22, [0x1A0C, (12 << 8) | hhmm[0], hhmm[1] << 8])


def test_slot_now():
    times = [0, 600, 1000, 1600, 2000, 2300]
    assert slot_now(times, 1030) == 2 and slot_now(times, 2330) == 5 and slot_now(times, 0) == 0
    assert slot_now([100, 600, 1000, 1600, 2000, 2300], 30) == 5        # before the day's first start: last slot


@pytest.mark.parametrize("fam", ["single", "three"])
def test_sunsynk_reads_and_hands_back(fam):
    d, fake, saved = make(SunsynkDriver, min_soc=15)
    _ss(fake, fam)
    m = MAPS[fam]
    a = run(d.read())
    assert a.soc == 50 and a.power_w == 500 and a.grid_w == 300 and a.load_w == 900 and a.pv_w == 500 and a.temp_c == 25
    assert a.own_kwh == (123.4, 100) and a.mode is Mode.AUTO and d.last_quota["slot"] == 3
    before = {k: v for k, v in fake.h.items()}
    run(d.apply(Desired(Mode.HOLD)))
    assert fake.h[m["pcap"] + 2] == 50 and fake.h[m["timer"]] & 1 and saved[-1]["held"] == {"slot": 2, "mode": "hold", "watts": 0}
    a = run(d.read())
    assert a.mode is Mode.HOLD and a.set_power_w == 0
    run(d.apply(Desired(Mode.CHARGE, 2600, target_soc=90)))
    assert fake.h[m["pcap"] + 2] == 90 and fake.h[m["pflag"] + 2] & 1 and fake.h[m["grid_en"]] & 1 and fake.h[m["grid_amps"]] == 50
    assert run(d.read()).mode is Mode.CHARGE
    run(d.apply(Desired(Mode.DISCHARGE, 3000, reserve_soc=25)))
    assert fake.h.get(m["load_limit"], 0) == 0 and fake.h[m["ppow"] + 2] == 3000 and fake.h[m["pcap"] + 2] == 25
    assert fake.h[m["pflag"] + 2] & m["sell"] and not fake.h[m["pflag"] + 2] & 1
    run(d.apply(Desired(Mode.DISCHARGE, 3000)))
    assert fake.h[m["pcap"] + 2] == 15
    run(d.apply(Desired(Mode.AUTO)))
    assert all(fake.h.get(k, 0) == before.get(k, 0) for k in range(m["block"], m["block"] + 50)) and saved[-1] is None


def test_sunsynk_moves_with_the_slot_and_detects():
    d, fake, saved = make(SunsynkDriver)
    _ss(fake)
    m = MAPS["single"]
    run(d.apply(Desired(Mode.HOLD)))
    assert fake.h[m["pcap"] + 2] == 50
    fake.put("h", 22, [0x1A0C, (12 << 8) | 16, 5 << 8])       # 16:05: the next slot is in force
    a = run(d.read())
    assert a.mode is Mode.AUTO and fake.h[m["pcap"] + 2] == 20 and d.orig is None      # the user's own slot back
    # charge with no reading yet: a voltage and charge level are assumed
    d2, fake2, _ = make(SunsynkDriver, conn={"model": "single"})
    _ss(fake2)
    fake2.fail[("h", 22)] = 2                                 # no clock: this machine's
    run(d2.apply(Desired(Mode.CHARGE, 1000)))
    run(d2.apply(Desired(Mode.HOLD)))
    d3, fake3, _ = make(SunsynkDriver)
    _ss(fake3)
    fake3.put("h", 0, [0x0006])
    a = run(d3.read())
    assert not a.online and "high-voltage" in d3.last_error
    p = run(make(SunsynkDriver, fake)[0].probe())
    assert p["model"].endswith("(single-phase)") and p["serial"] is None and p["power_w"] == 500
    fake.put("h", 3, [0x4142, 0x4344, 0, 0, 0])
    _ss(fake, "three")
    p = run(make(SunsynkDriver, fake)[0].probe())
    assert p["serial"] == "ABCD" and "three-phase" in p["model"]
    fake.fail[("h", 3)] = 2
    assert run(make(SunsynkDriver, fake)[0].probe())["serial"] is None
    d4, fake4, _ = make(SunsynkDriver, kept={"regs": {}, "held": "junk"})
    _ss(fake4)
    assert run(d4.read()).mode is Mode.AUTO and d4.orig is None


def test_sunsynk_hands_back_only_what_it_changed():
    """#469: a setting changed in the inverter's menu while HomePower held the battery is the user's, and stays."""
    d, fake, saved = make(SunsynkDriver)
    _ss(fake)
    m = MAPS["single"]
    fake.put("h", m["load_limit"], [2])
    run(d.apply(Desired(Mode.DISCHARGE, 2000)))
    assert fake.h[m["load_limit"]] == 0 and m["load_limit"] in saved[-1]["touched"]
    fake.put("h", m["pcap"] + 4, [77])                        # the user changes another slot meanwhile
    run(d.apply(Desired(Mode.HOLD)))                          # (the load limit HomePower set goes back first)
    assert fake.h[m["load_limit"]] == 2 and fake.h[m["pcap"] + 4] == 77
    run(d.apply(Desired(Mode.AUTO)))
    assert fake.h[m["pcap"] + 2] == 20 and fake.h[m["pcap"] + 4] == 77 and fake.h[m["timer"]] == 0


def test_sunsynk_three_phase_switches_on_today():
    """#480: on the three-phase models register 146 also has a bit per weekday; today's must be on for the slot to apply."""
    d, fake, _ = make(SunsynkDriver)
    _ss(fake, "three")                                        # 2026-12-12 (YY 0x1A, month 12, day 12): a Saturday
    m = MAPS["three"]
    run(d.apply(Desired(Mode.HOLD)))
    assert fake.h[m["timer"]] == 0xFF                         # every weekday, not only today's (#485: a slot past midnight)
    run(d.apply(Desired(Mode.AUTO)))
    assert fake.h[m["timer"]] == 0
    d2, fake2, _ = make(SunsynkDriver)
    _ss(fake2)
    run(d2.apply(Desired(Mode.HOLD)))
    assert fake2.h[MAPS["single"]["timer"]] == 1              # (single-phase: no weekday bits)


# ---------------------------------------------------------------- Sigenergy (#482)
def test_sigenergy():
    d, fake, saved = make(SigenergyDriver)
    assert SigenergyDriver.UNIT == 247
    a = [0] * 12
    a[0], a[2:4], a[11] = 0, words32(-400), 655
    fake.put("i", 30003, a)
    b = [0] * 17
    b[0:2], b[2:4], b[12:14], b[14:16], b[16] = words32(3000), words32(-1200), words32(5000), words32(4800), 1
    fake.put("i", 30035, b)
    fake.put("i", 30087, [985])
    fake.put("i", 30200, [0, 0, 0, 12345, 0, 0, 0, 10000])
    fake.put("h", 40029, [0, 0, 2, *words32(6000), *words32(6000)])
    r = run(d.read())
    assert r.soc == 65.5 and r.power_w == -1200 and r.grid_w == -400 and r.pv_w == 3000 and r.soh == 98.5
    assert r.own_kwh == (123.45, 100.0) and r.mode is Mode.AUTO and r.status == "running" and r.avail_charge_w == 5000
    run(d.apply(Desired(Mode.CHARGE, 2500)))
    assert saved[-1] == {"enable": 0, "control": 2, "charge_limit": 6000, "discharge_limit": 6000}
    assert fake.writes[-3:] == [(40032, words32(2500)), (40029, [1]), (40031, [3])]
    fake.put("i", 30003, [7])                               # the plant reports remote EMS now
    r = run(d.read())
    assert r.mode is Mode.CHARGE and r.set_power_w == 2500
    run(d.apply(Desired(Mode.DISCHARGE, 3000)))
    assert fake.writes[-2:] == [(40034, words32(3000)), (40031, [6])]       # (remote EMS already on)
    r = run(d.read())
    assert r.mode is Mode.DISCHARGE and r.set_power_w == 3000
    run(d.apply(Desired(Mode.HOLD)))
    r = run(d.read())
    assert r.mode is Mode.HOLD and r.set_power_w == 0
    fake.put("h", 40031, [0])
    assert run(d.read()).mode is None
    run(d.apply(Desired(Mode.AUTO)))
    assert fake.writes[-4:] == [(40032, words32(6000)), (40034, words32(6000)), (40031, [2]), (40029, [0])] and saved[-1] is None
    n = len(fake.writes)
    fake.put("h", 40029, [0])
    run(d.apply(Desired(Mode.AUTO)))                        # not in remote EMS, nothing saved: nothing sent
    assert len(fake.writes) == n
    fake.put("h", 40029, [1])
    run(d.apply(Desired(Mode.AUTO)))                        # remote EMS left on by someone, nothing saved: switched off
    assert fake.writes[-1] == (40029, [0])
    fake.fail[("i", 30087)] = fake.fail[("i", 30200)] = 2
    r = run(d.read())
    assert r.soh is None and r.own_kwh is None
    fake.put("i", 30068, [*words32(8000), *words32(7000)])
    fake.put("i", 30083, words32(1600))
    p = run(d.probe())
    assert p["capacity_wh"] == 16000 and p["max_charge_w"] == 8000 and p["max_discharge_w"] == 7000 and p["power_w"] == -1200
    fake.put("i", 30068, [0, 0, 0, 0])
    fake.put("i", 30083, [0, 0])
    p = run(d.probe())
    assert p["capacity_wh"] is None and p["max_charge_w"] is None and p["max_discharge_w"] is None
    fake.fail[("i", 30068)] = fake.fail[("i", 30083)] = 2
    assert run(d.probe())["capacity_wh"] is None


def test_sunsynk_without_its_clock_goes_by_home_assistants(monkeypatch):
    """The system's zone can be UTC inside a container: the slot must still be the local one."""
    from hp.drivers import sunsynk
    d, _, _ = make(SunsynkDriver)

    async def none(*a):
        return None
    monkeypatch.setattr(d, "optional", none)
    monkeypatch.setattr(sunsynk, "stamp", lambda: "2026-07-01 00:35:10")
    assert run(d._clock()) == 35


@pytest.mark.parametrize("scale", [1, 10, 100, 250])
def test_a_register_maps_coarse_set_point_reads_back_as_what_was_asked(scale):
    """A set point in 100 W steps holds 1200 W for 1250 W asked: the command was followed, not to be sent again for ever (#737)."""
    from hp.core.reconcile import diff
    from hp.drivers.modbus_generic import GenericModbusDriver

    m = {"soc": {"addr": 1}, "power": {"addr": 2, "type": "i16"}, "mode": {"addr": 20, "control_value": 3, "auto_value": 0},
         "setpoint": {"addr": 10, "type": "i16", "scale": scale, "positive_is": "charge"}}
    d = GenericModbusDriver(cfg("modbus", {"map": m}), client=FakeModbus())
    for mode in (Mode.CHARGE, Mode.DISCHARGE):
        for w in range(300, 3000, 37):
            run(d.apply(Desired(mode, w)))
            assert diff(Desired(mode, w), run(d.read())) == [], (mode, w)
    assert diff(Desired(Mode.CHARGE, 2900), run(d.read()))              # (the other way, or another power, is still a difference)
    run(d.apply(Desired(Mode.AUTO)))
    assert run(d.read()).set_power_step_w is None
