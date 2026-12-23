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
from custom_components.homepower import coordinator as CO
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
    with mgr._leaving("a"), mgr._leaving("a"):                   # (deleted while its control is being switched off)
        assert coord.leaving == {"a"}
    assert not coord.leaving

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
