"""The vendor Modbus TCP drivers (#455, #458-#461, #463-#465, #467, #468) against a fake device: two register banks (holding
and input), every write logged, and failures by address (an exception reply, or the link dropping)."""
from dataclasses import replace

import pytest

from one_loop import run
from core.models import Capabilities, Desired, DeviceConfig, Mode
from core.reconcile import clamp, diff
from hp.drivers import modbus as modbus_mod
from hp.drivers.modbus import ModbusError, ModbusTcpClient
from hp.drivers.vendor_modbus import VendorModbusDriver, ac_side, pct, s16, s32, text, u32, words32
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


@pytest.mark.parametrize("cls,addr,forced,first,then", [(SungrowDriver, 13049, 2, 0, 3), (SolarEdgeDriver, 57348, 4, 1, 2),
                                                               (VictronDriver, 2902, 3, 1, 2)])
def test_the_mode_chosen_last_goes_back(cls, addr, forced, first, then):
    """#1195: chosen in the app while HomePower held it, and replaced on Auto by the one from before."""
    d, fake, saved = make(cls, **({"vebus": FakeModbus()} if cls is VictronDriver else {}))
    fake.put("h", addr, [first])
    run(d.apply(Desired(Mode.CHARGE, 1000)))
    n = len(saved)
    run(d.apply(Desired(Mode.HOLD)))
    assert fake.h[addr] == forced and len(saved) == n                  # (HomePower's own is never taken for the user's)
    fake.h[addr] = then
    run(d.apply(Desired(Mode.CHARGE, 1000)))
    assert fake.h[addr] == forced and len(saved) == n + 1
    run(d.apply(Desired(Mode.AUTO)))
    assert fake.h[addr] == then and d.orig is None


