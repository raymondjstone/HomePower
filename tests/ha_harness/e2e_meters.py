"""Smart meters in real Home Assistant: an Anker Smart Meter Gen 2 (simulated, over Modbus TCP) and a Shelly read from its Home
Assistant sensors, added through the panel's websocket commands. Checks the grid reading comes from the meter, solar from
another inverter is counted once (meters first, the Solarbank's own "3rd party PV" otherwise), the meters' sensors, the grid
order's off switch, and backup / restore."""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

import asyncio, json, tempfile
from types import SimpleNamespace
import conftest  # noqa: F401
import _harness  # noqa: F401 - Python 3.12+ server shutdown (see _harness.py)
from test_drivers import FakeAnker
from test_meters import _meter_regs
from homeassistant.core import HomeAssistant
from homeassistant.config_entries import ConfigEntry
from homeassistant.util import dt as dt_util
from custom_components.homepower.manager import HomePowerManager
from custom_components.homepower.coordinator import HomePowerCoordinator
from custom_components.homepower import websocket_api as H
from custom_components.homepower import sensor as S


def _di(info, key):
    """A device info's field: a dict before Home Assistant 2026.11, a dataclass since (read by key: deprecated in 2026.12)."""
    return info[key] if isinstance(info, dict) else getattr(info, key)


