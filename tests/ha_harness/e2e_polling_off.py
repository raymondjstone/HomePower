"""Home Assistant's own "Enable polling for updates" off for HomePower: the loop that steers the batteries runs all the same (#1106)."""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]
import asyncio, tempfile
from datetime import timedelta
import conftest  # noqa: F401
import _harness  # noqa: F401 - Python 3.12+ server shutdown (see _harness.py)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from custom_components.homepower.coordinator import HomePowerCoordinator
from custom_components.homepower.manager import HomePowerManager


async def cycles(off: bool) -> int:
    tmp = tempfile.mkdtemp(); hass = HomeAssistant(tmp); hass.config.config_dir = tmp
    entry = ConfigEntry(data={}, disabled_by=None, discovery_keys={}, domain="homepower", entry_id="e1", minor_version=1, options={},
                        pref_disable_new_entities=False, pref_disable_polling=off, source="user", subentries_data=[],
                        title="HomePower", unique_id="homepower", version=1)
    mgr = HomePowerManager(hass); await mgr.async_load()
    coord = HomePowerCoordinator(hass, entry, mgr, *mgr.build()); mgr.coordinator = coord
    _harness.attach(hass, entry, mgr)
    coord.update_interval = timedelta(seconds=1)
    ran = []
    real = coord._async_update_data

    async def counted():
        ran.append(1)
        return await real()
    coord._async_update_data = counted
    stop = coord.async_add_listener(lambda: None)
    await coord.async_refresh()
    await asyncio.sleep(3.6)
    assert coord.config_entry is entry
    stop()
    await coord.async_shutdown(); await mgr.async_close(); await hass.async_stop(force=True)
    return len(ran)


async def main():
    for off in (False, True):
        n = await cycles(off)
        print("polling", "off" if off else "on ", ":", n, "cycles")
        assert n >= 3, (off, n)
    print("E2E POLLING OFF OK")

asyncio.run(main())