@pytest.mark.parametrize("cls,conn", ROUND_TRIP, ids=lambda x: x.__name__ if isinstance(x, type) else x.get("model", ""))
def test_what_must_be_sent_although_it_reads_back(cls, conn):
    """#1207: a command that runs out is said again once after a restart. #1208: so is one that stops at another charge level."""
    fake = FakeModbus()
    fake.put("i", 30003, [7])
    if cls is SunsynkDriver:
        fake.put("h", MAPS[conn["model"]]["time"], [0, 400, 800, 1200, 1600, 2000])
    kw = {"vebus": FakeModbus()} if cls is VictronDriver else {}
    d, _, _ = make(cls, fake, conn, **kw)
    own_stop = cls in (AlphaEssDriver, SunsynkDriver) or (cls is SolaxDriver and "charge")
    for first, other, stops in ((Desired(Mode.CHARGE, 900, 60), Desired(Mode.CHARGE, 900, 90), bool(own_stop)),
                                (Desired(Mode.DISCHARGE, 900, None, 40), Desired(Mode.DISCHARGE, 900, None, 20), own_stop is True),
                                (Desired(Mode.HOLD, reserve_soc=40), Desired(Mode.HOLD, reserve_soc=20), False)):
        if cls is SolisDriver and first.mode is Mode.HOLD:
            continue
        run(d.read())
        run(d.apply(first))
        assert run(d.read()).mode is first.mode and d.behind(first) is None
        assert bool(d.behind(other)) is stops, (cls.__name__, first.mode)
        if stops:
            assert "(now " in d.behind(other) and "(now " in d.behind(other, 50)
            near = replace(first, target_soc=61) if first.mode is Mode.CHARGE else replace(first, reserve_soc=39)
            assert d.behind(near, 50) is None and d.behind(near, first.target_soc or first.reserve_soc)       # (#1216)
            run(d.apply(other))
            assert d.behind(other) is None and d.behind(replace(other, target_soc=None, reserve_soc=None))
        again, _, _ = make(cls, fake, conn, kept=d.orig, **kw)                      # Home Assistant restarted
        assert bool(again.behind(other)) is bool(cls.REFRESH_S)
        assert d.behind(Desired(Mode.AUTO)) is None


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
    for low, temp in ((0, 21.5), ((-15) & 0xFFFF, -1.5), (180, 18.0), (300, 21.5)):      # the coldest cell decides (#986)
        b[0x0D] = low
        fake.put("h", 0x0100, b)
        a = run(d.read())
        assert (a.temp_c, a.inner_temp_c) == (temp, 21.5) and a.soh is None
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
    fake.put("h", 37780, [*words32(41930912), *words32(2085396)])          # (as a real one reads, #988)
    fake.put("h", 37753, [*words32(17655), *words32(10000)])
    a = run(d.read())
    assert a.soc == 43 and a.power_w == -4000 and a.own_kwh == (300, 200) and a.status == "running"
    assert run(d.probe())["power_w"] == -4000
    fake.fail[("h", 37753)] = 2                          # the second not answered: the total, where that is
    fake.put("h", 37780, [*words32(30000), *words32(20000)])
    assert run(d.read()).own_kwh == (300, 200)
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
def test_marstek_that_does_not_let_go():
    """#1211: RS485 control off not taken: told again, its own work mode is written too, which always ends the control."""
    d, fake, _ = make(MarstekDriver, conn={"model": "e_v3"})
    for own, more in ((2, [(43000, [2])]), (9, [])):
        fake.put("h", 43000, [own])
        run(d.apply(Desired(Mode.HOLD)))
        for n, extra in enumerate(([], more)):
            fake.writes.clear()
            run(d.apply(Desired(Mode.AUTO)))
            assert fake.writes == [(42010, [0]), (42000, [0x55BB]), *extra], (own, n)
            run(d.read())
            assert not d.clung()                         # it took it
            fake.h[42000] = 0x55AA                       # ... and is back under control some seconds later
            run(d.read())
            assert d.clung()
        run(d.apply(Desired(Mode.AUTO)))
        fake.h[42000] = 0x55AA
        run(d.read())
        assert not d.clung()                             # told often enough
        run(d.apply(Desired(Mode.HOLD)))
        run(d.read())
        assert not d.clung()                             # HomePower's own hold
        run(d.apply(Desired(Mode.AUTO)))
        fake.h[42000] = 0x55AA
        run(d.read())
        d._sent_at -= 1000
        assert not d.clung()                             # so much later it is somebody else's doing
    fake.fail[("h", 43000)] = 2                          # a version without it
    run(d.apply(Desired(Mode.AUTO)))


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
    # as a real Venus reads: its electronics 6 degrees above its coldest cell (#986)
    one = 1 if model == "e_v12" else 10
    fake.put("h", 35010, [4 * one, (-1 * one) & 0xFFFF])
    a = run(d.read())
    assert (a.temp_c, a.inner_temp_c) == (-1, 31.2) and d.last_quota["max_cell_temp"] == 4
    fake.fail[("h", 35010)] = 2                          # a version without them: the only one there is
    assert run(d.read()).temp_c == 31.2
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
    fake.put("i", 34350, [385, 405])
    a = run(d.read())
    assert a.soc == 70 and a.power_w == -1800 and a.soh == 97 and a.temp_c == 38.5 and a.inner_temp_c == 40.5 and a.mode is Mode.AUTO
    assert d.last_quota["direction"] == "discharging" and d.last_quota["active_power"] == -2000
    fake.put("i", 33149, words32(-1800))                 # firmware that gives it signed (#989)
    assert run(d.read()).power_w == -1800 and d.last_quota["battery_power"] == 1800 and run(d.probe())["power_w"] == -1800
    fake.put("i", 33149, words32(1800))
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
    fake.put("i", 34350, [(-15) & 0xFFFF, (-5) & 0xFFFF])
    a = run(d.read())
    assert a.temp_c == -1.5 and a.inner_temp_c == -0.5
    fake.fail[("i", 34350)] = 2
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
    fake.fail[("i", 5213)] = 2                           # some SH-RS: the power without a direction, and the flow's bits (#987)
    for flow, raw, w in ((0x02, 1400, 1400), (0x05, 1400, -1400), (0x00, 0, 0), (0x01, 1400, None), (0x06, 1400, None), (0x02, 0xFFFF, None),
                         (0x04, 65036, -500), (0x00, 65036, -500), (0x02, 500, 500)):      # newer firmware: signed (#1202)
        fake.put("i", 13000, [flow])
        fake.put("i", 13021, [raw])
        a = run(d.read())
        assert a.power_w == w and d.last_quota.get("battery_power") == (None if w is None else -w), (flow, raw)
    fake.fail[("i", 13000)] = 2
    assert run(d.read()).power_w is None
    fake.put("i", 13021, [65036])
    assert run(d.read()).power_w == -500
    fake.put("i", 13021, [0])
    assert run(d.read()).power_w is None
    # what its management allows now: 7 A in and 39 A out of a cold pack at 274.3 V, in whole hundreds of watts
    assert a.avail_charge_w is None and a.avail_discharge_w is None
    fake.put("i", 13019, [2743])
    fake.put("i", 5634, [7, 39])
    a = run(d.read())
    assert (a.avail_charge_w, a.avail_discharge_w) == (1900, 10600) and d.last_quota["bms_max_charge"] == 7
    for volts, amps in ((2743, [0, 0xFFFF]), (0xFFFF, [7, 39]), (0, [7, 39])):
        fake.put("i", 13019, [volts])
        fake.put("i", 5634, amps)
        a = run(d.read())
        assert a.avail_charge_w is None and a.avail_discharge_w is None
    fake.fail[("i", 5634)] = 2
    assert run(d.read()).avail_charge_w is None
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
def test_solax_gen5_and_gen6():
    """#990: three or four solar inputs and two batteries, told by the inverter's serial."""
    def one(serial, protocol=101):
        d, fake, _ = make(SolaxDriver)
        fake.put("h", 0x00, [int.from_bytes(serial.encode()[i:i + 2], "big") for i in range(0, 14, 2)])
        fake.put("h", 0x82, [protocol])
        fake.put("i", 0x0A, [1200, 800])
        fake.put("i", 0x16, [(-600) & 0xFFFF, 0, 24, 0, 0, 0, 77])
        fake.put("i", 0x2C, [300, 0, 40, 0, 50])
        fake.put("i", 0x3C, [64])
        fake.put("i", 0x124, [500, 0, 0, 0, 0, (-900) & 0xFFFF, 0, 0, 0, 55, 66, 0, 0, (-3) & 0xFFFF])
        return d, fake
    d, _ = one("H34T1000000000")                         # Gen4: the same registers are something else there
    a = run(d.read())
    assert (a.soc, a.power_w, a.pv_w, a.temp_c) == (77, -600, 2000, 24)
    d, fake = one("H3BC2500000000")                      # an X3-Ultra
    a = run(d.read())
    assert (a.soc, a.power_w, a.pv_w, a.temp_c) == (64, -1500, 2500, -3) and d.last_quota["soc_1"] == 77
    p = run(d.probe())
    assert p["soc"] == 64 and p["power_w"] == -1500
    fake.put("i", 0x3C, [0])                             # both together not given: the lower one
    assert run(d.read()).soc == 55
    fake.put("i", 0x16, [0, 0, 24, 0, 0, 0, 0])          # only the second port is in use
    assert run(d.read()).soc == 55
    fake.put("i", 0x12D, [0])                            # no second battery
    fake.put("i", 0x16, [(-600) & 0xFFFF, 0, 24, 0, 0, 0, 77])
    a = run(d.read())
    assert (a.soc, a.power_w, a.pv_w, a.temp_c) == (77, -600, 2500, 24)
    fake.fail[("i", 0x124)] = 2
    assert run(d.read()).pv_w == 2000
    for protocol, pv, soc in ((101, 2540, 64), (99, 2350, 66)):
        d, fake = one("10K0800000000A", protocol)        # an X3-Hybrid-G4 Pro
        a = run(d.read())
        assert (a.pv_w, a.soc, a.power_w) == (pv, soc, -1500), protocol
    fake.fail[("i", 0x2C)] = 2
    assert run(d.read()).pv_w == 2500
    d, fake = one("80210000000000")                      # an X3-Aelio: up to six solar inputs (#1203)
    a = run(d.read())
    assert (a.pv_w, a.soc, a.power_w) == (2590, 64, -1500) and d.last_quota["pv6"] == 50
    d.config = replace(d.config, caps=replace(d.config.caps, max_discharge_w=50000))
    run(d.apply(Desired(Mode.DISCHARGE, 50000)))
    assert fake.writes[-1][1][2:4] == words32(-52590, "little")      # the battery's 50 kW and the solar: past 30 kW
    fake.fail[("i", 0x2E)] = 2
    assert run(d.read()).pv_w == 2500
    d, fake = one("H3BC2500000000")
    fake.fail[("h", 0x82)] = 2                           # its protocol not answered: read as an early one
    assert run(d.read()).soc == 66
    d, fake = one("H3BC2500000000")
    fake.fail[("h", 0x00)] = 2
    assert run(d.read()).pv_w == 2000
    del fake.fail[("h", 0x00)]
    assert run(d.read()).pv_w == 2500                    # answered the next time


