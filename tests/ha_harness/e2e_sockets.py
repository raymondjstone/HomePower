"""Sockets in real Home Assistant: sensors that measure power used inside the house, added through the panel's websocket
commands. Checks the sensors offered, what a socket may not use, readings (power, reversed, a kWh counter, no reading, an old
reading), the Flow chart's branches (groups, "Other", a socket feeding a battery kept out), energy and cost each day, the
energy sensors, saving across a restart, the debug file, backup / restore and removal."""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

import asyncio, json, tempfile, time
from types import SimpleNamespace
import conftest  # noqa: F401
import _harness  # noqa: F401 - Python 3.12+ server shutdown (see _harness.py)
from test_drivers import FakeAnker
from homeassistant.core import HomeAssistant
from homeassistant.config_entries import ConfigEntry
from homeassistant.util import dt as dt_util
from custom_components.homepower.manager import HomePowerManager
from custom_components.homepower.core.serde import ValidationError
from custom_components.homepower.coordinator import HomePowerCoordinator
from custom_components.homepower import websocket_api as H
from custom_components.homepower import sensor as S
from custom_components.homepower import coord_sockets as CS


async def main():
    dt_util.set_default_time_zone(dt_util.get_time_zone("Europe/London"))
    tmp = tempfile.mkdtemp(); hass = HomeAssistant(tmp); hass.config.config_dir = tmp
    bat = FakeAnker(); bat.put(10004, 0)
    srv = await asyncio.start_server(bat.handle, "127.0.0.1", 0); bport = srv.sockets[0].getsockname()[1]
    entry = ConfigEntry(data={}, disabled_by=None, discovery_keys={}, domain="homepower", entry_id="e1", minor_version=1, options={},
                        pref_disable_new_entities=False, pref_disable_polling=False, source="user", subentries_data=[],
                        title="HomePower", unique_id="homepower", version=1)
    hass.config_entries = SimpleNamespace(async_get_known_entry=lambda i: entry, async_entries=lambda d=None: [entry],
                                          async_get_entry=lambda i: entry if i == "e1" else None, async_wait_initialized=lambda: asyncio.sleep(0))
    from homeassistant.helpers import device_registry as dr, entity_registry as er
    for reg_mod in (dr, er):
        if hasattr(reg_mod, "async_setup"):
            reg_mod.async_setup(hass)
    await dr.async_load(hass)
    await er.async_load(hass)
    mgr = HomePowerManager(hass); await mgr.async_load()
    coord = HomePowerCoordinator(hass, entry, mgr, *mgr.build()); mgr.coordinator = coord
    coord.set_sockets(mgr.build_sockets())
    _harness.attach(hass, entry, mgr)
    hass.config_entries = SimpleNamespace(async_get_known_entry=lambda i: entry, async_entries=lambda d=None: [entry],
                                          async_get_entry=lambda i: entry if i == "e1" else None, async_wait_initialized=lambda: asyncio.sleep(0),
                                          async_update_entry=lambda e, options=None, **kw: coord.apply_settings(options) or True)
    hass.data.setdefault("websocket_api", {})
    H.async_register(hass)
    cmds, out = hass.data["websocket_api"], {}

    class Conn:
        user = SimpleNamespace(is_admin=True)
        def __init__(self): self.subscriptions = {}
        def send_result(self, i, result=None): out["r"] = ("ok", json.loads(json.dumps(result)))
        def send_error(self, i, code, msg): out["r"] = ("err", code, msg)
        def send_message(self, m): pass
        def async_handle_exception(self, msg, err): out["r"] = ("exc", repr(err))
    conn, n = Conn(), [0]

    async def call(type_, **kw):
        n[0] += 1
        handler, schema = cmds[type_]
        out.pop("r", None)
        msg = {"id": n[0], "type": type_, **kw}
        handler(hass, conn, msg if schema is False else schema(msg))
        for _ in range(200):
            if "r" in out:
                break
            await asyncio.sleep(0.05)
        return out.get("r")

    async def must(type_, **kw):
        r = await call(type_, **kw)
        assert r and r[0] == "ok", (type_, r)
        return r[1]

    # the house: a grid sensor and a battery, and the sensors that could be sockets
    hass.states.async_set("sensor.grid", "3000", {"unit_of_measurement": "W"})
    coord.apply_settings({"grid_import_entity": "sensor.grid"})
    await mgr.save_device({"device_id": "sb", "name": "Solarbank", "kind": "anker_e5000_pro", "connection": {"host": "127.0.0.1", "port": bport}})
    for ent, v, unit in (("sensor.kettle_plug_power", "1500", "W"), ("sensor.toaster_power", "-0.5", "kW"),
                         ("sensor.tv_energy", "100.0", "kWh"), ("sensor.ebike_charger_power", "300", "W"),
                         ("sensor.outdoor_temp", "5", "°C"), ("sensor.smart_meter_electricity_power", "0.2", "kW"),
                         ("sensor.anker_solix_smart_meter_gen_2_main_ct_total_active_power", "-27", "W")):
        hass.states.async_set(ent, v, {"unit_of_measurement": unit, "friendly_name": ent.split(".")[1].replace("_", " ").title()})
    cands = [c["entity"] for c in (await must("homepower/socket/candidates"))["sensors"]]
    assert "sensor.kettle_plug_power" in cands and "sensor.tv_energy" in cands, cands
    assert "sensor.grid" not in cands and "sensor.outdoor_temp" not in cands, cands          # the grid reading, and not power
    assert "sensor.smart_meter_electricity_power" not in cands and not any("smart_meter_gen_2" in c for c in cands),         "a Glow's grid power (over MQTT, no device to go by) and a meter's clamps are never offered as sockets"
    assert cands.index("sensor.kettle_plug_power") < cands.index("sensor.tv_energy"), "power sensors (and plugs) first"
    assert (await must("homepower/get"))["sockets"] == []

    kettle = {"socket_id": "kettle", "name": "Kettle", "entity": "sensor.kettle_plug_power", "group": "Kitchen"}
    await must("homepower/socket/save", socket=kettle, new=True)
    await must("homepower/socket/save", socket={"socket_id": "toaster", "name": "Toaster", "entity": "sensor.toaster_power", "invert": True, "group": "kitchen"}, new=True)
    await must("homepower/socket/save", socket={"socket_id": "tv", "name": "TV", "entity": "sensor.tv_energy", "icon": "mdi:television"}, new=True)
    await must("homepower/socket/save", socket={"socket_id": "ebike", "name": "E-bike", "entity": "sensor.ebike_charger_power", "feeds_battery": True}, new=True)
    dup = await call("homepower/socket/save", socket=kettle, new=True)
    assert dup[0] == "err" and "already exists" in dup[2], dup
    used = await call("homepower/socket/save", socket={"socket_id": "g", "name": "G", "entity": "sensor.grid"}, new=True)
    assert used[0] == "err" and "grid reading" in used[2], used
    twice = await call("homepower/socket/save", socket={"socket_id": "k2", "name": "K2", "entity": "sensor.kettle_plug_power"}, new=True)
    assert twice[0] == "err" and "socket Kettle" in twice[2], twice
    bad = await call("homepower/socket/save", socket={"socket_id": "x", "name": "X", "entity": "light.kitchen"}, new=True)
    assert bad[0] == "err" and "not a Home Assistant sensor" in bad[2], bad
    await must("homepower/socket/save", socket={**kettle, "name": "Kettle"})              # saving itself again is not "used twice"
    # the other way round: a socket's sensor may not then be picked as the grid reading, a smart meter's or a battery's
    hass.states.async_set("sensor.spare_power", "10", {"unit_of_measurement": "W"})
    g = await call("homepower/settings/save", settings={"grid_import_entity": "sensor.kettle_plug_power"})
    assert g[0] == "err" and "socket Kettle" in g[2] and "grid reading" in g[2], g
    try:
        await mgr.save_meter({"meter_id": "m", "name": "M", "kind": "entities", "channels": [{"role": "grid", "entity": "sensor.kettle_plug_power"}]}, new=True)
    except ValidationError as err:
        assert "socket Kettle" in str(err), err
    else:
        raise AssertionError("a meter on a socket's sensor was saved")
    assert "m" not in mgr.meters
    mgr.check_not_a_socket(["sensor.spare_power", None, ""], "the grid reading")         # a sensor no socket uses: fine
    print("saved    :", sorted(mgr.sockets), "| the grid sensor and a sensor already used are refused, both ways")

    # readings: power, reversed, a kWh counter (worked out once it moves), and the Flow chart's branches
    await coord.async_refresh()
    v = coord.view()
    assert v["sockets"]["kettle"]["w"] == 1500 and v["sockets"]["toaster"]["w"] == 500, v["sockets"]
    assert v["sockets"]["tv"]["w"] is None and "counter" in v["sockets"]["tv"]["error"], v["sockets"]["tv"]
    hass.states.async_set("sensor.tv_energy", "100.1", {"unit_of_measurement": "kWh"})
    t0 = time.monotonic()
    await asyncio.sleep(0.3)
    hass.states.async_set("sensor.tv_energy", "100.1", {"unit_of_measurement": "kWh"})
    coord._socket_reader._c["sock:tv"]["t"] = time.monotonic() - 1800            # its last step half an hour ago: 0.1 kWh in 30 minutes
    coord._socket_reader._c["sock:tv"]["kwh"] = 100.0
    await coord.async_refresh()
    v = coord.view()
    assert abs((v["sockets"]["tv"]["w"] or 0) - 200) < 2, (v["sockets"]["tv"], coord._socket_reader._c)
    f = v["socket_flow"]
    by = {b["key"]: b for b in f["branches"]}
    assert set(by) == {"s:kettle", "s:toaster", "s:tv"}, by                      # the e-bike's charger is the battery's charging
    assert by["s:kettle"]["w"] == 1500 and by["s:kettle"]["name"] == "Kettle" and by["s:kettle"]["group"] == "Kitchen"
    assert by["s:toaster"]["w"] == 500 and by["s:toaster"]["group"] == "kitchen"
    assert v["house_w"] is not None and f["other_w"] == max(0, round(v["house_w"] - f["measured_w"], 1)), (v["house_w"], f)
    print("flow     :", {k: b["w"] for k, b in by.items()}, "other", f["other_w"], "house", v["house_w"])

    # no reading, and an old reading: shown, never counted as now
    hass.states.async_set("sensor.kettle_plug_power", "unavailable", {"unit_of_measurement": "W"})
    await coord.async_refresh()
    r = coord.view()["sockets"]["kettle"]
    assert r["w"] is None and not r["online"] and "unavailable" in r["error"], r
    hass.states.async_set("sensor.kettle_plug_power", "1500", {"unit_of_measurement": "W"})
    real = CS.STALE_S
    CS.STALE_S = -1
    try:
        await coord.async_refresh()
        v = coord.view()
        assert v["sockets"]["kettle"]["stale"] and v["sockets"]["kettle"]["w"] == 1500
        assert {b["key"]: b for b in v["socket_flow"]["branches"]}["s:kettle"]["w"] is None       # an old reading: no figure now
        hass.states.async_set("sensor.ebike_charger_power", "0", {"unit_of_measurement": "W"})     # at rest, not reported for long
        await coord.async_refresh()
        assert not coord.view()["sockets"]["ebike"]["stale"], "a socket at 0 W is not out of date however long it says nothing"
        hass.states.async_set("sensor.ebike_charger_power", "300", {"unit_of_measurement": "W"})
    finally:
        CS.STALE_S = real
    hass.states.async_set("sensor.toaster_power", "0.5", {"unit_of_measurement": "kW"})           # reads positive: Reverse is wrong now
    await coord.async_refresh()
    assert "Reverse" in coord.view()["sockets"]["toaster"]["error"]
    hass.states.async_set("sensor.toaster_power", "-0.5", {"unit_of_measurement": "kW"})
    # Reverse ticked on a counter: a counter only goes up, so it changes nothing (it would otherwise throw every reading away)
    await must("homepower/socket/save", socket={**mgr.sockets["tv"], "invert": True})
    coord._socket_reader._c["sock:tv"] = {"kwh": 100.0, "t": time.monotonic() - 1800, "w": None, "step": None}
    await coord.async_refresh()
    assert abs((coord.view()["sockets"]["tv"]["w"] or 0) - 200) < 2, coord.view()["sockets"]["tv"]
    await must("homepower/socket/save", socket={**mgr.sockets["tv"], "invert": False})
    # another counter picked for a socket: no jump worked out between the old sensor's count and the new one's
    hass.states.async_set("sensor.tv2_energy", "5000.0", {"unit_of_measurement": "kWh"})
    await must("homepower/socket/save", socket={**mgr.sockets["tv"], "entity": "sensor.tv2_energy"})
    await coord.async_refresh()
    tv = coord.view()["sockets"]["tv"]
    assert tv["w"] is None and "counter" in tv["error"], tv
    await must("homepower/socket/save", socket={**mgr.sockets["tv"], "entity": "sensor.tv_energy"})
    print("readings : no reading, an old reading and a wrong Reverse are shown, not counted")

    # energy and cost: added up each cycle, by half hour, at the price of the moment
    coord.apply_settings({"price_peak": 30.0, "price_offpeak": 30.0})
    for _ in range(3):
        await coord.async_refresh()
        await asyncio.sleep(0.2)
    assert coord.meter.get("sock:kettle_in") > 0, coord.meter.totals
    today = dt_util.now().strftime("%Y-%m-%d")
    day = coord.socket_log.day(today, "kettle")
    assert day and sum(day["kwh"]) > 0, coord.socket_log.days
    sv = coord.view()["sockets"]["kettle"]
    assert sum(sv["slots"]) > 0 and sv["today_cost"] is not None and len(sv["slots"]) == 48 and sv["days"][-1]["day"] == today, sv
    print("energy   : kettle", round(coord.meter.get("sock:kettle_in") * 1000, 4), "Wh so far, cost", day["cost"])

    # the energy sensors: one per socket, on HomePower's device; renamed with the socket; gone with it
    added = []
    await S.async_setup_entry(hass, entry, lambda ents: added.extend(ents))
    socks = {e.unique_id: e for e in added if "_socket_" in (e.unique_id or "")}
    assert set(socks) == {f"e1_socket_{s}_energy" for s in ("kettle", "toaster", "tv", "ebike")}, sorted(socks)
    k = socks["e1_socket_kettle_energy"]
    assert k.translation_key == "socket_energy" and k.translation_placeholders == {"name": "Kettle"} and k.native_value == round(coord.meter.get("sock:kettle_in"), 3) and k.extra_state_attributes["power_w"] == 1500, (k.translation_placeholders, k.native_value)
    from homeassistant.const import MATCH_ALL                # (its live figures are not recorded: a new attributes row each update)
    assert MATCH_ALL in k._unrecorded_attributes, k._unrecorded_attributes
    assert socks["e1_socket_tv_energy"].icon == "mdi:television"
    k.__dict__["name"] = "Kettle energy"                                          # as Home Assistant keeps it once worked out
    await must("homepower/socket/save", socket={**mgr.sockets["kettle"], "name": "Big kettle"})
    coord.async_update_listeners()
    assert "name" not in k.__dict__, "Home Assistant's kept name is dropped, so the new one is shown"
    assert k.translation_placeholders == {"name": "Big kettle"} and len([e for e in added if "_socket_" in (e.unique_id or "")]) == 4, "renamed, not added again"
    await must("homepower/socket/save", socket={**mgr.sockets["kettle"], "name": "Kettle", "icon": "mdi:kettle"})
    coord.async_update_listeners()
    assert k.icon == "mdi:kettle" and k.translation_placeholders == {"name": "Kettle"}, "a new icon reaches the sensor too"
    await must("homepower/socket/save", socket={**mgr.sockets["kettle"], "icon": ""})
    coord.async_update_listeners()
    assert k.icon is None, "no icon: the usual socket icon (icons.json)"
    # removed and added again before the sensors were looked at: a new sensor, not the removed one kept
    tv = socks["e1_socket_tv_energy"]
    tv.entity_id = er.async_get(hass).async_get_or_create("sensor", "homepower", "e1_socket_tv_energy", config_entry=entry).entity_id
    tv_raw = dict(mgr.sockets["tv"])
    await must("homepower/socket/delete", socket_id="tv")
    await must("homepower/socket/save", socket=tv_raw, new=True)
    n_before = len(added)
    coord.async_update_listeners()
    assert len(added) == n_before + 1 and added[-1].unique_id == "e1_socket_tv_energy" and added[-1] is not tv, "a new TV sensor"

    # kept across a restart; the debug file names no socket and no sensor
    for at in (0.0, 60.0):                       # a quiet plug's energy held back is kept too (#1309)
        coord._socket_gaps.hold("kettle", 600.0, at, today, 3, 0.2)
    await mgr._save()
    mgr2 = HomePowerManager(hass)
    await mgr2._store.async_save({**(await mgr2._store.async_load() or {}), "sockets": list(mgr.sockets.values()) + [{"socket_id": "bad", "name": ""}]})
    await mgr2.async_load()
    assert set(mgr2.sockets) == {"kettle", "toaster", "tv", "ebike"}, mgr2.sockets       # the damaged one left out
    assert sum(mgr2.socket_log_data[today]["kettle"]["kwh"]) > 0
    gaps = type(coord)(hass, entry, mgr2, *mgr2.build())._socket_gaps
    assert [round(x[2], 3) for x in gaps.settle("kettle", 600.0, 60.0)] == [0.01]
    coord._socket_gaps.forget("kettle")
    dbg = json.dumps(coord.debug_bundle())
    assert '"sockets"' in dbg and "kettle" not in dbg.lower() and "Kitchen" not in dbg, "no names or sensors in the debug file"
    print("saved    : sockets and their days kept across a restart; the debug file names none")

    # backup / restore and removal
    exported = await must("homepower/export")
    assert {x["socket_id"] for x in exported["sockets"]} == {"kettle", "toaster", "tv", "ebike"}
    ereg = er.async_get(hass)
    ereg.async_get_or_create("sensor", "homepower", "e1_socket_kettle_energy", config_entry=entry)
    await must("homepower/socket/delete", socket_id="kettle")
    assert ereg.async_get_entity_id("sensor", "homepower", "e1_socket_kettle_energy") is None, "its sensor goes with it"
    assert coord.meter.get("sock:kettle_in") == 0 and coord.socket_log.day(today, "kettle") is None, "and its figures"
    assert "kettle" not in coord.view()["sockets"] and not k.available
    assert (await call("homepower/socket/delete", socket_id="nope"))[0] == "err"
    assert "sock:kettle" not in coord.meter._last and "sock:kettle" not in coord._socket_reader._c, "re-added: counting starts afresh"
    for sid in list(mgr.sockets):
        await must("homepower/socket/delete", socket_id=sid)
    assert coord.view()["socket_flow"] is None, "no sockets: the Flow chart is as it was"
    res = await must("homepower/import", data=exported)
    assert res["added"]["sockets"] == 4 and set(mgr.sockets) == {"kettle", "toaster", "tv", "ebike"}, res
    coord.apply_settings({"grid_import_entity": "sensor.grid"})        # (set on the coordinator here, so the restore above cleared it)
    res = await must("homepower/import", data={"homepower_export": 1, "sockets": [{"socket_id": "g", "name": "G", "entity": "sensor.grid"}]})
    assert res["added"]["sockets"] == 0 and any("grid reading" in x for x in res["skipped"]), res
    res = await must("homepower/import", data={"homepower_export": 1, "settings": {"grid_import_entity": "sensor.kettle_plug_power"}})
    assert any("already used by socket Kettle" in x for x in res["skipped"]), res
    # a restored smart meter or battery may not take a socket's sensor either (it would be counted twice), as when saved
    res = await must("homepower/import", data={"homepower_export": 1, "meters": [{"meter_id": "km", "name": "KM", "kind": "entities",
                                                "channels": [{"entity": "sensor.kettle_plug_power", "role": "circuit"}]}]})
    assert res["added"]["meters"] == 0 and "km" not in mgr.meters and any("smart meter KM" in x and "socket Kettle" in x for x in res["skipped"]), res
    res = await must("homepower/import", data={"homepower_export": 1, "devices": [{
        "device_id": "kb", "name": "KB", "kind": "custom", "capacity_wh": 5000, "max_charge_w": 2000, "max_discharge_w": 2000,
        "entities": {"soc": "sensor.kb_soc", "power": "sensor.kettle_plug_power", "mode": "select.kb_mode", "set_power": "number.kb_w"},
        "mode_map": {"auto": "Auto", "charge": "Charge", "discharge": "Discharge", "hold": "Hold"}}]})
    assert res["added"]["devices"] == 0 and "kb" not in mgr.devices and any("battery KB" in x and "socket Kettle" in x for x in res["skipped"]), res
    res = await must("homepower/import", data={"homepower_export": 1, "sockets": [{"socket_id": "j", "name": "J", "entity": "switch.x"}]})
    assert res["added"]["sockets"] == 0 and any("socket J" in x for x in res["skipped"]), res
    print("backup   : sockets exported and restored; removing one takes its sensor and figures")

    # on a battery's backup sockets: drawn from that battery and still part of the house's use; the battery must be one
    # HomePower has, and one removed later leaves the socket drawn from the house (its setting kept)
    hass.states.async_set("sensor.fridge_power", "120", {"unit_of_measurement": "W"})
    nob = await call("homepower/socket/save", socket={"socket_id": "fridge", "name": "Fridge", "entity": "sensor.fridge_power", "parent": "nope"}, new=True)
    assert nob[0] == "err" and "battery" in nob[2] and "fridge" not in mgr.sockets, nob
    await must("homepower/socket/save", socket={"socket_id": "fridge", "name": "Fridge", "entity": "sensor.fridge_power", "parent": "sb"}, new=True)
    await coord.async_refresh()
    f = coord.view()["socket_flow"]
    by = {b["key"]: b for b in f["branches"]}
    assert by["b:sb:s:fridge"]["w"] == 120 and by["b:sb:s:fridge"]["parent"] == "sb", f
    assert f["measured_w"] == round(sum(b["w"] or 0 for b in f["branches"] if not b["parent"]), 1), "not the house's use: left out"
    assert coord.view()["sockets"]["fridge"]["share"] is None, "no share of the house for a socket the house does not power"
    # the house's figure worked out from the flows: where a battery's AC figure includes its backup port (a Solarbank's 10006,
    # an X1's, or one worked out from its solar and charging), the sockets on it are taken off, as not the house's use (#320).
    # A STREAM 5000's own AC figure is its grid side only, the port not in it: nothing is taken off again (#318)
    import dataclasses
    real = coord.shown_actuals()
    assert real["sb"].ac_w is not None and real["sb"].ac_port_apart is False, real["sb"]

    def house(acts, stale):       # (stale: and nothing known of it, so it is not estimated either)
        coord.socket_readings["fridge"] = {**coord.socket_readings["fridge"], "stale": stale}
        coord._socket_last = {} if stale else {"fridge": (120.0, time.monotonic())}
        return coord._house_load(acts, 5000.0, coord._solar_total(acts) or 0.0)       # (worked out from a grid reading)
    assert round(house(real, True) - house(real, False)) == 120, "a Solarbank: its port's sockets are taken off"
    # its sensor unavailable (its integration down): its power is still the socket's, not the house's (#556)
    reading = house(real, False)
    coord.socket_readings["fridge"] = {"w": None, "online": False, "stale": False, "age_s": 5, "error": "unavailable"}
    mute = {**real, "sb": dataclasses.replace(real["sb"], eps_w=None)}
    assert coord._house_load(mute, 5000.0, coord._solar_total(mute) or 0.0) == reading, "no port figure: its last reading stands"
    coord._socket_last = {"fridge": (120.0, time.monotonic() - 3700)}
    assert round(coord._house_load(mute, 5000.0, coord._solar_total(mute) or 0.0) - reading) == 120, "for an hour"
    port = {**real, "sb": dataclasses.replace(real["sb"], eps_w=120.0)}
    assert coord._house_load(port, 5000.0, coord._solar_total(port) or 0.0) == reading, "the battery says what its port gives"
    shown, coord.shown_actuals = coord.shown_actuals, lambda: port
    b = next(b for b in coord.socket_flow(None)["branches"] if b["key"] == "b:sb:s:fridge")
    assert b["w"] == 120 and b["est"] is True, b
    coord.shown_actuals = shown
    coord.socket_readings["fridge"] = {"w": 120.0, "online": True, "stale": False, "age_s": 5, "error": None}
    apart = {**real, "sb": dataclasses.replace(real["sb"], ac_port_apart=True)}
    assert house(apart, False) == house(apart, True), "grid side only: the port's sockets are not taken off again"
    worked = {**real, "sb": dataclasses.replace(real["sb"], ac_w=None)}
    assert round(house(worked, True) - house(worked, False)) == 120, "no AC figure (worked out): they are"
    coord.socket_readings["fridge"] = {**coord.socket_readings["fridge"], "stale": False}
    # everything the batteries feed: the house and those sockets, whichever way the battery's figure counts them (#784)
    for acts in (real, apart):
        assert coord._ports_total_w(acts) == 120, acts["sb"]
        assert coord._whole_draw(acts, 5000.0, 400.0) == 520 and coord._whole_draw(acts, None, 400.0) == 400
        assert coord._whole_draw(acts, 5000.0, None) is None
    out = {**real, "sb": dataclasses.replace(real["sb"], ac_port_apart=True, outlets_w=300.0, eps_w=None)}
    assert coord._ports_total_w(out) == 300, "the battery says its outlets give more than the known sockets take"
    comb = coord._combined({**real, "sb": dataclasses.replace(real["sb"], power_w=0.0)})
    assert comb["draw_w"] == comb["load_w"] + 120, comb
    coord.usage.days.clear()
    for _ in range(3):                                   # (one cycle to begin counting, the next adds its share)
        coord._socket_last = {"fridge": (120.0, time.monotonic())}
        await coord.async_refresh()
        await asyncio.sleep(0.05)
    assert coord.meter.totals.get("ports_in", 0) > 0 and any(sum(d.get("port", [])) > 0 for d in coord.usage.days.values()), coord.usage.days
    # a battery whose backup sockets power the house (a house wired to run from them): the sockets on them are the house's
    await mgr.save_device({**mgr.devices["sb"], "backup_powers_house": True})
    assert mgr.devices["sb"]["backup_powers_house"] is True and mgr.sockets["fridge"]["parent"] == "sb", "the socket's own setting kept"
    await coord.async_refresh()
    f2 = coord.view()["socket_flow"]
    by2 = {b["key"]: b for b in f2["branches"]}
    assert "s:fridge" in by2 and "b:sb:s:fridge" not in by2 and by2["s:fridge"]["parent"] == "", by2
    assert f2["measured_w"] == round(sum(b["w"] or 0 for b in f2["branches"]), 1), "counted in the house's sockets"
    acts = coord.shown_actuals()
    assert coord._backup_port_w(acts) == 0.0, "nothing taken off the house: its backup port is the house's supply"
    await mgr.save_device({**mgr.devices["sb"], "backup_powers_house": False})
    await coord.async_refresh()
    assert "b:sb:s:fridge" in {b["key"] for b in coord.view()["socket_flow"]["branches"]}, "back under the battery"
    assert '"on_battery": true' in json.dumps(coord.debug_bundle()), "the debug file says one is on a battery (not which)"
    saved = mgr.devices.pop("sb")
    assert next(s for s in mgr.build_sockets() if s["socket_id"] == "fridge")["parent"] == "", "battery gone: from the house"
    mgr.devices["sb"] = saved
    assert mgr.sockets["fridge"]["parent"] == "sb", "the setting is kept"
    print("battery  : a socket on a battery's backup sockets hangs off it, and is not the house's use")

    # what goes wrong is said, never stops anything: a sensor not in Home Assistant, a damaged stored row, a reading, the
    # Flow branches or the tab's figures failing, the read failing as a whole, a sensor that cannot be removed
    await must("homepower/socket/save", socket={"socket_id": "ghost", "name": "Ghost", "entity": "sensor.ghost_power"}, new=True)
    await coord.async_refresh()
    assert coord.view()["sockets"]["ghost"]["error"] == "the sensor is not in Home Assistant"
    mgr.sockets["broken"] = {"socket_id": "broken", "name": ""}
    assert "broken" not in {s["socket_id"] for s in mgr.build_sockets()}, "a damaged row is left out"
    del mgr.sockets["broken"]
    real_read, real_view = coord._socket_reader.read, coord.socket_log.view
    def boom(*a, **k):
        raise RuntimeError("boom")
    coord._socket_reader.read = boom
    coord._read_sockets()
    assert coord.socket_readings["fridge"]["error"] == "could not be read"
    coord._socket_reader.read = real_read
    real_branches, CS.branches = CS.branches, boom
    coord.socket_log.view = boom
    v = coord.view()
    assert v["socket_flow"] is None and v["sockets"]["fridge"] == {"w": None, "online": False}, "the rest of the live view is still sent"
    CS.branches, coord.socket_log.view = real_branches, real_view
    real_acc, coord._account_sockets = coord._account_sockets, boom
    before_load = coord.meter.get("load_in")
    await coord.async_refresh()
    assert coord.last_update_success and coord.meter.get("load_in") >= before_load, "the house's figures are still counted"
    coord._account_sockets = real_acc
    real_rs, coord._read_sockets = coord._read_sockets, boom
    await coord.async_refresh()
    assert coord.last_update_success, "a failed sockets read never stops the cycle"
    coord._read_sockets = real_rs
    real_get = er.async_get
    er.async_get = boom
    await must("homepower/socket/delete", socket_id="ghost")
    er.async_get = real_get
    assert "ghost" not in mgr.sockets, "removed even though its sensor could not be"
    # a smart meter's channel and HomePower's own sensors are not offered, and the meter's channel cannot be a socket
    hass.states.async_set("sensor.meter_power", "300", {"unit_of_measurement": "W"})
    await mgr.save_meter({"meter_id": "mm", "name": "MM", "kind": "entities", "channels": [{"role": "grid", "entity": "sensor.meter_power"}]}, new=True)
    on_meter = await call("homepower/socket/save", socket={"socket_id": "mp", "name": "MP", "entity": "sensor.meter_power"}, new=True)
    assert on_meter[0] == "err" and "smart meter MM" in on_meter[2], on_meter
    own = er.async_get(hass).async_get_or_create("sensor", "homepower", "e1_test_own_power", config_entry=entry)
    hass.states.async_set(own.entity_id, "5", {"unit_of_measurement": "W"})
    cands = [c["entity"] for c in (await must("homepower/socket/candidates"))["sensors"]]
    assert own.entity_id not in cands and "sensor.meter_power" not in cands, cands
    # a removed socket's sensor is let go; a renamed one on Home Assistant writes its new name at once
    sensors_before = dict(mgr.sockets)
    coord.async_update_listeners()
    fr = next(e for e in added if getattr(e, "unique_id", "") == "e1_socket_fridge_energy")
    wrote = []
    fr.entity_id = er.async_get(hass).async_get_or_create("sensor", "homepower", "e1_socket_fridge_energy", config_entry=entry).entity_id
    fr.hass, fr.async_write_ha_state = hass, lambda: wrote.append(1)
    await must("homepower/socket/save", socket={**mgr.sockets["fridge"], "name": "Big fridge"})
    coord.async_update_listeners()
    assert wrote and fr.translation_placeholders == {"name": "Big fridge"}, "written to Home Assistant with the new name"
    fr.hass = None
    await must("homepower/socket/delete", socket_id="fridge")
    coord.async_update_listeners()
    await must("homepower/socket/save", socket=sensors_before["fridge"], new=True)
    coord.async_update_listeners()
    assert added[-1].unique_id == "e1_socket_fridge_energy" and added[-1] is not fr, "removed, then added again: a new sensor"
    # a battery read through Home Assistant's own sensors: those sensors are its, not a socket's
    mgr.devices["hab"] = {"device_id": "hab", "name": "HA battery", "entities": {"soc": "sensor.hab_soc", "power": "sensor.hab_power", "x": 3}}
    assert mgr.used_sensors()["sensor.hab_power"] == "battery HA battery"
    del mgr.devices["hab"]
    HomePowerManager(hass)._remove_socket_entities("kettle")          # no coordinator yet: nothing to remove, no error
    print("failures : each said, none stops the cycle, the live view or a removal")

    await coord.async_close()
    await mgr.async_close()
    srv.close()
    print("OK: sockets: offered sensors, readings, Flow branches, energy and cost, sensors, restart, backup")


asyncio.run(main())
