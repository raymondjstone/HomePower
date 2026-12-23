"""n3rgy in real Home Assistant, against a fake n3rgy (its consumer API's answers): adding it by the display's MAC
(refused: not a MAC, not signed up, no data), electricity and gas read into today's and yesterday's totals and their
sensors, yesterday incomplete, failures slowing the reads, gas gone, the MAC refused later, diagnostics without the MAC,
the settings kept over a restart, and removing it."""
import _home  # noqa: F401 - sets up the paths first
import asyncio, json, logging, time
from datetime import timedelta
from types import SimpleNamespace
from homeassistant.config_entries import ConfigEntries
from homeassistant.helpers import device_registry as dr, entity_registry as er, frame
from homeassistant.helpers.entity_platform import EntityPlatform
from homeassistant.util import dt as dt_util
from custom_components.homepower import diagnostics, ihd_n3rgy, sensor, websocket_api as H
from custom_components.homepower.core import n3rgy as n3
from custom_components.homepower.drivers import n3rgy_api as A

MAC = "0123456789ABCDEF"


def rows(value, n_yday=None):
    """Yesterday's half hours (all of them), then today's first three, as n3rgy gives them (UTC)."""
    yday = dt_util.start_of_local_day(dt_util.start_of_local_day() - timedelta(hours=12))
    today = dt_util.start_of_local_day()
    n = int((today - yday).total_seconds() // 1800) if n_yday is None else n_yday
    start = dt_util.as_utc(yday)
    return [{"timestamp": (start + timedelta(minutes=30 * (i + 1))).strftime("%Y-%m-%d %H:%M"), "value": value} for i in range(n)] + [
        {"timestamp": (dt_util.as_utc(today) + timedelta(minutes=30 * (i + 1))).strftime("%Y-%m-%d %H:%M"), "value": value} for i in range(3)]


STATE = {"rows": {}, "fail": None, "bad": None, "gas_404": False}
ASKED = []


async def f_consumption(self, fuel, start, end):
    ASKED.append((fuel, start, end))
    if self.mac == "FFFFFFFFFFFFFFFF":
        raise n3.N3AuthError("n3rgy refused the display's MAC address: sign the home up on n3rgy's consumer site with it first")
    if self.mac == "EEEEEEEEEEEEEEEE" or (fuel == "gas" and STATE["gas_404"]):
        return None
    if STATE["fail"] is not None:
        raise STATE["fail"]
    if STATE["bad"] is not None:
        return STATE["bad"]
    return {"values": STATE["rows"][fuel], **({"unit": "m3"} if fuel == "gas" else {})}


A.N3rgyClient.consumption = f_consumption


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
    STATE["rows"] = {"electricity": rows(0.5), "gas": rows(0.1)}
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
            if mgr.n3rgy is None or not mgr.n3rgy._busy:
                break
            await asyncio.sleep(0.01)
        await hass.async_block_till_done()
        coord.async_update_listeners()
        await hass.async_block_till_done()

    # ---- refused: not a MAC, refused (not signed up), no data at all
    assert (await call("homepower/ihd"))[1]["n3rgy"] is None
    assert "MAC address" in (await call("homepower/ihd/n3rgy/save", mac="0123"))[2]
    assert "sign the home up" in (await call("homepower/ihd/n3rgy/save", mac="FFFFFFFFFFFFFFFF"))[2]
    assert "no meter data" in (await call("homepower/ihd/n3rgy/save", mac="EEEEEEEEEEEEEEEE"))[2]
    STATE["bad"] = {"values": "x"}
    assert "no readings" in (await call("homepower/ihd/n3rgy/save", mac=MAC))[2]
    STATE["bad"] = None
    assert mgr.n3rgy is None and "n3rgy" not in mgr.ihd_conf
    print("refused  : not a MAC, not signed up, no data, an odd answer")

    # ---- added (hyphens and lower case are fine): electricity and gas read at once
    r = await call("homepower/ihd/n3rgy/save", mac="01-23-45-67-89-ab-cd-ef")
    assert r[0] == "ok", r
    assert mgr.ihd_conf["n3rgy"] == {"mac": MAC, "fuels": ["electricity", "gas"]}, mgr.ihd_conf
    await settle()
    acc = mgr.n3rgy
    el, gas = acc.fuels["electricity"], acc.fuels["gas"]
    assert el.yesterday == 24.0 and el.today == 1.5 and gas.unit == "m³" and gas.yesterday == 4.8, (el, gas)
    v = (await call("homepower/ihd"))[1]["n3rgy"]
    assert v["read"] and v["fuels"]["electricity"]["today"] == 1.5 and v["fuels"]["gas"]["unit"] == "m³" and "mac" not in v
    assert ASKED[-1][2] == dt_util.utcnow().date() + timedelta(days=1)             # (to tomorrow: all of today)
    print("added    : electricity 24 kWh yesterday, 1.5 today; gas 4.8 m3 yesterday")

    # ---- its sensors
    p = EntityPlatform(hass=hass, logger=logging.getLogger("t"), domain="sensor", platform_name="homepower", platform=None,
                       scan_interval=timedelta(seconds=30), entity_namespace=None)
    p.config_entry = entry
    _home.load_entity_names(p, "sensor")
    await sensor.async_setup_entry(hass, entry, lambda ents: hass.async_create_task(p.async_add_entities(list(ents))))
    await settle()

    def eid(key, fuel="electricity"):
        return reg.async_get_entity_id("sensor", "homepower", f"n3rgy_{fuel}_{key}")

    st = lambda k, f="electricity": hass.states.get(eid(k, f))
    assert st("today").state == "1.5" and st("today").attributes["unit_of_measurement"] == "kWh" and st("today").attributes["state_class"] == "total_increasing"
    assert st("yesterday").state == "24.0" and "state_class" not in st("yesterday").attributes
    assert st("today", "gas").attributes["unit_of_measurement"] == "m³" and st("today", "gas").attributes["device_class"] == "gas"
    assert st("newest").attributes["device_class"] == "timestamp" and st("newest").state.startswith(str(dt_util.utcnow().date())[:4])
    assert reg.async_get(eid("yesterday")).original_name == "Usage yesterday"
    assert coord._grid_w({}) is None                                   # (historic: never the grid reading)
    print("sensors  : today, yesterday, newest half hour per fuel; never the grid")

    # ---- yesterday incomplete: unavailable (its part shown on the tab); a fuel with nothing: its sensors unavailable
    STATE["rows"]["electricity"] = STATE["rows"]["electricity"][:20]
    STATE["rows"]["gas"] = []
    await acc.poll()
    await settle()
    assert st("yesterday").state == "unavailable" and acc.view()["fuels"]["electricity"]["yesterday_so_far"] is not None
    assert st("today", "gas").state == "unavailable"
    from custom_components.homepower import sensor_n3rgy
    acc.fuels["gas"] = None                                            # (a fuel n3rgy has stopped giving: no sensors made)
    assert all(e._fuel == "electricity" for e in sensor_n3rgy.n3rgy_sensors(coord, set()))
    print("partial  : yesterday unavailable until complete; a fuel with nothing unavailable")

    # ---- failures slow the reads (2x, up to 6 hours); a good read goes back to every half hour; the tick waits
    STATE["fail"] = n3.N3Error("no answer from n3rgy")
    await acc.poll()
    await acc.poll()
    assert acc.error == "no answer from n3rgy" and acc._wait == 4 * n3.POLL_S
    n = len(ASKED)
    acc._tick()
    await settle()
    assert len(ASKED) == n
    acc._wait = n3.BACKOFF_MAX_S
    await acc.poll()
    assert acc._wait == n3.BACKOFF_MAX_S
    STATE["fail"] = None
    acc._next = 0
    acc._tick()
    await settle()
    assert acc.error == "" and acc._wait == n3.POLL_S and acc._next > time.monotonic() + 1000
    from homeassistant.core import HassJob, HassJobType
    assert HassJob(acc._tick).job_type is HassJobType.Callback
    acc._busy = True
    acc._next = 0
    n = len(ASKED)
    acc._tick()
    assert len(ASKED) == n
    acc._busy = False
    print("failure  : said; reads slow down; back to every half hour")

    # ---- gas gone from n3rgy: saved again, its sensors and device go
    STATE["gas_404"] = True
    r = await call("homepower/ihd/n3rgy/save", mac=MAC)
    assert r[0] == "ok" and list(r[1]["n3rgy"]["fuels"]) == ["electricity"], r
    await settle()
    assert eid("today", "gas") is None and eid("today") is not None
    print("edit     : gas gone -> its sensors removed")

    # ---- refused later: not asked again until saved again
    STATE["fail"] = n3.N3AuthError("n3rgy refused the display's MAC address")
    acc = mgr.n3rgy
    await acc.poll()
    assert acc.auth_failed and (await call("homepower/ihd"))[1]["n3rgy"]["auth_failed"]
    n = len(ASKED)
    acc._next = 0
    acc._tick()
    assert len(ASKED) == n
    STATE["fail"] = None

    # ---- diagnostics never hold the MAC; kept over a restart (not in the backup copy)
    diag = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
    assert MAC not in json.dumps(diag, default=str) and diag["ihd"]["n3rgy"]["auth_failed"] is True
    from custom_components.homepower.manager import HomePowerManager
    await mgr._save()
    m2 = HomePowerManager(hass)
    await m2.async_load()
    assert m2.ihd_conf["n3rgy"]["mac"] == MAC and MAC not in json.dumps(mgr.export_all({}))
    assert m2.ihd_view()["n3rgy"] == {"error": "", "auth_failed": False, "read": False, "fuels": {}}
    m2.start_ihd()
    m2.stop_ihd()
    print("diag     : no MAC; kept over a restart")

    # ---- removed
    r = await call("homepower/ihd/n3rgy/remove")
    assert r[0] == "ok" and r[1]["n3rgy"] is None and mgr.n3rgy is None
    await settle()
    assert eid("today") is None
    assert "not set up" in (await call("homepower/ihd/n3rgy/remove"))[2]
    stopped = ihd_n3rgy.N3rgyAccount(hass, {"mac": MAC, "fuels": ["water"]})
    assert stopped.fuels == {}
    stopped.stop()
    stopped._tick()
    await mgr.async_close()
    print("E2E N3RGY OK")


asyncio.run(main())