def test_solax():
    d, fake, _ = make(SolaxDriver)
    fake.put("i", 0x0A, [1200, 800])
    fake.put("i", 0x16, [(-600) & 0xFFFF, 0, 24, 0, 0, 0, 77])
    fake.put("i", 0x46, words32(500, "little"))
    a = run(d.read())
    assert a.soc == 77 and a.power_w == -600 and a.pv_w == 2000 and a.grid_w == -500 and a.temp_c == 24 and a.mode is Mode.AUTO
    run(d.apply(Desired(Mode.CHARGE, 2500, target_soc=90)))
    assert fake.writes[-1] == (0x7C, [1, 1, 500, 0, 0, 0, 180, 90, 0, 0, 0, 0, 0])      # 2500 less 2000 of solar (#1001)
    a = run(d.read())
    assert a.mode is Mode.CHARGE and a.set_power_w == 2500
    run(d.apply(Desired(Mode.DISCHARGE, 1000)))
    assert fake.writes[-1][1][2:4] == words32(-3000, "little")
    run(d.apply(Desired(Mode.HOLD)))
    assert fake.writes[-1][1][2:4] == words32(-2000, "little")       # the house takes 2100 W: all the solar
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
    assert a.temp_c == d.last_quota["temp"]
    fake.put("h", base + 1, [(-25) & 0xFFFF])            # (#991: what charging in the cold goes by)
    assert run(d.read()).temp_c == -2.5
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
    assert a.soc == 66 and a.power_w == -300 and a.grid_w == -50 and (a.pv_w, a.pv_ext_w) == (200, 300) and a.load_w == 1200 and a.mode is Mode.AUTO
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
    a = run(d.read())
    assert (a.pv_w, a.pv_ext_w) == (200, 1000) and d.last_quota["pv_grid"] == 1000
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
    fake.put("h", 57718 + 256, [0] * 4)                  # charged but not discharged yet: it does count
    assert run(d.read()).own_kwh is not None
    fake.put("h", 57718 + 256, [0] * 8)                  # the second never counts its energy: not a total of both (#985)
    assert run(d.read()).own_kwh is None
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
    fake.put("h", 22, [0x1A0C, (12 << 8) | hhmm[0], hhmm[1] << 8] if fam == "single" else [0x0203, 0, 0])      # (three-phase: inputs and phases)
    if fam == "three":
        fake.put("h", 62, [0x1A0C, (12 << 8) | hhmm[0], hhmm[1] << 8])


@pytest.mark.parametrize("model", ["single", "three"])
def test_sunsynk_reads_what_belongs_together_at_once(model):
    # #1004: and one by one from an inverter that refuses the blocks, with the same result
    def filled():
        d, fake, _ = make(SunsynkDriver, conn={"model": model})
        m = MAPS[model]
        for k, w in (("soc", 55), ("power", 1200), ("volt", 5200), ("temp", 1250), ("grid", 300), ("ct", 310), ("load", 900)):
            fake.put("h", m[k], [w])
        fake.put("h", m["pv"][0], [100, 200, 30, 40])
        fake.put("h", m["charged"], [500, 1])
        fake.put("h", m["discharged"], [400, 1])
        asked, was = [], fake.read_holding

        async def noted(addr, count):
            asked.append((addr, count))
            return await was(addr, count)
        fake.read_holding = noted
        return d, fake, m, asked
    d, fake, m, asked = filled()
    a = run(d.read())
    spans = m["spans"]
    assert all(s in asked for s in spans) and (a.soc, a.power_w, a.pv_w, a.grid_w, a.load_w) == (55, -1200, 370, 310, 900)
    e, fake2, _, asked2 = filled()
    for start, count in spans:
        was2 = fake2.read_holding

        async def refuses(addr, count2, start=start, count=count, was2=was2):
            if (addr, count2) == (start, count) and count > 1:
                asked2.append((addr, count2))
                raise ModbusError("refused", code=2)
            return await was2(addr, count2)
        fake2.read_holding = refuses
    b = run(e.read())
    assert replace(b, own_kwh=None) == replace(a, own_kwh=None) and b.own_kwh == a.own_kwh == ((65536 + 500) / 10, (65536 + 400) / 10)
    asked2.clear()
    run(e.read())
    assert not [s for s in asked2 if s in spans and s[1] > 1]                       # not tried again at each reading
    for addr in (m["ct"], m["pv"][0] + 2, m["pv"][0] + 3):
        fake2.fail[("h", addr)] = 2                                                 # older firmware: no such registers
    b = run(e.read())
    assert b.online and b.pv_w == 300


def test_the_sunsynk_registers_are_the_published_ones():
    """The other tests write where the map says, so a wrong address in it would pass them: kellerza/sunsynk's numbers."""
    pick = ("soc", "power", "volt", "temp", "grid", "ct", "load", "pv", "charged", "discharged", "time", "ppow", "pcap", "pflag", "load_limit", "timer", "grid_en", "grid_amps", "clock", "top_amps")
    assert [MAPS["single"][k] for k in pick] == [184, 190, 183, 182, 169, 172, 178, (186, 187), 72, 74, 250, 256, 268, 274, 244, 248, 232, 230, 22, 210]
    assert [MAPS["three"][k] for k in pick] == [588, 590, 587, 586, 625, 619, 653, (672, 673), 516, 518, 148, 154, 166, 172, 142, 146, 130, 128, 62, 108]


