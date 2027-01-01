"""An entity renamed in Home Assistant's own registry is followed wherever HomePower keeps it (#778)."""
import asyncio
from types import SimpleNamespace
from _home import Home
from homeassistant.helpers import device_registry as dr, entity_registry as er
from custom_components.homepower.core.advice import RunLog
from custom_components.homepower.core.appliance import Run
from custom_components.homepower.core.heatstore import Held
from custom_components.homepower.core.meters import circuit_id


async def main():
    h = await Home().start(options={"grid_import_entity": "sensor.grid", "event_entity": "calendar.a, sensor.grid",
                                    "load_rules": [{"entity": "sensor.car", "above_w": 1000, "action": "hold"}]})
    hass, mgr, coord = h.hass, h.mgr, h.coord
    options = []
    real = hass.config_entries.async_update_entry
    hass.config_entries.async_update_entry = lambda e, options=None, **kw: (saved.append(options), real(e, options=options))[1]
    saved = options
    if dr.DATA_REGISTRY not in hass.data:                # (newer releases of Home Assistant: set up on its own, before the entities')
        if hasattr(dr, "async_setup"):
            dr.async_setup(hass)
        await dr.async_load(hass)
    reg = er.async_get(hass)
    await reg.async_load()
    hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, mgr.on_entity_registry)

    async def rename(old, new):
        domain, name = old.split(".")
        hass.states.async_remove(old)
        reg.async_get_or_create(domain, "demo", name, suggested_object_id=name)
        reg.async_update_entity(old, new_entity_id=new)
        hass.states.async_set(new, "500", {"unit_of_measurement": "W"})
        await hass.async_block_till_done()
        await coord.async_refresh()

    def log():
        return [e[2] for e in coord._snap.events if "renamed" in e[2]]

    for e in ("sensor.grid", "sensor.car", "sensor.soc", "sensor.plug", "sensor.oven", "sensor.unused"):
        hass.states.async_set(e, "50", {"unit_of_measurement": "W"})
    await mgr.save_device({"device_id": "e", "name": "E", "kind": "generic", "control_enabled": False, "mode_map": {"auto": "A", "hold": "H", "charge": "C", "discharge": "D"}, "capacity_wh": 5000, "max_charge_w": 1000, "max_discharge_w": 1000,
                           "entities": {"soc": "sensor.soc", "power": "sensor.bat", "mode": "select.mode", "set_power": "number.power"}})
    await mgr.save_socket({"socket_id": "plug", "name": "Plug", "entity": "sensor.plug"}, new=True)
    await mgr.save_meter({"meter_id": "sub", "kind": "entities", "name": "Sub", "channels": [{"entity": "sensor.oven", "role": "circuit", "label": "Oven"}]}, new=True)
    await mgr.save_schedule({"id": "s", "device_ids": ["a"], "start": "01:00", "end": "02:00", "mode": "hold", "days": [0], "condition_entity": "sensor.car"})
    await coord.async_refresh()

    # not used anywhere: nothing is said or saved; other changes of the registry neither
    await rename("sensor.unused", "sensor.unused_2")
    reg.async_update_entity("sensor.unused_2", name="x")
    await hass.async_block_till_done()
    assert not log() and not saved, (log(), saved)

    # settings (a list within a text, and a load rule) and a schedule's condition
    await rename("sensor.grid", "sensor.mains")
    assert saved[-1]["grid_import_entity"] == "sensor.mains" and saved[-1]["event_entity"] == "calendar.a, sensor.mains", saved
    assert coord.settings.grid_entity == "sensor.mains" and log() == ["sensor.grid was renamed sensor.mains in Home Assistant: followed"], log()
    await rename("sensor.car", "sensor.ev")
    assert coord.settings.load_rules[0]["entity"] == "sensor.ev" and mgr.schedules["s"]["condition_entity"] == "sensor.ev"
    # a battery read through entities, and a socket
    await rename("sensor.soc", "sensor.level")
    assert mgr.devices["e"]["entities"]["soc"] == "sensor.level"
    assert next(a for a in coord.adapters if a.config.device_id == "e").ent["soc"] == "sensor.level"
    await rename("sensor.plug", "sensor.plug_2")
    assert coord.view()["sockets"]["plug"]["w"] == 500, coord.view()["sockets"]
    # a meter's circuit keeps its energy so far
    old, new = circuit_id("sub", "sensor.oven"), circuit_id("sub", "sensor.cooker")
    coord.meter.totals[f"sock:{old}_in"] = 12.0
    coord.socket_log.days = {"2026-12-01": {old: {"kwh": [1.0] * 48, "cost": 0.0, "priced": 0.0}}, "2026-12-02": {}}
    await rename("sensor.oven", "sensor.cooker")
    assert coord.meter.totals[f"sock:{new}_in"] >= 12.0 and f"sock:{old}_in" not in coord.meter.totals
    assert sum(coord.socket_log.day("2026-12-01", new)["kwh"]) == 48 and coord.socket_log.day("2026-12-01", old) is None
    # a circuit whose id does not change by it, and one whose id a socket added by hand has: their figures are left alone
    m = mgr.meters["sub"]
    mgr._move_circuits(m, m)
    mgr.sockets[new] = {}
    mgr._move_circuits(m, {**m, "channels": [{**m["channels"][0], "key": "sensor.x", "entity": "sensor.x"}]})
    del mgr.sockets[new]
    # one removed takes its nights along: another with the same name starts afresh (#1324)
    await mgr.save_socket({"socket_id": "gone", "name": "Gone", "entity": "sensor.unused_2"}, new=True)
    coord.nights.days = {"2026-12-01": {"soc": None, "house": [300.0, 1], "sockets": {"gone": [90.0, 1], "plug": [10.0, 1]}}}
    await mgr.delete_socket("gone")
    assert coord.nights.days["2026-12-01"]["sockets"] == {"plug": [10.0, 1]}, coord.nights.days
    assert coord.meter.totals[f"sock:{new}_in"] >= 12.0
    there = {**m, "channels": [{**m["channels"][0], "key": "sensor.x", "entity": "sensor.x"}]}
    coord._socket_gaps.hold(new, 60.0, 1e9, "2026-12-01", 3, 0.2)                 # what is held back for it goes along too (#1309)
    coord.nights.days = {"2026-12-01": {"soc": None, "house": [300.0, 1], "sockets": {new: [90.0, 1]}}, "2026-12-02": {"soc": None, "house": None, "sockets": {}}}
    mgr._move_circuits(m, there)
    assert coord.nights.days["2026-12-01"]["sockets"] == {circuit_id("sub", "sensor.x"): [90.0, 1]}, "its nights too (#1323)"
    assert new not in coord._socket_gaps.dump() and circuit_id("sub", "sensor.x") in coord._socket_gaps.dump()
    mgr._move_circuits(there, m)
    # what HomePower switched or changed itself, to be put back
    mgr.divert_on = coord._divert_entity = "switch.div"
    coord.heat_held["switch.div"] = Held(20.0, 25.0, "boost")
    coord.appliances["r"] = Run("r", "switch.div", 60, "2030-01-01T00:00:00+00:00", "2030-01-01T00:00:00+00:00", None)
    coord._divert_told_off["switch.div"], coord._heat_sent["switch.div"], coord._heat_skip["switch.div"] = 5.0, (20.0, None, None), "boost"
    coord._heat_maybe["switch.div"] = (Held(20.0, 23.0, "boost"), None)
    coord.appliance_runs = RunLog({"runs": {"switch.div": [{"start": "a", "end": "b", "kwh": 1.2, "cost": 0.1}]},      # (#941)
                                   "live": {"switch.div": {"kwh": 0.4, "last_t": 9.0, "last_v": 0.4}}})
    apply = mgr._apply

    async def nothing():            # (the next cycle would switch off this made-up load)
        pass
    mgr._apply = nothing
    assert await mgr.follow_rename("switch.div", "switch.surplus") is True
    assert mgr.divert_on == coord._divert_entity == coord.appliances["r"].entity_id == "switch.surplus" and "switch.div" not in coord.heat_held
    assert all(list(d) == ["switch.surplus"] for d in (coord._divert_told_off, coord._heat_sent, coord._heat_maybe, coord._heat_skip, coord.appliance_runs.runs, coord.appliance_runs._live))
    assert coord.appliance_runs.runs["switch.surplus"][0]["kwh"] == 1.2
    assert coord.appliance_runs.move("switch.surplus", "switch.x") and not coord.appliance_runs.move("switch.surplus", "switch.y")
    # a failure stays HomePower's own, and before it has started nothing is followed
    mgr._apply = None
    await mgr.on_entity_registry(SimpleNamespace(data={"action": "update", "old_entity_id": "sensor.level", "entity_id": "sensor.level_2"}))
    mgr._apply, mgr.coordinator = apply, None
    assert await mgr.follow_rename("sensor.level_2", "sensor.level_3") is False
    mgr.coordinator = coord
    await h.stop()
    print("E2E RENAMES OK")


asyncio.run(main())
