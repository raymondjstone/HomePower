"""The control loop when things go wrong around it: failing reads, reports and saves, test runs, Test control and hand-back."""
import _home  # noqa: F401 - sets up the paths first
import asyncio
from datetime import timedelta
from types import SimpleNamespace
from homeassistant.util import dt as dt_util
from custom_components.homepower import coordinator as C
from custom_components.homepower.core.models import Actual, Desired, Mode
from custom_components.homepower.drivers.modbus import ModbusError


def boom(*a, **kw):
    raise RuntimeError("boom")


async def aboom(*a, **kw):
    raise RuntimeError("boom")


async def loop():
    h = await _home.Home().start()
    coord, mgr = h.coord, h.mgr
    adapter = coord.adapters[0]

    # a read that raises is only an offline reading; an override runs out
    real_read, adapter.read = adapter.read, aboom
    assert not (await coord._read(adapter)).online
    adapter.read = real_read
    coord.set_override(["a"], Desired(Mode.HOLD), 1)
    coord.overrides["a"] = (coord.overrides["a"][0], dt_util.now() - timedelta(minutes=1))
    assert coord._active_overrides(dt_util.now()) == {}

    # nothing secondary can stop the loop
    names = ("_account", "_check_alerts", "_learn_rates", "_record_plan", "_note_solar", "_note_decision", "_startup_check", "_day_plan")
    saved = {n: getattr(coord, n) for n in names if hasattr(coord, n)}
    for n in saved:
        setattr(coord, n, boom)
    real_save, mgr.save_runtime = mgr.save_runtime, aboom
    coord._started, coord._last_persist = False, -1e9
    coord.set_override(["a"], Desired(Mode.HOLD), 5)
    await coord.async_refresh()
    assert coord.last_update_success
    for n, fn in saved.items():
        setattr(coord, n, fn)
    mgr.save_runtime = real_save

    # a command that cannot be sent is recorded, and the keep-alive failing is ignored
    real_apply, adapter.apply = adapter.apply, aboom
    coord.clear_override(None)
    coord.set_override(["a"], Desired(Mode.CHARGE, 500), 5)
    await coord.async_refresh()
    assert coord._snap.devices["a"].last_error
    st = coord._snap.devices["a"]

    # one the battery took, with only its answer lost: not failed any more once it reads back (#1198)
    async def answer_lost(want):
        await real_apply(want)
        raise RuntimeError("the answer was lost")
    adapter.apply, st.last_apply = answer_lost, None
    await coord.async_refresh()
    assert "lost" in st.last_error and "error:a" in coord.alerts.active()
    await coord.async_refresh()
    assert st.last_error is None and st.last_command["result"] == "confirmed" and "error:a" not in coord.alerts.active()
    # (whatever put the error there: also with no command on record)
    st.last_error, st.last_command = "old", None
    await coord.async_refresh()
    assert st.last_error is None and st.last_command is None
    for said, then in (("not yet confirmed", "confirmed"), ("waiting for the cloud to show it", "confirmed"), ("dry run: not sent",) * 2):
        st.last_command = {"at": "", "mode": "charge", "power_w": 500, "result": said}
        await coord.async_refresh()
        assert st.last_command["result"] == then
    adapter.apply = aboom
    st.release_pending, st.last_keepalive = True, -1e9
    adapter.config.extra["watchdog"] = True
    adapter.keepalive = aboom
    await coord._keepalive(1e6, [adapter])

    # a test run sends nothing
    sent = []

    async def record(want):
        sent.append(want.mode)

    adapter.apply = record
    coord.apply_settings({"dry_run": True})
    coord.clear_override(None)
    coord.set_override(["a"], Desired(Mode.DISCHARGE, 500), 5)
    st.last_applied = None
    await coord.async_refresh()
    assert Mode.DISCHARGE not in sent and st.last_command["result"] == "dry run: not sent", (sent, st.last_command)
    said = lambda: sum("DRY RUN" in e[2] for e in coord._snap.events)  # noqa: E731
    first = said()
    await coord.async_refresh()
    await coord.async_refresh()
    assert said() == first == 1, first                               # not again every cycle (#708)
    coord.set_override(["a"], Desired(Mode.DISCHARGE, 1500), 5)
    await coord.async_refresh()
    assert said() == 2                                               # a really different one is said at once
    coord.apply_settings({})

    # hand-back: one battery that will not answer stays marked, and is retried
    adapter.apply = aboom
    st.release_pending = True
    await coord.release_all(force=True)
    assert "a" in coord._retry_handback and st.release_pending
    lock = coord._send_lock()
    await lock.acquire()
    real_limit, C.HANDBACK_TIMEOUT_S = C.HANDBACK_TIMEOUT_S, 0.05
    adapter.apply = record
    await coord.release_all(force=True, closing=True)                # a command stuck going out: hand back anyway
    assert not st.release_pending
    C.HANDBACK_TIMEOUT_S = real_limit
    lock.release()
    await mgr.set_paused(True)
    await coord.release_all()                                         # paused: nothing is touched, totals are still saved
    await mgr.set_paused(False)
    adapter.apply = real_apply
    print("loop     : survives failing parts; test run and hand-back")
    await h.stop()