def test_solis_meter_two_on_a_solar_inverter():
    # #1002
    d, fake, _ = make(SolisDriver)
    fake.put("i", 33133, [520, 0, 1, 0, 0, 0, 60, 97])
    block = [0x0300, 0x0100, 2340, 33, 2349, 35, 2347, 89, *words32(35), *words32(44), *words32(41), *words32(1220)]
    fake.put("i", 33300, block)
    assert run(d.read()).pv_ext_w == 1220 and d.last_quota["pv_meter"] == 1220
    fake.put("i", 33314, [0xFFFF, 0xFFF6])                   # night: 10 W of standby use is not solar
    assert run(d.read()).pv_ext_w == 0
    fake.put("i", 33314, words32(1220))
    for addr, other in ((33300, 0x0200), (33300, 0x0100), (33302, 0)):        # it measures the load; one meter; nothing on it
        fake.put("i", 33300, block)
        fake.put("i", addr, [other])
        assert run(d.read()).pv_ext_w is None and "pv_meter" not in d.last_quota
    fake.fail[("i", 33300)] = 2
    a = run(d.read())
    assert a.online and a.pv_ext_w is None


def test_solis_looks_for_what_is_not_there_now_and_then(monkeypatch):
    # #1003
    d, fake, _ = make(SolisDriver)
    clock, asked, was = [1000.0], [], fake.read_input
    monkeypatch.setattr("hp.drivers.solis.time.monotonic", lambda: clock[0])

    async def noted(addr, count):
        asked.append(addr)
        return await was(addr, count)
    fake.read_input = d.client.read_input = noted
    fake.put("i", 33133, [520, 0, 1, 0, 0, 0, 60, 97])

    def looked(later):
        clock[0] += later
        asked.clear()
        assert run(d.read()).online
        return [a for a in asked if a in (33300, 34275)]
    assert [looked(0), looked(10), looked(280), looked(20)] == [[33300, 34275], [], [], [33300, 34275]]
    fake.put("i", 34275, [5100, 0, 0, 42, 98])
    assert [looked(301), looked(10)] == [[33300, 34275], [34275]]
    fake.put("i", 34275, [0])                                # seen once: asked for each time, also while it is away
    assert [looked(10), looked(10)] == [[34275], [34275]] and 33149 not in asked


def test_huawei_reads_what_must_add_up_together():
    d, fake, _ = make(HuaweiDriver)
    asked, was = [], fake.read_holding

    async def noted(addr, count):
        asked.append(addr)
        return await was(addr, count)
    fake.read_holding = noted
    run(d.read())
    assert asked[:4] == [37000, 37760, 32064, 37113]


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
    fake.put("h", m["pv"][1] + 1, [70, 5])               # a model with four solar inputs (#992)
    assert run(d.read()).pv_w == 575 and run(d.probe())["pv_w"] == 575
    d._apart.update(start for start, _ in m["spans"])        # (older firmware refuses the block, so each is asked for)
    fake.fail[("h", m["pv"][1] + 1)] = fake.fail[("h", m["pv"][1] + 2)] = 2
    assert run(d.read()).pv_w == 500
    before = {k: v for k, v in fake.h.items()}
    run(d.apply(Desired(Mode.HOLD)))
    assert fake.h[m["pcap"] + 2] == 50 and fake.h[m["timer"]] & 1 and saved[-1]["held"] == {"slot": 2, "mode": "hold", "watts": 0, "cap": 50}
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


@pytest.mark.parametrize("fam", ["single", "three"])
def test_sunsynk_grid_is_the_clamp_at_the_supply(fam):
    """#999: loads wired before the inverter do not go through its grid port."""
    d, fake, _ = make(SunsynkDriver)
    _ss(fake, fam)
    m = MAPS[fam]
    assert run(d.read()).grid_w == 300                       # no clamp: it reads 0
    fake.put("h", m["ct"], [(-150) & 0xFFFF])
    assert run(d.read()).grid_w == -150 and run(d.probe())["grid_w"] == -150
    fake.put("h", m["ct"], [0])
    assert run(d.read()).grid_w == 0                         # 0 is a reading now
    d, fake, _ = make(SunsynkDriver)
    _ss(fake, fam)
    fake.put("h", m["load_limit"], [2])                      # "zero export to CT"
    assert run(d.read()).grid_w == 0
    fake.fail[("h", m["ct"])] = 2
    d, _, _ = make(SunsynkDriver, fake)
    fake.put("h", m["load_limit"], [1])
    assert run(d.read()).grid_w == 300 and run(d.read()).grid_metered is None


def test_a_large_single_phase_sunsynk_is_not_the_house_s_meter_unasked():
    for rated, said in ((80_000, None), (160_000, False)):
        d, fake, _ = make(SunsynkDriver)
        _ss(fake)
        fake.put("h", 16, words32(rated, "little"))
        a = run(d.read())
        assert a.grid_metered is said and (a.load_w is None) is (said is False)


