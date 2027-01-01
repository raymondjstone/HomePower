"""Warranty samples (Settings > Warranty): each battery gets one sample line, a note starting `#` (so nothing is tracked) with the
day it was added, once: added now, or added before samples were written. A rename moves its lines to the new name; removing the
battery takes its sample away. Saving a line for a battery there is no such name for is refused. (Real HA, simulated batteries.)"""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]
import asyncio, json, tempfile
from datetime import datetime, timezone
from types import MappingProxyType, SimpleNamespace
import conftest  # noqa
import _harness  # noqa: F401 - Python 3.12+ server shutdown (see _harness.py)
from test_drivers import FakeAnker
from homeassistant.core import HomeAssistant
from homeassistant.config_entries import ConfigEntry
from homeassistant.util import dt as dt_util
from custom_components.homepower import entity as E
from custom_components.homepower import websocket_api as H
from custom_components.homepower.manager import HomePowerManager
from custom_components.homepower.coordinator import HomePowerCoordinator


def mk_entry():
    return ConfigEntry(data={}, disabled_by=None, discovery_keys={}, domain="homepower", entry_id="e1", minor_version=1, options={},
                       pref_disable_new_entities=False, pref_disable_polling=False, source="user", subentries_data=[],
                       title="HomePower", unique_id="homepower", version=1)