async def main():
    dt_util.set_default_time_zone(dt_util.get_time_zone("Europe/London"))
    tmp = tempfile.mkdtemp(); hass = HomeAssistant(tmp); hass.config.config_dir = tmp
    bat = FakeAnker(); bat.put(10002, 0); bat.put(10004, 1500)            # a Solarbank whose paired meter sees 1.5 kW of other solar
    bat.put(10010, -1)                                                    # and no load figure of its own: the house's use is worked out
    meter = FakeAnker(); meter.inp.update(_meter_regs(ct1=-700, ct2=-2300))
    srvs = [await asyncio.start_server(d.handle, "127.0.0.1", 0) for d in (bat, meter)]
    bport, mport = (s.sockets[0].getsockname()[1] for s in srvs)
    entry = ConfigEntry(data={}, disabled_by=None, discovery_keys={}, domain="homepower", entry_id="e1", minor_version=1, options={},
                        pref_disable_new_entities=False, pref_disable_polling=False, source="user", subentries_data=[],
                        title="HomePower", unique_id="homepower", version=1)
    anker_entry = ConfigEntry(data={"ip_address": "192.168.9.9", "port": 502}, disabled_by=None, discovery_keys={}, domain="anker_solix_official",
                              entry_id="anker1", minor_version=1, options={}, pref_disable_new_entities=False, pref_disable_polling=False,
                              source="user", subentries_data=[], title="Anker Solix 192.168.9.9", unique_id="192.168.9.9", version=1)
    entries = {"e1": entry, "anker1": anker_entry}
    hass.config_entries = SimpleNamespace(async_get_known_entry=lambda i: entries[i], async_entries=lambda d=None: [entry],
                                          async_get_entry=lambda i: entries.get(i), async_wait_initialized=lambda: asyncio.sleep(0))
    from homeassistant.helpers import device_registry as dr, entity_registry as er
    for reg_mod in (dr, er):                       # newer releases set each registry up before it can load
        if hasattr(reg_mod, "async_setup"):
            reg_mod.async_setup(hass)
    await dr.async_load(hass)
    await er.async_load(hass)
    mgr = HomePowerManager(hass); await mgr.async_load()
    # upgrading from a version without solar energy used: the solar counted before is not compared with it
    mgr.energy = {"pv_in": 850.0}
    old = HomePowerCoordinator(hass, entry, mgr, *mgr.build())
    assert old.meter.get("pv_used_from") == 850.0 and old.view()["energy"]["pv_since_used"] == 0.0, old.meter.totals
    old.stop_listening()                   # (only built to check the upgrade: it must not answer phone notification taps)
    mgr.energy = {}
    coord = HomePowerCoordinator(hass, entry, mgr, *mgr.build()); mgr.coordinator = coord
    coord.set_meters(mgr.build_meters())
    _harness.attach(hass, entry, mgr)
    hass.config_entries = SimpleNamespace(async_get_known_entry=lambda i: entry, async_entries=lambda d=None: [entry],
                                          async_get_entry=lambda i: entries.get(i), async_wait_initialized=lambda: asyncio.sleep(0),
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

    bat.put(10004, 0)                              # nothing paired: every Anker battery reads 0 there
    await mgr.save_device({"device_id": "sb", "name": "Solarbank", "kind": "anker_e5000_pro", "connection": {"host": "127.0.0.1", "port": bport}})
    await coord.async_refresh()
    assert coord.solar_ext_w is None and coord.view()["solar_ext_w"] is None, coord.solar_ext_w     # no other solar, not "0 W of it"
    bat.put(10004, 1500)
    await coord.async_refresh()
    assert coord.solar_ext_w == 1500 and "paired meter" in coord.solar_ext_source, (coord.solar_ext_w, coord.solar_ext_source)
    print("battery only: other solar", coord.solar_ext_w, "from", coord.solar_ext_source)

    got = await must("homepower/get")
    assert "anker_smart_meter_gen2" in got["meter_catalogue"]["kinds"] and got["meters"] == []
    anker = {"meter_id": "house", "name": "House meter", "kind": "anker_smart_meter_gen2", "connection": {"host": "127.0.0.1", "port": mport}}
    probe = await must("homepower/meter/probe", meter=anker)
    assert probe["online"] and probe["grid_w"] == -700 and probe["solar_w"] == 2300 and probe["info"]["model"] == "A17X8", probe
    saved = await must("homepower/meter/save", meter=anker, new=True)
    assert [c["role"] for c in saved["channels"]] == ["grid", "solar"]
    dup = await call("homepower/meter/save", meter=anker, new=True)
    assert dup[0] == "err" and "already exists" in dup[2], dup
    bad = await call("homepower/meter/save", meter={**anker, "meter_id": "x", "connection": {}})
    assert bad[0] == "err" and "IP address" in bad[2], bad
    import aiohttp
    from homeassistant.helpers import aiohttp_client
    session = aiohttp.ClientSession()                # (Home Assistant's own needs its network set up: a plain one here)
    real_session, aiohttp_client.async_get_clientsession = aiohttp_client.async_get_clientsession, lambda hass: session
    dtu = await must("homepower/meter/save", meter={"meter_id": "dtu", "name": "DTU", "kind": "opendtu",
                                                    "connection": {"host": "127.0.0.1", "port": 1, "password": "s3cret"}}, new=True)
    assert dtu["connection"]["password"] == "" and dtu["connection"]["secret_saved"], dtu       # (#496: never back to the browser)
    assert mgr.meters["dtu"]["connection"]["password"] == "s3cret"
    await must("homepower/meter/delete", meter_id="dtu")
    aiohttp_client.async_get_clientsession = real_session
    await session.close()

    # a Shelly Pro EM as Home Assistant's Shelly integration registers it: two clamps, plus a relay with a power reading
    assert (await must("homepower/meter/shelly"))["devices"] == []        # none yet: nothing listed, no error
    dreg, ereg = dr.async_get(hass), er.async_get(hass)
    shelly_dev = dreg.async_get_or_create(config_entry_id="e1", identifiers={("shelly", "aabbcc")}, name="Shed Shelly Pro EM", model="SPEM-002CEBEU50")
    plug_dev = dreg.async_get_or_create(config_entry_id="e1", identifiers={("shelly", "ddeeff")}, name="Kettle plug")
    # as Home Assistant does it: each Pro EM clamp on a child device of its own, and each Pro 3EM phase too (the total stays
    # on the Shelly itself)
    def child(parent, ident, name):
        if hasattr(dreg, "async_get_or_create_child"):     # newer releases: a child device under its parent (as the Shelly integration does)
            return dreg.async_get_or_create_child(config_entry_id="e1", identifiers={("shelly", ident)}, name=name, parent_device_id=parent.id)
        return dreg.async_get_or_create(config_entry_id="e1", identifiers={("shelly", ident)}, name=name, via_device=next(iter(parent.identifiers)))
    ch1, ch2 = child(shelly_dev, "aabbcc-em1:0", "Channel 1"), child(shelly_dev, "aabbcc-em1:1", "Channel 2")
    pro3 = dreg.async_get_or_create(config_entry_id="e1", identifiers={("shelly", "112233")}, name="House Pro 3EM", model="SPEM-003CEBEU")
    phase = {p: child(pro3, f"112233-em:0-{p}", f"Phase {p.upper()}") for p in "abc"}
    for dev, uid, obj, state, unit in ((ch1, "aabbcc-em1:0-power_em1", "shelly_ch1_power", "-450", "W"),
                                       (ch2, "aabbcc-em1:1-power_em1", "shelly_ch2_power", "0.8", "kW"),
                                       (plug_dev, "ddeeff-switch:0-power", "kettle_power", "2000", "W"),
                                       (pro3, "112233-em:0-total_act_power", "pro3_total", "300", "W"),
                                       *((phase[p], f"112233-em:0-{p}_act_power", f"pro3_{p}", "100", "W") for p in "abc")):
        e = ereg.async_get_or_create("sensor", "shelly", uid, device_id=dev.id, original_device_class="power", suggested_object_id=obj)
        hass.states.async_set(e.entity_id, state, {"unit_of_measurement": unit, "friendly_name": obj.replace("_", " ")})
    found = (await must("homepower/meter/shelly"))["devices"]
    assert [d["name"] for d in found] == ["House Pro 3EM", "Shed Shelly Pro EM"], found      # whole Shellys, not their channels; no plug
    p3 = found[0]["channels"]
    assert [(c["entity"], c["role"]) for c in p3] == [("sensor.pro3_total", "grid")] + [(f"sensor.pro3_{p}", "none") for p in "abc"], p3
    found = found[1:]
    chans = found[0]["channels"]
    assert [(c["entity"], c["role"]) for c in chans] == [("sensor.shelly_ch1_power", "grid"), ("sensor.shelly_ch2_power", "solar")], chans
    shelly = {"meter_id": "shed", "name": "Shed Shelly", "kind": "shelly", "ha_device": found[0]["device_id"],
              "channels": [{**chans[0], "role": "none"}, chans[1]]}      # its first clamp is not on the grid here
    # found by themselves: the Shelly, and meters of Anker's and EcoFlow's integrations; not the House meter, already added
    anker_dev = dreg.async_get_or_create(config_entry_id="e1", identifiers={("anker_solix_official", "m1")}, name="Garage Anker meter")
    ef_dev = dreg.async_get_or_create(config_entry_id="e1", identifiers={("ecoflow_cloud", "M1")}, name="EcoFlow meter", model="Smart Meter")
    stream_dev = dreg.async_get_or_create(config_entry_id="e1", identifiers={("ecoflow_cloud", "BK1")}, name="STREAM", model="STREAM Ultra X")
    for platform, dev, uid in (("anker_solix_official", anker_dev, "01J_primary_total_active_power"), ("anker_solix_official", anker_dev, "01J_secondary_total_active_power"),
                               ("ecoflow_cloud", ef_dev, "ecoflow-api-M1-powGetSysGrid"), ("ecoflow_cloud", stream_dev, "ecoflow-api-BK1-powGetSysGrid")):
        ereg.async_get_or_create("sensor", platform, uid, device_id=dev.id)
    auto = (await must("homepower/meter/found"))["found"]
    assert sorted((f["name"], f["source"]) for f in auto) == [("EcoFlow meter", "EcoFlow-Cloud integration"), ("Garage Anker meter", "Anker SOLIX integration"),
                                                              ("House Pro 3EM", "Shelly integration"), ("Shed Shelly Pro EM", "Shelly integration")], auto
    await must("homepower/meter/save", meter=shelly, new=True)
    assert "Shed Shelly Pro EM" not in [f["name"] for f in (await must("homepower/meter/found"))["found"]]      # added: no longer offered
    await coord.async_refresh()
    assert coord.last_grid == -700 and coord.grid_source == "House meter (smart meter)", (coord.last_grid, coord.grid_source)
    assert coord.solar_ext_w == 3100 and "House meter" in coord.solar_ext_source, coord.solar_ext_w   # 2.3 kW + 0.8 kW; not the 1.5 kW copy
    view = coord.view()
    assert view["meters"]["house"]["channels"] == {"ct1": -700, "ct2": -2300} and view["meters"]["shed"]["solar_w"] == 800
    assert view["solar_ext_w"] == 3100
    print("meters      : grid", coord.last_grid, "W from", coord.grid_source, "; other solar", coord.solar_ext_w, "W")

    # the meters' sensors, on their own devices
    m = mgr.meters["house"]
    grid_s, solar_s, ct2 = S.MeterPower(coord, entry, m, "grid"), S.MeterPower(coord, entry, m, "solar"), S.MeterChannelPower(coord, entry, m, "ct2")
    ext = S.ExtSolarPower(coord, entry)
    assert (grid_s.native_value, solar_s.native_value, ct2.native_value, ext.native_value) == (-700, 2300, -2300, 3100)
    assert grid_s.unique_id == "e1_meter:house_grid" and _di(grid_s.device_info, "identifiers") == {("homepower", "e1_meter:house")}
    assert ext.extra_state_attributes["source"]

    # the sensor platform: each meter's sensors; one for a channel no longer used is removed; the device gets the meter's details
    added = []
    entry.async_on_unload = lambda f: None
    # the Shed meter (solar alone) as it was kept before #499, a meter: its old sensor and device go at start
    from custom_components.homepower.entity import meter_identifier as _mi
    from homeassistant.helpers import entity_registry as _er
    _reg = _er.async_get(hass)
    old_dev = dreg.async_get_or_create(config_entry_id="e1", identifiers={_mi("e1", "shed")}, name="HomePower Shed Shelly")
    old_ent = _reg.async_get_or_create("sensor", "homepower", "e1_meter:shed_solar", config_entry=entry, device_id=old_dev.id,
                                       suggested_object_id="shed_shelly_solar_power").entity_id
    _reg.async_update_entity(old_ent, name="My shed panels")                    # something the user changed
    both_old = _reg.async_get_or_create("sensor", "homepower", "e1_meter:shed_solar_in", config_entry=entry).entity_id
    both_new = _reg.async_get_or_create("sensor", "homepower", "e1_inverter:shed_solar_in", config_entry=entry).entity_id
    await S.async_setup_entry(hass, entry, lambda ents: added.extend(ents))
    moved = _reg.async_get(old_ent)
    assert moved is not None and moved.unique_id == "e1_inverter:shed_solar" and moved.entity_id == "sensor.shed_shelly_solar_power" \
        and moved.name == "My shed panels", moved                               # moved, not made again: its id, history and name stay
    assert _di({"identifiers": dreg.async_get(old_dev.id).identifiers}, "identifiers") == {("homepower", "e1_inverter:shed")}
    assert _reg.async_get(both_old) is None and _reg.async_get(both_new) is not None    # kept under both: the new name's stays
    # ...a device under both names: the old one goes
    dup = dreg.async_get_or_create(config_entry_id="e1", identifiers={_mi("e1", "dup")}, name="Dup")
    dreg.async_get_or_create(config_entry_id="e1", identifiers={_mi("e1", "dup", True)}, name="Dup")
    coord.meters.append(({"meter_id": "dup", "name": "Dup", "kind": "entities", "channels": [{"key": "sensor.dup", "entity": "sensor.dup", "role": "solar"}]}, None))
    coord.async_update_listeners()
    assert dreg.async_get(dup.id) is None
    coord.meters.pop()
    # moving them failing leaves them as they are (and the sensors are still added)
    from unittest import mock as _mock
    coord.meters.append(({"meter_id": "dup2", "name": "Dup2", "kind": "entities", "channels": [{"key": "sensor.dup2", "entity": "sensor.dup2", "role": "solar"}]}, None))
    with _mock.patch.object(_reg, "async_get_entity_id", side_effect=RuntimeError("registry")):
        coord.async_update_listeners()
    assert any(e.unique_id == "e1_inverter:dup2_solar" for e in added)
    coord.meters.pop()
    ids = sorted(e.unique_id for e in added if e.unique_id.startswith(("e1_meter:", "e1_inverter:")) and ":dup" not in e.unique_id)
    assert ids == ["e1_inverter:shed_solar", "e1_inverter:shed_solar_in",          # solar alone: a solar-only inverter (#499)
                   "e1_meter:house_ct1", "e1_meter:house_ct2", "e1_meter:house_grid", "e1_meter:house_grid_in", "e1_meter:house_grid_out",
                   "e1_meter:house_solar", "e1_meter:house_solar_in"], ids
    shed_dev = next(e for e in added if e.unique_id == "e1_inverter:shed_solar").device_info
    assert _di(shed_dev, "identifiers") == {("homepower", "e1_inverter:shed")}, shed_dev
    # energy for the Energy dashboard: an Anker meter's grid from its own counters, solar added up by HomePower; the house's use
    by_uid = {e.unique_id: e for e in added}
    # an Anker meter's grid energy: what its own counters add from now on (12345.6 kWh bought before is no use to a dashboard)
    from test_meters import from_i32
    def count(a, v):
        meter.inp[a], meter.inp[a + 1] = from_i32(v, "big")
    gin, gout = by_uid["e1_meter:house_grid_in"], by_uid["e1_meter:house_grid_out"]
    await coord.async_refresh()
    assert (gin.native_value, gout.native_value) == (0.0, 0.0), (gin.native_value, gout.native_value)
    count(10656, 123471); count(10664, 791)                  # +1.5 kWh bought, +0.2 sold
    await coord.async_refresh()
    assert (gin.native_value, gout.native_value) == (1.5, 0.2), (gin.native_value, gout.native_value)
    # Reverse ticked: what comes next is counted the other way round, and nothing already counted moves
    await mgr.save_meter({**mgr.meters["house"], "channels": [{**c, "invert": c["role"] == "grid"} for c in mgr.meters["house"]["channels"]]})
    await coord.async_refresh()
    assert (gin.native_value, gout.native_value) == (1.5, 0.2), "no jump when Reverse changes"
    count(10656, 123481)                                     # the meter "bought" 1 kWh: really sold, the clamp faces the other way
    await coord.async_refresh()
    assert (gin.native_value, gout.native_value) == (1.5, 1.2), (gin.native_value, gout.native_value)
    count(10656, 12)                                         # reset (or a firmware that counts in other steps): a new start
    await coord.async_refresh()
    assert (gin.native_value, gout.native_value) == (1.5, 1.2), "lower: a dip until it lasts"
    coord._meter_dips = {k: (t - 601, low) for k, (t, low) in coord._meter_dips.items()}       # ...and it lasted
    count(10656, 22)
    await coord.async_refresh()
    assert (gin.native_value, gout.native_value) == (1.5, 2.2), (gin.native_value, gout.native_value)
    await mgr.save_meter({**mgr.meters["house"], "channels": [{**c, "invert": False} for c in mgr.meters["house"]["channels"]]})
    assert "mcount:house:ct1_import" in coord.meter.totals and "mcount:house:ct1_import" not in str(coord.view()["energy"])
    assert by_uid["e1_meter:house_grid_in"].state_class == "total_increasing" and by_uid["e1_meter:house_grid_in"].native_unit_of_measurement == "kWh"
    for _ in range(3):
        await asyncio.sleep(0.2); await coord.async_refresh()
    assert coord.meter.get("msolar:house_in") > 0 and coord.meter.get("msolar:shed_in") > 0           # added up each cycle
    assert by_uid["e1_meter:house_solar_in"].native_value == round(coord.meter.get("msolar:house_in"), 3)
    assert "e1_energy_load_in" in by_uid and by_uid["e1_energy_load_in"].native_value >= 0
    # the Energy dashboard guide finds every energy sensor by its unique id (as the sensor platform makes them)
    from homeassistant.helpers import entity_registry as er
    ereg = er.async_get(hass)
    for uid in by_uid:
        if "energy" in uid or uid.endswith(("_grid_in", "_grid_out", "_solar_in")):
            ereg.async_get_or_create("sensor", "homepower", uid, suggested_object_id=uid.replace(":", "_"))
    en = mgr.entity_ids()["energy"]
    did = next(iter(mgr.devices))
    assert en["grid_in"] and en["grid_out"] and en["solar"] and en["solar_used"] and en["house"], en
    assert en["batteries"][did]["in"] and en["batteries"][did]["out"], en["batteries"]
    assert en["meters"]["house"]["grid_in"] and en["meters"]["house"]["solar_in"] and en["meters"]["shed"]["grid_in"] is None \
        and en["meters"]["shed"]["solar_in"], en["meters"]          # (a solar-only inverter's, under its own name)
    from custom_components.homepower.entity import meter_identifier
    house_dev = dreg.async_get_or_create(config_entry_id="e1", identifiers={meter_identifier("e1", "house")}, name="HomePower House meter")
    ereg.async_get_or_create("sensor", "homepower", "e1_meter:house_solar", config_entry=None, device_id=house_dev.id)
    coord.async_update_listeners()
    d = dreg.async_get(house_dev.id)
    assert (d.model, d.serial_number, d.sw_version) == ("A17X8", "AZV8E0A1234567890000", "1.2.3.4"), (d.model, d.serial_number, d.sw_version)
    # HomePower's own device shows the version installed (#579)
    from custom_components.homepower import VERSION
    from custom_components.homepower.entity import system_device
    dev = system_device("e1")          # (an object with attributes from Home Assistant 2026.12, a dict before)
    assert (getattr(dev, "sw_version", None) or dev["sw_version"]) == VERSION and VERSION != "0", VERSION
    # a battery's device page: its firmware once read, and a firmware update followed (#579)
    import dataclasses
    from custom_components.homepower.core.models import Actual
    from custom_components.homepower.entity import battery_identifier
    bdev = dreg.async_get_or_create(config_entry_id="e1", identifiers={battery_identifier("e1", did)}, name="HomePower battery")
    st = coord._snap.devices[did]
    for version in ("v1.5.6", "v1.6.0"):
        st.actual = dataclasses.replace(st.actual or Actual(online=True, soc=50), online=True, firmware=version)
        coord.async_update_listeners()
        assert dreg.async_get(bdev.id).sw_version == version, (dreg.async_get(bdev.id).sw_version, version)
    st.actual = dataclasses.replace(st.actual, firmware=None)          # a reading without it: the last one stays
    coord.async_update_listeners()
    assert dreg.async_get(bdev.id).sw_version == "v1.6.0"
    from custom_components.homepower import sensor as sensor_mod
    real_find = sensor_mod.find_device
    sensor_mod.find_device = lambda *a: (_ for _ in ()).throw(RuntimeError("registry busy"))
    st.actual = dataclasses.replace(st.actual, firmware="v1.7.0")
    coord.async_update_listeners()                                        # a failure only leaves the device as it was
    sensor_mod.find_device = real_find
    assert dreg.async_get(bdev.id).sw_version == "v1.6.0"
    coord.async_update_listeners()
    assert dreg.async_get(bdev.id).sw_version == "v1.7.0"                # ...and is put right on the next update
    conn_before = mgr._meter_srcs["house"][1].client
    await must("homepower/meter/save", meter={**mgr.meters["house"], "channels": [{"key": "ct1", "role": "grid"}, {"key": "ct2", "role": "none"}]})
    assert mgr._meter_srcs["house"][1].client is conn_before        # an edit keeps the meter's one connection
    await hass.async_block_till_done()
    assert (await mgr._meter_srcs["house"][1].read()).online        # ...still open and answering (not closed under it)
    coord.async_update_listeners()
    assert ereg.async_get_entity_id("sensor", "homepower", "e1_meter:house_solar") is None          # CT2 not used: no solar sensor
    before = len(added)
    await must("homepower/meter/save", meter={**mgr.meters["house"], "channels": [{"key": "ct1", "role": "grid"}, {"key": "ct2", "role": "solar"}]})
    coord.async_update_listeners()
    assert [e.unique_id for e in added[before:]] == ["e1_meter:house_solar", "e1_meter:house_solar_in"], [e.unique_id for e in added[before:]]   # back again (power and energy)
    await coord.async_refresh()

    # a solar-only inverter given a grid part becomes a meter: its sensors and device are made again as a meter's, and back (#499)
    inv_dev = dreg.async_get_or_create(config_entry_id="e1", identifiers={meter_identifier("e1", "shed", True)}, name="HomePower Shed Shelly")
    for sfx in ("solar", "solar_in"):
        ereg.async_get_or_create("sensor", "homepower", f"e1_inverter:shed_{sfx}", config_entry=entry, device_id=inv_dev.id)
    shed_was = mgr.meters["shed"]
    before = len(added)
    await must("homepower/meter/save", meter={**shed_was, "channels": [{**shed_was["channels"][0], "role": "grid"}, shed_was["channels"][1]]})
    coord.async_update_listeners()
    assert sorted(e.unique_id for e in added[before:]) == ["e1_meter:shed_grid", "e1_meter:shed_grid_in", "e1_meter:shed_grid_out",
                                                           "e1_meter:shed_solar", "e1_meter:shed_solar_in"], [e.unique_id for e in added[before:]]
    assert ereg.async_get_entity_id("sensor", "homepower", "e1_inverter:shed_solar") is None and dreg.async_get(inv_dev.id) is None
    meter_dev = dreg.async_get_or_create(config_entry_id="e1", identifiers={meter_identifier("e1", "shed")}, name="HomePower Shed Shelly")
    ereg.async_get_or_create("sensor", "homepower", "e1_meter:shed_grid", config_entry=entry, device_id=meter_dev.id)
    before = len(added)
    await must("homepower/meter/save", meter=shed_was)
    coord.async_update_listeners()
    assert sorted(e.unique_id for e in added[before:]) == ["e1_inverter:shed_solar", "e1_inverter:shed_solar_in"], [e.unique_id for e in added[before:]]
    assert ereg.async_get_entity_id("sensor", "homepower", "e1_meter:shed_grid") is None and dreg.async_get(meter_dev.id) is None
    # the old device cannot be removed (the device registry failing): the sensors are still made again under the new name
    from unittest import mock as _m2
    before = len(added)
    with _m2.patch.object(S.dr, "async_get", side_effect=RuntimeError("device registry")):
        await must("homepower/meter/save", meter={**shed_was, "channels": [{**shed_was["channels"][0], "role": "grid"}, shed_was["channels"][1]]})
        coord.async_update_listeners()
    assert "e1_meter:shed_grid" in [e.unique_id for e in added[before:]], [e.unique_id for e in added[before:]]
    await must("homepower/meter/save", meter=shed_was)
    coord.async_update_listeners()
    await coord.async_refresh()

    # solar energy and the house's use include the other solar
    before = coord.meter.totals.get("pv_in", 0.0)
    used_before = coord.meter.totals.get("pv_used_in", 0.0)
    for _ in range(3):
        await asyncio.sleep(0.3)
        await coord.async_refresh()
    assert coord.meter.totals.get("pv_in", 0.0) > before, coord.meter.totals
    assert coord.meter.totals.get("pv_used_in", 0.0) > used_before, "solar used is counted too (another inverter's: all of it)"
    ev = coord.view()["energy"]
    assert ev["pv_used_in"] <= ev["pv_since_used"] <= ev["pv_in"], ev      # compared over the same time
    house = coord.view()["house_w"]
    assert house == -700 - 1500 + 3100, house       # grid (exporting 700) less the battery charging 1500, plus all the solar

    # a meter that stops answering: no grid from it, and the solar it measures is not replaced by the battery's copy
    meter_srv = srvs[1]; meter_srv.close()
    await mgr._meter_srcs["house"][1].close()
    await coord.async_refresh()
    r = coord.meter_readings["house"]
    assert r.online and "last reading kept" in r.error and coord.last_grid == -700, (r, coord.last_grid)   # one missed read: kept
    good = coord._meter_good
    good["house"] = (good["house"][0], good["house"][1] - 61)            # a minute later and still no answer
    await coord.async_refresh()
    r = coord.meter_readings["house"]
    assert not r.online and r.error and not grid_s.available, r
    # ...and once that has lasted as long as a battery would be called offline, an alert under Repairs
    notes = []
    real_notify = coord._notify
    async def note(key, msg, raised):
        notes.append((key, raised, msg))
    coord._notify = note
    import time as _t
    base = _t.monotonic()
    from homeassistant.core import CoreState
    hass.set_state(CoreState.starting)               # Home Assistant still starting: its other integrations' sensors may not be here yet
    await coord._check_meter_alerts(base - 3600)
    await coord._check_meter_alerts(base - 1)
    assert not notes and "meteroffline:house" not in coord.alerts.keys(), "no alert while Home Assistant starts"
    hass.set_state(CoreState.running)
    await coord._check_meter_alerts(base)
    await coord._check_meter_alerts(base + 5 * 60.0 + 1)
    assert notes and notes[-1][0] == "meteroffline:house" and notes[-1][1] and "House meter" in notes[-1][2] and "next source" in notes[-1][2], notes
    assert coord.solar_ext_w == 800, coord.solar_ext_w          # the Shelly still measures its part
    assert "smart meter" not in coord.grid_source

    # the grid order's off switch for the meters
    meter_srv = await asyncio.start_server(meter.handle, "127.0.0.1", mport)
    meter.inp.update(_meter_regs(ct1=-700, ct2=-2300))
    await coord.async_refresh()
    assert "smart meter" not in coord.grid_source and "trying again" in coord.meter_readings["house"].error   # not asked every cycle
    mgr._meter_srcs["house"][1]._retry_at = 0                                # its next try comes round
    await coord.async_refresh()
    assert coord.grid_source == "House meter (smart meter)", coord.grid_source
    await coord._check_meter_alerts(base + 5 * 60.0 + 20)
    assert notes[-1][:2] == ("meteroffline:house", False) and "reading again" in notes[-1][2], notes      # cleared when it answers
    # a meter that reads, but not the part HomePower needs: that is an alert too, naming the part
    from custom_components.homepower.core.meters import MeterReading
    coord.meter_readings["shed"] = MeterReading(online=True, channels={"sensor.shelly_ch1_power": -450.0}, missing=("solar",))
    await coord._check_meter_alerts(base + 400)
    await coord._check_meter_alerts(base + 400 + 5 * 60.0 + 1)
    assert notes[-1][:2] == ("solaroffline:shed", True) and "solar part has no reading" in notes[-1][2] and "next source" not in notes[-1][2], notes[-1]
    assert notes[-1][2].startswith("Solar inverter Shed Shelly has no reading"), notes[-1][2]          # a solar-only inverter, named one (#499)
    assert coord.alert_label("solaroffline:shed") == "solar inverter Shed Shelly - solar inverter offline", coord.alert_label("solaroffline:shed")
    await coord.async_refresh()                  # its real reading again: cleared
    await coord._check_meter_alerts(base + 1200)
    assert notes[-1][:2] == ("solaroffline:shed", False) and notes[-1][2] == "Solar inverter Shed Shelly is reading again.", notes[-1]
    # an alert under the name a meter no longer has (it became a solar-only inverter, or stopped being one) goes
    coord.alerts.observe("meteroffline:shed", True, 0.0, 0.0)
    coord.alerts.observe("solaroffline:house", True, 0.0, 0.0)
    coord.set_meters(list(coord.meters))
    await hass.async_block_till_done()
    assert not {"meteroffline:shed", "solaroffline:house"} & set(coord.alerts.keys()), coord.alerts.keys()

    # a meter removed while its alert is up takes the alert with it
    coord.alerts.observe("meteroffline:gone", True, 0.0, 0.0)
    coord.set_meters(list(coord.meters))
    await hass.async_block_till_done()
    assert "meteroffline:gone" not in coord.alerts.keys() and notes[-1][:2] == ("meteroffline:gone", False), notes
    coord._notify = real_notify
    await must("homepower/settings/save", settings={"grid_order": "sensor,-meter,battery,glow,cloud"})
    await coord.async_refresh()
    assert "smart meter" not in coord.grid_source, coord.grid_source
    await must("homepower/settings/save", settings={"grid_order": "sensor,meter,battery,glow,cloud"})

    # the network scan: an Anker meter HomePower does not read is offered; the one it reads is left alone, and found again
    # at another address (same serial) gets that address
    other = FakeAnker()
    for a in range(10000, 10260):
        other.inp[a] = 0
    other.inp.update(_meter_regs(ct1=100, ct2=0))
    other_srv = await asyncio.start_server(other.handle, "127.0.0.1", 0); oport = other_srv.sockets[0].getsockname()[1]
    from custom_components.homepower.drivers import discovery
    seen_hosts = []
    async def fake_scan(skip):
        seen_hosts.append(set(skip))
        return [await discovery.probe_host("127.0.0.1", oport)]
    mgr._scan_anker = fake_scan
    await mgr.learn_meter_serials()
    assert mgr.meters["house"]["connection"]["serial"] == "AZV8E0A1234567890000"         # learnt from its reading
    auto = (await must("homepower/meter/found", scan=True))["found"]
    assert "127.0.0.1" in seen_hosts[-1], seen_hosts                                      # the meter HomePower reads is not contacted
    assert not any(f["kind"] == "anker_smart_meter_gen2" for f in auto), auto             # same serial as the House meter: not new
    assert mgr.meters["house"]["connection"]["port"] == oport, mgr.meters["house"]        # ...but it moved: its address is put right
    mgr.meters["house"]["connection"].update(port=mport, serial="SOMEONE_ELSE")       # back where it was: the one found is another meter
    auto = (await must("homepower/meter/found", scan=True))["found"]
    assert [f["connection"]["port"] for f in auto if f["kind"] == "anker_smart_meter_gen2"] == [oport], auto
    mgr.found_meters["10.77.0.9"] = {"host": "10.77.0.9", "port": 502, "meter": True, "kind": "anker_p1_meter", "model": None, "serial": None}
    p1 = [f for f in (await must("homepower/meter/found"))["found"] if (f.get("connection") or {}).get("host") == "10.77.0.9"]
    assert [(f["kind"], f["name"], [c["key"] for c in f["channels"]]) for f in p1] == [("anker_p1_meter", "Anker SOLIX P1 Meter", ["ct1"])], p1
    mgr.found_meters.pop("10.77.0.9")
    other_srv.close()

    # the grid reading's age comes from its grid sensors only: an unused phase that has not changed for an hour does not
    # make it old
    from datetime import timedelta
    from custom_components.homepower.meter_sources import EntityMeterSource
    hass.states.async_set("sensor.pro3_a", "100", {"unit_of_measurement": "W"}, timestamp=(dt_util.utcnow() - timedelta(hours=1)).timestamp())
    src3 = EntityMeterSource(hass, {"meter_id": "p3", "name": "P3", "kind": "shelly", "channels": [
        {"key": "sensor.pro3_total", "entity": "sensor.pro3_total", "role": "grid"}, {"key": "sensor.pro3_a", "entity": "sensor.pro3_a", "role": "none"}]})
    hass.states.async_set("sensor.pro3_total", "300", {"unit_of_measurement": "W"})
    r3 = await src3.read()
    assert r3.online and r3.info["age_s"] < 60, r3.info

    # a meter with only kWh counters: one read cannot give its power, and Test says why rather than "no reading"
    hass.states.async_set("sensor.inverter_total", "1234.5", {"unit_of_measurement": "kWh"})
    t = await must("homepower/meter/probe", meter={"meter_id": "kwh", "name": "Inverter", "kind": "entities", "channels": [{"entity": "sensor.inverter_total", "role": "solar"}]})
    assert not t["online"] and "counters" in t["error"], t
    # ...and while it waits for them to move it is not an alert
    from custom_components.homepower.meter_sources import EntityMeterSource as _EMS
    kwh_src = _EMS(hass, {"meter_id": "kwh", "name": "Inverter", "kind": "entities", "channels": [
        {"key": "sensor.inverter_total", "entity": "sensor.inverter_total", "role": "solar"}]})
    waiting = await kwh_src.read()
    assert waiting.waiting and not waiting.online, waiting
    coord.meters.append(({"meter_id": "kwh", "name": "Inverter", "kind": "entities", "channels": [{"key": "sensor.inverter_total", "role": "solar"}]}, kwh_src))
    coord.meter_readings["kwh"] = waiting
    await coord._check_meter_alerts(base + 2000)
    await coord._check_meter_alerts(base + 2000 + 10 * 60.0)
    assert "solaroffline:kwh" not in coord.alerts.active(), coord.alerts.active()
    coord.meter_readings["kwh"] = MeterReading(online=False, error="no reading")       # a real fault, by contrast, is raised
    await coord._check_meter_alerts(base + 2000 + 11 * 60.0)
    await coord._check_meter_alerts(base + 2000 + 17 * 60.0)
    assert "solaroffline:kwh" in coord.alerts.active(), coord.alerts.active()
    coord.alerts.forget("solaroffline:kwh")
    coord.meters.pop(); coord.meter_readings.pop("kwh", None)

    # the debug file: the meters, with no addresses or serials (names only in the event log, as for batteries)
    dbg = json.dumps(coord.debug_bundle())
    assert '"smart_meters"' in dbg and "AZV8E0A1234567890000" not in dbg and "127.0.0.1" not in dbg, dbg[-600:]
    assert json.loads(dbg)["smart_meters"][0]["channels"][0]["role"] == "grid"

    # a meter removed while it is being read leaves no reading behind
    slow = asyncio.Event()
    real_read = mgr._meter_srcs["shed"][1].read
    async def slow_read():
        await slow.wait()
        return await real_read()
    mgr._meter_srcs["shed"][1].read = slow_read
    cycle = asyncio.ensure_future(coord._read_meters())
    await asyncio.sleep(0.05)
    coord.set_meters([(m, s_) for m, s_ in coord.meters if m["meter_id"] != "shed"])
    slow.set(); await cycle
    assert "shed" not in coord.meter_readings, coord.meter_readings.keys()
    mgr._meter_srcs["shed"][1].read = real_read
    coord.set_meters(mgr.build_meters())

    # ---- the less travelled paths
    # Test on a meter that is being read reuses its connection (a meter may take one Modbus client)
    live_client = mgr._meter_srcs["house"][1].client
    t = await must("homepower/meter/probe", meter=mgr.meters["house"])
    assert t["online"] and mgr._meter_srcs["house"][1].client is live_client
    # renaming a meter renames its device (its sensors' entity ids stay)
    from custom_components.homepower.entity import find_device
    house_dev = find_device(dreg, meter_identifier("e1", "house"), "e1")
    await must("homepower/meter/save", meter={**mgr.meters["house"], "name": "Main meter"})
    coord.async_update_listeners()
    assert dreg.async_get(house_dev.id).name == "HomePower Main meter", dreg.async_get(house_dev.id).name
    await must("homepower/meter/save", meter={**mgr.meters["house"], "name": "House meter"})
    coord.async_update_listeners()
    # a meter device's model, serial and firmware
    from custom_components.homepower.entity import meter_device
    di = meter_device(hass, "e1", mgr.meters["house"], {"model": "A17X8", "serial": "SN1", "firmware": "1.2"})
    assert (_di(di, "serial_number"), _di(di, "sw_version"), _di(di, "model")) == ("SN1", "1.2", "A17X8")
    # sensors of a meter that are missing or unavailable, and a kWh counter that is unavailable
    gone = EntityMeterSource(hass, {"meter_id": "g", "name": "G", "kind": "entities", "channels": [
        {"key": "sensor.not_there", "entity": "sensor.not_there", "role": "grid"}, {"key": "sensor.dead_kwh", "entity": "sensor.dead_kwh", "role": "solar"}]})
    hass.states.async_set("sensor.dead_kwh", "unavailable", {"unit_of_measurement": "kWh"})
    rg = await gone.read()
    assert not rg.online and not rg.waiting and "no reading" in rg.error, rg
    from custom_components.homepower.meter_sources import reading_view, shelly_devices, integration_meter_list
    assert reading_view({}, None) == {"online": False, "pending": True, "channels": {}}
    # a Shelly hung under a device of another integration (a hub) is its own meter; its voltage sensors are not channels
    hub = dreg.async_get_or_create(config_entry_id="e1", identifiers={("somehub", "h1")}, name="Hub")
    em = (dreg.async_get_or_create(config_entry_id="e1", identifiers={("shelly", "778899")}, name="Garage EM", via_device_id=hub.id)
          if "via_device_id" in __import__("inspect").signature(dreg.async_get_or_create).parameters
          else dreg.async_get_or_create(config_entry_id="e1", identifiers={("shelly", "778899")}, name="Garage EM", via_device=("somehub", "h1")))
    for uid, dc, obj in (("778899-emeter_0-power", "power", "garage_em_power"), ("778899-emeter_0-voltage", "voltage", "garage_em_voltage")):
        e = ereg.async_get_or_create("sensor", "shelly", uid, device_id=em.id, original_device_class=dc, suggested_object_id=obj)
        hass.states.async_set(e.entity_id, "5", {})
    garage = next(d for d in shelly_devices(hass) if d["name"] == "Garage EM")
    assert garage["device_id"] == em.id and [c["entity"] for c in garage["channels"]] == ["sensor.garage_em_power"], garage
    # a meter of Anker's integration: offered with the address that integration reads it at (kept out of what is offered)
    adev = dreg.async_get_or_create(config_entry_id="anker1", identifiers={("anker_solix_official", "anker1")}, name="Anker meter (integration)")
    ereg.async_get_or_create("sensor", "anker_solix_official", "anker1_primary_total_active_power", device_id=adev.id)
    assert any(f.get("host") == "192.168.9.9" for f in integration_meter_list(hass))
    offered = (await must("homepower/meter/found"))["found"]
    assert any(f["name"] == "Anker meter (integration)" for f in offered) and not any("host" in f for f in offered)
    # a child device (a part of a device, in newer Home Assistant) has no model of its own: its parent's (#933)
    from types import SimpleNamespace as NS
    from custom_components.homepower.meter_sources import device_model
    parents = NS(async_get={"p": NS(model="OpenDTU")}.get)
    assert device_model(parents, NS(parent_device_id="p")) == "OpenDTU" and device_model(parents, NS(parent_device_id="gone")) is None
    assert device_model(parents, NS(model="EM3")) == "EM3" and device_model(parents, None) is None
    # a meter whose reading raises is a reading that says so; the cycle goes on
    class Broken:
        async def read(self):
            raise RuntimeError("boom")
        async def close(self):
            return None
    bm = {"meter_id": "broken", "name": "Broken", "kind": "entities", "channels": [{"key": "sensor.x", "entity": "sensor.x", "role": "grid"}]}
    coord.set_meters(list(coord.meters) + [(bm, Broken())])
    await coord._read_meters()
    assert not coord.meter_readings["broken"].online and coord.meter_readings["broken"].error == "boom"
    # a meter whose alert cannot be worked out does not stop the others; one whose view cannot be drawn is shown offline
    coord.set_meters(list(coord.meters) + [({"meter_id": "odd", "name": "Odd"}, Broken())])
    await coord._check_meter_alerts(base + 3000)
    coord.meter_readings["odd"] = object()
    assert coord.meters_view()["odd"] == {"online": False, "channels": {}}
    coord.set_meters(mgr.build_meters())
    # no meter with a grid part: the meter source gives no grid reading (the next source is used)
    coord.set_meters([(m, s_) for m, s_ in mgr.build_meters() if m["meter_id"] == "shed"])
    await coord._read_meters()
    assert coord._grid_w({}) is None or "smart meter" not in coord.grid_source
    # a meter the comparison of grid readings found not to measure the whole house is not the grid (#630): the user's Anker
    # meter clamped on the house's circuits read the house's use, which the house figure then counted twice
    coord.set_meters(mgr.build_meters())
    await coord._read_meters()
    assert coord._grid_w({}) is not None and coord.grid_source_key == "meter.house", coord.grid_source_key
    saved = coord.__dict__.get("_grid_samples")
    try:
        coord._grid_meters_off = set()
        coord._grid_samples = [(base + i, {"meter.house": 700.0, "bat.x": 0.0, "meter.other": 5.0}) for i in range(5)]
        assert coord._meters_not_whole_house() == {"house"}
        coord._grid_w({})
        assert coord.grid_source_key != "meter.house", coord.grid_source_key
        assert "leaves it out of the grid reading" in next(x["verdict"] for x in coord.grid_compare()["sources"] if x["key"] == "meter.house")
        # found by three readings agreeing: holds only while they do (one set not to measure the house: two left, kept, #633)
        coord._grid_samples = [(base + i, {"meter.house": 700.0, "bat.x": 0.0}) for i in range(5)]
        assert coord._meters_not_whole_house() == set()
        # found against the Glow display: holds after it goes quiet for over the hour, until it is heard again
        coord._grid_samples = [(base + i, {"meter.house": 700.0, "bat.x": 0.0, "glow": 3.0}) for i in range(5)]
        assert coord._meters_not_whole_house() == {"house"}
        coord._grid_samples = [(base + i, {"meter.house": 700.0, "bat.x": 0.0}) for i in range(5)]
        assert coord._meters_not_whole_house() == {"house"}
        coord._grid_samples = []
        assert coord._meters_not_whole_house() == {"house"}
        coord._grid_w({})
        assert coord.grid_source_key != "meter.house", coord.grid_source_key
        coord._grid_samples = [(base + i, {"meter.house": 5.0, "glow": 3.0}) for i in range(5)]      # the Glow agrees with it now
        assert coord._meters_not_whole_house() == set()
        coord._grid_samples = []
        assert coord._meters_not_whole_house() == set()
        assert not any("leaves it out" in x["verdict"] for x in coord.grid_compare()["sources"])
        # the user's house: an X1, the meter wired to it and a meter on the house's circuits, the Glow quiet since the start
        coord._grid_samples = [(base + i, {"meter.house": 700.0, "bat.x": 0.0, "meter.x1m": -19.0}) for i in range(5)]
        assert coord._meters_not_whole_house() == {"house"}
    finally:
        coord._grid_samples = saved if saved is not None else []
        coord._grid_meters_off = set()
        coord.set_meters(mgr.build_meters())
        await coord._read_meters()
    # each smart meter in its own place in the grid order (#634): "meter" is then any meter the order does not name
    from custom_components.homepower.core.meters import MeterReading
    other = {"meter_id": "other", "name": "Other meter", "kind": "entities", "channels": [{"key": "sensor.g", "entity": "sensor.g", "role": "grid"}]}
    was_order = coord.settings.grid_order
    coord.set_meters(list(coord.meters) + [(other, None)])
    coord.meter_readings["other"] = MeterReading(online=True, grid_w=123.0)
    try:
        coord.settings.grid_order = ["meter:other", "meter"]
        assert coord._grid_w({}) == 123.0 and coord.grid_source_key == "meter.other" and coord.grid_source == "Other meter (smart meter)"
        coord.settings.grid_order = ["meter", "meter:other"]                  # "meter" passes the one named after it by
        assert coord._grid_w({}) is not None and coord.grid_source_key == "meter.house", coord.grid_source_key
        coord.settings.grid_order = ["meter:other", "-meter:other"]          # (a "-" entry is never read itself)
        assert coord._grid_w({}) == 123.0
        house_r = coord.meter_readings["house"]
        coord.meter_readings["house"] = MeterReading(online=False)
        coord.settings.grid_order = ["meter", "-meter:other"]                # left out by name: never used, nor named as silent
        assert coord._grid_w({}) is None and coord.grid_silent == ["House meter"] and coord.grid_silent_tab == "meters", coord.grid_silent
        coord.meter_readings["other"] = MeterReading(online=False)
        coord.settings.grid_order = ["meter:other", "meter"]                 # named and silent: said by name, in the order
        assert coord._grid_w({}) is None and coord.grid_silent == ["Other meter", "House meter"], coord.grid_silent
        coord.meter_readings["house"] = house_r
    finally:
        coord.settings.grid_order = was_order
        coord.set_meters(mgr.build_meters())
        await coord._read_meters()
    # the registries failing never stops the meters' sensors: renaming, describing and removing are only tidying
    import custom_components.homepower.sensor as S_mod
    real_dr, real_er = S_mod.dr.async_get, er.async_get
    def broken(*a, **k):
        raise RuntimeError("registry not available")
    coord.set_meters(mgr.build_meters())
    await coord._read_meters()                                        # (the house meter read again: its reading went with it above)
    S_mod.dr.async_get = broken
    er.async_get = broken
    try:
        await must("homepower/meter/save", meter={**mgr.meters["house"], "name": "Renamed while broken",
                                                  "channels": [{"key": "ct1", "role": "grid"}, {"key": "ct2", "role": "none"}]})
        r_house = coord.meter_readings["house"]
        assert r_house.online, r_house
        r_house.info = {**r_house.info, "firmware": "9.9.9"}           # a new firmware to describe: the registry fails as it is
        bat = coord.adapters[0]
        bat_name = bat.config.name
        bat.config.name = bat_name + " (renamed)"                      # a battery renamed: its device's name fails to follow
        coord.async_update_listeners()                                # rename, describe and drop all fail quietly
        bat.config.name = bat_name
        coord.set_meters(list(coord.meters) + [({"meter_id": "weird", "name": "W", "kind": "nope", "channels": []}, None)])
        coord.async_update_listeners()                                # a meter the sensors cannot be made for: the rest carry on
    finally:
        S_mod.dr.async_get, er.async_get = real_dr, real_er
    await must("homepower/meter/save", meter={**mgr.meters["house"], "name": "House meter",
                                              "channels": [{"key": "ct1", "role": "grid"}, {"key": "ct2", "role": "solar"}]})
    coord.set_meters(mgr.build_meters())
    coord.async_update_listeners()

    # a damaged meter in storage is left out at start; one in a backup file is skipped, with the reason
    mgr2 = HomePowerManager(hass)
    await mgr2._store.async_save({**(await mgr2._store.async_load() or {}), "meters": [{"meter_id": "bad", "name": ""}, mgr.meters["house"]]})
    await mgr2.async_load()
    assert set(mgr2.meters) == {"house"}, mgr2.meters
    res = await must("homepower/import", data={"homepower_export": 1, "meters": [{"meter_id": "junk", "kind": "toaster", "name": "J"},
                                                                                  {"meter_id": "junk2", "kind": "toaster", "name": "K", "channels": [{"role": "solar"}]},
                                                                                  {"meter_id": "junk3", "kind": "toaster", "name": "L", "channels": "solar"}]})
    assert res["added"]["meters"] == 0 and any("smart meter J" in x for x in res["skipped"]) and any("solar inverter K" in x for x in res["skipped"]) \
        and any("smart meter L" in x for x in res["skipped"]), res
    await mgr._save()

    # backup and restore carry the meters
    exported = await must("homepower/export")
    assert {x["meter_id"] for x in exported["meters"]} == {"house", "shed"}
    ereg.async_get_or_create("sensor", "homepower", "e1_meter:house_grid", config_entry=entry)        # its sensor goes with it
    await must("homepower/meter/delete", meter_id="house")
    assert ereg.async_get_entity_id("sensor", "homepower", "e1_meter:house_grid") is None
    assert not any(k.startswith(("mgrid:house_", "msolar:house_")) for k in coord.meter.totals), "its own energy totals go with it"
    await must("homepower/meter/delete", meter_id="shed")
    await coord.async_refresh()
    assert coord.meters == [] and coord.solar_ext_w == 1500, coord.solar_ext_w          # back to the battery's own copy
    res = await must("homepower/import", data=exported)
    assert res["added"]["meters"] == 2 and set(mgr.meters) == {"house", "shed"}, res
    assert (await call("homepower/meter/delete", meter_id="nope"))[0] == "err"

    # an Anker X1's own meter: offered once the X1 is added, read through the X1's own connection (its copy of the meter's
    # registers, counters in 0.01 kWh), counted from its own kWh counters; one per X1, and only an X1's
    x1 = FakeAnker(); x1.inp.update({a: v for a, v in _meter_regs(ct1=900).items() if a < 10665})
    x1.inp[10656], x1.inp[10657] = 0, 50000                                   # 500.00 kWh bought so far
    x1_srv = await asyncio.start_server(x1.handle, "127.0.0.1", 0)
    await mgr.save_device({"device_id": "x1", "name": "Garage X1", "kind": "anker_x1", "connection": {"host": "127.0.0.1", "port": x1_srv.sockets[0].getsockname()[1]},
                           "control_enabled": False})
    offered = [f for f in (await must("homepower/meter/found"))["found"] if f["kind"] == "anker_x1_meter"]
    assert len(offered) == 1 and offered[0]["connection"] == {"battery": "x1"} and offered[0]["name"] == "Garage X1 meter", offered
    not_x1 = await call("homepower/meter/save", meter={**offered[0], "meter_id": "bad", "connection": {"battery": "sb"}}, new=True)
    assert not_x1[0] == "err" and "Anker X1" in not_x1[2], not_x1
    await must("homepower/meter/save", meter={**offered[0], "meter_id": "x1meter"}, new=True)
    twice = await call("homepower/meter/save", meter={**offered[0], "meter_id": "x1meter2"}, new=True)
    assert twice[0] == "err" and "already here" in twice[2], twice
    assert not [f for f in (await must("homepower/meter/found"))["found"] if f["kind"] == "anker_x1_meter"], "not offered again once read"
    res = await must("homepower/import", data={"homepower_export": 1, "meters": [{**mgr.meters["x1meter"], "meter_id": "x1copy"},
                                                                                 {**mgr.meters["x1meter"], "meter_id": "nox1", "connection": {"battery": "sb"}}]})
    assert res["added"]["meters"] == 0 and len([x for x in res["skipped"] if "already here" in x or "Anker X1" in x]) == 2, res
    assert "x1copy" not in mgr.meters and "nox1" not in mgr.meters
    await coord.async_refresh()
    v = coord.view()["meters"]["x1meter"]
    assert v["online"] and v["grid_w"] == 900 and v["info"]["ct1_import_kwh"] == 500.0 and v["info"]["voltage"][0] == 239.8, v
    probe = await must("homepower/meter/probe", meter=mgr.meters["x1meter"])
    assert probe["online"] and probe["grid_w"] == 900, probe
    x1.inp[10656], x1.inp[10657] = 0, 50125                                   # its own counter rises 1.25 kWh
    await coord.async_refresh()
    from custom_components.homepower.core.meters import meter_energy_keys
    assert abs(coord.meter.get(meter_energy_keys("x1meter")[0] + "_in") - 1.25) < 1e-6, "counted from its own counter"
    x1.inp[10631] = 1                                                          # the X1 has lost its meter
    await coord.async_refresh()
    lost = coord.view()["meters"]["x1meter"]                                   # (its last reading is shown a minute, marked so)
    assert "meter is offline" in lost["error"] and (not lost["online"] or lost["error"].startswith("last reading kept")), lost
    x1.inp[10631] = 0
    # the X1 itself not answering: its own alert says so; one for the meter read through it would be the same outage twice (#536)
    sent = []
    real_notify = coord._notify
    async def note(key, msg, raised):
        sent.append((key, raised, msg))
    coord._notify = note
    coord.alerts.observe("meteroffline:x1meter", True, 0.0, 0.0)
    coord._snap.devices["x1"].link = "offline"
    await coord._check_meter_alerts(10_000.0)
    assert "meteroffline:x1meter" not in coord.alerts.keys() and sent == [("meteroffline:x1meter", False, "")], sent
    await coord._check_meter_alerts(20_000.0)                                 # ...and none raised while it stays so
    assert "meteroffline:x1meter" not in coord.alerts.keys() and len(sent) == 1, sent
    coord._snap.devices["x1"].link = "online"
    coord._notify = real_notify
    # another integration set up at the X1's address: named in why it may not answer (it takes one Modbus client, #536)
    from types import SimpleNamespace as _NS
    from custom_components.homepower.core.sanity import FIXED_IP_HINT
    real_entries = hass.config_entries.async_entries
    x1_ad = next(x for x in coord.adapters if x.config.device_id == "x1")
    hass.config_entries.async_entries = lambda *a, **k: [_NS(domain="anker_x1", title="Anker X1", data={"host": "127.0.0.1", "port": 502}),
                                                         _NS(domain="homepower", title="HomePower", data={"host": "127.0.0.1"}),
                                                         _NS(domain="modbus", title="Old Modbus", data={"host": "127.0.0.1"}, disabled_by="user"),
                                                         _NS(domain="solix", title="Ignored", data={"host": "127.0.0.1"}, source="ignore")]
    h = coord._offline_hint(x1_ad)
    assert h and h.startswith("Anker X1 also reads this battery at 127.0.0.1") and "HomePower also" not in h, h
    assert "Old Modbus" not in h and "Ignored" not in h, h                   # disabled or ignored: not connecting (#538)
    coord._snap.devices["x1"].actual = None
    assert coord.devices_view()["x1"]["offline_hint"] == h, coord.devices_view()["x1"]     # on its card too, while it is not read
    assert h.endswith(FIXED_IP_HINT), h                                       # at an IP address: a fixed one suggested (#536)
    hass.config_entries.async_entries = lambda *a, **k: 1 / 0               # (the hint is never worth a failure)
    assert "also reads" not in coord._offline_hint(x1_ad) and coord._offline_hint(x1_ad).endswith(FIXED_IP_HINT)
    hass.config_entries.async_entries = real_entries
    others = set(mgr.meters) - {"x1meter"}
    from homeassistant.helpers import entity_registry as er
    ereg = er.async_get(hass)
    x1_ents = [ereg.async_get_or_create("sensor", "homepower", f"{entry.entry_id}_meter:x1meter_grid", config_entry=entry).entity_id]
    await must("homepower/device/delete", device_id="x1")                    # the X1 removed: its meter (read through it) goes with it
    await coord.async_refresh()
    assert "x1meter" not in mgr.meters and "x1meter" not in coord.view()["meters"], mgr.meters
    assert not any(k.startswith(("mgrid:x1meter", "msolar:x1meter", "mcount:x1meter:")) for k in coord.meter.totals), "its energy goes too"
    assert not any(ereg.async_get(e) for e in x1_ents), "and its sensors"
    assert set(mgr.meters) == others, "the other meters stay"
    assert mgr._x1_driver("x1") is None and mgr._x1_driver("sb") is None, "no X1 to read a meter through: gone, or not an X1"
    x1_srv.close()
    print("x1 meter : offered, read through the X1, its own kWh counted, one per X1, removed with its X1")

    await coord.async_close()
    await mgr.async_close()
    for s in srvs + [meter_srv]:
        s.close()
    print("OK: smart meters (Anker Smart Meter Gen 2 over Modbus, Shelly sensors): grid, other solar counted once, sensors, order, backup")


asyncio.run(main())
