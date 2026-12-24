"""The backup reserve set in each battery (#788): read and changed through every driver that has one, and the manager's side of it."""
import asyncio
import json
import time
from types import SimpleNamespace as NS

import pytest

from core.models import Desired, Mode
from hp.core import anker_app as happ
from hp.core.reserve import APP_SWITCH, IN_USE, Reserve, check, percent
from hp.core.serde import ValidationError
from hp.drivers import anker_cloud as A
from hp.drivers.anker import AnkerModbusDriver
from hp.drivers.foxess import FoxEssDriver
from hp.drivers.huawei import HuaweiDriver
from hp.drivers.powerwall import PowerwallDriver
from hp.drivers.sigenergy import SigenergyDriver
from hp.drivers.solaredge import SolarEdgeDriver, to_f32
from hp.drivers.solax import SolaxDriver
from hp.drivers.sungrow import SungrowDriver
from hp.drivers.victron import VictronDriver
from hp.manager_reserve import X1_LOGIN, X1_UNREAD, ReserveMixin
from test_drivers import cfg as anker_cfg, eco, fake_anker
from test_vendor_modbus import FakeModbus, make
from test_vendor_more import PW_ENT, FakeHass, cfg, pw_states


def run(c):
    return asyncio.run(c)


def test_what_may_be_sent():
    assert [percent(v) for v in (0, 55.0, 100, 101, -1, None, True, "5")] == [0, 55, 100, None, None, None, None, None]
    plain, sw = Reserve(20, 10, 80, 5), Reserve(30, on=False, can_switch=True)
    assert check(plain, 25, None) == (25, None) and check(plain, 80.0, None) == (80, None)
    assert check(sw, 40, None) == (40, True)                              # a level given to one that is off switches it on
    assert check(sw, None, False) == (30, False) and check(Reserve(None, 5, can_switch=True), None, False) == (5, False)
    for r, level, on, why in ((plain, 27, None, "steps of 5"), (plain, 85, None, "between 10 and 80"), (plain, 5, None, "between"), (plain, 20.5, None, "whole number"),
                              (plain, None, None, "whole number"), (plain, True, None, "whole number"), (plain, 20, True, "cannot be switched"), (sw, 20, "off", "cannot be switched"),
                              (Reserve(20, locked="no, because"), 20, None, "no, because")):
        with pytest.raises(ValueError, match=why):
            check(r, level, on)
    assert plain.view()["level"] == 20 and json.dumps(plain.view())


@pytest.mark.parametrize("cls,addr,raw,sent,lo", [
    (VictronDriver, 2901, [200], [350], 0), (SigenergyDriver, 40046, [200], [350], 0), (HuaweiDriver, 47102, [200], [350], 0),
    (SungrowDriver, 13099, [20], [35], 0), (FoxEssDriver, 41011, [20], [35], 10), (SolarEdgeDriver, 57352, to_f32(20), to_f32(35), 0)], ids=lambda x: getattr(x, "__name__", ""))
def test_inverters_with_a_reserve_register(cls, addr, raw, sent, lo):
    d, fake, _ = make(cls, conn={"model": "h1"}, **({"vebus": FakeModbus()} if cls is VictronDriver else {}))
    fake.put("h", addr, raw)
    r = run(d.reserve())
    assert (r.level, r.lo, r.on, r.locked) == (20, lo, None, "")
    run(d.set_reserve(35))
    assert fake.writes == [(addr, sent)] and run(d.reserve()).level == 35
    fake.put("h", addr, [0xFFFF] * len(raw))                              # "not there"
    assert run(d.reserve()) is None
    fake.fail[("h", addr)] = 2                                            # a model without it
    assert run(d.reserve()) is None


def test_an_inverter_with_none():
    assert run(make(SolaxDriver)[0].reserve()) is None


def test_solarbank():
    async def go():
        async with fake_anker() as dev:
            d = AnkerModbusDriver(anker_cfg(dev.port))
            dev.hold.update({60000: 90, 60001: 10, 60002: 20, 60003: 1})
            dev.inp[32775] = 0b1111
            r = await d.reserve()
            assert (r.level, r.lo, r.hi, r.on, r.locked) == (20, 10, 89, True, "")
            assert d.kept_back() == 0                                     # not read yet
            for limits, floor in (((90, 10, 20, True), 20), ((90, 10, 20, False), 10), ((90, 25, 20, True), 25), ((None, None, None, True), 0)):
                d._limits = limits
                assert d.kept_back() == floor, limits
            await d.set_reserve(35)
            assert dev.hold[60002] == 35 and (await d.reserve()).level == 35
            dev.hold[60003] = 0
            r = await d.reserve()
            assert r.on is False and r.locked == APP_SWITCH and r.level == 35
            dev.inp[32775] = 0b1011                                           # its own list says it has none
            assert await d.reserve() is None
            x1 = AnkerModbusDriver(anker_cfg(dev.port, house_meter=True))
            assert await x1.reserve() is None                                 # (only Anker's cloud has it)
            await d.close(); await x1.close()
    run(go())


