"""The IHD tab's Octopus Home Mini in real Home Assistant, against a fake Octopus (its GraphQL answers as the Kraken API
gives them): adding the account (refused: a bad number or key, a refused key, no smart meter), the readings and sensors,
the grid reading, the Home Mini going quiet, failures slowing the reads, the key refused later, editing with the key kept
and a meter gone, diagnostics without the account or ids, removing it, and the settings kept over a restart."""
import _home  # noqa: F401 - sets up the paths first
import asyncio, json, logging, time
from datetime import timedelta
from types import SimpleNamespace
from homeassistant.config_entries import ConfigEntries
from homeassistant.helpers import device_registry as dr, entity_registry as er, frame
from homeassistant.helpers.entity_platform import EntityPlatform
from homeassistant.util import dt as dt_util
from custom_components.homepower import diagnostics, ihd_octopus, sensor, websocket_api as H
from custom_components.homepower.core import octopus as octo
from custom_components.homepower.drivers import octopus_api as A

KEY = "sk_live_" + "a" * 24


def account(*devices, gas=1):
    return {"data": {"account": {
        "electricityAgreements": [{"meterPoint": {"mpan": "1100", "meters": [
            {"serialNumber": f"S{d}", "smartImportElectricityMeter": {"deviceId": d}} for d in devices]}}],
        "gasAgreements": [{"meterPoint": {"mprn": "2200", "meters": []}}] * gas}}}


def rows(demand, at=None, today=(1000, 1500)):
    at = at or dt_util.utcnow().replace(second=0, microsecond=0)
    out = [{"readAt": (at - timedelta(minutes=30 * (len(today) - 1 - i))).isoformat(), "consumptionDelta": str(d),
            "consumption": str(5_000_000 + 1000 * i), "demand": str(demand), "export": "12345"} for i, d in enumerate(today)]
    return {"data": {"smartMeterTelemetry": out}}


STATE = {"accounts": {"A-1234ABCD": account("00-AA")}, "keys": {KEY}, "rows": {"00-AA": rows(432)}, "fail": None}
ASKED = []


async def f_account(self, number):
    if self.api_key not in STATE["keys"]:
        raise octo.OctoAuthError("Octopus refused the API key (KT-CT-1139)")
    if number not in STATE["accounts"]:
        raise octo.OctoError("Octopus answered: account not found")
    return STATE["accounts"][number]


async def f_telemetry(self, device_id, start, end):
    ASKED.append(device_id)
    assert dt_util.as_local(start).hour == 0 and end - start == timedelta(days=1)       # today, from local midnight
    if STATE["fail"] is not None:
        raise STATE["fail"]
    return STATE["rows"].get(device_id, {"data": {"smartMeterTelemetry": []}})


