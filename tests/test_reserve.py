"""The backup reserve set in each battery (#788): read and changed through every driver that has one, and the manager's side of it."""
import json
import time
from types import SimpleNamespace as NS

import pytest

from one_loop import run
from core.models import Desired, Mode
from hp.core import anker_app as happ
from hp.core.reserve import IN_USE, NO_SWITCH, Reserve, check, percent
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
from hp import manager_reserve as MR
from hp.manager_reserve import REFUSED, SB_LOGIN, SB_NOT_FOUND, X1_LOGIN, X1_UNREAD, ReserveMixin
from test_drivers import cfg as anker_cfg, eco, fake_anker
from test_vendor_modbus import FakeModbus, make
from test_vendor_more import PW_ENT, FakeHass, cfg, pw_states


def test_limits_with_a_register_missing_are_not_shown():
    from core.reserve import limits_shown
    assert limits_shown((100, 5, 20, True)) == [100, 5, 20, True] and limits_shown((100, 5, None, False)) == [100, 5, None, False]
    assert limits_shown(None) is None and limits_shown((None, 5, 20, True)) is None and limits_shown((100, 0xFFFF, 20, True)) is None
    assert limits_shown((100, 5, 0xFFFF, True)) == [100, 5, None, False], "a reserve that is no level (#869)"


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


@pytest.mark.parametrize("cls,addr,raw,changed", [
    (VictronDriver, 2901, [200], 35), (SigenergyDriver, 40046, [200], 35), (HuaweiDriver, 47102, [200], 35), (SungrowDriver, 13099, [20], 35),
    (FoxEssDriver, 41011, [20], 35), (SolarEdgeDriver, 57352, to_f32(20), 35)], ids=lambda x: getattr(x, "__name__", ""))
def test_the_reserve_in_an_inverter_is_counted_as_kept_back(cls, addr, raw, changed, monkeypatch):
    # #1137: only Anker, EcoFlow and Powerwall said what they keep back, so plans went below what these give
    from hp.core.models import Actual
    from hp.drivers import vendor_modbus as V

    d, fake, _ = make(cls, conn={"model": "h1"}, **({"vebus": FakeModbus()} if cls is VictronDriver else {}))
    fake.put("h", addr, raw)
    clock, reads, real = [1000.0], [], d.reserve

    async def fine():
        return Actual(online=True, soc=50.0)

    async def counted():
        reads.append(clock[0])
        return await real()
    monkeypatch.setattr(V, "time", NS(monotonic=lambda: clock[0]))
    d._read, d.reserve = fine, counted
    assert d.kept_back() == 0
    for _ in range(3):
        run(d.read())
        clock[0] += 10
    assert d.kept_back() == 20 and len(reads) == 1                       # with the slow readings, not every time
    run(d.set_reserve(changed))
    run(d.read())
    assert d.kept_back() == changed and len(reads) == 2                  # changed from here: at once

    async def lost():
        raise V.ModbusError("no reply")
    d.reserve = lost
    clock[0] += 700
    assert run(d.read()).online and d.kept_back() == changed             # a miss: not offline, and the last one stands
    if cls is SungrowDriver:                                             # its backup mode off: nothing is kept back
        d.reserve = counted
        fake.put("h", 13074, [0x55])
        clock[0] += 700
        run(d.read())
        assert d.kept_back() == 0