def test_ecoflow_stream():
    async def go():
        d = eco({"soc": 60, "backupReverseSoc": 10, "cmsMinDsgSoc": 5, "cmsMaxChgSoc": 90})
        assert await d.reserve() is None                                  # not read yet
        await d.read()
        r = await d.reserve()
        assert (r.level, r.lo, r.hi, r.locked, r.on) == (10, 8, 90, "", None) and d.kept_back() == 10
        await d.set_reserve(30)
        assert d.api.sent == [{"cfgBackupReverseSoc": 30}] and (await d.reserve()).level == 30 and d._cache is None
        await d.read()                                                    # the cloud lags: still 10, and no change to note yet
        assert (await d.reserve()).level == 30 and not d.changes
        await d.apply(Desired(Mode.HOLD))                                 # a Hold meanwhile saves the level just set, not the old one
        assert d._orig["reserve"] == 30
        d.api._q = {**d.api._q, "backupReverseSoc": 30}
        d._orig, d._cache = None, None
        await d.read()
        assert (await d.reserve()).level == 30 and d._set_reserve is None # shown now
        d._set_reserve = ({"backupReverseSoc": 44}, -1e6)                 # never shown: the battery's own word again
        assert (await d.reserve()).level == 30
        d._orig = {"reserve": 30, "wrote": [60]}                          # HomePower has it raised: the user's own is shown
        d._state = {**d._state, "backupReverseSoc": 60}
        r = await d.reserve()
        assert (r.level, r.raised, r.locked) == (30, 60, IN_USE) and d.kept_back() == 30
    run(go())


def test_ecoflow_stream_5000():
    async def go():
        d = eco({"soc": 60, "backupSoc": 100, "backupSocOnOff": False, "workMode": "SELF_CONSUMPTION"})
        await d.read()
        r = await d.reserve()
        assert (r.level, r.on, r.can_switch, r.lo, r.hi) == (100, False, True, 0, 100) and d.kept_back() == 0
        await d.set_reserve(25, True)
        assert d.api.sent == [{"bpBackupConfig": {"backupSocOnOff": True, "backupSoc": 25}}] and d.api.ids == [38]
        assert ((await d.reserve()).level, (await d.reserve()).on) == (25, True)
        await d.set_reserve(25, False)                                    # off keeps its level
        assert d.api.sent[-1] == {"bpBackupConfig": {"backupSocOnOff": False, "backupSoc": 25}} and (await d.reserve()).on is False
        d._set_reserve = ({"backupSocOnOff": True, "backupSoc": 25}, time.monotonic())
        await d.apply(Desired(Mode.HOLD))
        assert (d._orig["on"], d._orig["level"]) == (True, 25)
        d._orig, d._set_reserve = None, None
        d._orig = {"on": True, "level": 25, "mode": None, "wrote": [60]}
        d._state = {**d._state, "backupSoc": 60, "backupSocOnOff": True}
        r = await d.reserve()
        assert (r.level, r.on, r.raised, r.locked) == (25, True, 60, IN_USE) and d.kept_back() == 25
        d._orig, d._state, d.last_quota = None, {}, {"backupSocOnOff": True}
        assert await d.reserve() is None
    run(go())


def test_powerwall():
    hass = FakeHass(pw_states())
    d = PowerwallDriver(cfg("tesla_powerwall", modes=frozenset({Mode.AUTO, Mode.HOLD}), extra={"entities": PW_ENT}), hass)
    assert run(d.reserve()).level == 20 and d.kept_back() == 20
    run(d.set_reserve(35))
    assert hass.calls == [("number", "set_value", {"entity_id": "number.pw_reserve", "value": 35})]
    with pytest.raises(ValueError, match="0-80 % or 100 %"):
        run(d.set_reserve(90))
    d.remember({"reserve": 35, "held": "hold"})
    r = run(d.reserve())
    assert r.locked == IN_USE and r.level == 35 and d.kept_back() == 35
    hass.st["number.pw_reserve"] = NS(state="unavailable", attributes={})
    assert run(d.reserve()) is None


X1 = {"electricity_strategy": {"mode": 0, "conserve_percent": 20}}


def test_the_x1s_reserve_in_ankers_cloud(monkeypatch):
    assert happ.x1_reserve(X1) == 20
    assert [happ.x1_reserve(x) for x in (None, {}, {"electricity_strategy": {"conserve_percent": 120}}, {"electricity_strategy": {"conserve_percent": "x"}})] == [None] * 4
    site = happ.Site("s2", "House", [("A5102", "SN")], happ.x1_plan(X1), None, 20)
    assert happ.unpack(json.loads(json.dumps(happ.pack([site]))))[0].reserve == 20
    old = happ.pack([site])
    del old[0]["reserve"]                                                 # kept by an earlier version
    assert happ.unpack(old)[0].reserve is None

    async def go():
        waits, asked, shown = [], [], [20, 40]

        async def sleep(s):
            waits.append(s)
        monkeypatch.setattr(A.asyncio, "sleep", sleep)
        c = A.AnkerCloud(None, "m", "p", auth={"token": "t", "gtoken": "g", "expires": time.time() + 9e6})

        async def ask(path, body):
            asked.append((path, body))
            if path == happ.SET_X1_COMMAND:
                return {}
            return {"electricity_strategy": {"mode": 0, "conserve_percent": shown.pop(0) if len(shown) > 1 else shown[0]}}
        c.ask = ask
        await c.set_x1_reserve(site, 40)
        body = asked[0][1]
        assert body["electricity_strategy"] == {"conserve_percent": 40} and body["main_sn"] == "SN" and body["station_id"] == "s2" and body["utility_rate_plan"] is None
        assert site.reserve == 40 and waits == [A.SHOWN_WAIT_S]           # read back until the cloud shows it
        with pytest.raises(happ.AnkerError, match="does not show it"):
            await c.set_x1_reserve(site, 55)
    run(go())


