"""A geo display in real Home Assistant, against a fake geo cloud (its answers as the community Geo Home integration reads
them): adding the login (refused: nothing entered, refused, no display, an outage), each supply's sensors, the grid
reading, failures slowing the reads, the login refused later, the password kept when editing, diagnostics without the
login, the settings kept over a restart, and removing it."""
import _home  # noqa: F401 - sets up the paths first
import asyncio, json, logging, time
from datetime import timedelta
from types import SimpleNamespace
from homeassistant.config_entries import ConfigEntries
from homeassistant.helpers import device_registry as dr, entity_registry as er, frame
from homeassistant.helpers.entity_platform import EntityPlatform
from custom_components.homepower import diagnostics, ihd_geo, sensor, websocket_api as H
from custom_components.homepower.core import geo
from custom_components.homepower.drivers import geo_api as A

USER, PW = "me@example.com", "Geo-pw-71z"
LIVE = {"power": [{"type": "ELECTRICITY", "watts": 812, "valueAvailable": True}, {"type": "GAS_ENERGY", "watts": 0, "valueAvailable": True}]}
PERIODIC = {"totalConsumptionList": [{"commodityType": "ELECTRICITY", "totalConsumption": 12345.678, "valueAvailable": True},
                                     {"commodityType": "GAS_ENERGY", "totalConsumption": 2569646, "valueAvailable": True}],
            "currentCostsElec": [{"duration": "DAY", "energyAmount": 7.25, "costAmount": 312}],
            "currentCostsGas": [{"duration": "DAY", "energyAmount": 20.5, "costAmount": 150}],
            "activeTariffList": [{"commodityType": "ELECTRICITY", "activeTariffPrice": 24.5, "valueAvailable": True}]}
STATE = {"systems": {"systemDetails": [{"systemId": "sys-1", "name": "Home", "devices": [{"deviceType": "TRIO"}]}]}, "fail": None}
ASKED = []


async def f_systems(self):
    if (self.username, self.password) != (USER, PW):
        raise geo.GeoAuthError("geo refused the login (the email address and password of the geo app)")
    return {"systemDetails": []} if self.username == "none@example.com" else STATE["systems"]


async def f_live(self, sid):
    ASKED.append(("live", sid))
    if STATE["fail"] is not None:
        raise STATE["fail"]
    return LIVE


async def f_periodic(self, sid):
    ASKED.append(("periodic", sid))
    if STATE["fail"] is not None:
        raise STATE["fail"]
    return PERIODIC


A.GeoClient.systems, A.GeoClient.live, A.GeoClient.periodic = f_systems, f_live, f_periodic