def test_sungrow_reserve_counts_only_in_backup_mode():
    """#987: a forced discharge goes through the reserve while the inverter's backup mode is off."""
    d, fake, _ = make(SungrowDriver)
    fake.put("h", 13099, [20])
    for mode, said in ((0xAA, False), (0x55, True), (0, False)):
        fake.put("h", 13074, [mode])
        assert bool(run(d.reserve()).note) is said and run(d.reserve()).level == 20
    fake.fail[("h", 13074)] = 2
    assert run(d.reserve()).note == ""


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
            assert d.kept_back() == 20 and d.soc_limits() == (90, 10)
            d._limits = None
            assert d.kept_back() == 0 and d.soc_limits() == (None, None)  # not read yet
            for limits, floor in (((90, 10, 20, True), 20), ((90, 10, 20, False), 10), ((90, 25, 20, True), 25), ((None, None, None, True), 0)):
                d._limits = limits
                assert d.kept_back() == floor, limits
            await d.set_reserve(35)
            assert dev.hold[60002] == 35 and (await d.reserve()).level == 35
            dev.hold[60003] = 0
            r = await d.reserve()
            assert r.on is False and r.locked == "" and r.level == 35 and d.kept_back() == 10
            del dev.hold[60003]                                           # it does not say
            r = await d.reserve()
            assert r.on is None and r.locked == NO_SWITCH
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
            auth_failed = False
            sites = [happ.Site("s2", "House", [("A5102", "SN")], None, None, None)]
            fail = False

            async def write_reserve(self, site_id, level):
                if self.fail:
                    raise ValidationError("Anker said no")
                assert site_id == "s2"
                self.sites[0].reserve = level
        m.anker = Schedules()
        m._anker_site = lambda did: m.anker.sites[0]
        assert (await m.reserves())["x"]["locked"] == X1_UNREAD
        m.anker.sites[0].reserve = 20
        x = (await m.reserves())["x"]
        assert (x["level"], x["lo"], x["hi"], x["locked"], x["login"]) == (20, 0, 80, "", "")
        m.anker.auth_failed = True                                        # what was read stays; to change it: the login
        x = (await m.reserves())["x"]
        assert (x["level"], x["locked"], x["login"]) == (20, REFUSED, "anker")
        m.anker.auth_failed = False
        assert (await m.set_reserve("x", 35))["reserve"]["level"] == 35
        m.anker.fail = True
        with pytest.raises(ValidationError, match="Anker said no"):
            await m.set_reserve("x", 40)
        del m._anker_site
        m.anker.sites = []
        assert m._anker_site("x") is None
        m.devices["x"].update(kind="anker_x1")
        m.anker.sites = [happ.Site("s2", "House", [("A5102", "SN")], None, None, 20)]
        assert m._anker_site("x").reserve == 20 and m.kept_back("x") == 20
    run(go())


SOC = {"backup_reserve": 5, "charge_upper_limit": 100, "backup_reserve_switch": 0, "discharge_lower_limit": 5, "soc_calibration_enable": 1}


def test_a_solarbanks_switch_as_the_app_sends_it():
    """#791: the whole record, its other fields as they were and the limits as the battery itself has them."""
    assert [happ.soc_param(x) for x in (None, {"param_data": "not json"}, {"param_data": "[1]"}, {"param_data": SOC}, {"param_data": json.dumps(SOC)})] == [{}, {}, {}, SOC, SOC]
    assert json.loads(happ.soc_body("s", SOC, 30, False, (None, None))["param_data"]) == {**SOC, "backup_reserve": 30}

    async def go():
        site, asked = happ.Site("s1", "Solarbank 4", [("AE103", "SN")], None, None, None), []
        c = A.AnkerCloud(None, "m", "p", auth={"token": "t", "gtoken": "g", "expires": time.time() + 9e6})
        have = {"param_data": json.dumps(SOC)}

        async def post(path, body, bare=False):
            asked.append((path, body, bare))
            return {} if path == happ.SET_SITE_PARAM else have
        c._post = post
        await c.set_solarbank_reserve(site, 30, True, (90, 10))
        assert asked[0] == (happ.SITE_PARAM, {"site_id": "s1", "param_type": "27"}, False)
        path, body, bare = asked[1]
        assert (path, bare, body["site_id"], body["param_type"], body["cmd"]) == (happ.SET_SITE_PARAM, True, "s1", "27", 0)
        assert json.loads(body["param_data"]) == {"backup_reserve": 30, "charge_upper_limit": 90, "backup_reserve_switch": 1, "discharge_lower_limit": 10, "soc_calibration_enable": 1}
        have = {"param_data": {}}                                         # a site with none: nothing is sent
        with pytest.raises(happ.AnkerError, match="nothing was changed"):
            await c.set_solarbank_reserve(site, 30, True, (90, 10))
        assert len(asked) == 3
    run(go())


