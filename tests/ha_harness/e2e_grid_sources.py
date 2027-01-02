"""Which battery's grid reading stands for the house, and what happens when two that should both be the house's disagree.
The case reported: an X1 on another building's supply (its own meter reads +2 kW: that building, not the house) and a
battery at the house's grid connection reading about 0. Runs in real Home Assistant against simulated batteries."""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

import asyncio, tempfile, time
from types import SimpleNamespace
import conftest  # noqa: F401
import _harness  # noqa: F401 - Python 3.12+ server shutdown (see _harness.py)
from test_drivers import FakeAnker
from homeassistant.core import HomeAssistant
from homeassistant.config_entries import ConfigEntry
from homeassistant.util import dt as dt_util
from custom_components.homepower.manager import HomePowerManager
from custom_components.homepower.coordinator import HomePowerCoordinator


async def main():
    dt_util.set_default_time_zone(dt_util.get_time_zone("Europe/London"))
    tmp = tempfile.mkdtemp(); hass = HomeAssistant(tmp); hass.config.config_dir = tmp
    x1, sb = FakeAnker(), FakeAnker()
    x1.inp[10631] = 0                     # the X1's own grid meter answers
    x1.put(10012, 2000)                   # ...and reads 2 kW: the other building's supply, not the house
    sb.put(10012, 20)                     # the house's grid connection: about nothing (as the Glow display showed)
    srvs = [await asyncio.start_server(d.handle, "127.0.0.1", 0) for d in (x1, sb)]
    xport, sport = (s.sockets[0].getsockname()[1] for s in srvs)
    entry = ConfigEntry(data={}, disabled_by=None, discovery_keys={}, domain="homepower", entry_id="e1", minor_version=1, options={},
                        pref_disable_new_entities=False, pref_disable_polling=False, source="user", subentries_data=[],
                        title="HomePower", unique_id="homepower", version=1)
    mgr = HomePowerManager(hass); await mgr.async_load()
    coord = HomePowerCoordinator(hass, entry, mgr, *mgr.build()); mgr.coordinator = coord
    _harness.attach(hass, entry, mgr)
    hass.config_entries = SimpleNamespace(async_get_known_entry=lambda i: entry, async_entries=lambda d=None: [entry],
                                          async_get_entry=lambda i: entry, async_update_entry=lambda e, options=None, **kw: True)
    notes = []

    async def note(key, msg, raised):
        notes.append((key, raised, msg))
    coord._notify = note

    # the X1 first in the list, as an X1 usually is at the grid connection; the Solarbank said by the user to measure the house
    await mgr.save_device({"device_id": "x1", "name": "Garden X1", "kind": "anker_x1", "connection": {"host": "127.0.0.1", "port": xport}})
    await mgr.save_device({"device_id": "sb", "name": "House Solarbank", "kind": "anker_e5000_pro", "grid_meter": "yes",
                           "connection": {"host": "127.0.0.1", "port": sport}})
    await coord.async_refresh()
    print("grid     :", coord.last_grid, "from", coord.grid_source)
    assert coord.grid_source.startswith("House Solarbank") and coord.last_grid == 20, "the battery you said measures the house comes first"

    # both claim the house and clearly disagree: after 10 minutes, one alert naming both and the one in use
    t = time.monotonic()
    await coord._check_grid_sources(t)
    await coord._check_grid_sources(t + 601)
    raised = [n for n in notes if n[0].startswith("griddisagree:") and n[1]]
    assert len(raised) == 1 and "Garden X1 (+2000 W)" in raised[0][2] and "House Solarbank (+20 W)" in raised[0][2] \
        and "HomePower is using House Solarbank" in raised[0][2], notes
    print("alert    :", raised[0][2][:120], "...")
    # Diagnostics: an hour of the house's grid readings side by side, one sample every 30 s, judged against each other
    tc = time.monotonic() + 90000
    for i in range(6):
        await coord._check_grid_sources(tc + 30 * i)
    gc = coord.view()["grid_compare"]
    names = {x["name"] for x in gc["sources"]}
    assert {"Garden X1", "House Solarbank"} <= names and gc["reference"], gc
    assert any(not x["ok"] for x in gc["sources"]), gc
    print("compare  :", gc["reference_name"], [(x["name"], x["agree_pct"]) for x in gc["sources"]])

    # readings a little apart (taken seconds apart) are not a disagreement; the alert clears when they agree
    x1.put(10012, 150)
    await coord.async_refresh()
    await coord._check_grid_sources(t + 700)
    assert notes[-1][0] == raised[0][0] and notes[-1][1] is False, notes[-1]

    # the same power, one turned round (+1200 W against -1200 W): one of them reads the wrong way round, said so
    sb.put(10012, 1200); x1.put(10012, -1200)
    await coord.async_refresh()
    await coord._check_grid_sources(t + 800); await coord._check_grid_sources(t + 1401)
    mir = [n for n in notes if n[0].startswith("griddisagree:") and n[1]][-1]
    assert "mirror images" in mir[2] and "Reverse" in mir[2] and coord.view()["grid_mirror"] == [mir[0]], (mir, coord.grid_mirror)
    sb.put(10012, 20); x1.put(10012, 150)
    await coord.async_refresh()
    await coord._check_grid_sources(t + 1500)
    assert coord.grid_mirror == set() and notes[-1][1] is False, notes[-1]
    print("mirror   : two readings that are each other turned round are called reversed, not elsewhere")

    # three readings of the house's grid, one of them off: that one is named on its own (not one alert per pair)
    third = FakeAnker(); third.put(10012, 40)
    tsrv = await asyncio.start_server(third.handle, "127.0.0.1", 0); srvs.append(tsrv)
    await mgr.save_device({"device_id": "th", "name": "Hall Solarbank", "kind": "anker_e5000_pro", "grid_meter": "yes",
                           "connection": {"host": "127.0.0.1", "port": tsrv.sockets[0].getsockname()[1]}})
    x1.put(10012, 2000)
    await coord.async_refresh()
    seen = len(notes)
    t2 = time.monotonic() + 1000
    await coord._check_grid_sources(t2)
    await coord._check_grid_sources(t2 + 601)
    new = [n for n in notes[seen:] if n[1]]
    assert [n[0] for n in new] == ["griddisagree:bat.x1"], notes[seen:]
    assert "Garden X1 (+2000 W) has disagreed" in new[0][2] and "House Solarbank (+20 W)" in new[0][2] and "Hall Solarbank (+40 W)" in new[0][2], new[0][2]
    assert "griddisagree:bat.x1" not in coord.grid_mirror
    # the odd one out reading the others' power turned round: it is named as reading the wrong way round
    x1.put(10012, -2000); third.put(10012, 2000); sb.put(10012, 2010)
    await coord.async_refresh()
    await coord._check_grid_sources(t2 + 1)
    await coord._check_grid_sources(t2 + 602)
    assert "griddisagree:bat.x1" in coord.grid_mirror, coord.grid_mirror
    x1.put(10012, 2000); third.put(10012, 40); sb.put(10012, 20)
    await coord.async_refresh()
    await coord._check_grid_sources(t2 + 603)
    assert "griddisagree:bat.x1" not in coord.grid_mirror
    # a battery whose reads are failing (shown with its last reading for a while) is no reading to compare
    tsrv.close()
    for a in coord.adapters:
        if a.config.device_id == "th":
            await a.driver.client.close()
    await coord.async_refresh()
    assert coord.link("th") in ("stale", "offline") and coord.shown_actual("th") is not None   # still shown...
    await coord._check_grid_sources(t2 + 700)
    since = notes[seen:]
    assert ("griddisagree:bat.x1", False) not in [n[:2] for n in since], since   # ...but not compared: a missed read ends nothing (#733)
    await coord._check_grid_sources(t2 + 1204)                                   # still not reading 10 minutes on: that alert goes, saying why
    since = notes[seen:]
    assert [n[2] for n in since if n[0] == "griddisagree:bat.x1" and not n[1]] == [
        "The house's grid readings can no longer be compared: not all of them give a reading."], since
    assert not any("th" in n[0] and n[1] for n in notes[seen + 1:]), since         # and nothing is raised about the stale one
    await mgr.delete_device("th")
    await coord.async_refresh()
    await coord._check_grid_sources(t2 + 1210)

    # readings worked out from kWh counters are averages over minutes: never compared with a reading of the moment
    from custom_components.homepower.meter_sources import EntityMeterSource
    from custom_components.homepower.core.meters import meter_from_dict
    hass.states.async_set("sensor.grid_kwh", "1000.000", {"unit_of_measurement": "kWh"})
    cm = meter_from_dict({"meter_id": "cnt", "name": "Counter meter", "kind": "entities",
                          "channels": [{"entity": "sensor.grid_kwh", "role": "grid"}]})
    src = EntityMeterSource(hass, cm)
    await src.read()
    src.reader._c["cnt:sensor.grid_kwh"]["t"] -= 30                          # 30 s later the counter has moved 30 Wh: 3.6 kW
    hass.states.async_set("sensor.grid_kwh", "1000.030", {"unit_of_measurement": "kWh"})
    coord.set_meters([(cm, src)])
    await coord._read_meters()
    r = coord.meter_readings["cnt"]
    assert r.online and r.grid_w is not None and r.grid_w > 3000 and r.info.get("averaged"), r
    seen = len(notes)
    t3 = time.monotonic() + 3000
    await coord._check_grid_sources(t3)
    await coord._check_grid_sources(t3 + 601)
    assert not any("meter.cnt" in n[0] and n[1] for n in notes[seen:]), notes[seen:]
    coord.set_meters([])
    # the same for your own grid sensor when it is a kWh counter
    coord.grid_source, coord.grid_source_key, coord.grid_age_s, real_last = "sensor.grid_kwh", "sensor", 0.0, coord.last_grid
    coord.last_grid = 3600.0
    assert coord._grid_is_counter()
    await coord._check_grid_sources(t3 + 700)
    await coord._check_grid_sources(t3 + 1400)
    assert not any("inuse" in n[0] and n[1] for n in notes[seen:]), notes[seen:]
    hass.states.async_set("sensor.grid_w", "3600", {"unit_of_measurement": "W"})       # a power sensor, by contrast, is compared
    coord.grid_source = "sensor.grid_w"
    assert not coord._grid_is_counter()
    coord.last_grid = real_last
    await coord.async_refresh()

    # an X1 whose own grid meter is not answering is no whole-house meter (unless you said it is)
    x1.put(10012, 2000)
    x1.inp[10631] = 1
    await mgr.save_device({**mgr.devices["sb"], "grid_meter": "auto"})       # nothing said for either now
    coord._snap.devices  # (rebuilt)
    for a in coord.adapters:
        drv = getattr(a, "driver", None)
        if drv is not None:
            drv._slow_at = 0.0                                                # read the extras now, not in a minute
    await coord.async_refresh()
    act = coord.shown_actual("x1")
    assert act is not None and act.grid_metered is False, act
    assert not coord.grid_source.startswith("Garden X1"), coord.grid_source
    x1.inp[10631] = 0
    for a in coord.adapters:
        if getattr(a, "driver", None) is not None:
            a.driver._slow_at = 0.0
    await coord.async_refresh()
    assert coord.shown_actual("x1").grid_metered is True and coord.grid_source.startswith("Garden X1"), coord.grid_source

    # the house's use: with a grid reading, what flows into the house (the grid, every battery, solar) - never one battery's
    # own "load" figure (the X1 here reports the other building's 5 kW; the Solarbank what it gives its own output, 600 W)
    await mgr.save_device({**mgr.devices["x1"], "grid_meter": "no"})              # as you would set it: the X1 is elsewhere
    await mgr.save_device({**mgr.devices["sb"], "grid_meter": "yes"})
    x1.put(10010, 5000)
    sb.put(10010, 600)
    await coord.async_refresh()
    acts = coord.shown_actuals()
    expect = max(0.0, coord.last_grid - sum(a.power_w or 0.0 for a in acts.values() if a.online) + (coord._solar_total(acts) or 0.0))
    assert coord.view()["house_w"] == round(expect) and coord.view()["house_w"] not in (600, 5000), (coord.view()["house_w"], expect)
    assert coord._combined(acts)["load_w"] == round(expect)                         # the "batteries could run the house" figure too
    # with no grid reading at all: what the battery that measures the house reports (not the X1's 5 kW)
    assert coord._house_load(acts, None, 0.0) == 600.0
    sb.put(10010, -1)                                                                # no load from it either: the largest any reports
    await coord.async_refresh()
    acts = coord.shown_actuals()
    assert coord._house_load(acts, None, 0.0) == 5000.0
    from dataclasses import replace
    idle = {did: replace(x, load_w=0.0) for did, x in acts.items()}                  # a plug-in battery giving nothing: no house at 0 W (#1029)
    assert coord._house_load(idle, None, 0.0) is None
    print("house    :", coord.view()["house_w"], "W (the X1's other building at 5 kW is not the house)")

    # a load that goes on and off: the meter read while the battery still gave for it, the battery when it no longer did (#1353)
    import custom_components.homepower.coord_inputs as inputs
    coord.__dict__.pop("_house_sums", None)
    real_time, clock = inputs._time, [1000.0]
    inputs._time = SimpleNamespace(monotonic=lambda: clock[0])

    def house(grid: float, gives: float, after: float = 10.0) -> float | None:
        clock[0] += after
        return coord._house_load({"x1": Actual(online=True, power_w=-gives)}, grid, 0.0)

    from custom_components.homepower.core.models import Actual
    assert house(-50, 0) == 0.0                                                      # nothing before it to go by
    assert house(0, 2200, 70) == 2200 and house(30, 270) == 300                      # a sum above zero is shown as it is
    assert house(-1800, 600) == (2200 + 300 - 1200) / 3, "the last minute's average, not 0"
    assert all(house(-1800, 600, 1.0) == (2200 + 300 - 1200) / 3 for _ in range(4)), "asked for again: counted once"
    assert house(-1800, 600, 1.5) == 300 and len(coord._house_sums) == 4, "and no less than the lowest use in it; the next one after 5 s, however often it is asked"
    assert [house(-1800, 600) for _ in range(7)][-1] == 0.0, "below zero all the time is not two moments"
    assert coord._house_load({"x1": Actual(online=True, power_w=-600)}, -1800, 0.0, counted=True) == -1200, "for the energy: as it is (#1354)"
    asked, real_load = [], coord._house_load
    coord._house_load = lambda *a, **k: asked.append(k.get("counted")) or (-500.0 if k.get("counted") else real_load(*a, **k))
    inputs._time = real_time
    await coord.async_refresh()
    was = coord.meter.get("load_in")
    await coord.async_refresh()
    assert True in asked and coord.meter.get("load_in") == was and coord.meter._owed["load"] < 0
    coord._house_load = real_load
    coord.__dict__.pop("_house_sums", None)

    # a battery's order that its own reading is from before reaches the grid correction and the engine (#1352)
    from custom_components.homepower import coordinator as co
    from custom_components.homepower.core.models import Desired, Mode
    st, seen = coord._snap.devices["sb"], {}
    was = (st.last_apply, st.last_applied, coord._power_ages, coord._grid_lag.now_w, co.compute)
    st.last_apply, st.last_applied = time.monotonic() - 5, Desired(Mode.DISCHARGE, 750)
    coord._power_ages = lambda *_a: {"sb": 20.0}
    co.compute = lambda w: seen.setdefault("world", w) and was[4](w)
    coord._grid_lag.now_w = lambda *a, told=None, **k: (seen.update(told=told) if told else None, was[3](*a, **k))[1]
    order = st.last_apply
    await coord.async_refresh()
    assert seen["told"]["sb"] == order and {d.config.device_id: d.told_w for d in seen["world"].devices}["sb"] == 750, seen
    # and which of them are on their own control: those told nothing, or given back (#1401)
    note, ids = coord._grid_lag.note, set(coord._snap.devices)
    coord._grid_lag.note = lambda *a, own=(): (seen.update(own=set(own)), note(*a, own))[1]
    for how in (Mode.DISCHARGE, Mode.HOLD, Mode.AUTO, None):
        coord._commanded = lambda did, how=how: how if did == "sb" else None
        await coord.async_refresh()
        assert seen["own"] == (ids if how in (Mode.AUTO, None) else ids - {"sb"}) and len(ids) > 1, (how, seen["own"])
    del coord._commanded, coord._grid_lag.note
    st.last_apply, st.last_applied, coord._power_ages, coord._grid_lag.now_w, co.compute = was

    # the Hildebrand Glow cloud sensor (found by itself in the entity registry): the "glow" source while there is no live feed
    from homeassistant.helpers import entity_registry as er
    from homeassistant.helpers import device_registry as dr
    from custom_components.homepower.coord_base import GLOW_DOMAIN
    if not hasattr(hass.config_entries, "async_wait_initialized"):      # (the newest releases wait on it before loading)
        hass.config_entries.async_wait_initialized = lambda: asyncio.sleep(0)
    for reg in (dr, er):                      # as e2e_devices.py: newer releases set a registry up before it loads
        if hasattr(reg, "async_setup"):
            reg.async_setup(hass)
        if hasattr(reg, "DATA_REGISTRY") and reg.DATA_REGISTRY in hass.data:
            await reg.async_get(hass).async_load()
        else:
            await reg.async_load(hass)
    ent = er.async_get(hass).async_get_or_create("sensor", GLOW_DOMAIN, "abc123-power", suggested_object_id="glow_power")
    hass.states.async_set(ent.entity_id, "750", {"unit_of_measurement": "W", "device_class": "power"})
    kept = {k: coord.config_entry.options.get(k) for k in ("grid_entity", "grid_export_entity")}
    # ("positive when exporting" left ticked from a sensor since removed: said of that sensor, not of the Glow's)
    coord.apply_settings({**coord.config_entry.options, "grid_entity": "", "grid_export_entity": "", "grid_order": "glow,battery,sensor,meter,cloud",
                          "grid_invert": True})
    coord._glow_at = -1e9
    await coord.async_refresh()
    assert coord.grid_source_key == "glow" and coord.last_grid == 750 and coord.grid_source == ent.entity_id, (coord.grid_source, coord.last_grid)
    assert "inuse" not in coord._grid_flipped()
    er.async_get(hass).async_remove(ent.entity_id); hass.states.async_remove(ent.entity_id); coord._glow_at = -1e9
    coord.apply_settings({**coord.config_entry.options, **{k: v or "" for k, v in kept.items()}, "grid_invert": False})
    print("glow     : the cloud sensor, found by itself, used while there is no live feed (never turned round)")

    # a Glow display's live MQTT feed: the grid reading while it is up to date, the next source once it goes quiet
    import json as _json
    await coord.glow_local.async_start(hass)                     # no MQTT integration here: nothing, and no error
    coord.apply_settings({"grid_order": "glow,battery,sensor,meter,cloud"})
    coord.glow_local.on_message("glow/AABB/SENSOR/electricitymeter",
                                _json.dumps({"electricitymeter": {"power": {"value": -0.42, "units": "kW"}}}))
    await coord.async_refresh()
    assert coord.last_grid == -420 and coord.grid_source == "Glow display (local MQTT)" and coord.grid_source_key == "glow", (coord.last_grid, coord.grid_source)
    assert coord.grid_age_s is not None and coord.grid_age_s < 5 and not coord._grid_is_counter()   # live, and compared with the others
    # the Glow in use is compared as the Glow (the reference), not as "the reading in use", and not twice
    tg0 = time.monotonic() + 200000                              # (after the samples taken further down this script)
    for i in range(4):
        await coord._check_grid_sources(tg0 + 30 * i)
    gc = coord.grid_compare()
    assert gc["reference"] == "glow" and "inuse" not in {x["key"] for x in gc["sources"]}, gc
    coord.glow_local.at -= 120                                   # two minutes without a message
    await coord.async_refresh()
    await coord._check_grid_sources(tg0 + 800)                    # (its disagreement ends once it has been quiet for 10 minutes)
    assert "Glow display" not in coord.grid_source, coord.grid_source
    coord.apply_settings({"grid_order": "sensor,meter,battery,glow,cloud"})
    await coord.async_refresh()
    # the live Glow reading is compared even when another source is in use: here a battery's, which disagrees with it
    coord.apply_settings({"grid_order": "battery,sensor,meter,glow,cloud"})
    coord.glow_local.on_message("glow/AABB/SENSOR/electricitymeter",
                                _json.dumps({"electricitymeter": {"power": {"value": 1.5, "units": "kW"}}}))
    await coord.async_refresh()
    assert coord.grid_source_key.startswith("bat."), coord.grid_source_key
    tg = time.monotonic() + 300000                              # (later than the times above)
    seen = len(notes)
    await coord._check_grid_sources(tg); await coord._check_grid_sources(tg + 601)
    hit = [n for n in notes[seen:] if n[0].startswith("griddisagree:") and n[1] and "glow" in n[0]]
    assert hit and "Glow display (+1500 W)" in hit[0][2], notes[seen:]
    coord.glow_local.at -= 120                                   # the Glow goes quiet: nothing left to disagree with
    await coord._check_grid_sources(tg + 700)
    assert (hit[0][0], False) not in [n[:2] for n in notes[seen:]], notes[seen:]     # (not at once: a feed that missed a moment, #733)
    await coord._check_grid_sources(tg + 1202)
    assert (hit[0][0], False) in [n[:2] for n in notes[seen:]], notes[seen:]
    coord.apply_settings({"grid_order": "sensor,meter,battery,glow,cloud"})
    await coord.async_refresh()

    # ...and with Home Assistant's MQTT integration: HomePower subscribes to the display's topic, and a message reaches it
    from homeassistant.components import mqtt as _mqtt
    from types import SimpleNamespace as _NS
    got = {}
    async def fake_subscribe(h, topic, cb, qos=0):
        got["topic"], got["cb"] = topic, cb
        return lambda: got.__setitem__("unsubscribed", True)
    real_sub = _mqtt.async_subscribe
    _mqtt.async_subscribe = fake_subscribe
    hass.config.components.add("mqtt")
    try:
        from custom_components.homepower.glow_local import GlowLocal
        gl = GlowLocal()
        await gl.async_start(hass)
        assert got["topic"] == "+/+/SENSOR/+", got        # (the gas meter's too: the IHD tab's Glow account)
        got["cb"](_NS(topic="glow/CCDD/SENSOR/electricitymeter", payload=_json.dumps({"electricitymeter": {"power": {"value": 1.25, "units": "kW"}}})))
        assert gl.reading()[0] == 1250 and gl.device == "CCDD"
        gl.stop()
        assert got.get("unsubscribed")
        # a broker set up after HomePower: the next cycle starts listening (at most one try a minute); never after stop
        got.clear()
        late = GlowLocal()
        hass.config.components.remove("mqtt")
        await late.async_ensure(hass)
        assert "topic" not in got
        hass.config.components.add("mqtt")
        await late.async_ensure(hass)
        assert got["topic"] == "+/+/SENSOR/+"
        got.clear(); await late.async_ensure(hass)
        assert "topic" not in got, "already listening"
        late.stop(); got.clear(); late._tried_at = None
        await late.async_ensure(hass)
        assert "topic" not in got, "stopped (unloaded): not again"
        # unloaded while the subscription is being made: it is let go as soon as it is made
        racing = GlowLocal()
        async def slow_subscribe(h, topic, cb, qos=0):
            racing.stop()                                          # (the unload, while this await is pending)
            return lambda: got.__setitem__("unsubscribed", True)
        _mqtt.async_subscribe = slow_subscribe
        got.clear()
        await racing.async_start(hass)
        assert got.get("unsubscribed") and racing._unsub is None, "a subscription made after the unload is let go"
        got.clear(); await racing.async_start(hass)
        assert not got, "and none is made once stopped"
    finally:
        _mqtt.async_subscribe = real_sub
        hass.config.components.remove("mqtt")
    print("glow     : live MQTT feed used while up to date, the next source after; subscribes through Home Assistant's MQTT")

    # a smart meter whose grid clamp faces the other way: at night, nothing discharging and no solar, it says the house exports
    from custom_components.homepower.core.meters import meter_from_dict
    from custom_components.homepower.meter_sources import EntityMeterSource
    hass.states.async_set("sensor.backwards_grid", "-650", {"unit_of_measurement": "W"})
    bm = meter_from_dict({"meter_id": "back", "name": "Back meter", "kind": "entities", "channels": [{"entity": "sensor.backwards_grid", "role": "grid"}]})
    coord.set_meters([(bm, EntityMeterSource(hass, bm))])
    await coord._read_meters()
    sb.put(10008, 0); x1.put(10008, 0)                            # no battery discharging
    await coord.async_refresh()
    seen = len(notes)
    hass.states.async_set("sun.sun", "above_horizon")
    t5 = time.monotonic() + 400000
    await coord._check_meters_reversed(t5); await coord._check_meters_reversed(t5 + 1801)
    assert not any(n[0] == "meterreversed:back" for n in notes[seen:]), "by day it could be solar the meter does not know of"
    hass.states.async_set("sun.sun", "below_horizon")
    await coord._check_meters_reversed(t5 + 1802); await coord._check_meters_reversed(t5 + 1802 + 1801)
    hit = [n for n in notes[seen:] if n[0] == "meterreversed:back" and n[1]]
    assert hit and "tick Reverse" in hit[0][2] and "650 W" in hit[0][2], notes[seen:]
    # the meter removed while its alert is up: the alert goes with it
    coord.set_meters([])
    await coord._check_meters_reversed(t5 + 1802 + 1900)
    assert ("meterreversed:back", False) in [n[:2] for n in notes[seen:]], notes[seen:]
    coord.set_meters([(bm, EntityMeterSource(hass, bm))])
    await coord._read_meters()
    await coord._check_meters_reversed(t5 + 1802 + 2000); await coord._check_meters_reversed(t5 + 1802 + 3900)
    hass.states.async_set("sensor.backwards_grid", "650", {"unit_of_measurement": "W"})     # Reverse ticked (or the clamp turned)
    await coord._read_meters()
    await coord._check_meters_reversed(t5 + 6000)
    assert notes[-1][:2] == ("meterreversed:back", False), notes[-1]
    # exporting for real, from something HomePower does not know of: another reading of the house's grid says so too
    hass.states.async_set("sensor.backwards_grid", "-650", {"unit_of_measurement": "W"})
    await coord._read_meters()
    seen = len(notes)
    coord.grid_found = {"meter.back": ("smart meter Back meter", -650.0), "glow": ("Glow display", -640.0)}
    await coord._check_meters_reversed(t5 + 7000); await coord._check_meters_reversed(t5 + 9000)
    assert not any(n[0] == "meterreversed:back" for n in notes[seen:]), "another reading agrees: the house is exporting"
    # an X1's meter: the X1's own grid figure is that same meter, so it agreeing is no second opinion: still flagged
    on_x1 = {**bm, "connection": {"battery": "x1"}}
    coord.set_meters([(on_x1, EntityMeterSource(hass, on_x1))])
    await coord._read_meters()
    coord.grid_found = {"meter.back": ("smart meter Back meter", -650.0), "bat.x1": ("X1", -650.0)}
    await coord._check_meters_reversed(t5 + 9010); await coord._check_meters_reversed(t5 + 9010 + 1801)
    assert "meterreversed:back" in coord.alerts.active(), "the X1 it is read through does not count as agreeing"
    coord.alerts.forget("meterreversed:back")
    coord.set_meters([(bm, EntityMeterSource(hass, bm))])
    await coord._read_meters()
    seen = len(notes)
    # a battery HomePower cannot read could be the one discharging: nothing is called reversed meanwhile
    import dataclasses
    coord.grid_found = {}
    st0 = next(iter(coord._snap.devices.values()))
    real = st0.actual
    for gone in (dataclasses.replace(real, online=False), dataclasses.replace(real, power_w=None), None):
        st0.actual = gone
        await coord._check_meters_reversed(t5 + 9100); await coord._check_meters_reversed(t5 + 11000)
        assert not any(n[0] == "meterreversed:back" for n in notes[seen:]), ("a battery unread", gone)
    st0.actual = real
    await coord._check_meters_reversed(t5 + 11100); await coord._check_meters_reversed(t5 + 13000)
    assert any(n[0] == "meterreversed:back" and n[1] for n in notes[seen:]), "every battery read again, nothing agrees: flagged"
    # once raised it stands while no verdict can be made: sunrise, a battery unread for a moment (no "resolved", no new
    # notification each night); a change to the meter's settings (Reverse ticked) clears it at once, by day too
    seen = len(notes)
    hass.states.async_set("sun.sun", "above_horizon")
    await coord._check_meters_reversed(t5 + 13100)
    st0.actual = None
    hass.states.async_set("sun.sun", "below_horizon")
    await coord._check_meters_reversed(t5 + 13200)
    st0.actual = real
    await coord._check_meters_reversed(t5 + 13300)
    assert "meterreversed:back" in coord.alerts.active() and not [n for n in notes[seen:] if n[0] == "meterreversed:back"], notes[seen:]
    hass.states.async_set("sun.sun", "above_horizon")
    fixed = meter_from_dict({**bm, "channels": [{"entity": "sensor.backwards_grid", "role": "grid", "invert": True}]})
    coord.set_meters([(fixed, EntityMeterSource(hass, fixed))])
    await coord._read_meters()
    await coord._check_meters_reversed(t5 + 13400)
    assert "meterreversed:back" not in coord.alerts.active() and ("meterreversed:back", False) in [n[:2] for n in notes[seen:]], notes[seen:]
    hass.states.async_set("sun.sun", "below_horizon")
    coord.set_meters([])
    await coord._check_meters_reversed(t5 + 6100)
    print("reversed : a meter that says the house exports at night with nothing making power is flagged")

    # the X1 limit mirror (an option): the house's import/export limits go into an X1 that measures the house, and come back
    # off one you say does not (on another building's supply its limits are that building's, not the house's)
    x1.hold[10077], x1.hold[10078], x1.hold[10079] = 0, 0, 0           # import limit off, as the installer left it
    await mgr.save_device({**mgr.devices["x1"], "control_enabled": True, "grid_meter": "auto"})
    coord.apply_settings({"x1_grid_limits": True, "import_limit_w": 3000})
    await coord.async_refresh()
    coord._last_limit_sync = -1e9
    await coord._sync_x1_limits(time.monotonic(), coord.adapters)
    assert (x1.hold[10077], x1.hold[10078] << 16 | x1.hold[10079]) == (2, 3000), (x1.hold[10077], x1.hold[10079])
    await mgr.save_device({**mgr.devices["x1"], "grid_meter": "no"})
    await coord.async_refresh()
    coord._last_limit_sync = -1e9
    await coord._sync_x1_limits(time.monotonic(), coord.adapters)
    assert x1.hold[10077] == 0, "taken back off: the import limit is disabled again, as the installer left it"
    assert not any(k.startswith("x1lim:x1:") for k in coord._event_state), "and HomePower no longer counts it as its own"
    writes = len(x1.writes)
    coord._last_limit_sync = -1e9
    await coord._sync_x1_limits(time.monotonic(), coord.adapters)
    assert len(x1.writes) == writes, "and nothing more is written to it"
    print("x1 limits: mirrored while it measures the house, taken back off once it does not")

    await coord.async_close(); await mgr.async_close()
    for s in srvs:
        s.close()
    print("OK: the battery you name comes first; disagreeing whole-house readings raise an alert; an X1 without its meter is not one")


asyncio.run(main())
