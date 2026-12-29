"""The IHD tab's HomeWizard Wi-Fi P1 meters in real Home Assistant, against fake meters (their local API answers, as
api-documentation.homewizard.com shows them): adding one over its Local API (v1) and pairing one with its button (v2), the
sensors and their units, the grid reading, a meter that stops answering, a token refused later, diagnostics without its
serial or address, removing it, and the settings kept over a restart."""
import _home  # noqa: F401 - sets up the paths first
import asyncio, json, logging, time
from datetime import timedelta
from types import SimpleNamespace
from homeassistant.config_entries import ConfigEntries
from homeassistant.helpers import device_registry as dr, entity_registry as er, frame
from homeassistant.helpers.entity_platform import EntityPlatform
from custom_components.homepower import diagnostics, ihd_homewizard, manager_ihd, sensor, sensor_homewizard, websocket_api as H
from custom_components.homepower.core import homewizard as hw
from custom_components.homepower.drivers import homewizard_api as A

V1 = {"wifi_strength": 90, "smr_version": 50, "meter_model": "ISKRA 2M550T-101", "active_tariff": 2,
      "total_power_import_kwh": 13779.338, "total_power_import_t1_kwh": 10830.511, "total_power_import_t2_kwh": 2948.827,
      "total_power_export_kwh": 1234.567, "active_power_w": -678, "active_power_l1_w": -676, "active_power_l2_w": 133,
      "active_power_l3_w": 18, "active_voltage_l1_v": 235.4, "active_current_l1_a": -4.0,
      "external": [{"unique_id": "FF", "type": "gas_meter", "timestamp": 210606140010, "value": 2569.646, "unit": "m3"}]}
V2 = {"energy_import_kwh": 500.25, "energy_export_kwh": 0, "power_w": 321, "tariff": 1}
TOKEN = "AB" * 16


def info(serial, ptype="HWE-P1", name="P1 Meter"):
    return {"product_type": ptype, "product_name": name, "serial": serial, "firmware_version": "6.00", "api_version": "v1"}


# host -> what the meter there answers: its info, its reading (or an error to raise), and its answers to pairing
METERS = {
    "p1a": {"info": info("3C39E7AABBCC"), "data": V1},
    "p1a-moved": {"info": info("3C39E7AABBCC"), "data": V1},
    "p1c": {"info": info("5C2FAFDDEEFF"), "data": V1},
    "p1-off": {"info": info("3C39E7000000"), "data": A.HwDisabledError("the meter's Local API is off: switch it on")},
    "socket": {"info": info("3C39E7111111", "HWE-SKT", "Energy Socket"), "data": {"active_power_w": 5}},
    "p1b": {"info": info("5C2FAF001122"), "data": V2, "pair": [A.HwPairWaiting("press"), A.HwPairWaiting("press"), TOKEN]},
    "old-fw": {"info": info("3C39E7333333"), "data": V1, "pair": [hw.HwError("the meter answered 404")]},
    "never": {"info": info("3C39E7444444"), "data": V1, "pair": [A.HwPairWaiting("press")] * 1000},
}
ASKED = []


def answer(a):
    if isinstance(a, Exception):
        raise a
    return a


async def f_info(self):
    if self.host not in METERS:
        raise hw.HwError(f"could not reach {self.host}")
    return METERS[self.host]["info"]


async def f_measurement(self):
    ASKED.append((self.host, self.token))
    return answer(METERS[self.host]["data"])


async def f_pair(self):
    assert self.tls is not None                     # pairing is over HTTPS with HomeWizard's CA
    return answer(METERS[self.host]["pair"].pop(0))


A.HomeWizardClient.info, A.HomeWizardClient.measurement, A.HomeWizardClient.pair = f_info, f_measurement, f_pair