def test_a_solarbank_is_switched_from_here(monkeypatch):
    async def go():
        waits = []

        async def sleep(s):
            waits.append(s)
        monkeypatch.setattr(MR.asyncio, "sleep", sleep)

        class Bank:
            """A battery whose switch follows Anker's cloud after `lag` reads."""
            scan = None

            def __init__(self):
                self.config, self.level, self.on, self.lag, self.next, self.sent = NS(extra={}), 5, False, 0, None, []

            async def reserve(self):
                if self.next is not None:
                    self.lag -= 1
                    if self.lag == 1:
                        raise OSError("one read missed")
                    if self.lag < 0:
                        self.on, self.next = self.next, None
                return Reserve(self.level, 5, 99, on=self.on)

            async def set_reserve(self, level, on=None):
                self.sent.append(level)
                self.level = level

            def soc_limits(self):
                return 100, 5

        bank, told = Bank(), []
        m = Manager(b=bank)
        m.devices["b"].update(kind="anker_solarbank")
        r = (await m.reserves())["b"]
        assert (r["level"], r["on"], r["locked"], r["login"], r["can_switch"]) == (5, False, SB_LOGIN, "anker", False)
        with pytest.raises(ValidationError, match="add your Anker login"):
            await m.set_reserve("b", 30)

        class Schedules:
            auth_failed, sites = True, []

            async def write_reserve(self, site_id, level, on=True, limits=None):
                told.append((site_id, level, on, limits))
                bank.next, bank.lag = on, 2
        m.anker = Schedules()
        assert (await m.reserves())["b"]["locked"] == REFUSED
        m.anker.auth_failed = False
        r = (await m.reserves())["b"]
        assert (r["locked"], r["login"]) == (SB_NOT_FOUND, "")            # another account's
        m.anker.sites = [happ.Site("s1", "Solarbank 4", [("AE103", "SN")], None, None, None)]
        r = (await m.reserves())["b"]
        assert (r["locked"], r["login"], r["can_switch"], r["level"], r["lo"]) == ("", "", True, 5, 6)      # (on: above the discharge limit)
        with pytest.raises(ValidationError, match="between 6 and 99"):
            await m.set_reserve("b", 5)
        # on, at 30 %: through the cloud, then waited for on the battery; its level, still the old one, is set there
        r = (await m.set_reserve("b", 30))["reserve"]
        assert (r["on"], r["level"]) == (True, 30) and told == [("s1", 30, True, (100, 5))] and bank.sent == [30] and waits == [MR.SHOWN_WAIT_S] * 2
        await m.set_reserve("b", 40)                                      # on already: its level over Modbus alone
        assert bank.sent == [30, 40] and len(told) == 1
        assert (await m.set_reserve("b", on=False))["reserve"]["on"] is False and told[1] == ("s1", 40, False, (100, 5)) and bank.sent == [30, 40]
        bank.on = True
        login, m.anker = m.anker, None                                    # on, with no login: its level can be set, not its switch
        r = (await m.reserves())["b"]
        assert (r["locked"], r["note"], r["login"], r["can_switch"]) == ("", SB_LOGIN, "anker", False)
        assert (await m.set_reserve("b", 45))["reserve"]["level"] == 45
        with pytest.raises(ValidationError, match="cannot be switched"):
            await m.set_reserve("b", on=False)
        m.anker = login

        async def lost(site_id, level, on=True, limits=None):
            bank.next = None
        m.anker.write_reserve = lost                                      # the cloud says yes, the battery never shows it
        with pytest.raises(ValidationError, match="does not show it yet"):
            await m.set_reserve("b", on=False)
        waits.clear()

        async def removed(site_id, level, on=True, limits=None):
            m._adapters["b"] = ({}, NS(driver=Bank()))
        m.anker.write_reserve = removed                                   # edited meanwhile: the old connection is left alone
        with pytest.raises(ValidationError, match="does not show it yet"):
            await m.set_reserve("b", on=False)
        assert waits == []
    run(go())