@pytest.mark.parametrize("unit", [1, 10])
@pytest.mark.parametrize("clamp", [False, True])
def test_a_large_single_phase_sunsynk_tells_its_own_unit(unit, clamp):
    """#1394: the load is the inverter's own power, always in watts, and the grid. Charging (as read from a real 16 kW one), then discharging."""
    def put(fake, own, grid, load, port=0):
        fake.put("h", 175, [own & 0xFFFF])
        fake.put("h", 169, [(port if clamp else grid) // unit & 0xFFFF])
        fake.put("h", 172, [grid // unit & 0xFFFF if clamp else 0])
        fake.put("h", 178, [load // unit])

    def new():
        d, fake, _ = make(SunsynkDriver)
        _ss(fake)
        fake.put("h", 16, words32(160_000, "little"))
        return d, fake
    d, fake = new()
    put(fake, 120, 300, 420)
    for _ in range(9):
        assert run(d.read()).grid_metered is False              # too little power to tell
    put(fake, -15876, 19440, 3560, port=15880)
    seen = [run(d.read()) for _ in range(5)]
    assert [a.grid_metered for a in seen] == [False] * 4 + [None] and [a.load_w for a in seen] == [None] * 4 + [3560.0]
    assert seen[-1].grid_w == 19440 and d.last_quota["load"] == 3560 and d.last_quota["inverter"] == -15876
    put(fake, 3200, 20, 3220, port=-3200)
    a = run(d.read())
    assert (a.grid_w, a.load_w) == (20, 3220)
    put(fake, 0, 300, 300)
    a = run(d.read())
    assert (a.grid_w, a.load_w, a.grid_metered) == (300, 300, None)             # known from then on
    put(fake, 3000, 20, 9000)                                   # (what does not add up says nothing)
    assert [run(d.read()).load_w for _ in range(9)] == [9000.0] * 9
    d, fake = new()
    put(fake, -15876, 19440, 3560, port=15880)
    p = run(d.probe())
    assert (p["grid_w"], p["load_w"]) == (19440, 3560)          # the connection test sees it in one reading
    fake.fail[("h", 175)] = 2       # an inverter without that figure: as before, not used
    d, _, _ = make(SunsynkDriver, fake)
    d._apart.add(169)                                           # (its registers read one by one)
    assert [run(d.read()).grid_metered for _ in range(9)] == [False] * 9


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
    # #1021: more high-voltage codes, and one nobody knows: refused, nothing written, not taken for a single-phase one
    for kind, says in ((0x0007, "high-voltage"), (0x0008, "high-voltage"), (0x0600, "high-voltage"), (0x0104, "0x0104"), (0, "0x0000")):
        d4, fake4, _ = make(SunsynkDriver)
        _ss(fake4)
        fake4.put("h", 0, [kind])
        before = dict(fake4.h)
        a = run(d4.read())
        assert not a.online and says in d4.last_error, d4.last_error
        with pytest.raises(ValueError):
            run(d4.apply(Desired(Mode.HOLD)))
        assert fake4.h == before
        chosen, _f, _ = make(SunsynkDriver, fake4, conn={"model": "single"})      # chosen by hand: used
        assert run(chosen.read()).online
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


@pytest.mark.parametrize("fam", ["single", "three"])
def test_sunsynk_changes_the_slot_its_own_clock_is_in(fam, monkeypatch):
    """#1189: a three-phase one's clock is elsewhere, and what is at the single-phase address took it for midnight."""
    monkeypatch.setattr("hp.drivers.sunsynk.stamp", lambda: "2026-12-30T21:15:00")
    m = MAPS[fam]
    for clock, slot in (([0x1A0C, (30 << 8) | 17, 5 << 8], 3), ([0, 0, 0], 4), ([0x1A0D, (30 << 8) | 17, 5 << 8], 4), ([0x1A0C, 17, 5 << 8], 4)):
        d, fake, saved = make(SunsynkDriver)
        _ss(fake, fam)
        fake.put("h", m["clock"], clock)                      # (no date and time: this machine's, 21:15)
        run(d.apply(Desired(Mode.HOLD)))
        assert [fake.h[m["pcap"] + i] for i in range(6)] == [50 if i == slot else 20 for i in range(6)] and saved[-1]["held"]["slot"] == slot


@pytest.mark.parametrize("fam", ["single", "three"])
def test_sunsynk_charges_with_what_the_inverter_allows(fam):
    """#1189: a 12 kW one charges with 240 A, not 185."""
    m = MAPS[fam]
    for top, amps in ((240, 231), (100, 100), (0, 185), (0xFFFF, 185), (None, 185)):
        d, fake, _ = make(SunsynkDriver, max_c=12000)
        _ss(fake, fam)
        if top is None:
            fake.fail[("h", m["top_amps"])] = 2
        else:
            fake.put("h", m["top_amps"], [top])
        run(d.apply(Desired(Mode.CHARGE, 12000)))
        assert fake.h[m["grid_amps"]] == amps, top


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
    assert fake2.h[MAPS["single"]["timer"]] == 0xFF           # (single-phase has them too, #1191)
    # one whose firmware takes only on or off there: on; any other refusal is one
    for was, code, ends in ((0, 3, 1), (0, 4, None), (1, 3, None)):
        d3, fake3, _ = make(SunsynkDriver)
        _ss(fake3)
        fake3.put("h", 248, [was])
        real = fake3.write_multiple

        async def write(addr, values, real=real, code=code):
            if addr == 248 and values[0] > 1:
                raise ModbusError("refused", code=code)
            await real(addr, values)
        fake3.write_multiple = d3.client.write_multiple = write
        if ends is None:
            with pytest.raises(ModbusError):
                run(d3.apply(Desired(Mode.HOLD)))
        else:
            run(d3.apply(Desired(Mode.HOLD)))
        assert fake3.h[248] == (was if ends is None else ends)


@pytest.mark.parametrize("fam", ["single", "three"])
def test_sunsynk_sees_a_command_that_was_undone(fam, monkeypatch):
    """#1192: some RS485 ports take a setting and put it back; it was shown as followed."""
    from hp.drivers import sunsynk
    clock = [1000.0]
    monkeypatch.setattr(sunsynk.time, "monotonic", lambda: clock[0])
    d, fake, saved = make(SunsynkDriver, min_soc=15)
    _ss(fake, fam)
    m = MAPS[fam]
    fake.put("h", m["load_limit"], [2])
    fake.put("h", m["pflag"] + 2, [1])
    cap, flag = m["pcap"] + 2, m["pflag"] + 2
    mine = dict(fake.h)
    hold, charge, sell = Desired(Mode.HOLD), Desired(Mode.CHARGE, 2600, target_soc=90), Desired(Mode.DISCHARGE, 3000)
    for want, addr, to in ((hold, flag, 1), (hold, cap, 20), (hold, m["timer"], 0), (charge, flag, 0), (charge, cap, 50),
                           (charge, m["grid_en"], 0), (sell, m["load_limit"], 2), (sell, m["timer"], 0)):
        clock[0] += 1000                                      # (changed at its menu, long after: no fault of the port)
        run(d.apply(want))
        assert run(d.read()).mode is want.mode
        clock[0] += 1000
        fake.h[addr] = to
        assert run(d.read()).mode is Mode.AUTO and saved[-1] is None and d._undone == 0, (want, addr)
        # (what HomePower had not changed is as they set it: here charging was on already)
        assert {a: v for a in mine if (v := fake.h.get(a, 0)) != mine[a]} == ({flag: 0} if (want, addr) == (charge, flag) else {})
        fake.h.update(mine)
    # limits the inverter keeps instead of ours are no undoing: held higher, charging to less, selling down to more
    for want, to in ((hold, 55), (charge, 85), (sell, 20)):
        run(d.apply(want))
        fake.h[cap] = to
        assert run(d.read()).mode is want.mode
    # one kept by an earlier version, that did not note the capacity
    run(d.apply(hold))
    del d.orig["held"]["cap"]
    fake.h[cap] = 20
    assert run(d.read()).mode is Mode.HOLD
    run(d.apply(Desired(Mode.AUTO)))
    # put back soon after it was sent, again and again: said, and still tried
    for n in range(3):
        if n < 2:
            run(d.apply(hold))
        else:
            with pytest.raises(ValueError, match="put them back"):
                run(d.apply(hold))
        assert run(d.read()).mode is Mode.HOLD
        fake.h.update(mine)
        clock[0] += 10
        if n < 2:
            assert run(d.read()).mode is Mode.AUTO and d._undone == n + 1
    fake.h[cap], fake.h[flag], fake.h[m["timer"]] = 50, 0, 0xFF        # (this time it stays)
    assert run(d.read()).mode is Mode.HOLD and d._undone == 2
    clock[0] += 400
    assert run(d.read()).mode is Mode.HOLD and d._undone == 0
    run(d.apply(hold))


def test_sunsynk_holds_what_the_sun_adds():
    """#1200: held at the level it was sent at, it gave back what the sun had added since."""
    d, fake, saved = make(SunsynkDriver)
    _ss(fake)
    cap, soc = MAPS["single"]["pcap"] + 2, MAPS["single"]["soc"]
    run(d.renew())                                            # nothing held
    run(d.apply(Desired(Mode.HOLD)))
    for level, want in ((52, 50), (53, 53), (49, 53), (55, 53), (90, 90)):
        fake.put("h", soc, [level])
        run(d.read())
        run(d.renew())
        assert fake.h[cap] == want and run(d.read()).mode is Mode.HOLD
    for level, w, want in ((91, 50, 90), (90, 400, 90), (91, 400, 91)):        # a cloud: it gives back what came
        fake.put("h", soc, [level])
        fake.put("h", MAPS["single"]["power"], [w])
        run(d.read())
        run(d.renew())
        assert fake.h[cap] == want
    run(d.apply(Desired(Mode.CHARGE, 1000, target_soc=80)))
    n = len(fake.writes)
    run(d.renew())
    assert len(fake.writes) == n
    run(d.apply(Desired(Mode.AUTO)))
    assert fake.h[cap] == 20 and saved[-1] is None


def test_sunsynk_counts_a_second_battery():
    """#1190: larger three-phase models have two battery connections."""
    d, fake, _ = make(SunsynkDriver)
    _ss(fake, "three")
    a = run(d.read())
    assert (a.soc, a.power_w) == (50, 500) and "soc_2" not in d.last_quota
    fake.put("h", 589, [70])
    assert run(d.read()).soc == 50                            # nothing connected there: no voltage
    fake.put("h", 593, [5210])
    fake.put("h", 595, [1200])
    a = run(d.read())
    assert (a.soc, a.power_w) == (60, -700) and (d.last_quota["soc_1"], d.last_quota["soc_2"], d.last_quota["battery_2_power"]) == (50, 70, 1200)
    assert run(d.probe())["power_w"] == -700
    fake.put("h", 588, [300])                                 # (the first one's level is no reading)
    assert run(d.read()).soc == 70
    fake.put("h", 588, [50])
    for addr in (589, 593, 595):
        fake.fail[("h", addr)] = 2                            # older firmware: no such registers
    d._apart.add(586)
    a = run(d.read())
    assert a.online and (a.soc, a.power_w) == (50, 500)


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
    fake.put("i", 30194, words32(1700))                     # another maker's inverter, measured by the system (#995)
    r = run(d.read())
    assert r.pv_w == 3000 and r.pv_ext_w == 1700 and d.last_quota["third_party_pv"] == 1700
    fake.put("i", 30194, words32(-6))                       # what it uses itself at night
    assert run(d.read()).pv_ext_w == 0
    fake.fail[("i", 30194)] = 2
    assert run(d.read()).pv_ext_w is None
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


# ---------------------------------------------------------------- the hybrids' own solar (#997) and a Solis's second battery (#998)
@pytest.mark.parametrize("model", ["h1", "h3"])
def test_foxess_solar(model):
    d, fake, _ = make(FoxEssDriver, conn={"model": model})
    fake.put("h", 31022 if model == "h1" else 31036, [(-900) & 0xFFFF, 0, 48])
    fake.fail[("h", 39279)] = 2                              # an H1 G1, or any H3
    fake.put("h", 31000, [3000, 40, 1200, 3100, 30, 800])
    a = run(d.read())
    assert a.pv_w == 2000 and a.power_w == 900 and d.last_quota["pv"] == 2000 and run(d.probe())["pv_w"] == 2000
    fake.put("h", 31002, [(-3) & 0xFFFF])
    assert run(d.read()).pv_w == 800
    fake.fail[("h", 31002)] = 2
    assert run(d.read()).pv_w is None
    fake.fail.pop(("h", 39279))
    fake.fail[("h", 39283)] = 2
    fake.put("h", 39279, [*words32(1500), 0, 0xFFFF])        # an H1 G2: its -1 has no high word
    assert run(d.read()).pv_w == (1500 if model == "h1" else None)
    if model == "h1":
        fake.fail.pop(("h", 39283))
        fake.put("h", 39283, [*words32(700), *words32(300)])         # a KH's four strings
        assert run(d.read()).pv_w == 2500


def test_solis_solar_and_second_battery():
    d, fake, _ = make(SolisDriver)
    fake.put("i", 33133, [520, 0, 1, 0, 0, 0, 60, 97])
    fake.put("i", 33149, [0xFFFF, 0xF704])                   # -2300 W, discharging (as solis_modbus's own test has it)
    fake.put("i", 33057, words32(4100))
    a = run(d.read())
    assert a.soc == 60 and a.power_w == -2300 and a.pv_w == 4100 and "soc_2" not in d.last_quota       # one battery
    fake.put("i", 34275, [5100, 0, 0, 42, 98])
    fake.put("i", 34291, [1])
    fake.put("i", 34368, [0xFFFF, 0xF63C])
    assert run(d.read()).soc == 60 and d._look_at["battery 2"] > 0      # looked for again in a few minutes only
    d._look_at["battery 2"] = 0.0
    a = run(d.read())
    assert a.soc == 51 and a.power_w == -4800 and (d.last_quota["soc_1"], d.last_quota["soc_2"]) == (60, 42)
    fake.put("i", 34368, words32(1000))
    fake.put("i", 34291, [0])
    assert run(d.read()).power_w == -1300 and d.last_quota["battery_2_power"] == 1000
    p = run(d.probe())
    assert (p["soc"], p["power_w"], p["pv_w"]) == (51, -1300, 4100)
    fake.put("i", 33139, [101])                              # the first gives no level
    assert run(d.read()).soc == 42
    fake.put("i", 33139, [60])
    fake.put("i", 34291, [7])                                # which way is not known: nor is the total
    assert run(d.read()).power_w is None
    fake.put("i", 34291, [0])
    fake.put("i", 33135, [7])
    assert run(d.read()).power_w is None
    fake.put("i", 33135, [1])
    fake.put("i", 34275, [0])                                # a level but no voltage: no battery there
    assert run(d.read()).power_w == -2300
    fake.put("i", 34275, [5100])
    fake.put("i", 34278, [0])                                # no battery on the second port
    assert run(d.read()).power_w == -2300
    fake.fail[("i", 34275)] = fake.fail[("i", 33057)] = 2
    a = run(d.read())
    assert a.soc == 60 and a.power_w == -2300 and a.pv_w is None


def test_solaredge_solar():
    d, fake, _ = make(SolarEdgeDriver)
    _se_battery(fake, power=2100.0)                          # charging
    fake.put("h", 40100, [5000, 0])
    a = run(d.read())
    assert a.pv_w == 7100 and a.power_w == 2100
    _se_battery(fake, power=-800.0)
    fake.put("h", 40100, [2512, (-1) & 0xFFFF])              # 251.2 W: less than the battery gives (losses)
    assert run(d.read()).pv_w == 0
    fake.put("h", 40100, [30000, (-1) & 0xFFFF])
    assert run(d.read()).pv_w == 2200 and run(d.probe())["pv_w"] == 2200
    for gone in ([0x8000, 0], [5000, 0x8000]):
        fake.put("h", 40100, gone)
        assert run(d.read()).pv_w is None
    fake.fail[("h", 40100)] = 2
    assert run(d.read()).pv_w is None


def test_alphaess_solar():
    d, fake, _ = make(AlphaEssDriver)
    fake.put("h", 0x041D, [0] * 24)
    for i in range(6):
        fake.put("h", 0x041F + 4 * i, words32(100 * (i + 1)))
    fake.put("h", 0x00A1, words32(-650))                     # a meter on another inverter, whichever way it counts
    a = run(d.read())
    assert a.pv_w == 2100 and a.pv_ext_w == 650
    fake.fail[("h", 0x041D)] = fake.fail[("h", 0x00A1)] = 2
    a = run(d.read())
    assert a.online and a.pv_w is None and a.pv_ext_w is None


def test_what_the_ac_side_gives_for_the_battery_to_do_as_asked():
    """#1001: 0 W on the AC side with sun is no Hold for the house: it buys while the battery fills."""
    assert ac_side(Mode.CHARGE, 2000, None, None, 50) == -2000 and ac_side(Mode.DISCHARGE, 1000, 49, 500, 50) == 1000
    assert ac_side(Mode.CHARGE, 2000, 1500, 400, 50) == -500 and ac_side(Mode.CHARGE, 1000, 3000, 400, 50) == 2000
    assert ac_side(Mode.DISCHARGE, 1000, 2000, 400, 50) == 3000
    assert ac_side(Mode.HOLD, 0, 2000, 600, 50) == 600 and ac_side(Mode.HOLD, 0, 2000, 2600, 50) == 2000
    assert ac_side(Mode.HOLD, 0, 2000, 600, 98) == 2000 and ac_side(Mode.HOLD, 0, 2000, 600, None) == 600
    assert ac_side(Mode.HOLD, 0, 2000, None, 50) == 2000 and ac_side(Mode.HOLD, 0, 2000, 0, 50) == 2000
    assert ac_side(Mode.HOLD, 0, 0, 600, 50) == 0


def test_solax_and_foxess_follow_the_sun():
    d, fake, _ = make(SolaxDriver)
    fake.put("i", 0x0A, [3000, 0])
    fake.put("i", 0x16, [2000, 0, 24, 0, 0, 0, 60])              # 3000 of sun, 2000 into the battery, no meter: 1000 out
    run(d.apply(Desired(Mode.HOLD)))
    assert fake.writes[-1][1][2:4] == words32(-3000, "little") and d.REFRESH_S == 9
    fake.put("i", 0x46, words32(400, "little"))                  # a meter: the house takes 600 of the 1000
    run(d.apply(Desired(Mode.HOLD)))
    assert fake.writes[-1][1][2:4] == words32(-600, "little") and run(d.read()).mode is Mode.HOLD
    fake.put("i", 0x46, [0, 0])                                  # 0 is a reading of it now: the house takes the 1000
    run(d.apply(Desired(Mode.HOLD)))
    assert fake.writes[-1][1][2:4] == words32(-1000, "little")
    fake.put("i", 0x0A, [0, 0])
    run(d.apply(Desired(Mode.HOLD)))
    assert fake.writes[-1][1][2:4] == [0, 0] and d.REFRESH_S == 60
    run(d.apply(Desired(Mode.DISCHARGE, 90000)))
    for model in ("h1", "h3"):
        d, fake, _ = make(FoxEssDriver, conn={"model": model})
        fake.fail[("h", 39279)] = 2
        fake.put("h", 31022 if model == "h1" else 31036, [0, 200, 60])
        fake.put("h", 31002, [1500, 0, 0, 500])
        fake.put("h", *((31016, [700]) if model == "h1" else (31029, [300, 300, 100])))

        def sent():
            return s16(fake.h[44002]) if model == "h1" else s32([fake.h[44002], fake.h[44003]])
        run(d.apply(Desired(Mode.HOLD)))
        assert sent() == 700 and d.REFRESH_S == 9
        a = run(d.read())
        assert a.mode is Mode.HOLD and a.set_power_w == 0        # (700 out on its AC side is no discharge)
        run(d.apply(Desired(Mode.CHARGE, 1200)))
        a = run(d.read())
        assert sent() == 800 and a.mode is Mode.CHARGE and a.set_power_w == 1200
        run(d.apply(Desired(Mode.DISCHARGE, 1000)))
        assert sent() == 3000 and run(d.read()).set_power_w == 1000
        fake.put("h", 44002, [500] if model == "h1" else words32(500))       # another tool's
        a = run(d.read())
        assert a.mode is Mode.DISCHARGE and a.set_power_w == 500
        fake.fail[("h", 31016 if model == "h1" else 31029)] = 2
        run(d.apply(Desired(Mode.HOLD)))
        assert sent() == 2000                                    # the house's use not known: the battery rests
        fake.put("h", 31002, [0, 0, 0, 0])
        run(d.apply(Desired(Mode.HOLD)))
        assert sent() == 0 and d.REFRESH_S == 60 and run(d.read()).mode is Mode.HOLD


@pytest.mark.parametrize("make_of", ["sunsynk", "solaredge", "solax", "sungrow"])
def test_busy_is_no_answer_to_what_an_inverter_is(make_of):
    """#1395: what is decided once and for good is asked again after "busy", but not for ever: some gateways say so for every block there is not."""
    def new():
        if make_of == "sunsynk":
            d, fake, _ = make(SunsynkDriver)
            _ss(fake)
            fake.put("h", 16, words32(160_000, "little"))
            return d, fake, ("h", 16), lambda: run(d.read()).grid_metered, False, None, False
        if make_of == "solaredge":
            d, fake, _ = make(SolarEdgeDriver)
            fake.fail[("h", 57666 + 768)] = 2                    # no third
            _se_battery(fake, soe=40.0, power=-1000.0)
            fake.put("h", 57666, to_f32(10000.0))
            fake.put("h", 57708 + 256, [fake.h[57708 + k] for k in range(26)])
            fake.put("h", 57666 + 256, to_f32(5000.0))
            return d, fake, ("h", 57666 + 256), lambda: (lambda a: (a.power_w, a.own_kwh is None))(run(d.read())), (-2000, False), (-1000, False), (-1000, True)
        if make_of == "solax":
            d, fake, _ = make(SolaxDriver)
            fake.put("h", 0x00, [int.from_bytes(b"H3BC2500000000"[i:i + 2], "big") for i in range(0, 14, 2)])
            fake.put("h", 0x82, [101])
            fake.put("i", 0x0A, [1200, 800])
            fake.put("i", 0x16, [0, 0, 24, 0, 0, 0, 77])
            fake.put("i", 0x3C, [64])
            fake.put("i", 0x124, [500, 0, 0, 0, 0, 0, 0, 0, 0, 55, 66, 0, 0, 0])
            return d, fake, ("h", 0x82), lambda: run(d.read()).soc, 64, 66, 77
        d, fake, _ = make(SungrowDriver)
        d.config = replace(d.config, caps=replace(d.config.caps, max_discharge_w=9000))
        fake.put("i", 5627, [50])

        def sent():
            fake.writes.clear()
            run(d.apply(Desired(Mode.DISCHARGE, 9000)))
            return dict(fake.writes)[13051]
        return d, fake, ("i", 5627), sent, [5000], [9000], [9000]
    for code in (6, 11):
        d, fake, where, ask, right, without, meanwhile = new()
        fake.fail[where] = code
        assert ask() == meanwhile
        fake.fail.pop(where)
        assert ask() == right, code
        fake.fail[where] = code
        assert ask() == right                                    # known from then on
    for code, times in ((11, 9), (2, 0)):
        d, fake, where, ask, right, without, meanwhile = new()
        fake.fail[where] = code
        assert [ask() for _ in range(times)] == [meanwhile] * times and ask() == without, code
        fake.fail.pop(where)
        assert ask() == without                                  # it has no such block: not asked again
    d, fake, where, ask, *_ = new()
    fake.fail[where] = None                                      # the link drops: no answer at all
    if make_of == "sungrow":
        with pytest.raises(ModbusError):
            ask()
    else:
        assert not run(d.read()).online


@pytest.mark.parametrize("here,there", [("12:10", (10, 50)), ("23:50", (1, 20)), ("00:10", (22, 40))])
def test_a_sunsynk_clock_not_answered_for_once_goes_on(here, there, monkeypatch):
    """#1396: an inverter whose clock is off was sent everything again after one such reading."""
    import hp.drivers.sunsynk as ss
    monkeypatch.setattr(ss, "stamp", lambda: f"2027-01-02T{here}:00")
    d, fake, _ = make(SunsynkDriver)
    _ss(fake)
    fake.put("h", 22, [0x1A0C, (12 << 8) | there[0], there[1] << 8])
    run(d.apply(Desired(Mode.CHARGE, 1000)))
    run(d.read())
    n = len(fake.writes)
    monkeypatch.setattr(ss, "stamp", lambda: f"2027-01-02T{here[:4]}5:00")
    fake.fail[("h", 22)] = 6
    assert run(d.read()).mode is Mode.CHARGE and len(fake.writes) == n
    assert run(d._clock()) == there[0] * 100 + there[1] + 5


def test_a_sunsynk_block_lost_on_the_bus_once_is_read_whole_again():
    # #1008: only a refusal is remembered
    d, fake, _ = make(SunsynkDriver, conn={"model": "single"})
    _ss(fake)
    start = MAPS["single"]["spans"][0][0]
    for code, kept in ((11, set()), (6, set()), (None, set()), (2, {start})):          # (None: the link dropped)
        fake.fail[("h", start)] = code
        run(d.read())
        fake.fail.clear()
        assert d._apart == kept, code
        assert run(d.read()).soc == 50