async def main():
    from homeassistant.helpers import aiohttp_client
    aiohttp_client.async_get_clientsession = lambda hass: SimpleNamespace()     # (never used: the fake meters answer)
    h = await _home.Home().start(batteries=())
    hass, entry, mgr, coord = h.hass, h.entry, h.mgr, h.coord
    if hasattr(frame, "async_setup"):
        frame.async_setup(hass)
    hass.config_entries = ConfigEntries(hass, {})
    await hass.config_entries.async_initialize()
    hass.config_entries._entries[entry.entry_id] = entry
    for registry in (dr, er):
        if hasattr(registry, "async_setup"):
            registry.async_setup(hass)
        if hasattr(registry, "DATA_REGISTRY") and registry.DATA_REGISTRY in hass.data:
            await registry.async_get(hass).async_load()
        else:
            await registry.async_load(hass)
    reg = er.async_get(hass)
    entry.runtime_data.coordinator = coord
    hass.data.setdefault("websocket_api", {})
    H.async_register(hass)
    cmds, out = hass.data["websocket_api"], {}

    class Conn:
        user = SimpleNamespace(is_admin=True)
        def send_result(self, i, result=None): out["r"] = ("ok", json.loads(json.dumps(result, default=str)))
        def send_error(self, i, code, msg): out["r"] = ("err", code, msg)
        def async_handle_exception(self, msg, err): out["r"] = ("exc", repr(err))
    conn = Conn()

    async def call(type_, **kw):
        handler, schema = cmds[type_]
        out.pop("r", None)
        msg = {"id": 1, "type": type_, **kw}
        handler(hass, conn, msg if schema is False else schema(msg))
        for _ in range(500):
            if "r" in out:
                break
            await asyncio.sleep(0.02)
        return out.get("r")

    async def settle():
        for _ in range(500):                                 # (the meters are read in a background task)
            if mgr.homewizard is None or not mgr.homewizard._busy:
                break
            await asyncio.sleep(0.01)
        await hass.async_block_till_done()
        coord.async_update_listeners()
        await hass.async_block_till_done()

    # ---- nothing yet; refused: no address, the Local API off, a device that is not a P1 meter, nothing there
    assert (await call("homepower/ihd"))[1]["homewizard"] == []
    assert "IP address" in (await call("homepower/ihd/homewizard/save", host="p1a/status"))[2]
    assert "Local API is off" in (await call("homepower/ihd/homewizard/save", host="p1-off"))[2]
    assert "Energy Socket: only the Wi-Fi P1 meter" in (await call("homepower/ihd/homewizard/save", host="socket"))[2]
    assert "could not reach nowhere" in (await call("homepower/ihd/homewizard/save", host="nowhere"))[2]
    assert mgr.homewizard is None and "homewizard" not in mgr.ihd_conf
    print("refused  : a URL, the Local API off, an Energy Socket, nothing there")

    # ---- added over its Local API (v1): read at once, then every few seconds
    r = await call("homepower/ihd/homewizard/save", host="http://p1a/", name="  ")
    assert r[0] == "ok", r
    assert mgr.ihd_conf["homewizard"] == [{"serial": "3c39e7aabbcc", "host": "p1a", "name": "P1 Meter", "token": "",
                                           "product_name": "P1 Meter", "firmware": "6.00"}], mgr.ihd_conf
    await settle()
    m = mgr.homewizard.meter("3c39e7aabbcc")
    assert m.reading.power_w == -678 and m.fresh() and ("p1a", None) in ASKED
    v = (await call("homepower/ihd"))[1]["homewizard"][0]
    assert v["api"] == "v1" and v["online"] and v["reading"]["import_kwh"] == 13779.338 and v["reading"]["gas_m3"] == 2569.646, v
    print("v1       : added; -678 W (exporting), 13779.338 kWh in, gas 2569.646 m3")

    # ---- its sensors: made once it has answered, for the figures it gives
    p = EntityPlatform(hass=hass, logger=logging.getLogger("t"), domain="sensor", platform_name="homepower", platform=None,
                       scan_interval=timedelta(seconds=30), entity_namespace=None)
    p.config_entry = entry
    _home.load_entity_names(p, "sensor")
    await sensor.async_setup_entry(hass, entry, lambda ents: hass.async_create_task(p.async_add_entities(list(ents))))
    await settle()

    def eid(key, serial="3c39e7aabbcc"):
        return reg.async_get_entity_id("sensor", "homepower", f"hw_{serial}_{key}")

    st = lambda k, s="3c39e7aabbcc": hass.states.get(eid(k, s))
    assert st("power").state == "-678.0" and st("power").attributes["unit_of_measurement"] == "W", st("power")
    assert st("import").state == "13779.338" and st("import").attributes["state_class"] == "total_increasing"
    assert st("import").attributes["device_class"] == "energy" and st("export").state == "1234.567"
    assert st("gas").state == "2569.646" and st("gas").attributes["unit_of_measurement"] == "m³" and st("tariff").state == "2"
    for k in ("wifi", "power_l1", "power_l3", "voltage_l1", "current_l1", "import_t1", "import_t2"):
        e = reg.async_get(eid(k))
        assert e is not None and e.disabled_by is not None and st(k) is None, k        # there, but off until switched on
    assert reg.async_get(eid("tariff")).entity_category == "diagnostic" and eid("power_l2") and eid("export_t1") is None
    assert {e.original_name for e in [reg.async_get(eid(k)) for k in ("power_l2", "import_t2", "voltage_l1")]} == {
        "Power phase 2", "Energy imported tariff 2", "Voltage phase 1"}
    def device(ident):
        devs = dr.async_get(hass)
        if hasattr(devs, "async_get_device_by_identifier"):          # (newer Home Assistant: async_get_device is deprecated)
            return devs.async_get_device_by_identifier(("homepower", ident), entry.entry_id)
        return devs.async_get_device(identifiers={("homepower", ident)})

    vals = {k: sensor_homewizard._value(m.reading, k) for k in ("power_l2", "voltage_l1", "current_l1", "import_t2", "export_t1", "power_l3")}
    assert vals == {"power_l2": 133, "voltage_l1": 235.4, "current_l1": -4.0, "import_t2": 2948.827, "export_t1": None, "power_l3": 18}, vals
    dev = device("hw_3c39e7aabbcc")
    assert dev.manufacturer == "HomeWizard" and dev.sw_version == "6.00" and dev.name == "P1 Meter"
    n_made = len([e for e in reg.entities.values() if str(e.unique_id).startswith("hw_")])
    await settle()
    assert len([e for e in reg.entities.values() if str(e.unique_id).startswith("hw_")]) == n_made     # (made once)
    print("sensors  : power, import, export, gas, tariff; phases, voltage, tariffs and Wi-Fi made but off")

    # ---- the grid reading: it, when nothing better is set
    assert coord.settings.grid_order == ["sensor", "meter", "battery", "glow", "ihd", "cloud"]
    assert coord._grid_w({}) == -678 and coord.grid_source == "P1 Meter (IHD tab)" and coord.grid_source_key == "ihd", coord.grid_source
    coord.apply_settings({**coord.config_entry.options, "grid_order": "sensor,-ihd"})
    assert coord._grid_w({}) is None
    coord.apply_settings({**coord.config_entry.options, "grid_order": "sensor,meter,battery,glow,ihd,cloud"})
    print("grid     : -678 W from the P1 meter; not used when switched off")

    # ---- stops answering: power goes (not used as the grid reading), the registers keep their last value
    METERS["p1a"]["data"] = hw.HwError("no answer from p1a")
    await mgr.homewizard.poll()
    assert m.error == "no answer from p1a" and m.fresh()             # (still fresh: its last good reading is seconds old)
    await mgr.homewizard.poll()                                     # (the same error again: logged once)
    m.at = time.monotonic() - 60
    await settle()
    assert st("power").state == "unavailable" and st("import").state == "13779.338" and st("tariff").state == "2"
    assert mgr.homewizard.power_w() is None and coord._grid_w({}) is None
    assert (await call("homepower/ihd"))[1]["homewizard"][0]["error"] == "no answer from p1a"
    METERS["p1a"]["data"] = V1
    await mgr.homewizard.poll()
    await settle()
    assert st("power").state == "-678.0" and m.error == ""
    print("silent   : power unavailable and not the grid reading; registers kept; back when it answers")

    # ---- the timer's tick runs on the event loop (a plain function would be run in a worker thread, its read dropped)
    from homeassistant.core import HassJob, HassJobType
    assert HassJob(mgr.homewizard._tick).job_type is HassJobType.Callback

    # ---- a second round never starts while one is waiting; stopped, nothing more
    hws = mgr.homewizard
    hws._busy = True
    n = len(ASKED)
    hws._tick()
    await settle()
    assert len(ASKED) == n
    hws._busy = False

    # ---- paired with the button (API v2): asked again until pressed; the token kept and used
    manager_ihd.PAIR_EVERY_S = 0.01
    r = await call("homepower/ihd/homewizard/pair", host="p1b", name="Meter cupboard")
    assert r[0] == "ok", r
    conf = next(c for c in mgr.ihd_conf["homewizard"] if c["serial"] == "5c2faf001122")
    assert conf["token"] == TOKEN and conf["name"] == "Meter cupboard" and METERS["p1b"]["pair"] == []
    await settle()
    assert ("p1b", TOKEN) in ASKED and mgr.homewizard.meter("5c2faf001122").client.tls is not None
    assert st("power", "5c2faf001122").state == "321.0" and eid("gas", "5c2faf001122") is None      # (no gas: no gas sensor)
    assert [x["api"] for x in (await call("homepower/ihd"))[1]["homewizard"]] == ["v1", "v2"]
    assert "API v2" in (await call("homepower/ihd/homewizard/pair", host="old-fw"))[2]
    manager_ihd.PAIR_WAIT_S = 0.05
    assert "not pressed in time" in (await call("homepower/ihd/homewizard/pair", host="never"))[2]
    assert "IP address" in (await call("homepower/ihd/homewizard/pair", host=""))[2]
    print("v2       : paired after the button; 321 W read with the token; old firmware and no press said so")

    # ---- the first meter is still the grid reading (the first one fresh)
    assert coord._grid_w({}) == -678

    # ---- renamed and moved: kept under its serial; a different meter at the new address is refused
    r = await call("homepower/ihd/homewizard/save", host="p1a-moved", name="Hall", meter_id="3c39e7aabbcc")
    assert r[0] == "ok", r
    assert {c["serial"]: (c["host"], c["name"]) for c in mgr.ihd_conf["homewizard"]}["3c39e7aabbcc"] == ("p1a-moved", "Hall")
    assert "a different P1 meter" in (await call("homepower/ihd/homewizard/save", host="p1c", meter_id="3c39e7aabbcc"))[2]
    r = await call("homepower/ihd/homewizard/save", host="p1b", name="Cupboard", meter_id="5c2faf001122")      # (paired: checked with its token)
    assert r[0] == "ok" and next(c for c in mgr.ihd_conf["homewizard"] if c["serial"] == "5c2faf001122")["token"] == TOKEN
    print("edit     : renamed and moved, kept by serial; a different meter refused; a paired one keeps its token")

    # ---- the token refused later: not asked again until paired again
    METERS["p1b"]["data"] = A.HwAuthError("the meter refused HomePower's token: pair it again")
    await settle()
    await mgr.homewizard.poll()
    mb = mgr.homewizard.meter("5c2faf001122")
    assert mb.auth_failed and "pair it again" in mb.error
    n = len(ASKED)
    await mgr.homewizard.poll()
    assert not [a for a in ASKED[n:] if a[0] == "p1b"] and mgr.homewizard.view()[-1]["auth_failed"] is True
    print("token    : refused later -> not asked again; the panel says pair again")

    # ---- diagnostics: neither its serial (its MAC) nor its address
    diag = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
    text = json.dumps(diag, default=str)
    assert "3c39e7aabbcc" not in text and "p1a-moved" not in text and diag["ihd"]["homewizard"][0]["id"] == "meter 1", diag["ihd"]
    print("diag     : without the serial or the address")

    # ---- removed: its sensors and device go; the other stays
    assert (await call("homepower/ihd/homewizard/remove", meter_id="nope"))[2] == "no such P1 meter"
    r = await call("homepower/ihd/homewizard/remove", meter_id="3c39e7aabbcc")
    assert r[0] == "ok" and [x["id"] for x in r[1]["homewizard"]] == ["5c2faf001122"]
    await settle()
    assert eid("power") is None and device("hw_3c39e7aabbcc") is None
    assert eid("power", "5c2faf001122") is not None
    print("remove   : its sensors and device gone; the other meter stays")

    # ---- kept over a restart (not in the backup copy: it holds a token); listed before the first reading
    from custom_components.homepower.manager import HomePowerManager
    await mgr._save()
    m2 = HomePowerManager(hass)
    await m2.async_load()
    assert m2.ihd_conf["homewizard"][0]["token"] == TOKEN and "homewizard" not in json.dumps(mgr.export_all({}))
    assert m2.ihd_view()["homewizard"][0]["online"] is False          # (not started yet)
    m2.start_ihd()
    m2.stop_ihd()
    m2.ihd_conf["homewizard"] = "damaged"
    assert m2._hw_confs() == []
    mgr.stop_ihd()
    assert mgr.homewizard is None
    # the device answers, but the smart meter's own time in it has stopped (#984): stale, with the reason, until it moves again
    P1 = {**V2, "timestamp": "2024-06-28T14:12:34"}
    METERS["p1b"]["data"] = P1
    one = ihd_homewizard.HomeWizardMeters(hass, [{"serial": "5c2faf001122", "host": "p1b", "name": "House"}])
    m = one.meters[0]
    await one._read(m)
    assert one.power_w()[0] == 321 and m.reading.sent.minute == 12
    m.sent_at -= hw.SAME_S - 5; await one._read(m)
    assert one.power_w() and not m.error, "not two minutes yet"
    m.sent_at -= 10; m.at -= hw.STALE_S; was = m.at; await one._read(m)
    assert one.power_w() is None and m.at == was and "stopped sending" in m.error and m.reading.import_kwh == 500.25
    METERS["p1b"]["data"] = {**P1, "timestamp": "2024-06-28T14:12:35", "power_w": 300}
    await one._read(m)
    assert one.power_w()[0] == 300 and not m.error
    METERS["p1b"]["data"] = V2                      # (a kWh meter gives no time: nothing to compare)
    m.sent_at -= 1000; await one._read(m); m.sent_at -= 1000; await one._read(m)
    assert one.power_w()[0] == 321 and not m.error

    stopped = ihd_homewizard.HomeWizardMeters(hass, [])
    stopped.stop()
    stopped._tick()                                                   # (stopped, and nothing to read: never polls)
    await mgr.async_close()
    print("E2E HOMEWIZARD OK")


asyncio.run(main())