A.OctopusClient.account, A.OctopusClient.telemetry = f_account, f_telemetry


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
            if mgr.octopus is None or not mgr.octopus._busy:
                break
            await asyncio.sleep(0.01)
        await hass.async_block_till_done()
        coord.async_update_listeners()
        await hass.async_block_till_done()

    # ---- refused: a bad number, a bad key, a refused key, an unknown account, no smart meter
    assert (await call("homepower/ihd"))[1]["octopus"] is None
    assert "account number" in (await call("homepower/ihd/octopus/save", account="1234", key=KEY))[2]
    assert "sk_live_" in (await call("homepower/ihd/octopus/save", account="A-1234ABCD", key="nope"))[2]
    assert "sk_live_" in (await call("homepower/ihd/octopus/save", account="A-1234ABCD"))[2]                # (none kept)
    assert "refused the API key" in (await call("homepower/ihd/octopus/save", account="A-1234ABCD", key="sk_live_" + "b" * 24))[2]
    assert "not found" in (await call("homepower/ihd/octopus/save", account="A-0000FFFF", key=KEY))[2]
    STATE["accounts"]["A-9999EEEE"] = account()
    assert "no smart electricity meter" in (await call("homepower/ihd/octopus/save", account="A-9999EEEE", key=KEY))[2]
    assert mgr.octopus is None and "octopus" not in mgr.ihd_conf
    print("refused  : bad number, bad key, refused key, unknown account, no smart meter")

    # ---- added (the number in any case): read at once
    r = await call("homepower/ihd/octopus/save", account=" a-1234abcd ", key=KEY)
    assert r[0] == "ok", r
    assert mgr.ihd_conf["octopus"] == {"account": "A-1234ABCD", "key": KEY, "gas_meters": 1,
                                       "meters": [{"device_id": "00-AA", "mpan": "1100", "serial": "S00-AA"}]}, mgr.ihd_conf
    await settle()
    m = mgr.octopus.meter("00-AA")
    assert m.reading.power_w == 432 and m.reading.today_kwh == 2.5 and m.live()
    v = (await call("homepower/ihd"))[1]["octopus"]
    assert v["account"] == "A-1234ABCD" and v["gas_meters"] == 1 and v["meters"][0]["live"] and v["meters"][0]["reading"]["import_kwh"] == 5001.0
    print("added    : 432 W now, 2.5 kWh today, register 5001 kWh")

    # ---- its sensors
    p = EntityPlatform(hass=hass, logger=logging.getLogger("t"), domain="sensor", platform_name="homepower", platform=None,
                       scan_interval=timedelta(seconds=30), entity_namespace=None)
    p.config_entry = entry
    _home.load_entity_names(p, "sensor")
    await sensor.async_setup_entry(hass, entry, lambda ents: hass.async_create_task(p.async_add_entities(list(ents))))
    await settle()

    def eid(key, d="00-AA"):
        return reg.async_get_entity_id("sensor", "homepower", f"octo_{d}_{key}")

    st = lambda k, d="00-AA": hass.states.get(eid(k, d))
    assert st("power").state == "432.0" and st("power").attributes["unit_of_measurement"] == "W", st("power")
    assert st("today").state == "2.5" and st("import").state == "5001.0" and st("import").attributes["state_class"] == "total_increasing"
    assert reg.async_get(eid("export")).disabled_by is not None                           # (switch it on if you export)
    assert {reg.async_get(eid(k)).original_name for k in ("power", "today")} == {"Power (now)", "Usage today"}
    devs = dr.async_get(hass)
    dev = devs.async_get_device_by_identifier(("homepower", "octo_00-AA"), entry.entry_id) if hasattr(
        devs, "async_get_device_by_identifier") else devs.async_get_device(identifiers={("homepower", "octo_00-AA")})
    assert dev.manufacturer == "Octopus Energy" and dev.model == "Home Mini" and dev.name == "Octopus Home Mini" and dev.serial_number == "S00-AA"
    print("sensors  : power, today, import; export made but off")

    # ---- the grid reading: it, when nothing better is set
    assert coord._grid_w({}) == 432 and coord.grid_source == "Octopus Home Mini (IHD tab)", coord.grid_source
    print("grid     : 432 W from the Home Mini")

    # ---- the Home Mini stops sending (its newest half hour old): no power, the totals kept; read long ago: no power
    STATE["rows"]["00-AA"] = rows(432, at=dt_util.utcnow() - timedelta(hours=1))
    await mgr.octopus.poll()
    await settle()
    assert not m.live() and st("power").state == "unavailable" and st("today").state == "2.5" and coord._grid_w({}) is None
    STATE["rows"]["00-AA"] = rows(500)
    await mgr.octopus.poll()
    m.at = time.monotonic() - 400
    assert not m.live() and mgr.octopus.power_w() is None
    print("quiet    : not sending -> power unavailable and not the grid; totals kept")

    # ---- a failure: said, and the next read waits longer (doubling, at most 15 minutes); the timer's tick waits too
    STATE["fail"] = octo.OctoError("Octopus asked HomePower to slow down (too many requests)")
    acc = mgr.octopus
    await acc.poll()
    await acc.poll()                                               # (the same error again: logged once)
    assert "slow down" in acc.error and acc._wait == 240 and acc._next > time.monotonic() + 200
    n = len(ASKED)
    acc._tick()
    await settle()
    assert len(ASKED) == n                                         # (not due yet)
    acc._wait = octo.BACKOFF_MAX_S
    await acc.poll()
    assert acc._wait == octo.BACKOFF_MAX_S
    STATE["fail"] = None
    acc._next = 0
    acc._tick()
    await settle()
    assert acc.error == "" and acc._wait == octo.POLL_S and len(ASKED) == n + 2
    assert time.monotonic() + 50 < acc._next < time.monotonic() + 60                 # (one meter: once a minute)
    print("failure  : said; reads slow down (2x each time, 15 min at most); back to once a minute")

    # ---- a new day with nothing yet: yesterday's reading not kept as today's
    m.reading.read_at = dt_util.start_of_local_day() - timedelta(minutes=30)
    STATE["rows"]["00-AA"] = {"data": {"smartMeterTelemetry": []}}
    await acc.poll()
    assert m.reading is None and acc.power_w() is None
    STATE["rows"]["00-AA"] = rows(432)
    await acc.poll()
    print("new day  : yesterday's reading dropped until today's first half hour")

    # ---- the timer's tick runs on the event loop; one round at a time
    from homeassistant.core import HassJob, HassJobType
    assert HassJob(acc._tick).job_type is HassJobType.Callback
    acc._busy = True
    n = len(ASKED)
    acc._tick()
    await settle()
    assert len(ASKED) == n
    acc._busy = False

    # ---- saving one reader restarts only it: another one running (a stand-in here) is left alone (#242)
    class Other:
        stopped, reading = False, None
        def power_w(self):
            return None
        def stop(self):
            self.stopped = True
        def view(self):
            return None
    other = Other()
    mgr.tibber = other
    # ---- edited: a second meter appears, the key left unchanged; then the first one goes (its sensors and device too)
    STATE["accounts"]["A-1234ABCD"] = account("00-AA", "00-BB", gas=0)
    STATE["rows"]["00-BB"] = rows(-200)
    r = await call("homepower/ihd/octopus/save", account="A-1234ABCD", key="")
    assert r[0] == "ok" and mgr.ihd_conf["octopus"]["key"] == KEY and len(r[1]["octopus"]["meters"]) == 2, r
    assert mgr.tibber is other and not other.stopped
    mgr.tibber = None
    await settle()
    assert st("power", "00-BB").state == "-200.0" and coord._grid_w({}) == 432
    await mgr.octopus.poll()
    assert mgr.octopus._next > time.monotonic() + 110                                    # (two meters: each every two minutes, #237)
    STATE["accounts"]["A-1234ABCD"] = account("00-BB", gas=0)
    r = await call("homepower/ihd/octopus/save", account="A-1234ABCD")
    assert r[0] == "ok" and [x["device_id"] for x in r[1]["octopus"]["meters"]] == ["00-BB"]
    await settle()
    assert eid("power") is None and eid("power", "00-BB") is not None and coord._grid_w({}) == -200
    print("edit     : key kept; a meter added; one gone with its sensors")

    # ---- the key refused later: not asked again until saved again
    STATE["fail"] = octo.OctoAuthError("Octopus refused the API key (KT-CT-1139)")
    acc = mgr.octopus
    await acc.poll()
    assert acc.auth_failed and (await call("homepower/ihd"))[1]["octopus"]["auth_failed"] is True
    n = len(ASKED)
    acc._next = 0
    acc._tick()
    await settle()
    assert len(ASKED) == n
    STATE["fail"] = None
    print("refused  : the key refused later -> not asked again")

    # ---- diagnostics: neither the account number nor the device ids or serials; the key never
    diag = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
    text = json.dumps(diag, default=str)
    assert "A-1234ABCD" not in text and "00-BB" not in text and "S00-BB" not in text and KEY not in text, [k for k in ("A-1234ABCD", "00-BB", "S00-BB", KEY) if k in text] + [text[max(0, text.find("00-BB") - 150):text.find("00-BB") + 20]]
    assert diag["ihd"]["octopus"]["meters"][0]["device_id"] == "meter 1"
    print("diag     : without the account, ids, serials or key")

    # ---- kept over a restart (not in the backup copy: it holds the key); listed before it is started
    from custom_components.homepower.manager import HomePowerManager
    await mgr._save()
    m2 = HomePowerManager(hass)
    await m2.async_load()
    assert m2.ihd_conf["octopus"]["key"] == KEY and KEY not in json.dumps(mgr.export_all({}))
    assert m2.ihd_view()["octopus"] == {"account": "A-1234ABCD", "error": "", "auth_failed": False, "gas_meters": 0, "meters": []}
    m2.start_ihd()
    m2.stop_ihd()

    # ---- removed: its sensors and devices go
    r = await call("homepower/ihd/octopus/remove")
    assert r[0] == "ok" and r[1]["octopus"] is None and mgr.octopus is None
    await settle()
    assert eid("power", "00-BB") is None
    assert "no Octopus account" in (await call("homepower/ihd/octopus/remove"))[2]
    stopped = ihd_octopus.OctopusAccount(hass, {"account": "A-1", "key": "k", "meters": [{"device_id": ""}, "junk"]})
    assert stopped.meters == [] and stopped.power_w() is None and stopped.meter("x") is None
    stopped.stop()
    stopped._tick()
    await mgr.async_close()
    print("E2E OCTOPUS OK")


asyncio.run(main())