async def main():
    dt_util.set_default_time_zone(dt_util.get_time_zone("Europe/London"))
    dev = FakeAnker(); srv = await asyncio.start_server(dev.handle, "127.0.0.1", 0); port = srv.sockets[0].getsockname()[1]
    tmp = tempfile.mkdtemp()
    hass = HomeAssistant(tmp); hass.config.config_dir = tmp
    entry = mk_entry()

    def update(e, options=None, **kw):
        object.__setattr__(e, "options", MappingProxyType(dict(options or {})))
        return True
    mgr = HomePowerManager(hass); await mgr.async_load()
    coord = HomePowerCoordinator(hass, entry, mgr, *mgr.build()); mgr.coordinator = coord
    _harness.attach(hass, entry, mgr)
    hass.config_entries = SimpleNamespace(async_get_known_entry=lambda i: entry, async_update_entry=update,
                                          async_entries=lambda d=None: [entry])
    today = dt_util.now().date()
    w = lambda: str(entry.options.get("warranty") or "")
    conn_dev = {"connection": {"host": "127.0.0.1", "port": port}, "kind": "anker_e5000_pro", "control_enabled": False}

    # a battery added before samples were written: its device says when it was added (a date the user can check)
    mgr.devices["old"] = {"device_id": "old", "name": "Garage", "capacity_wh": 5000, "max_charge_w": 1000, "max_discharge_w": 1000, **conn_dev}
    from homeassistant.helpers import device_registry as dr
    real_find, real_reg = E.find_device, dr.async_get
    dr.async_get = lambda h: object()          # (the registry itself is not loaded here: newer releases refuse to give it)
    E.find_device = lambda reg, ident, eid: SimpleNamespace(created_at=datetime(2025, 6, 4, 23, 30, tzinfo=timezone.utc))
    await mgr.seed_warranty()
    assert w() == "# Garage: from 05-06-2025, 10 years, 6000 cycles", w()       # (23:30 UTC on 4 June was the 5th in London)
    assert "old" in mgr.warranty_seeded
    # ...once: deleting the sample keeps it deleted, and a start again writes nothing
    update(entry, {**entry.options, "warranty": ""})
    await mgr.seed_warranty()
    assert w() == ""
    # lines saved year first, before dates were typed day first: written day first at the start, so the boxes read as typed
    update(entry, {**entry.options, "warranty": "Garage: from 2025-02-01, 10 years", "bad_data": "Garage: 2026-11-01 to 2026-12-03 13:00 # faulty"})
    await mgr.seed_warranty()
    assert (w(), entry.options["bad_data"]) == ("Garage: from 01-02-2025, 10 years", "Garage: 01-11-2026 to 03-12-2026 13:00 # faulty"), entry.options
    update(entry, {**entry.options, "warranty": "", "bad_data": ""})
    # a registry with no date, or a date from before 2000 (a device kept from before dates were kept), or none: today
    for found in (None, SimpleNamespace(created_at=datetime(1970, 1, 1, tzinfo=timezone.utc)), SimpleNamespace()):
        E.find_device = lambda reg, ident, eid, f=found: f
        assert mgr._added_on("old") == today
    E.find_device = lambda reg, ident, eid: 1 / 0
    assert mgr._added_on("old") == today
    E.find_device, dr.async_get = real_find, real_reg

    # a new battery: its sample, after the user's own lines (kept as they are)
    update(entry, {**entry.options, "warranty": "Garage: from 01-02-2025, 10 years\n"})
    await mgr.save_device({"device_id": "b", "name": "Shed", **conn_dev}, new=True)
    assert w() == f"Garage: from 01-02-2025, 10 years\n# Shed: from {today:%d-%m-%Y}, 10 years, 6000 cycles", w()
    # a battery with a line already (typed before it was added) gets no sample
    update(entry, {**entry.options, "warranty": w() + "\nloft: 30 MWh"})
    await mgr.save_device({"device_id": "loft", "name": "Loft", **conn_dev, "connection": {**conn_dev["connection"], "unit_id": 2}}, new=True)
    assert "# Loft" not in w() and "loft" in mgr.warranty_seeded
    # a name with a colon in it is written by its id (a colon ends the name in a line)
    await mgr.save_device({"device_id": "c2", "name": "Unit: 2", **conn_dev, "connection": {**conn_dev["connection"], "unit_id": 3}}, new=True)
    assert w().endswith(f"# c2: from {today:%d-%m-%Y}, 10 years, 6000 cycles"), w()

    # renamed: its lines, in use or a sample, follow it
    await mgr.save_device({"device_id": "b", "name": "Barn", **conn_dev})
    assert f"# Barn: from {today:%d-%m-%Y}" in w() and "Shed" not in w(), w()
    await mgr.save_device({"device_id": "old", "name": "Workshop", **conn_dev})
    assert "Workshop: from 01-02-2025, 10 years" in w() and "Garage" not in w(), w()
    await mgr.save_device({"device_id": "old", "name": "Workshop", **conn_dev})     # saved again, not renamed: nothing changes
    assert "Workshop: from 01-02-2025, 10 years" in w()
    # its bad-data periods follow a rename too (they would otherwise stop being left out), times and note kept
    update(entry, {**entry.options, "bad_data": "Workshop: 20-11-2026 13:00 to 03-12-2026 # faulty\nother: 01-12-2026 to 02-12-2026"})
    await mgr.save_device({"device_id": "old", "name": "Studio", **conn_dev})
    assert entry.options["bad_data"] == "Studio: 20-11-2026 13:00 to 03-12-2026 # faulty\nother: 01-12-2026 to 02-12-2026", entry.options
    assert "Studio: from 01-02-2025, 10 years" in w()
    await mgr.save_device({"device_id": "old", "name": "Workshop", **conn_dev})
    # a line naming it by part of its name follows a rename too; one by its id stays as written (#566)
    await mgr.save_device({"device_id": "old", "name": "Old Workshop", **conn_dev})
    update(entry, {**entry.options, "bad_data": "workshop: 20-11-2026 to 03-12-2026\nold: 01-12-2026 to 02-12-2026"})
    await mgr.save_device({"device_id": "old", "name": "Workshop", **conn_dev})
    assert entry.options["bad_data"] == "Workshop: 20-11-2026 to 03-12-2026\nold: 01-12-2026 to 02-12-2026", entry.options
    # renamed to a name a line cannot start with: its lines go by its id, and still read
    await mgr.save_device({"device_id": "b", "name": "Barn: east", **conn_dev})
    assert f"# b: from {today:%d-%m-%Y}" in w() and "Barn" not in w(), w()
    await mgr.save_device({"device_id": "b", "name": "Barn", **conn_dev})
    assert f"# Barn: from {today:%d-%m-%Y}" in w(), w()

    # another battery with the same name: the lines stay with the first, by its id, and the new one gets its own sample (#1326)
    kept = dict(entry.options)
    update(entry, {**entry.options, "warranty": "Workshop: from 01-02-2025, 10 years", "bad_data": "workshop: 20-11-2026 to 03-12-2026\nBarn: 01-12-2026 to 02-12-2026"})
    await mgr.save_device({"device_id": "twin", "name": "workshop", **conn_dev, "connection": {**conn_dev["connection"], "unit_id": 9}}, new=True)
    assert w() == f"old: from 01-02-2025, 10 years\n# twin: from {today:%d-%m-%Y}, 10 years, 6000 cycles", w()
    assert entry.options["bad_data"] == "old: 20-11-2026 to 03-12-2026\nBarn: 01-12-2026 to 02-12-2026", entry.options
    await mgr.save_device({"device_id": "twin", "name": "Attic", **conn_dev, "connection": {**conn_dev["connection"], "unit_id": 9}})   # told apart again
    assert w() == f"old: from 01-02-2025, 10 years\n# Attic: from {today:%d-%m-%Y}, 10 years, 6000 cycles", w()
    # a line by part of a name that the new name has too
    update(entry, {**entry.options, "warranty": "work: 5 MWh"})
    await mgr.save_device({"device_id": "old", "name": "Work shed", **conn_dev})
    await mgr.save_device({"device_id": "twin", "name": "Work bench", **conn_dev, "connection": {**conn_dev["connection"], "unit_id": 9}})
    assert w() == "Work shed: 5 MWh", w()
    await mgr.delete_device("twin")
    await mgr.save_device({"device_id": "old", "name": "Workshop", **conn_dev})
    update(entry, kept)

    # the settings save: a line for a battery there is no such name for is refused, naming the ones there are; by name or id is fine
    hass.data.setdefault("websocket_api", {})
    H.async_register(hass)
    cmds = hass.data["websocket_api"]
    out = {}

    class Conn:
        user = SimpleNamespace(is_admin=True)
        def __init__(self): self.subscriptions = {}
        def send_result(self, i, result=None): out["r"] = ("ok", json.loads(json.dumps(result)))
        def send_error(self, i, code, msg): out["r"] = ("err", code, msg)
        def send_message(self, m): pass
        def async_handle_exception(self, msg, err): out["r"] = ("exc", repr(err))

    async def call(**kw):
        msg = {"id": 1, "type": "homepower/settings/save", **kw}
        handler, schema = cmds["homepower/settings/save"]
        out.pop("r", None)
        handler(hass, Conn(), schema(msg))
        for _ in range(300):
            if "r" in out:
                break
            await asyncio.sleep(0.02)
        return out.get("r")
    r = await call(settings={"warranty": "Nobody: from 15-01-2026, 10 years"})
    assert r[0] == "err" and "no battery is called 'Nobody'" in r[2] and "Workshop" in r[2], r
    was = entry.options
    update(entry, {**was, "warranty": ""})
    mgr.devices["b"]["name"] = "Workshop"                            # two of that name: the ids to use are named (#1326)
    r = await call(settings={"warranty": "Workshop: from 15-01-2026, 10 years"})
    assert r[0] == "err" and "2 batteries are called 'Workshop': start the line with its id (old, b)" in r[2], r
    mgr.devices["b"]["name"] = "Barn"
    update(entry, was)
    r = await call(settings={"warranty": "barn: from 15/01/2026, 10 yrs, 6,000 cycles\nloft: 30000 kWh\n# Nobody: 5 MWh"})
    assert r[0] == "ok", r
    r = await call(settings={"warranty": "barn: from 15/01/2026, 10 yrs\nBARN: 6000 cycles"})       # two lines, one battery
    assert r[0] == "err" and "'barn' and 'BARN' are both" in r[2] and "one line" in r[2], r
    r = await call(settings={"warranty": "Barn: from 01-15-2026, 10 years"})
    assert r[0] == "err" and "the day first" in r[2], r
    # bad data the same: a period for a battery there is no such name for is refused; one by name or id is saved
    r = await call(settings={"bad_data": "ghost: 20-11-2026 to 03-12-2026"})
    assert r[0] == "err" and "bad data: no battery is called 'ghost'" in r[2], r
    r = await call(settings={"bad_data": "barn: 20-11-2026 to 03-12-2026 13:00 # faulty"})
    assert r[0] == "ok", r
    # part of a battery's name, as whole words, is that battery when only one has it (#566)
    r = await call(settings={"bad_data": "work: 20-11-2026 to 03-12-2026"})
    assert r[0] == "err" and "no battery is called 'work'" in r[2], r
    r = await call(settings={"bad_data": "unit: 20-11-2026 to 03-12-2026"})      # (the battery called "Unit: 2")
    assert r[0] == "ok", r
    # a line saved before, for a battery since removed, does not stop the settings saved with it being saved again
    update(entry, {**entry.options, "warranty": "Gone: 30 MWh", "bad_data": "gone: 20-11-2026 to 21-11-2026"})
    r = await call(settings={"warranty": "Gone: 30 MWh\nbarn: 5 MWh", "bad_data": "gone: 20-11-2026 to 21-11-2026", "losses_report": True})
    assert r[0] == "ok", r
    r = await call(settings={"warranty": "Gone: 30 MWh\nOther: 5 MWh"})                # ...but a new unknown name still is refused
    assert r[0] == "err" and "'Other'" in r[2], r
    update(entry, {**entry.options, "warranty": "broken line"})                         # (a saved text that no longer reads: no names kept)
    r = await call(settings={"warranty": "Gone: 30 MWh"})
    assert r[0] == "err" and "'Gone'" in r[2], r

    # removed: its sample goes; another battery's line, and lines in use, stay
    update(entry, {**entry.options, "warranty": f"Workshop: 30 MWh\n# Barn: from {today:%d-%m-%Y}, 10 years, 6000 cycles\n# Loft: 1 MWh"})
    sk = await mgr.save_socket({"socket_id": "desk", "name": "Desk", "entity": "sensor.desk_power", "parent": "b"}, new=True)
    await mgr.delete_device("b")
    # a socket on its backup port is the house's now, so its draw counts somewhere again (and it can be saved again)
    assert mgr.sockets[sk["socket_id"]]["parent"] == "", mgr.sockets[sk["socket_id"]]
    await mgr.save_socket({**mgr.sockets[sk["socket_id"]], "name": "Desk lamp"})
    assert w() == "Workshop: 30 MWh\n# Loft: 1 MWh" and "b" not in mgr.warranty_seeded, w()
    await mgr.delete_device("old")
    assert w() == "Workshop: 30 MWh\n# Loft: 1 MWh", w()
    # (with HomePower not running, there is nothing to write to)
    mgr.coordinator = None
    assert mgr._warranty_text() == "" and await mgr.seed_warranty() is None
    mgr._set_warranty("x")
    srv.close()
    print("warranty samples : ok")


asyncio.run(main())
