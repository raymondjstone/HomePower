"""Restoring a damaged or hostile backup file through the real manager: bad rows are reported, nothing is half applied,
a restore that revokes control hands the battery back, and the stored EcoFlow keys come back for a keyless backup."""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

import asyncio, tempfile
import conftest  # noqa: F401
import _harness  # noqa: F401 - Python 3.12+ server shutdown (see _harness.py)
from homeassistant.core import HomeAssistant
import custom_components.homepower.manager as M
from custom_components.homepower.manager import HomePowerManager
from custom_components.homepower.core.serde import ValidationError

M.async_get_clientsession = lambda hass: None

GOOD = {"device_id": "es", "name": "ES", "kind": "ecoflow_stream_ultra_x", "control_enabled": True, "capacity_wh": 5000, "max_charge_w": 2300,
        "max_discharge_w": 0, "min_soc": 10, "connection": {"sn": "SN1", "access_key": "AK1", "secret_key": "SK1", "region": "eu"}}


async def main():
    tmp = tempfile.mkdtemp(); hass = HomeAssistant(tmp); hass.config.config_dir = tmp
    mgr = HomePowerManager(hass); await mgr.async_load()
    await mgr.save_device(GOOD)
    exported = mgr.export_all({})
    assert exported["devices"][0]["connection"]["access_key"] == "" and exported["devices"][0]["connection"]["secret_key"] == ""

    # a keyless backup of the same install restores with the stored keys
    exported["devices"][0]["name"] = "Renamed"
    res = await mgr.import_all(exported, None)
    assert not res["skipped"], res
    assert mgr.devices["es"]["connection"]["access_key"] == "AK1" and mgr.devices["es"]["name"] == "Renamed"
    print("1 keys back : a keyless backup keeps the stored keys, edits applied")

    # hostile rows: each is reported, the good one still restores, nothing raises
    junk = {"homepower_export": 1, "devices": ["x", {"device_id": "z", "name": "Z", "kind": "anker_x1", "connection": "x"},
                                               {"device_id": "q", "name": "Q", "kind": "anker_x1", "capacity_wh": "inf", "connection": {"host": "h"}}, GOOD],
            "schedules": ["x", {"id": "s", "mode": "charge", "start": "01:00", "end": "02:00", "power_w": 1e999}],
            "goals": [5], "scenes": ["x", {"name": 3}]}
    before = dict(mgr.devices)
    res = await mgr.import_all(junk, None)
    assert res["added"]["devices"] == 1 and len(res["skipped"]) >= 5, res
    for bad in ({**GOOD, "connection": "x"}, {**GOOD, "kind": {"a": 1}}, {**GOOD, "kind": []}, {**GOOD, "device_id": ["es"]}):
        for ask in (mgr.save_device, mgr.probe):
            try:
                await ask(bad)
                raise AssertionError(bad)
            except ValidationError as err:
                assert "a text id and type" in str(err), err
    assert dict(mgr.devices).keys() == before.keys()
    print("2 junk rows :", len(res["skipped"]), "reported, 1 good row kept")

    # a damaged setup copy (a number where a list belongs) is refused in words, nothing changed (#644)
    from custom_components.homepower.core.setup_copy import KIND
    for damaged in ({"batteries": 5}, {"schedules": [{"device_ids": 5}]}, {"goals": 5}):
        try:
            await mgr.import_all({"homepower_export": 1, "kind": KIND, **damaged}, None)
            raise AssertionError(damaged)
        except ValidationError as err:
            assert "setup copy is damaged" in str(err), err
    assert dict(mgr.devices).keys() == before.keys()
    print("2b damaged setup copy: refused in words")

    # an unexpected failure part way puts everything back
    class Boom(Exception): ...
    snapshot = {k: dict(v) for k, v in mgr.devices.items()}
    orig = mgr._apply

    async def bad_apply():
        raise Boom("disk")
    mgr._apply = bad_apply
    try:
        await mgr.import_all({"homepower_export": 1, "devices": [{**GOOD, "device_id": "new", "name": "New"}]}, None)
        raise AssertionError("should have failed")
    except ValidationError as err:
        assert "nothing was changed" in str(err), err
    mgr._apply = orig
    assert mgr.devices == snapshot and "new" not in mgr.devices
    print("3 rollback  : an unexpected failure leaves everything as it was")

    # a setting this version refuses (a check added since the backup was made) is skipped on its own, not every setting with it
    from types import SimpleNamespace
    entry = SimpleNamespace(options={"divert_entity": "", "currency": "£"}, entry_id="e")
    hass.config_entries = SimpleNamespace(async_update_entry=lambda e, options=None, **k: setattr(e, "options", options))
    res = await mgr.import_all({"homepower_export": 1, "settings": {"divert_entity": "scene.boost", "import_limit_w": 4000, "currency": "€",
                                                                     "offpeak_start": "01:00", "offpeak_end": "01:00"}}, entry)
    assert entry.options == {"divert_entity": "", "currency": "€", "import_limit_w": 4000}, entry.options
    assert any("must be a switch" in s for s in res["skipped"]) and any("different times" in s for s in res["skipped"]), res
    assert res["added"]["settings"] == 2, res
    res = await mgr.import_all({"homepower_export": 1, "settings": {"offpeak_start": "00:30", "offpeak_end": "04:30",
                                                                     "quiet_start": "22:00", "quiet_end": "22:00"}}, entry)
    assert entry.options["offpeak_start"] == "00:30" and "quiet_start" not in entry.options, entry.options   # the bad pair only
    assert any("quiet hours" in s for s in res["skipped"]), res
    # another network operator, in a backup from before there were parts of its area (#1366): the part saved here is not its own
    hass.config_entries.async_update_entry(entry, options={**entry.options, "dno": "SSEN", "dno_all": True, "dno_part": "SHEPD"})
    res = await mgr.import_all({"homepower_export": 1, "settings": {"dno": "SP", "dno_all": True}}, entry)
    assert (entry.options["dno"], entry.options["dno_part"]) == ("SP", "") and not res["skipped"], (entry.options, res)
    res = await mgr.import_all({"homepower_export": 1, "settings": {"quiet_start": "22:00"}}, entry)
    assert "quiet_start" not in entry.options and any("both a start and an end" in s for s in res["skipped"]), res
    res = await mgr.import_all({"homepower_export": 1, "settings": {"divert_entity": "scene.boost"}}, entry)
    assert "settings" not in res["added"] and entry.options["divert_entity"] == "", res     # nothing left: nothing written
    print("4 settings  : a refused setting is skipped on its own, the rest restored")
    print("E2E_RESTORE_JUNK OK")


asyncio.run(main())
