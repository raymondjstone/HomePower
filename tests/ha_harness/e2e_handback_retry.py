"""A battery that is being forced must always be handed back: when control is switched off while the first hand-back fails, when it is
deleted, when a test run (dry run) is turned on, and the stale held-list entry after a clean hand-back. (Real HA, simulated Anker.)"""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]
import asyncio, tempfile
from types import SimpleNamespace
import conftest  # noqa
import _harness  # noqa: F401 - Python 3.12+ server shutdown (see _harness.py)
from test_drivers import FakeAnker
from homeassistant.core import HomeAssistant
from homeassistant.config_entries import ConfigEntry
from homeassistant.util import dt as dt_util
from custom_components.homepower.manager import HomePowerManager
from custom_components.homepower.coordinator import HomePowerCoordinator
from custom_components.homepower.core.models import Desired, Mode
from hp.drivers.modbus import to_i32, ModbusError


def mk_entry(opts=None):
    return ConfigEntry(data={}, disabled_by=None, discovery_keys={}, domain="homepower", entry_id="e1", minor_version=1, options=opts or {},
                       pref_disable_new_entities=False, pref_disable_polling=False, source="user", subentries_data=[],
                       title="HomePower", unique_id="homepower", version=1)


async def setup(tmp, dev, port, opts=None):
    hass = HomeAssistant(tmp); hass.config.config_dir = tmp
    entry = mk_entry(opts)
    mgr = HomePowerManager(hass); await mgr.async_load()
    coord = HomePowerCoordinator(hass, entry, mgr, *mgr.build()); mgr.coordinator = coord
    _harness.attach(hass, entry, mgr)
    hass.config_entries = SimpleNamespace(async_get_known_entry=lambda i: entry)
    return hass, mgr, coord