async def main():
    from homeassistant.helpers import aiohttp_client
    aiohttp_client.async_get_clientsession = lambda hass: SimpleNamespace()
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
        for _ in range(500):
            if mgr.geo is None or not mgr.geo._busy:
                break
            await asyncio.sleep(0.01)
        await hass.async_block_till_done()
        coord.async_update_listeners()
        await hass.async_block_till_done()

    # ---- refused
    assert (await call("homepower/ihd"))[1]["geo"] is None
    assert "email address and password" in (await call("homepower/ihd/geo/save", username="", password=PW))[2]
    assert "email address and password" in (await call("homepower/ihd/geo/save", username=USER))[2]      # (none kept)
    assert "refused the login" in (await call("homepower/ihd/geo/save", username=USER, password="wrong"))[2]
    STATE["systems"], kept = {"systemDetails": []}, STATE["systems"]
    assert "no display" in (await call("homepower/ihd/geo/save", username=USER, password=PW))[2]
    STATE["systems"] = kept
    STATE["fail"] = geo.GeoError("geo answered 503")
    assert "503" in (await call("homepower/ihd/geo/save", username=USER, password=PW))[2]
    STATE["fail"] = None
    assert mgr.geo is None and "geo" not in mgr.ihd_conf
    print("refused  : nothing entered, refused, no display, an outage")

    # ---- added
    r = await call("homepower/ihd/geo/save", username=USER, password=PW)
    assert r[0] == "ok", r
    assert mgr.ihd_conf["geo"] == {"username": USER, "password": PW, "system_id": "sys-1", "name": "Home"}
    await settle()
    acc = mgr.geo
    assert acc.fresh() and acc.supply("electricity").power_w == 812 and acc.supply("gas").register == 2569.646
    v = (await call("homepower/ihd"))[1]["geo"]
    assert v["system"] == "Home" and v["online"] and v["supplies"]["electricity"]["cost_today"] == 3.12 and "password" not in v
    print("added    : 812 W, 7.25 kWh today for GBP 3.12, gas 2569.646 m3")

    # ---- sensors
    plat = EntityPlatform(hass=hass, logger=logging.getLogger("t"), domain="sensor", platform_name="homepower", platform=None,
                          scan_interval=timedelta(seconds=30), entity_namespace=None)
    plat.config_entry = entry
    _home.load_entity_names(plat, "sensor")
    await sensor.async_setup_entry(hass, entry, lambda ents: hass.async_create_task(plat.async_add_entities(list(ents))))
    await settle()

    def eid(key, sup="electricity"):
        return reg.async_get_entity_id("sensor", "homepower", f"geo_{sup}_{key}")

    st = lambda k, s="electricity": hass.states.get(eid(k, s))
    assert st("power").state == "812.0" and st("today").state == "7.25" and st("cost").state == "3.12" and st("rate").state == "0.245"
    assert st("register").attributes["unit_of_measurement"] == "kWh" and st("register", "gas").attributes["unit_of_measurement"] == "m³"
    assert st("cost").attributes["device_class"] == "monetary" and eid("rate", "gas") is None
    assert reg.async_get(eid("register")).original_name == "Meter reading"
    from custom_components.homepower import sensor_geo
    assert sensor_geo.GeoSensor(coord, "water", "power").available is False          # (a supply geo does not give)
    print("sensors  : power, today, cost, rate, registers (gas in m3)")

    # ---- the grid reading
    assert coord._grid_w({}) == 812 and coord.grid_source == "geo display (IHD tab)", coord.grid_source
    print("grid     : 812 W from the geo display")

    # ---- failures: said once, reads slow down; power goes when old; back when it answers
    STATE["fail"] = geo.GeoError("no answer from geo")
    await acc.poll()
    await acc.poll()
    assert acc.error == "no answer from geo" and acc._wait == 4 * geo.POLL_S
    n = len(ASKED)
    acc._tick()
    await settle()
    assert len(ASKED) == n
    acc._wait = geo.BACKOFF_MAX_S
    await acc.poll()
    assert acc._wait == geo.BACKOFF_MAX_S
    acc.at = time.monotonic() - 400
    await settle()
    assert st("power").state == "unavailable" and st("register").state == "12345.678" and acc.power_w() is None
    STATE["fail"] = None
    acc._next = 0
    acc._tick()
    await settle()
    assert acc.error == "" and acc._wait == geo.POLL_S and st("power").state == "812.0"
    from homeassistant.core import HassJob, HassJobType
    assert HassJob(acc._tick).job_type is HassJobType.Callback
    acc._busy = True
    acc._next = 0
    n = len(ASKED)
    acc._tick()
    assert len(ASKED) == n
    acc._busy = False
    print("failure  : said; reads slow down; power unavailable when old; back")

    # ---- edited with the password left empty: kept (same login)
    r = await call("homepower/ihd/geo/save", username=USER, password="")
    assert r[0] == "ok" and mgr.ihd_conf["geo"]["password"] == PW, r
    await settle()

    # ---- refused later: not tried again
    acc = mgr.geo
    STATE["fail"] = geo.GeoAuthError("geo refused the login")
    await acc.poll()
    assert acc.auth_failed and (await call("homepower/ihd"))[1]["geo"]["auth_failed"]
    n = len(ASKED)
    acc._next = 0
    acc._tick()
    assert len(ASKED) == n
    STATE["fail"] = None
    print("refused  : later -> not tried again; an empty password keeps the kept one")

    # ---- diagnostics; kept over a restart; not in the backup copy
    diag = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
    text = json.dumps(diag, default=str)
    assert USER not in text and PW not in text and '"Home"' not in text, diag["ihd"]["geo"]
    from custom_components.homepower.manager import HomePowerManager
    await mgr._save()
    m2 = HomePowerManager(hass)
    await m2.async_load()
    assert m2.ihd_conf["geo"]["password"] == PW and PW not in json.dumps(mgr.export_all({}))
    assert m2.ihd_view()["geo"]["online"] is False and m2.ihd_view()["geo"]["supplies"] == {}
    m2.start_ihd()
    m2.stop_ihd()
    print("diag     : no login; kept over a restart")

    # ---- removed
    r = await call("homepower/ihd/geo/remove")
    assert r[0] == "ok" and r[1]["geo"] is None and mgr.geo is None
    await settle()
    assert eid("power") is None
    assert "no geo login" in (await call("homepower/ihd/geo/remove"))[2]
    stopped = ihd_geo.GeoAccount(hass, {"username": USER, "password": PW, "system_id": "x"})
    assert stopped.supply("electricity") is None and stopped.power_w() is None
    stopped.stop()
    stopped._tick()
    await mgr.async_close()
    print("E2E GEO OK")


asyncio.run(main())