async def test_control():
    h = await _home.Home().start()
    coord = h.coord
    coord._closing = False
    adapter = coord.adapters[0]

    async def no_wait(s):
        return None

    real_sleep, C.asyncio.sleep = C.asyncio.sleep, no_wait

    def results(r):
        return {s["name"]: s["ok"] for s in r["steps"]}

    assert (await coord.test_control("nope"))["steps"][0]["name"] == "find battery"
    coord.testing.add("a")
    assert (await coord.test_control("a"))["steps"][0]["name"] == "already testing"
    coord.testing.discard("a")
    await h.mgr.set_safe(True)
    assert (await coord.test_control("a"))["steps"][0]["name"] == "safe mode"
    await h.mgr.set_safe(False)

    battery = {"soc": 50.0, "mode": Mode.AUTO, "power": 0.0, "online": True, "follow": True, "step": 800.0}

    async def read():
        return Actual(online=battery["online"], soc=battery["soc"], mode=battery["mode"], power_w=battery["power"])

    async def apply(want):
        if battery["follow"]:
            battery["mode"] = want.mode
            sign = {Mode.CHARGE: 1, Mode.DISCHARGE: -1}.get(want.mode, 0)
            battery["power"] = sign * battery["step"]

    adapter.read, adapter.apply = read, apply
    battery["online"] = False
    assert results(await coord.test_control("a"))["battery readable"] is False
    battery["online"] = True
    adapter.config.extra["control_enabled"] = False
    assert results(await coord.test_control("a"))["control allowed"] is False
    adapter.config.extra["control_enabled"] = True
    # a hand-back the battery does not take is tried again by the loop, while paused too (#696)
    await h.mgr.set_paused(True)
    good = adapter.apply

    async def deaf_to_auto(want):
        if want.mode is not Mode.AUTO:
            await good(want)
    adapter.apply = deaf_to_auto
    assert results(await coord.test_control("a"))["handed back"] is False
    assert "a" in coord._retry_handback and battery["mode"] is not Mode.AUTO
    adapter.apply = good
    coord._snap.devices["a"].last_apply = None
    await coord.async_refresh()
    assert battery["mode"] is Mode.AUTO and not coord._snap.devices["a"].release_pending and "a" not in coord._retry_handback
    await h.mgr.set_paused(False)
    battery["power"] = 0.0
    battery["soc"] = 99.0                                             # full: tested by discharging
    assert any(n.startswith("sent discharge") for n in results(await coord.test_control("a")))
    battery["soc"] = 12.0
    caps = adapter.config.caps
    import dataclasses
    adapter.config.caps = dataclasses.replace(caps, supported_modes=frozenset({Mode.AUTO, Mode.HOLD}))
    assert "sent hold" in results(await coord.test_control("a"))
    adapter.config.caps, battery["soc"] = caps, 50.0

    # does its power follow, not only its setting (#1197)? (what each reading says, the first one before the command)
    for powers, ok, words in (((0.0, 90.0), True, "its power is 90 W"), ((95.0, 100.0), True, "charging already"),
                              ((-700.0, -650.0, None, 60.0), True, "its power is 60 W"), ((-700.0, -650.0), False, "still -650 W"), ((0.0, None), None, "")):
        battery["mode"], left = Mode.AUTO, list(powers)

        async def read_next(left=left):
            a = await read()
            return dataclasses.replace(a, power_w=left.pop(0) if len(left) > 1 else left[0])

        adapter.read = read_next
        r = await coord.test_control("a")
        got = [s for s in r["steps"] if s["name"] == "battery's power followed"]
        assert r["ok"] and [s["ok"] for s in got] == ([] if ok is None else [ok]) and all(s["info"] and words in s["detail"] for s in got), (powers, r)
    adapter.read = read

    # the local EcoFlow driver also checks which way the power moved
    adapter.config.extra["driver"] = "ecoflow_modbus"
    seen = []
    for step in (800.0, -800.0, 5.0, None):
        battery["power"], battery["mode"] = 0.0, Mode.AUTO
        battery["step"] = step if step is not None else 0.0

        async def read_step(step=step):
            a = await read()
            return dataclasses.replace(a, power_w=None) if step is None else a

        adapter.read = read_step
        r = await coord.test_control("a")
        seen.append(next(s for s in r["steps"] if s["name"] == "power moves the right way"))
    assert [s["ok"] for s in seen] == [True, False, True, True] and "reversed" in seen[1]["detail"], seen
    adapter.read = read

    async def fails(want):
        raise RuntimeError("refused")

    adapter.apply = fails
    assert results(await coord.test_control("a"))["error"] is False
    C.asyncio.sleep = real_sleep
    adapter.apply = apply
    print("test ctl : every refusal and outcome")
    await h.stop()