class Driver:
    def __init__(self, reserve=None, err=None, x1=False):
        self.r, self.err, self.sent = reserve, err, []
        self.config = NS(extra={"house_meter": x1})
        if x1:
            self.scan = None

    async def reserve(self):
        if isinstance(self.r, Exception):
            raise self.r
        return self.r

    async def set_reserve(self, level, on=None):
        if self.err:
            raise self.err
        self.sent.append((level, on))
        self.r = OSError("gone") if self.r.note == "then gone" else Reserve(level, on=on, can_switch=on is not None)


class Manager(ReserveMixin):
    def __init__(self, **drivers):
        self._adapters = {k: ({}, NS(driver=d)) for k, d in drivers.items()}
        self.devices = {k: {"device_id": k, "kind": "x"} for k in drivers}
        self.anker = self.coordinator = None


def test_the_managers_side():
    async def go():
        m = Manager(a=Driver(Reserve(20)), b=Driver(OSError("no answer")), c=NS(config=None), none=Driver(None), x=Driver(x1=True))
        assert [m.kept_back(x) for x in ("a", "nope", "x")] == [0, 0, 0]       # not known
        m._adapters["a"][1].driver.kept_back = lambda: 20
        m._adapters["b"][1].driver.kept_back = lambda: 1 / 0
        assert [m.kept_back(x) for x in "ab"] == [20, 0]
        got = await m.reserves()
        assert set(got) == {"a", "x"} and got["a"]["level"] == 20 and got["x"]["locked"] == X1_LOGIN
        refreshed = []

        async def refresh():
            refreshed.append(1)
        m.coordinator = NS(_snap=NS(devices={"none": NS(actual=None)}), async_request_refresh=refresh)
        assert (await m.set_reserve("a", 35))["reserve"]["level"] == 35 and refreshed == [1]
        assert "none" not in await m.reserves()                           # not answering: not asked
        m._adapters["s"] = ({}, NS(driver=Driver(Reserve(30, on=True, can_switch=True))))
        m.devices["s"] = {"device_id": "s"}
        assert (await m.set_reserve("s", on=False))["reserve"]["on"] is False and m._adapters["s"][1].driver.sent == [(30, False)]
        assert (await m.set_reserve("s", 40))["reserve"]["on"] is True
        m._adapters["g"] = ({}, NS(driver=Driver(Reserve(30, note="then gone"))))
        m.devices["g"] = {"device_id": "g"}
        assert await m.set_reserve("g", 40) == {"reserve": None}          # sent; what it says afterwards is not known
        for did, driver, level, why in (("nope", None, 5, "not answering"), ("a", None, 101, "between 0 and 100"), ("a", Driver(Reserve(1), OSError("said no")), 5, "did not accept it"),
                                        ("a", Driver(OSError("silent")), 5, "did not accept it"), ("x", None, 5, "Anker login")):
            if driver:
                m._adapters[did] = ({}, NS(driver=driver))
            with pytest.raises(ValidationError, match=why):
                await m.set_reserve(did, level)

        # an X1: Anker's cloud
        class Schedules:
            sites = [happ.Site("s2", "House", [("A5102", "SN")], None, None, None)]
            fail = False

            async def write_reserve(self, site_id, level):
                if self.fail:
                    raise ValidationError("Anker said no")
                assert site_id == "s2"
                self.sites[0].reserve = level
        m.anker = Schedules()
        m._x1_site = lambda did: m.anker.sites[0]
        assert (await m.reserves())["x"]["locked"] == X1_UNREAD
        m.anker.sites[0].reserve = 20
        x = (await m.reserves())["x"]
        assert (x["level"], x["lo"], x["hi"], x["locked"]) == (20, 0, 80, "")
        assert (await m.set_reserve("x", 35))["reserve"]["level"] == 35
        m.anker.fail = True
        with pytest.raises(ValidationError, match="Anker said no"):
            await m.set_reserve("x", 40)
        del m._x1_site
        m.anker.sites = []
        assert m._x1_site("x") is None
        m.devices["x"].update(kind="anker_x1")
        m.anker.sites = [happ.Site("s2", "House", [("A5102", "SN")], None, None, 20)]
        assert m._x1_site("x").reserve == 20 and m.kept_back("x") == 20
    run(go())
