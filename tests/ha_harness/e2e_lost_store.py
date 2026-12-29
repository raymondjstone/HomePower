"""HomePower's saved file damaged or lost while a battery is being charged: the next start says where its daily copies are, does
not push them out with empty ones, and restoring one hands the battery back (#1090)."""
import asyncio, json, os
from pathlib import Path

import _home
from custom_components import homepower as HP
from custom_components.homepower.core.models import Desired, Mode
from custom_components.homepower.coordinator import HomePowerCoordinator
from custom_components.homepower.manager import HomePowerManager
from homeassistant.components import persistent_notification as pn



async def main():
    h = await _home.Home().start()
    hass, entry, folder = h.hass, h.entry, Path(h.hass.config.path("homepower_backups"))
    notes = lambda: {k: v["message"] for k, v in pn._async_get_or_create_notifications(hass).items()}

    await HP._say_lost(hass)
    assert not notes(), "a first start has no copies: nothing is said"
    assert not h.mgr.lost, "a battery is saved now"
    h.coord.set_override(["a"], Desired(Mode.CHARGE, 900), 60)
    await h.coord.async_refresh()
    assert h.fakes["a"].hold[10064] != 0 and h.mgr.forced == {"a"}
    HP._write_backup(str(folder), h.mgr.export_all(dict(entry.options)), "2026-12-28", True, True)
    (folder / "homepower-2026-12-29.json").write_text("{cut sho")               # a damaged copy: the one before it counts
    (folder / "homepower-2026-12-30.json").write_text(json.dumps({"devices": []}))
    print("charging : by an override, with a daily copy")

    os.remove(h.mgr._store.path)
    assert h.mgr.ecoflow_orig
    mgr = HomePowerManager(hass); await mgr.async_load()
    assert mgr.lost and not mgr.devices and not mgr.forced
    coord = HomePowerCoordinator(hass, entry, mgr, *mgr.build()); mgr.coordinator = coord
    hass.config_entries.async_update_entry = lambda e, options=None, **kw: coord.apply_settings(options) or True
    await HP._say_lost(hass)
    assert "28-12-2026" in notes()["homepower_lost"], notes()
    await mgr.save_runtime()
    again = HomePowerManager(hass); await again.async_load()
    assert again.lost, "said at every start until something is set up"
    print("lost     :", notes()["homepower_lost"][:90], "...")

    kept = {p.name for p in HP.backup_files(folder)}
    for day in range(1, 10):
        HP._write_backup(str(folder), mgr.export_all({}), f"2027-01-{day:02d}", False, True)
    assert {p.name for p in HP.backup_files(folder)} == kept, "an empty daily copy pushed a good one out"
    HP._write_backup(str(folder), mgr.export_all({}), "2027-01-01")                 # (Back up now: as asked)
    assert (folder / "homepower-2027-01-01.json").exists()

    res = await mgr.restore_backup("homepower-2026-12-28.json", entry)
    assert res["added"]["devices"] == 1, res
    for _ in range(3):
        await coord.async_refresh()
    assert h.fakes["a"].hold[10064] == 0, "left charging, with nothing managing it"
    assert not mgr.lost and not mgr.forced and "homepower_lost" not in notes()
    print("restored : handed back, and no longer said")

    # restored over a set-up that was not lost: a battery's own mode is its own business
    await mgr.delete_device("a")
    h.fakes["a"].hold[10064] = 3
    await mgr.restore_backup("homepower-2026-12-28.json", entry)
    for _ in range(2):
        await coord.async_refresh()
    assert h.fakes["a"].hold[10064] == 3 and not mgr.forced
    await coord.async_close(); await h.stop()
    print("E2E LOST STORE OK")


asyncio.run(main())