async def x1_limits_and_removal():
    h = await _home.Home().start()
    coord = h.coord
    adapter = coord.adapters[0]
    adapter.config.extra["house_meter"] = True
    calls = []

    async def limits(import_w, export_w, mine, orig):
        calls.append((import_w, export_w))
        if calls[-1] == (None, None) and len(calls) > 2:
            raise ModbusError("no answer")
        mine["export"] = 500
        return ["export limit 500 W"]

    adapter.driver.set_grid_limits = limits
    coord.apply_settings({"x1_grid_limits": True, "export_limit_w": 500, "dry_run": True})
    coord._x1_at = -1e9
    await coord._sync_x1_limits(1e9, [adapter])
    assert calls == []                                                # test run: nothing new is written
    coord.apply_settings({"x1_grid_limits": True, "export_limit_w": 500})
    # not answering, or running off the grid (a power cut): nothing is written to it now
    for act, when in ((Actual(online=False), 1.5e9), (Actual(online=True, soc=50, off_grid=True), 1.6e9)):
        coord._snap.devices["a"].actual = act
        await coord._sync_x1_limits(when, [adapter])
        assert calls == [], (act, calls)
    coord._snap.devices["a"].actual = Actual(online=True, soc=50)
    coord._x1_at = -1e9
    await coord._sync_x1_limits(2e9, [adapter])
    assert calls and calls[-1][1] == 500, calls
    coord.testing.add("a")                                            # under Test control the test reads the battery itself:
    held = coord._snap.devices["a"].actual                            # the loop reuses its last reading, never a second read
    assert await coord._read(adapter) is held
    coord.testing.discard("a")
    calls.extend([(0, 0), (0, 0)])
    await coord.release_x1_limits("a")                                # being deleted while the X1 does not answer: the user is told
    assert not [k for k in coord._event_state if k.startswith("x1lim:a:")]
    await coord.release_x1_limits("a")                                # nothing of HomePower's left in it
    coord.__dict__.setdefault("_own_last", {})["a"] = ((10.0, 9.0), 0.0)   # its own lifetime counters, last reported
    coord.__dict__.setdefault("_own_wait", {})["a"] = 0.0
    coord.set_config([], coord.schedules, coord.goals)                # the battery removed: what was kept about it goes
    assert "a" not in coord._snap.devices
    assert "a" not in coord._own_last and "a" not in coord._own_wait   # (a new battery with the same name never gets them)
    print("x1       : limits written, and taken off on removal")
    await h.stop()


async def conditional_schedule():
    """A schedule with a condition runs only while its Home Assistant entity is on (a tariff's cheap window, say)."""
    h = await _home.Home().start()
    h.hass.states.async_set("binary_sensor.cheap", "off")
    await h.mgr.save_schedule({"id": "Cheap", "all_day": True, "mode": "charge", "power_w": 1500, "condition_entity": "binary_sensor.cheap"})
    await h.coord._async_update_data()
    off = h.coord.view()["devices"]["a"]["desired_mode"]
    h.hass.states.async_set("binary_sensor.cheap", "on")
    await h.coord._async_update_data()
    on = h.coord.view()["devices"]["a"]
    print("condition:", off, "->", on["desired_mode"], on["power_w"])
    assert off != "charge" and on["desired_mode"] == "charge" and on["power_w"] == 1500
    h.hass.states.async_set("binary_sensor.cheap", "unavailable")
    await h.coord._async_update_data()
    assert h.coord.view()["devices"]["a"]["desired_mode"] != "charge", "unavailable is not on"
    await h.stop()


async def renewals():
    """#492: a command that runs out on the battery's side is renewed by the controller, under its send lock, only while it
    may write: never while paused, with the battery's control off, or under Test control."""
    from custom_components.homepower.adapters.direct import DirectAdapter
    h = await _home.Home().start()
    coord, mgr = h.coord, h.mgr
    renewed = []

    class Driver:
        def __init__(self, did, fail=False):
            self.did, self.fail = did, fail

        async def renew(self):
            if self.fail:
                raise RuntimeError("link down")
            renewed.append(self.did)

    def adapter(did, control=True, fail=False):
        cfg = SimpleNamespace(device_id=did, extra={"control_enabled": control})
        return DirectAdapter(cfg, Driver(did, fail))
    on, off, broken = adapter("on"), adapter("off", control=False), adapter("broken", fail=True)
    await coord._renew([on, off, broken])
    assert renewed == ["on"]                               # (the failing one is only logged: tried again next cycle)
    mgr.paused = True
    renewed.clear()
    await coord._renew([on, off])
    assert renewed == []                                   # paused: nothing written
    mgr.paused = False
    coord.testing.add("on")
    await coord._renew([on])
    assert renewed == []                                   # under Test control: the test sends its own commands
    coord.testing.discard("on")
    await DirectAdapter(SimpleNamespace(device_id="x", extra={}), object()).renew()      # (a driver with nothing to renew)
    await coord.async_refresh()                            # (every cycle renews, the simulated batteries have nothing to)
    assert coord.last_update_success
    await h.stop()