async def main():
    dt_util.set_default_time_zone(dt_util.get_time_zone("Europe/London"))
    dev = FakeAnker(); srv = await asyncio.start_server(dev.handle, "127.0.0.1", 0); port = srv.sockets[0].getsockname()[1]
    tmp = tempfile.mkdtemp()
    hass, mgr, coord = await setup(tmp, dev, port)
    conn = {"host": "127.0.0.1", "port": port}
    await mgr.save_device({"device_id": "a", "name": "A", "kind": "anker_e5000_pro", "connection": conn, "control_enabled": True})
    coord.set_override(["a"], Desired(Mode.CHARGE, 1500), 30)
    await coord._async_update_data()
    print("A forced:", dev.hold[10064], "forced", sorted(mgr.forced))

    # --- 1: revoke control while the hand-back write fails once (Modbus timeout)
    drv = mgr._adapters["a"][1].driver
    real = drv.client.write_register
    async def boom(*a, **k): raise ModbusError("timeout")
    drv.client.write_register = boom
    real_wm = drv.client.write_multiple
    drv.client.write_multiple = boom
    await mgr.save_device({**mgr.devices["a"], "control_enabled": False})
    # the connection recovers; the loop runs many cycles
    drv = mgr._adapters["a"][1].driver
    drv.client.write_register = real; drv.client.write_multiple = real_wm
    coord.clear_override()
    for _ in range(5):
        coord._snap.devices["a"].last_apply = None
        await coord._async_update_data()
    assert dev.hold[10064] != 3 and to_i32(dev.hold[10071], dev.hold[10072], "big") == 0, ("revoked control, hand-back failed once: still forced", dev.hold[10064])
    print("1 revoke + failed hand-back: the loop retried and handed it back")

    # --- 2: stale forced id after a successful revoke hand-back
    await mgr.save_device({**mgr.devices["a"], "control_enabled": True})
    for _ in range(3):
        coord._snap.devices["a"].last_apply = None
        await coord._async_update_data()
    print("   re-enabled -> handed back:", dev.hold[10064], "forced", sorted(mgr.forced))
    coord.set_override(["a"], Desired(Mode.CHARGE, 1500), 30)
    coord._snap.devices["a"].last_applied = None
    await coord._async_update_data()
    await mgr.save_device({**mgr.devices["a"], "control_enabled": False})   # succeeds now
    assert sorted(mgr.forced) == [] and sorted(coord._forced_ids) == [], (sorted(mgr.forced), sorted(coord._forced_ids))
    print("2 stale id   : a clean hand-back leaves no stale held id")

    # --- 3: delete while hand-back fails
    await mgr.save_device({**mgr.devices["a"], "control_enabled": True})
    coord.set_override(["a"], Desired(Mode.CHARGE, 1500), 30)
    coord._snap.devices["a"].last_applied = None
    await coord._async_update_data()
    drv = mgr._adapters["a"][1].driver
    drv.client.write_register = boom; drv.client.write_multiple = boom
    from custom_components.homepower.core.serde import ValidationError
    try:
        await mgr.delete_device("a")
        raise AssertionError("deleting a held battery whose hand-back failed must be refused")
    except ValidationError:
        pass
    assert "a" in mgr.devices
    drv.client.write_register = real; drv.client.write_multiple = real_wm
    await mgr.delete_device("a")                                 # the link is back: now it is handed back and deleted
    for _ in range(3):
        await coord._async_update_data()
    await coord.release_all()
    assert dev.hold[10064] != 3 and "a" not in mgr.devices, dev.hold[10064]
    print("3 delete     : refused while the hand-back failed; handed back and deleted once it worked")
    await coord.async_close()

    # --- 4: dry run switched on while forced
    dev2 = FakeAnker(); srv2 = await asyncio.start_server(dev2.handle, "127.0.0.1", 0); p2 = srv2.sockets[0].getsockname()[1]
    await mgr.save_device({"device_id": "b", "name": "B", "kind": "anker_e5000_pro", "connection": {"host": "127.0.0.1", "port": p2}, "control_enabled": True})
    coord2 = HomePowerCoordinator(hass, mk_entry(), mgr, *mgr.build()); mgr.coordinator = coord2
    coord2.set_override(["b"], Desired(Mode.CHARGE, 1500), 30)
    await coord2._async_update_data()
    print("4) B forced:", dev2.hold[10064])
    coord2.apply_settings({"dry_run": True})
    coord2.clear_override()
    for _ in range(3):
        coord2._snap.devices["b"].last_apply = None
        await coord2._async_update_data()
    assert dev2.hold[10064] != 3 and to_i32(dev2.hold[10071], dev2.hold[10072], "big") == 0, dev2.hold[10064]
    print("4 dry run    : a forced battery is still handed back")

    # --- 5: safe mode, and the phone's hand-back while paused, for a battery that does not answer just then; a schedule still wants it
    coord2.apply_settings({"dry_run": False})
    await mgr.save_schedule({"id": "s", "name": "s", "device_ids": [], "days": list(range(7)), "start": "00:00", "end": "23:59", "mode": "charge",
                             "power_w": 1500})
    drv2 = mgr._adapters["b"][1].driver
    works = drv2.client.write_register, drv2.client.write_multiple
    for safe in (True, False):
        for _ in range(2):
            coord2._snap.devices["b"].last_apply = None
            await coord2._async_update_data()
        assert dev2.hold[10064] == 3, dev2.hold[10064]
        drv2.client.write_register = drv2.client.write_multiple = boom
        if safe:
            await mgr.set_safe(True)
        else:
            await mgr.set_paused(True)
            await coord2.release_all(force=True)
        await coord2._async_update_data()
        assert dev2.hold[10064] == 3
        drv2.client.write_register, drv2.client.write_multiple = works                  # it answers again
        for _ in range(2):
            coord2._snap.devices["b"].last_apply = None
            await coord2._async_update_data()
        assert dev2.hold[10064] != 3 and not mgr.forced, ("still forced", "safe mode" if safe else "paused", dev2.hold[10064])
        assert coord2.last_result.reasons["b"].startswith("schedule")                   # (what it would do, were it not for that)
        await mgr.set_paused(False)
    print("5 safe mode  : a battery that did not answer is handed back when it does, whatever the plan wants")

    # --- 6: it stops answering while forced, and then HomePower is removed, or the battery deleted: the user is told (#1100)
    from homeassistant.components import persistent_notification as pn
    import custom_components.homepower as HP
    hass2 = mgr.hass
    notes = pn._async_get_or_create_notifications(hass2)
    for _ in range(2):
        coord2._snap.devices["b"].last_apply = None
        await coord2._async_update_data()
    assert dev2.hold[10064] == 3 and "b" in mgr.forced
    await mgr._save()
    await HP._tell_still_held(hass2)
    text = notes.pop("homepower_still_held")["message"]
    assert text.startswith(mgr.devices["b"]["name"]) and "did not answer" in text, text
    drv2.client.write_register = drv2.client.write_multiple = boom
    coord2._snap.devices["b"].actual = None
    await mgr.delete_device("b")
    assert "homepower_still_held" in notes and "b" not in mgr.devices
    assert "b" in coord2._forced_ids                                                    # added again, it is handed back
    from hp.core.models import Actual
    for held, said in (({"b"}, False), ({"b", "a"}, True)):                              # only those there are, held at the start (#1108)
        mgr.forced = set(held); mgr.devices.setdefault("a", {"device_id": "a", "name": "A"})
        c3 = HomePowerCoordinator(hass2, coord2.config_entry, mgr, [], [], [])
        mgr.forced = {"a", "b", "c"}                                                    # (what the first cycle set since)
        c3._startup_check({"a": Actual(online=True)})
        assert ("1 battery held from before" in c3.startup_note) is said and "batteries held" not in c3.startup_note, c3.startup_note
    mgr.devices.pop("a", None)
    notes.clear()
    await HP._tell_still_held(hass2)
    assert not notes                                                                    # nothing held any more: nothing said
    print("6 gone       : a battery that could not be handed back is named to the user")
    print("E2E_HANDBACK OK")
    await coord2.async_close()
    await mgr.async_close()
    srv.close(); srv2.close()
    await hass.async_stop(force=True)

asyncio.run(main())
