"""Smart meters that measure the house's use or circuits, not the grid (issue #167), in real Home Assistant: a meter's house
channel is a house figure (never a grid reading), with its own power and energy sensors; each circuit channel is a socket
(read from the meter's reading: its Flow branch, energy, cost and sensor), listed for the panel apart from the sockets added
by hand, and forgotten with its sensor when it stops being a circuit or its meter goes."""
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
from custom_components.homepower.coordinator import HomePowerCoordinator
from custom_components.homepower.core.meters import MeterReading
from custom_components.homepower import websocket_api as H
from custom_components.homepower import sensor as S
from custom_components.homepower import coord_sockets as CS

OVEN, LIGHTS = "sub__sensor_oven_power", "sub__sensor_lights_power"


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
    coord.set_meters(mgr.build_meters())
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

    # the house: a grid sensor, a battery, and a sub-meter on the house's supply with two circuits
    hass.states.async_set("sensor.grid", "3000", {"unit_of_measurement": "W"})
    coord.apply_settings({"grid_import_entity": "sensor.grid"})
    await mgr.save_device({"device_id": "sb", "name": "Solarbank", "kind": "anker_e5000_pro", "connection": {"host": "127.0.0.1", "port": bport}})
    for ent, v in (("sensor.house_power", "2000"), ("sensor.oven_power", "800"), ("sensor.lights_power", "-150"), ("sensor.kettle_power", "1200")):
        hass.states.async_set(ent, v, {"unit_of_measurement": "W", "friendly_name": ent.split(".")[1].replace("_", " ").title()})
    sub = {"meter_id": "sub", "name": "Sub-meter", "kind": "entities", "channels": [
        {"entity": "sensor.house_power", "label": "House", "role": "house"},
        {"entity": "sensor.oven_power", "label": "Oven", "role": "circuit"},
        {"entity": "sensor.lights_power", "label": "", "role": "circuit", "invert": True}]}
    await must("homepower/meter/save", meter=sub, new=True)
    await must("homepower/socket/save", socket={"socket_id": "kettle", "name": "Kettle", "entity": "sensor.kettle_power"}, new=True)
    got = await must("homepower/get")
    circ = {c["socket_id"]: c for c in got["meter_circuits"]}
    assert set(circ) == {OVEN, LIGHTS} and [s["socket_id"] for s in got["sockets"]] == ["kettle"], (circ, got["sockets"])
    assert circ[OVEN]["name"] == "Oven" and circ[OVEN]["group"] == "Sub-meter" and circ[OVEN]["meter"] == "sub" and circ[OVEN]["channel"] == "sensor.oven_power"
    assert circ[LIGHTS]["name"] == "sensor.lights_power" and circ[LIGHTS]["invert"] is True, circ[LIGHTS]
    print("saved    : a meter with a house channel and two circuits; the circuits listed apart from the sockets")

    # readings: the house figure is the meter's, never a grid reading; each circuit read as a socket is
    await coord.async_refresh()
    v = coord.view()
    m = v["meters"]["sub"]
    assert m["house_w"] == 2000 and m["grid_w"] is None and m["solar_w"] is None and m["online"], m
    assert coord.grid_source == "sensor.grid" and coord.last_grid == 3000, (coord.grid_source, coord.last_grid)
    coord.apply_settings({"grid_import_entity": "sensor.grid", "grid_order": "meter,sensor"})     # meters first: one of the house only is passed over
    await coord.async_refresh()
    assert coord.grid_source == "sensor.grid" and coord.last_grid == 3000, (coord.grid_source, coord.last_grid)
    coord.apply_settings({"grid_import_entity": "sensor.grid"})
    assert v["sockets"][OVEN]["w"] == 800 and v["sockets"][LIGHTS]["w"] == 150 and v["sockets"]["kettle"]["w"] == 1200, v["sockets"]
    by = {b["key"]: b for b in v["socket_flow"]["branches"]}
    assert set(by) == {"s:kettle", f"s:{OVEN}", f"s:{LIGHTS}"} and by[f"s:{OVEN}"]["group"] == "Sub-meter", by
    assert v["socket_flow"]["measured_w"] == 2150, v["socket_flow"]
    # with no grid reading the house's figure is what the meter measures, before any battery's own load figure
    assert coord._house_load({}, None, 0.0) == 2000
    coord.meter_readings["sub2"] = MeterReading(online=True, house_w=500.0)
    coord.meters = [*coord.meters, ({"meter_id": "sub2", "name": "Garage", "kind": "entities", "channels": []}, None)]
    assert coord._house_load({}, None, 0.0) == 2500, "two buildings' meters add up"
    coord.meters = coord.meters[:-1]
    del coord.meter_readings["sub2"]
    rep = json.dumps(coord._meters_for_report())
    assert "sensor." not in rep and "house_w" in rep, rep                   # the bug report names no sensor
    print("readings : house", m["house_w"], "W (grid still from", coord.grid_source + ")", "| circuits", v["sockets"][OVEN]["w"], v["sockets"][LIGHTS]["w"])

    # a meter that reads the grid but disagrees with the grid sensor: the alert says it may be the house's or a circuit
    hass.states.async_set("sensor.gm_power", "1000", {"unit_of_measurement": "W"})
    await must("homepower/meter/save", meter={"meter_id": "gm", "name": "Garage meter", "kind": "entities",
                                               "channels": [{"entity": "sensor.gm_power", "role": "grid"}]}, new=True)
    await coord.async_refresh()
    t0 = time.monotonic()
    await coord._check_grid_sources(t0)
    await coord._check_grid_sources(t0 + 601)
    msg = coord._alert_msgs.get("griddisagree:inuse|meter.gm", "")
    assert "Garage meter" in msg and "set that part to House use or A circuit" in msg, (msg, coord._alert_msgs)
    await must("homepower/meter/delete", meter_id="gm")
    await coord._check_grid_sources(t0 + 700)

    # energy: the house's and each circuit's added up each cycle
    coord.apply_settings({"price_peak": 30.0, "price_offpeak": 30.0})
    for _ in range(3):
        await coord.async_refresh()
        await asyncio.sleep(0.2)
    assert coord.meter.get("mhouse:sub_in") > 0 and coord.meter.get(f"sock:{OVEN}_in") > 0, coord.meter.totals
    today = dt_util.now().strftime("%Y-%m-%d")
    assert coord.socket_log.day(today, OVEN) and coord.view()["sockets"][OVEN]["today_cost"] is not None

    # a restart: the circuits' energy and days come back with the meter (meters are set before the sockets, as at setup)
    await mgr._save()
    mgr2 = HomePowerManager(hass); await mgr2.async_load()
    coord2 = HomePowerCoordinator(hass, entry, mgr2, *mgr2.build()); mgr2.coordinator = coord2
    coord2.set_meters(mgr2.build_meters())
    coord2.set_sockets(mgr2.build_sockets())
    assert {s["socket_id"] for s in coord2.sockets} == {"kettle", OVEN, LIGHTS}, coord2.sockets
    assert coord2.meter.get(f"sock:{OVEN}_in") == coord.meter.get(f"sock:{OVEN}_in") > 0, "its energy kept"
    assert coord2.meter.get("mhouse:sub_in") == coord.meter.get("mhouse:sub_in") > 0, "the house's energy kept"
    assert abs(sum(coord2.socket_log.day(today, OVEN)["kwh"]) - sum(coord.socket_log.day(today, OVEN)["kwh"])) < 1e-4, "its days kept (to 5 places, as saved)"
    await coord2.async_close(); await mgr2.async_close()
    print("restart  : the circuits' energy and days and the meter's house energy are kept")

    # sensors: the meter's house power and energy (no grid sensors); each circuit's energy, as a socket's
    added = []
    await S.async_setup_entry(hass, entry, lambda ents: added.extend(ents))
    uids = {e.unique_id: e for e in added}
    mine = {u for u in uids if u.startswith("e1_meter:sub_")}
    assert any(u.endswith("_house") for u in mine) and any(u.endswith("_house_in") for u in mine), sorted(mine)
    assert not any(u.endswith(("_grid", "_grid_in", "_solar")) for u in mine), sorted(mine)
    hp = next(uids[u] for u in mine if u.endswith("_house"))
    he = next(uids[u] for u in mine if u.endswith("_house_in"))
    assert hp.translation_key == "meter_house_power" and hp.native_value == 2000, (hp.translation_key, hp.native_value)
    assert he.translation_key == "meter_house_energy" and he.native_value == round(coord.meter.get("mhouse:sub_in"), 3)
    assert f"e1_socket_{OVEN}_energy" in uids and f"e1_socket_{LIGHTS}_energy" in uids, sorted(uids)
    print("sensors  : house power and energy on the meter; an energy sensor per circuit")

    # no reading: a circuit's part of the meter, then the whole meter
    hass.states.async_set("sensor.oven_power", "unavailable", {"unit_of_measurement": "W"})
    await coord.async_refresh()
    v = coord.view()
    assert v["sockets"][OVEN]["w"] is None and "no reading" in v["sockets"][OVEN]["error"] and "circuit" in v["meters"]["sub"]["missing"], v["sockets"][OVEN]
    hass.states.async_set("sensor.oven_power", "800", {"unit_of_measurement": "W"})
    coord.meter_readings["sub"] = MeterReading(online=False, error="no reply")
    coord._meter_good.clear()
    r = coord._read_circuit(next(s for s in coord.sockets if s["socket_id"] == OVEN))
    assert not r["online"] and r["error"] == "its meter has no reading: no reply", r
    coord.meter_readings["sub"] = MeterReading(online=False)
    assert coord._read_circuit(next(s for s in coord.sockets if s["socket_id"] == OVEN))["error"] == "its meter has no reading"
    real = CS.STALE_S
    CS.STALE_S = -1
    try:
        await coord.async_refresh()
        assert coord.view()["sockets"][OVEN]["stale"], "an old reading of a circuit is shown, not counted as now"
    finally:
        CS.STALE_S = real
    hass.states.async_set("sensor.lights_power", "150", {"unit_of_measurement": "W"})       # Reverse is wrong now
    await coord.async_refresh()
    assert "Reverse" in coord.view()["sockets"][LIGHTS]["error"]
    hass.states.async_set("sensor.lights_power", "-150", {"unit_of_measurement": "W"})
    await coord.async_refresh()
    # the offline alert names what the meter measures
    from homeassistant.core import CoreState
    hass.set_state(CoreState.running)                        # (Home Assistant has started: before then no meter is judged)
    coord.meter_readings["sub"] = MeterReading(online=False, error="no reply")
    await coord._check_meter_alerts(1e9)
    await coord._check_meter_alerts(2e9)
    msg = coord._alert_msgs.get("meteroffline:sub", "")
    assert "the house's use and its circuits' readings" in msg and "next source" not in msg, msg
    await coord.async_refresh()
    print("no reading: each said; an old one is not counted; the alert names the house and the circuits")

    # a circuit no longer a circuit: its figures and its sensor go
    ereg = er.async_get(hass)
    ereg.async_get_or_create("sensor", "homepower", f"e1_socket_{OVEN}_energy", config_entry=entry)
    await must("homepower/meter/save", meter={**sub, "channels": [{**c, "role": "none"} if c["entity"] == "sensor.oven_power" else c for c in sub["channels"]]})
    assert ereg.async_get_entity_id("sensor", "homepower", f"e1_socket_{OVEN}_energy") is None, "its sensor goes"
    assert coord.meter.get(f"sock:{OVEN}_in") == 0 and coord.socket_log.day(today, OVEN) is None, "and its figures"
    assert OVEN not in {s["socket_id"] for s in coord.sockets} and OVEN not in coord.view()["sockets"]
    assert LIGHTS in {c["socket_id"] for c in (await must("homepower/get"))["meter_circuits"]}

    # a new socket may not take a circuit's id; one restored with it keeps it, and the circuit is left out
    hass.states.async_set("sensor.spare_power", "10", {"unit_of_measurement": "W"})
    hand = {"socket_id": LIGHTS, "name": "Hand", "entity": "sensor.spare_power"}
    r = await call("homepower/socket/save", socket=hand, new=True)
    assert r[0] == "err" and "already exists" in r[2], r
    res = await must("homepower/import", data={"homepower_export": 1, "sockets": [hand]})
    assert res["added"]["sockets"] == 1, res
    assert [s["name"] for s in coord.sockets if s["socket_id"] == LIGHTS] == ["Hand"]
    assert (await must("homepower/get"))["meter_circuits"] == []
    ereg.async_get_or_create("sensor", "homepower", f"e1_socket_{LIGHTS}_energy", config_entry=entry)
    await must("homepower/meter/delete", meter_id="sub")
    assert ereg.async_get_entity_id("sensor", "homepower", f"e1_socket_{LIGHTS}_energy") is not None, "the hand-added socket's sensor stays"
    assert coord.meter.get("mhouse:sub_in") == 0, "the meter's house total goes with it"
    await must("homepower/socket/delete", socket_id=LIGHTS)
    # a meter restored over one that measures other circuits: the old circuits' sensors go
    await must("homepower/meter/save", meter=sub, new=True)
    ereg.async_get_or_create("sensor", "homepower", f"e1_socket_{OVEN}_energy", config_entry=entry)
    res = await must("homepower/import", data={"homepower_export": 1, "meters": [{**sub, "channels": sub["channels"][:1]}]})
    assert res["added"]["meters"] == 1, res
    assert ereg.async_get_entity_id("sensor", "homepower", f"e1_socket_{OVEN}_energy") is None, "restored without it: its sensor goes"
    assert {s["socket_id"] for s in coord.sockets} == {"kettle"}, coord.sockets
    print("removal  : a circuit's figures and sensor go with it (saved, removed or restored over); a hand-added socket of the same id is kept")

    await coord.async_close()
    await mgr.async_close()
    srv.close()
    print("OK: meters measuring the house and circuits")


asyncio.run(main())