async def said_again():
    """A battery that reads as doing what is wanted, and must be told all the same: after a restart, or its command runs out
    unnoticed (#1207), and when only the level to stop at has changed (#1208)."""
    from custom_components.homepower.core.serde import device_from_dict
    from test_vendor_modbus import FakeModbus
    h = await _home.Home().start(batteries=())
    coord, mgr = h.coord, h.mgr
    coord._async_schedule = None

    def battery(kind, driver, fake):
        a = mgr.make_adapter(device_from_dict({"device_id": "s", "name": "S", "kind": kind, "driver": driver, "capacity_wh": 10000,
                                               "max_charge_w": 5000, "max_discharge_w": 5000, "min_soc": 10,
                                               "connection": {"host": "127.0.0.1"}}))
        a.config.extra["control_enabled"], a.driver.client = True, fake
        mgr.tests["s"] = {"ok": True, "at": "2026-01-01T00:00:00+00:00"}
        coord.set_config([a], [], [])
        return a

    async def cycle(fake, target):
        """One cycle; what it wrote."""
        coord.set_override(["s"], Desired(Mode.CHARGE, 1000, target_soc=target), 60)
        fake.writes.clear()
        await coord.async_refresh()
        return [addr for addr, _ in fake.writes]
    fake = FakeModbus()
    battery("solaredge_storedge", "solaredge", fake)
    assert 57357 in await cycle(fake, 90)
    assert await cycle(fake, 90) == []
    coord._snap.devices.clear()                                      # Home Assistant restarted: nothing sent since
    battery("solaredge_storedge", "solaredge", fake)
    assert 57355 in await cycle(fake, 90), "the command's clock starts again"
    assert coord._snap.devices["s"].decision == "apply" and await cycle(fake, 90) == []
    fake = FakeModbus()
    coord._snap.devices.clear()
    battery("alphaess", "alphaess", fake)
    fake.put("h", 0x0102, [400])
    await cycle(fake, 60)
    assert fake.h[0x0886] == round(60 / 0.392) and await cycle(fake, 90) == []      # (soon after the last: not yet)
    coord._snap.devices["s"].last_apply -= 1000
    assert 0x0880 in await cycle(fake, 90) and fake.h[0x0886] == round(90 / 0.392)
    assert any("to stop at 90% (now 60%)" in str(x) for x in coord._snap.events), "said in the activity list"
    import dataclasses
    for says in (None, "It is full."):                               # a charge that says why it takes nothing did not fail (#1210)
        fake = FakeModbus()
        coord._snap.devices.clear()
        coord.traces.cancel("s")
        a = battery("solaredge_storedge", "solaredge", fake)
        a.config.caps = dataclasses.replace(a.config.caps, power_control=False)
        mgr.confirmed.add("s")
        real = a.driver.read

        async def read(real=real, says=says):
            return dataclasses.replace(await real(), soc=None, power_w=0.0, not_charging=says)
        a.driver.read = read
        assert 57357 in await cycle(fake, 90)
        assert ("s" in coord.traces._open) is (says is None), says
    coord.traces.cancel("s")
    for paused in (False, True):                                     # handed back, and under control again by itself (#1211)
        fake = FakeModbus()
        coord._snap.devices.clear()
        a = battery("marstek_venus", "marstek", fake)
        fake.put("h", 34002, [500])
        fake.put("h", 43000, [1])
        await cycle(fake, 90)
        assert fake.h[42010] == 1
        coord.clear_override(["s"])
        await coord.async_refresh()
        st = coord._snap.devices["s"]
        assert fake.h[42000] == 0x55BB and not st.release_pending
        mgr.paused = paused
        fake.h[42000] = 0x55AA                                       # it did not stay let go: it stands still
        fake.writes.clear()
        st.last_apply -= 1000
        await coord.async_refresh()
        assert (43000, [1]) in fake.writes and fake.h[42000] == 0x55BB, (paused, fake.writes)
        await coord.async_refresh()
        assert not coord._snap.devices["s"].release_pending and "s" not in coord._retry_handback
        mgr.paused = False
    await h.stop()


async def main():
    await renewals()
    await said_again()
    await loop()
    await conditional_schedule()
    await test_control()
    await x1_limits_and_removal()
    print("E2E LOOP OK")


asyncio.run(main())
