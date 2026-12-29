"""A battery deleted, or its control switched off, while a control cycle is about to send it a command: it ends up on its own
control, never forced with nothing managing it. And after Safe mode the next command goes out at once (#742)."""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

import asyncio, logging, tempfile
from types import SimpleNamespace
import conftest  # noqa: F401
import _harness
from test_drivers import FakeAnker
from homeassistant.core import HomeAssistant
from homeassistant.config_entries import ConfigEntry
from homeassistant.util import dt as dt_util
from custom_components.homepower import autodiscover as AD, coordinator as CO
from custom_components.homepower.core.models import Desired, Mode
from custom_components.homepower.coordinator import HomePowerCoordinator
from custom_components.homepower.manager import HomePowerManager


async def main():
    dt_util.set_default_time_zone(dt_util.get_time_zone("Europe/London"))
    tmp = tempfile.mkdtemp(); hass = HomeAssistant(tmp); hass.config.config_dir = tmp
    dev = FakeAnker(); srv = await asyncio.start_server(dev.handle, "127.0.0.1", 0); port = srv.sockets[0].getsockname()[1]
    entry = ConfigEntry(data={}, disabled_by=None, discovery_keys={}, domain="homepower", entry_id="e1", minor_version=1, options={},
                        pref_disable_new_entities=False, pref_disable_polling=False, source="user", subentries_data=[],
                        title="HomePower", unique_id="homepower", version=1)
    mgr = HomePowerManager(hass); await mgr.async_load()
    coord = HomePowerCoordinator(hass, entry, mgr, *mgr.build()); mgr.coordinator = coord
    _harness.attach(hass, entry, mgr)
    hass.config_entries = SimpleNamespace(async_get_known_entry=lambda i: entry, async_entries=lambda *a: [entry],
                                          async_update_entry=lambda e, options=None, **kw: coord.apply_settings(options) or True)
    raw = {"device_id": "a", "name": "A", "kind": "anker_e5000_pro", "connection": {"host": "127.0.0.1", "port": port}, "control_enabled": True}
    mode = lambda: dev.hold[10064]

    async def with_a_command_waiting(job):
        """`job` run while a cycle that has decided to charge waits its turn to send."""
        await mgr.save_device(raw)
        await coord.async_refresh()
        await coord._send_lock().acquire()
        coord.set_override(["a"], Desired(Mode.CHARGE, 900), 30)
        cycle = asyncio.create_task(coord._async_update_data())
        while not coord._send_lock()._waiters:
            await asyncio.sleep(0.01)
        doing = asyncio.create_task(job())
        await asyncio.sleep(0.1)
        coord._send_lock().release()
        await asyncio.gather(cycle, doing)
        for _ in range(2):
            await coord.async_refresh()

    await with_a_command_waiting(lambda: mgr.delete_device("a"))
    assert mode() == 0 and not coord.adapters and not coord.leaving, (mode(), coord.adapters, coord.leaving)
    print("deleted  : left on its own control")
    await with_a_command_waiting(lambda: mgr.save_device({**raw, "control_enabled": False}))
    assert mode() == 0 and not coord.leaving and "a" not in mgr.forced, (mode(), coord.leaving, mgr.forced)
    assert coord._snap.devices["a"].desired is not None          # (still shown what it would do)
    print("revoked  : left on its own control")

    # safe mode hands it back; switched off, the override goes out at the next cycle, not after the cooldown
    await mgr.save_device(raw)
    await coord.async_refresh()
    assert mode() == 3
    await mgr.set_safe(True)
    assert mode() == 0
    await mgr.set_safe(False)
    await coord.async_refresh()
    assert mode() == 3, "the first command after Safe mode waited for the cooldown"
    # switched on and off again while the batteries are still being handed back: off, as asked last (#1081)
    await coord._send_lock().acquire()
    on = asyncio.create_task(mgr.set_safe(True))
    while not coord._send_lock()._waiters:
        await asyncio.sleep(0.01)
    await mgr.set_safe(False)
    coord._send_lock().release()
    await on
    assert not mgr.safe and not mgr.paused, "Safe mode came back on by itself"
    await coord.async_refresh()
    assert mode() == 3
    # the same for its control, switched off and on again in its form (#1082)
    await coord._send_lock().acquire()
    off = asyncio.create_task(mgr.save_device({**raw, "control_enabled": False}))
    while not coord._send_lock()._waiters:
        await asyncio.sleep(0.01)
    again = asyncio.create_task(mgr.save_device(raw))
    await asyncio.sleep(0.1)
    coord._send_lock().release()
    await asyncio.gather(off, again)
    assert mgr.devices["a"]["control_enabled"], "its control went off again by itself"
    for _ in range(2):
        await coord.async_refresh()
    assert mode() == 3
    # ... and for one deleted while its control is being switched off: it does not come back, and nothing found meanwhile is saved
    await coord._send_lock().acquire()
    off = asyncio.create_task(mgr.save_device({**raw, "control_enabled": False}))
    while not coord._send_lock()._waiters:
        await asyncio.sleep(0.01)
    assert mgr.being_let_go("a") and AD._now(mgr, "a", mgr.devices["a"]["connection"]) is None
    gone = asyncio.create_task(mgr.delete_device("a"))
    await asyncio.sleep(0.1)
    real_store, stored = mgr._store_device, []
    async def store(d, old):
        stored.append(d["device_id"])
        await real_store(d, old)
    mgr._store_device = store
    mgr.devices["a"] = dict(mgr.devices["a"])                    # (as saved again by the time the first is through)
    coord._send_lock().release()
    await asyncio.gather(off, gone)
    mgr._store_device = real_store
    assert not stored and "a" not in mgr.devices and not coord.leaving, (stored, list(mgr.devices), coord.leaving)
    await mgr.save_device(raw)
    await coord.async_refresh()
    print("last word: safe mode, control and removal end as asked last")

    # the same for an inverter whose output limit is being put back
    meter = {"meter_id": "m", "name": "M", "kind": "entities", "channels": [{"role": "grid", "entity": "sensor.g"}]}
    await mgr.save_meter(meter)
    real_back, go_on = coord.release_curtail, asyncio.Event()
    async def slow_back(mid):
        await go_on.wait()
    coord.release_curtail = slow_back
    first = asyncio.create_task(mgr.save_meter({**meter, "name": "First"}))
    await asyncio.sleep(0.02)
    coord.release_curtail = real_back
    await mgr.save_meter({**meter, "name": "Second"})
    go_on.set()
    await first
    assert mgr.meters["m"]["name"] == "Second", mgr.meters
    go_on.clear()                                               # deleted twice at once: no error
    coord.release_curtail = slow_back
    twice = [asyncio.create_task(mgr.delete_meter("m")) for _ in range(2)]
    await asyncio.sleep(0.02)
    go_on.set()
    await asyncio.gather(*twice)
    coord.release_curtail = real_back
    assert "m" not in mgr.meters
    with mgr._leaving("a"), mgr._leaving("a"):                   # (deleted while its control is being switched off)
        assert coord.leaving == {"a": 2}
    assert not coord.leaving

    # HomePower stops while a cycle is still going: what its later steps set (heating, a load, limits) is not set after everything
    # has been put back, and what is on its way already is put back once it is there (#1063)
    async def slow_heat(c):
        await asyncio.sleep(0.2)
        hass.states.async_set(c.data["entity_id"], "eco", {"temperature": c.data["temperature"], "min_temp": 40, "max_temp": 60})
    hass.services.async_register("water_heater", "set_temperature", slow_heat)
    loads = []
    hass.services.async_register("homeassistant", "turn_on", lambda c: loads.append(c.data["entity_id"]))
    coord.apply_settings({"heat_entities": "water_heater.tank", "heat_boost_c": 5, "price_peak": 0.3, "price_offpeak": 0.05,
                          "offpeak_start": "00:00", "offpeak_end": "23:59", "divert_entity": "switch.immersion"})
    from custom_components.homepower.core.heatstore import BOOST
    coord._cheap_now = True
    for early in (True, False):              # stopped before the cycle reaches the heating; while the raise is on its way
        coord._closing, coord._heat_at = False, -1e18
        coord.heat_held.clear(); coord._heat_sent.clear()
        hass.states.async_set("water_heater.tank", "eco", {"temperature": 50, "min_temp": 40, "max_temp": 60})
        go = asyncio.Event()
        real, at = coord._check_alerts, coord._heat_storage

        async def held(*a, **k):
            await go.wait()

        async def heat(now, wall, rates):
            coord._cheap_now = True
            await at(now, wall, rates)
        coord._check_alerts, coord._heat_storage = held, heat
        cycle = asyncio.create_task(coord._async_update_data())
        await asyncio.sleep(0.3)
        if not early:
            go.set()
            while "water_heater.tank" not in coord.heat_held:
                await asyncio.sleep(0.01)
            assert coord.heat_held["water_heater.tank"].phase == BOOST
        stop = asyncio.create_task(coord.release_all(closing=True))
        await asyncio.sleep(0.05 if early else 0)
        if early:
            await stop
            go.set()
        await asyncio.gather(cycle, stop)
        await hass.async_block_till_done()
        await asyncio.sleep(0.3)
        assert hass.states.get("water_heater.tank").attributes["temperature"] == 50 and not coord.heat_held, (early, hass.states.get("water_heater.tank"), coord.heat_held)
        coord._check_alerts, coord._heat_storage = real, at
    coord._closing = False
    print("stopping : nothing set after it was put back")

    # a command that never finishes does not hold the hand-back up for good
    CO.APPLY_TIMEOUT_S = CO.READ_TIMEOUT_S = 0.05
    logging.getLogger("custom_components.homepower").setLevel(logging.ERROR)
    await coord._send_lock().acquire()
    assert await mgr._hand_back("a") and mode() == 0 and coord._send_lock().locked()
    coord._send_lock().release()
    print("stuck    : handed back anyway")

    # a battery whose saved settings are too damaged to be set up has nothing to hand back: it can still be deleted
    mgr.devices["x"] = {"device_id": "x", "name": "X", "kind": "gone"}
    await mgr.delete_device("x")
    assert "x" not in mgr.devices and "a" in mgr.devices and not coord.leaving
    print("damaged  : deleted")
    srv.close(); await srv.wait_closed()
    print("HANDBACK RACES OK")


asyncio.run(main())
