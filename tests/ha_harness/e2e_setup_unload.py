"""async_setup_entry / async_unload_entry on a bare Home Assistant with NO http / frontend: control must still work."""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

import asyncio, sys, tempfile
from types import SimpleNamespace
import conftest  # noqa: F401
import _harness  # noqa: F401 - Python 3.12+ server shutdown (see _harness.py)
from test_drivers import FakeAnker
from homeassistant.core import HomeAssistant
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.util import dt as dt_util
import custom_components.homepower as HP
from custom_components.homepower._schema import vol as HP_vol
from custom_components.homepower.const import DOMAIN


async def main():
    dt_util.set_default_time_zone(dt_util.get_time_zone("Europe/London"))
    tmp = tempfile.mkdtemp(); hass = HomeAssistant(tmp); hass.config.config_dir = tmp
    dev = FakeAnker(); srv = await asyncio.start_server(dev.handle, "127.0.0.1", 0); port = srv.sockets[0].getsockname()[1]
    entry = ConfigEntry(data={}, disabled_by=None, discovery_keys={}, domain=DOMAIN, entry_id="e1", minor_version=1, options={"auto_discover": False, "voice": True},
                        pref_disable_new_entities=False, pref_disable_polling=False, source="user", subentries_data=[],
                        title="HomePower", unique_id="homepower", version=1)
    forwarded, unloaded = [], []
    async def fwd(e, platforms): forwarded.append(list(platforms))
    async def unl(e, platforms): unloaded.append(list(platforms)); return True
    hass.config_entries = SimpleNamespace(async_forward_entry_setups=fwd, async_unload_platforms=unl, async_get_known_entry=lambda i: entry,
                                          async_entries=lambda d: [entry])
    # a battery saved earlier by the user, so setup has something to read
    from custom_components.homepower.manager import HomePowerManager
    m0 = HomePowerManager(hass); await m0.async_load()
    m0.coordinator = None
    await m0.save_device({"device_id": "a", "name": "A", "kind": "anker_e5000_pro", "grid_meter": "yes", "connection": {"host": "127.0.0.1", "port": port}, "control_enabled": True})

    entry._async_set_state(hass, ConfigEntryState.SETUP_IN_PROGRESS, None)
    # Home Assistant calls async_setup first: the actions exist from then on, and say HomePower is not loaded until it is
    assert await HP.async_setup(hass, {})
    assert "pause" in hass.services.async_services().get(DOMAIN, {})
    from homeassistant.exceptions import ServiceValidationError
    try:
        await hass.services.async_call(DOMAIN, "pause", {}, blocking=True)
        raise AssertionError("an action before HomePower is loaded must not quietly do nothing")
    except ServiceValidationError as err:
        print("not yet  :", err)
    ok = await HP.async_setup_entry(hass, entry)          # no hass.http, no frontend, no panel_custom
    print("setup    :", ok, "| platforms", forwarded, "| services", sorted(hass.services.async_services().get(DOMAIN, {})))
    assert ok is True and forwarded == [["binary_sensor", "calendar", "sensor", "switch"]]
    assert {"override", "pause", "backup", "away", "test_control"} <= set(hass.services.async_services()[DOMAIN])
    mgr, coord = entry.runtime_data.manager, entry.runtime_data.coordinator      # kept on the entry, not in hass.data
    assert coord.view()["devices"]["a"]["soc"] == 62

    # the registered services work
    from homeassistant.helpers import device_registry as dr
    dr.async_get = lambda hass: SimpleNamespace(async_get=lambda i: None)       # (no device registry on this bare Home Assistant)
    await hass.services.async_call(DOMAIN, "override", {"mode": "charge", "power_w": 1200.0, "minutes": 10.0, "device_ids": ["a"]}, blocking=True)
    await asyncio.sleep(0.2)
    from hp.drivers.modbus import to_i32
    print("service  : setpoint", to_i32(dev.hold[10071], dev.hold[10072], "big"))
    assert to_i32(dev.hold[10071], dev.hold[10072], "big") == -1200
    try:                                                  # a mistyped id is refused, and the override stays (it is not quietly kept forced)
        await hass.services.async_call(DOMAIN, "clear_override", {"device_ids": ["A"]}, blocking=True)
        raise AssertionError("clearing an unknown battery must say so")
    except ServiceValidationError as err:
        assert "no battery called A" in str(err) and "a" in coord.overrides
    await hass.services.async_call(DOMAIN, "override", {"mode": "hold", "minutes": 5, "device_ids": "a"}, blocking=True)   # a single id, as YAML often has it
    assert coord.overrides["a"][0].mode.value == "hold"
    await hass.services.async_call(DOMAIN, "clear_override", {"device_ids": "a"}, blocking=True)
    assert "a" not in coord.overrides
    try:
        await hass.services.async_call(DOMAIN, "test_control", {"device_id": "nope"}, blocking=True)
        raise AssertionError("testing an unknown battery must say so")
    except ServiceValidationError as err:
        assert "no battery called nope" in str(err)
    await hass.services.async_call(DOMAIN, "pause", {}, blocking=True); assert mgr.paused
    await hass.services.async_call(DOMAIN, "resume", {}, blocking=True); assert not mgr.paused
    # values as a template gives them (#983): "on" for a switch, 1500.0 as text, a mode with a capital
    await hass.services.async_call(DOMAIN, "backup", {"enabled": "on"}, blocking=True); assert mgr.backup
    await hass.services.async_call(DOMAIN, "backup", {"enabled": "false"}, blocking=True); assert not mgr.backup
    await hass.services.async_call(DOMAIN, "away", {"enabled": "true"}, blocking=True); assert mgr.away
    await hass.services.async_call(DOMAIN, "away", {"enabled": False}, blocking=True); assert not mgr.away
    await hass.services.async_call(DOMAIN, "override", {"mode": "Charge", "power_w": "1500.0", "target_soc": "80", "device_ids": "a"}, blocking=True)
    d = coord.overrides["a"][0]
    assert (d.mode.value, d.power_w, d.target_soc) == ("charge", 1500, 80), d
    await hass.services.async_call(DOMAIN, "clear_override", {}, blocking=True)
    for bad in ({"mode": "charge", "power_w": "lots"}, {"mode": "charge", "power_w": "nan"}, {"mode": "fast"}, {"mode": "hold", "minutes": 0}):
        try:
            await hass.services.async_call(DOMAIN, "override", bad, blocking=True)
            raise AssertionError(f"taken: {bad}")
        except HP_vol.Invalid:
            pass
    res = await hass.services.async_call(DOMAIN, "test_control", {"device_id": "a"}, blocking=True, return_response=True)
    print("test svc :", res["ok"] if isinstance(res, dict) and "ok" in res else res)

    # options update is applied in place (no reload)
    told, waits = [], coord.async_request_refresh

    async def later():                                       # (a refresh soon after another waits up to 10 seconds)
        told.append("refresh")

    coord.async_request_refresh = later
    stop = coord.async_add_listener(lambda: told.append("entities"))
    await HP._options_updated(hass, entry)
    assert told == ["entities", "refresh"], told             # an optional feature's entities come at once (#1284)
    stop()
    coord.async_request_refresh = waits

    # graceful shutdown hands back a forced battery
    coord.set_override(["a"], __import__("hp.core.models", fromlist=["Desired"]).Desired(__import__("hp.core.models", fromlist=["Mode"]).Mode.CHARGE, 900), 30)
    await coord._async_update_data()
    assert dev.hold[10064] == 3
    await coord.release_all()
    print("shutdown : mode reg", dev.hold[10064])
    assert dev.hold[10064] == 0

    # an unknown scene is a clear service error, not a stack trace
    from homeassistant.exceptions import ServiceValidationError
    try:
        await hass.services.async_call(DOMAIN, "apply_scene", {"name": "no such scene"}, blocking=True)
        raise AssertionError("unknown scene accepted")
    except ServiceValidationError as err:
        print("bad scene:", err)

    # every control cycle sends the signal the panel's live feed follows (so the feed survives a reload)
    from homeassistant.helpers.dispatcher import async_dispatcher_connect
    from custom_components.homepower.const import SIGNAL_UPDATE
    seen = []
    off = async_dispatcher_connect(hass, SIGNAL_UPDATE, lambda *_: seen.append(1))
    unsub = coord.async_add_listener(lambda: None)
    await coord.async_refresh(); await asyncio.sleep(0.1)
    unsub(); off()
    assert seen, "no update signal after a control cycle"

    # unloading (reload / disable / remove) hands a forced battery back too
    from hp.core.models import Desired, Mode
    coord.set_override(["a"], Desired(Mode.CHARGE, 700), 30)      # a new instruction, so it is sent at once
    await coord._async_update_data()
    assert dev.hold[10064] == 3
    assert hass.bus.async_listeners().get("mobile_app_notification_action") == 1      # the phone-button listener is registered
    panel_gone, real_remove = [], HP._remove_panel
    HP._remove_panel = lambda hass: panel_gone.append(1)
    ok = await HP.async_unload_entry(hass, entry)
    assert not panel_gone, "a reload took the panel down: whoever had HomePower open was sent to the default dashboard"
    assert not hass.bus.async_listeners().get("mobile_app_notification_action"), "phone-button listener left behind after unload"
    hass.bus.async_fire("mobile_app_notification_action", {"action": "HOMEPOWER_PAUSE"}); await asyncio.sleep(0.2)
    assert not mgr.paused, "a stale coordinator answered a notification button after unload"
    print("unload   : mode reg", dev.hold[10064])
    assert dev.hold[10064] == 0
    from custom_components.homepower.runtime import running_manager
    entry._async_set_state(hass, ConfigEntryState.NOT_LOADED, None)      # what Home Assistant does once the unload returns
    print("unload   :", ok, unloaded, "| still found:", running_manager(hass) is not None)
    assert ok and unloaded == [["binary_sensor", "calendar", "sensor", "switch"]] and running_manager(hass) is None, "an unloaded HomePower must not be found"
    # removing HomePower keeps the saved data unless the user chose to erase it
    from homeassistant.helpers.storage import Store
    from custom_components.homepower.const import STORAGE_KEY, STORAGE_VERSION
    bdir = hass.config.path("homepower_backups"); os.makedirs(bdir, exist_ok=True)
    for n in ("homepower-2026-01-01.json", "homepower-2026-01-02.json", "my-notes.txt"):
        open(os.path.join(bdir, n), "w").write("{}")
    from custom_components.homepower import voice as V
    for _ in range(50):                    # (voice was on at start: its sentences were written in the background)
        if os.path.exists(V._path(hass)): break
        await asyncio.sleep(0.02)
    assert os.path.exists(V._path(hass)), "voice on at start: its sentences are written"
    await HP.async_remove_entry(hass, entry)
    assert not os.path.exists(V._path(hass)), "deleted, its voice sentences must go"
    assert panel_gone == [1], "deleted, its panel must go"
    HP._remove_panel = real_remove
    assert {"homepower-2026-01-01.json", "homepower-2026-01-02.json", "my-notes.txt"} <= set(os.listdir(bdir)), "backup copies were deleted without being asked"
    kept = await Store(hass, STORAGE_VERSION, STORAGE_KEY).async_load()
    assert kept and kept["devices"], "data was erased without being asked"
    # added again: the settings Home Assistant deleted with the entry come back too (#1098)
    opts = dict(entry.options)
    assert opts and kept["kept_settings"] == opts, kept.get("kept_settings")
    from custom_components.homepower.manager import HomePowerManager
    again = HomePowerManager(hass); await again.async_load()
    assert again.kept_settings == opts and again.devices
    given, real_first = [], HP.HomePowerManager.build
    def stop_here(self): raise RuntimeError("far enough")
    HP.HomePowerManager.build = stop_here
    hass.config_entries.async_update_entry = lambda e, **k: given.append(k)
    for have in ({}, {"price_peak": 1}):
        fresh = __import__("types").SimpleNamespace(options=have, data={})
        try: await HP.async_setup_entry(hass, fresh)
        except RuntimeError as err: assert str(err) == "far enough", err
    assert given == [{"options": opts}], given
    # a new installation starts with its home's own currency; settings that came back, or are there, stay as they are (#1111)
    given.clear(); real_load = HP.HomePowerManager.async_load
    async def nothing_kept(self): await real_load(self); self.kept_settings = {}
    HP.HomePowerManager.async_load = nothing_kept
    for have in ({}, {"price_peak": 1}):
        fresh = __import__("types").SimpleNamespace(options=have, data={"currency": "€"})
        try: await HP.async_setup_entry(hass, fresh)
        except RuntimeError as err: assert str(err) == "far enough", err
    # a saved file that was lost, and nothing set up since: said by the start itself (#1090)
    async def all_lost(self): await real_load(self); self.kept_settings, self.lost = {}, True; self.devices.clear()
    async def say(hass): raise RuntimeError("said")
    HP.HomePowerManager.async_load, HP.HomePowerManager.build, real_say, HP._say_lost = all_lost, real_first, HP._say_lost, say
    entry._async_set_state(hass, ConfigEntryState.SETUP_IN_PROGRESS, None)
    try: await HP.async_setup_entry(hass, entry); raise AssertionError("not said")
    except RuntimeError as err: assert str(err) == "said", err
    HP._say_lost = real_say
    HP.HomePowerManager.async_load = real_load; HP.HomePowerManager.build = real_first
    del hass.config_entries.async_update_entry
    assert given == [{"options": {"currency": "€"}}], given
    object.__setattr__(entry, "options", {"erase_on_remove": True})
    await HP.async_remove_entry(hass, entry)
    assert await Store(hass, STORAGE_VERSION, STORAGE_KEY).async_load() is None, "data was not erased"
    await mgr.save_runtime()        # an action that was still under way when it was removed ends only now (#894)
    assert await Store(hass, STORAGE_VERSION, STORAGE_KEY).async_load() is None, "the erased data came back"
    assert os.listdir(bdir) == ["my-notes.txt"], ("backup copies not erased, or another file was", os.listdir(bdir))
    print("remove   : kept by default, erased when chosen")
    srv.close(); await srv.wait_closed()
    print("E2E6 OK")

asyncio.run(main())
