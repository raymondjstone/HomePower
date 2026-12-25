import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]
import asyncio, sys
from types import SimpleNamespace
import conftest  # noqa: F401  (aliases hp.* so tests/test_drivers imports)
import _harness  # noqa: F401 - Python 3.12+ server shutdown (see _harness.py)
from test_drivers import FakeAnker  # simulated Anker device
from custom_components.homepower.options_flow import HomePowerOptionsFlow
from custom_components.homepower.core.serde import device_from_dict, device_to_dict, ValidationError
from custom_components.homepower.core.models import Mode
from custom_components.homepower.drivers import discovery
from custom_components.homepower.drivers.anker import AnkerModbusDriver


class FakeMgr:
    """Same behaviour as HomePowerManager for the parts the flow uses."""
    def __init__(self, port):
        self.port, self.devices, self.schedules, self.goals = port, {}, {}, {}

    async def discover_anker(self):
        return await discovery.scan(["127.0.0.1"], port=self.port)

    async def discover_ecoflow(self, region, access_key, secret_key):
        if secret_key == "bad":
            raise ValidationError("EcoFlow error 8521: signature is wrong")
        return [{"sn": "BK61ABC", "name": "Garage Ultra X", "online": True, "product": "STREAM Ultra X"}]

    async def probe(self, raw):
        conn = dict(raw["connection"])
        if raw["kind"].startswith("ecoflow"):
            return {"soc": 55, "power_w": -200, "model": "STREAM Ultra X", "capacity_wh": None, "max_charge_w": None, "max_discharge_w": None}
        cfg = device_from_dict({"capacity_wh": 5000, "max_charge_w": 1000, "max_discharge_w": 1000, "device_id": "p", "name": "p", **raw})
        d = AnkerModbusDriver(cfg)
        try:
            return await d.probe()
        except Exception as e:
            raise ValidationError(f"could not read the battery: {e}")
        finally:
            await d.close()

    async def save_schedule(self, raw):
        from custom_components.homepower.core.serde import schedule_from_dict, schedule_to_dict
        sc = schedule_to_dict(schedule_from_dict(raw)); self.schedules[sc["id"]] = sc
        return sc

    async def save_goal(self, raw):
        from custom_components.homepower.core.serde import goal_from_dict, goal_to_dict
        g = goal_to_dict(goal_from_dict(raw)); self.goals[g["id"]] = g
        return g

    def warnings_for(self, kind, row):
        from custom_components.homepower.core.report import goal_warnings, schedule_warnings
        return (schedule_warnings if kind == "schedule" else goal_warnings)(row, list(self.devices.values()))

    async def save_device(self, raw):
        d = device_to_dict(device_from_dict(raw)); self.devices[d["device_id"]] = d


def mkflow(mgr):
    f = HomePowerOptionsFlow()
    from homeassistant.config_entries import ConfigEntryState
    from custom_components.homepower.runtime import HomePowerData
    loaded = SimpleNamespace(runtime_data=HomePowerData(mgr, None), state=ConfigEntryState.LOADED)    # the running HomePower
    f.hass = SimpleNamespace(data={}, states=SimpleNamespace(get=lambda e: None),
                             config_entries=SimpleNamespace(async_get_known_entry=lambda i: SimpleNamespace(options={}),
                                                            async_entries=lambda d=None: [loaded]))
    f.flow_id, f.handler = "x", "entry"
    return f


async def main():
    dev = FakeAnker()
    srv = await asyncio.start_server(dev.handle, "127.0.0.1", 0)
    port = srv.sockets[0].getsockname()[1]
    mgr = FakeMgr(port)

    # ---- Anker
    f = mkflow(mgr)
    r = await f.async_step_add_battery({"name": "Garage E5000", "kind": "anker_e5000_pro"})
    assert r["step_id"] == "anker_find", r
    print("scan text :", r["description_placeholders"]["found"])
    r = await f.async_step_anker_find(r["data_schema"]({"host": "127.0.0.1", "port": port}))
    assert r["step_id"] == "battery_details", r
    print("readings  :", r["description_placeholders"]["readings"])
    print("asks for  :", [str(k) for k in r["data_schema"].schema])   # only control: the battery supplied the rest
    vals = r["data_schema"]({})
    r = await f.async_step_battery_details(vals)
    assert r["type"] == "create_entry", r
    saved = mgr.devices["garage_e5000"]
    print("saved     :", saved["driver"], saved["connection"]["host"], {k: saved[k] for k in ("capacity_wh","max_charge_w","max_discharge_w","min_soc","control_enabled")})

    # ---- Anker failure path (nothing listening)
    f = mkflow(mgr)
    await f.async_step_add_battery({"name": "Nope", "kind": "anker_x1"})
    r = await f.async_step_anker_find({"host": "127.0.0.1", "port": 1})
    print("failure   :", r["type"], r["errors"], "|", r["description_placeholders"]["error"][:60])

    # ---- EcoFlow STREAM 5000 over local Modbus: host form -> probe -> details -> saved as a power-controlled battery
    async def eco_probe(raw):
        assert raw["connection"]["host"] == "10.0.0.213" and raw["connection"].get("reverse_sign") is True
        return {"soc": 55.0, "power_w": 0, "capacity_wh": 5000, "max_charge_w": 3000, "max_discharge_w": 2300, "min_soc": 10,
                "control": True, "model": "STREAM 5000", "serial": "ES21X", "firmware": "1.1.7.28", "mode": None}
    real_probe, mgr.probe = mgr.probe, eco_probe
    f = mkflow(mgr)
    r = await f.async_step_add_battery({"name": "Cellar ES5000", "kind": "ecoflow_stream_5000_local"})
    assert r["step_id"] == "ecoflow_local", r
    r = await f.async_step_ecoflow_local(r["data_schema"]({"host": "10.0.0.213", "reverse_sign": True}))
    assert r["step_id"] == "battery_details", r
    r = await f.async_step_battery_details(r["data_schema"]({}))
    assert r["type"] == "create_entry", r
    sv = mgr.devices["cellar_es5000"]
    assert sv["driver"] == "ecoflow_modbus" and sv["power_control"] is True and sv["max_discharge_w"] == 2300 and sv["connection"]["reverse_sign"] is True, sv
    print("eco local :", sv["driver"], sv["connection"], sv["supported_modes"])
    mgr.probe = real_probe

    # ---- EcoFlow
    f = mkflow(mgr)
    r = await f.async_step_add_battery({"name": "Shed", "kind": "ecoflow_stream_ultra_x"})
    assert r["step_id"] == "ecoflow_account"
    r = await f.async_step_ecoflow_account({"region": "eu", "access_key": "AK", "secret_key": "bad"})
    print("eco bad   :", r["errors"], "|", r["description_placeholders"]["error"])
    r = await f.async_step_ecoflow_account({"region": "eu", "access_key": "AK", "secret_key": "SK"})
    assert r["step_id"] == "ecoflow_device"
    r = await f.async_step_ecoflow_device(r["data_schema"]({}))
    assert r["step_id"] == "battery_details"
    r = await f.async_step_battery_details(r["data_schema"]({"capacity_wh": 5000}))
    print("eco saved :", r["type"], mgr.devices["shed"]["connection"]["sn"], mgr.devices["shed"]["supported_modes"])

    # ---- schedules: add, then change one through the edit form (HA's own schema validation on both)
    f = mkflow(mgr)
    r = await f.async_step_add_schedule()
    r = await f.async_step_add_schedule(r["data_schema"]({"name": "Sun", "mode": "charge", "start": "10:00:00", "end": "15:00:00",
                                                          "power_w": 2000, "source": "solar", "target_soc": 95}))
    assert mgr.schedules["Sun"]["source"] == "solar" and mgr.schedules["Sun"]["target_soc"] == 95
    mgr.schedules["Sun"].update(priority=3, total_power_w=4000)            # things only the panel can set
    f = mkflow(mgr)
    r = await f.async_step_init()
    assert "edit_schedule" in r["menu_options"]
    r = await f.async_step_edit_schedule()
    r = await f.async_step_edit_schedule(r["data_schema"]({"schedule": "Sun"}))
    assert r["step_id"] == "edit_schedule_form" and r["description_placeholders"]["name"] == "Sun"
    shown = {str(k): k.default() if callable(getattr(k, "default", None)) else None for k in r["data_schema"].schema}
    assert shown["mode"] == "charge" and shown["source"] == "solar" and shown["start"] == "10:00:00", shown
    r = await f.async_step_edit_schedule_form(r["data_schema"]({"mode": "charge", "start": "11:00:00", "end": "16:00:00",
                                                               "source": "both", "power_w": 2500, "enabled": False}))
    sc = mgr.schedules["Sun"]
    print("sched edit:", r["type"], sc["start"], sc["source"], sc["power_w"], sc["target_soc"], sc["priority"], sc["enabled"])
    assert (sc["start"], sc["end"], sc["source"], sc["power_w"], sc["enabled"]) == ("11:00", "16:00", "both", 2500, False)
    assert sc["target_soc"] is None, "a cleared optional field is cleared"
    assert sc["priority"] == 3 and sc["total_power_w"] == 4000, "fields the form does not show are kept"

    # ---- the heads-ups the panel shows on saving are shown here too (#368); none: the flow just closes
    f = mkflow(mgr)
    r = await f.async_step_add_schedule()
    r = await f.async_step_add_schedule(r["data_schema"]({"name": "Zero", "mode": "discharge", "start": "17:00:00", "end": "19:00:00",
                                                          "power_w": 0}))
    assert r["type"] == "form" and r["step_id"] == "saved_warnings", r
    assert "0 W" in r["description_placeholders"]["warnings"] and "Zero" in mgr.schedules, r
    r = await f.async_step_saved_warnings({})
    assert r["type"] == "create_entry", r
    f = mkflow(mgr)
    f._warnings = ""
    f._mgr().warnings_for = lambda kind, row: []                     # (a goal with nothing to say)
    r = await f.async_step_add_goal()
    r = await f.async_step_add_goal(r["data_schema"]({"name": "Quiet", "target_soc": 80, "by": "07:00:00"}))
    assert r["type"] == "create_entry" and "Quiet" in mgr.goals, r
    del mgr.warnings_for
    print("save warnings:", "shown")

    # ---- a battery described by its connection fields alone (#450-#468): the form is built from the driver's fields
    asked = []

    async def fields_probe(raw):
        asked.append(raw)
        if raw["connection"].get("host") == "10.0.0.66":
            raise ValidationError("could not read the battery: no reply")
        return {"soc": 50.0, "power_w": 0, "capacity_wh": 5120, "max_charge_w": 2500, "max_discharge_w": 2500, "min_soc": None,
                "control": True, "model": "Marstek Venus E v3", "serial": None, "firmware": None, "mode": None}
    real_probe, mgr.probe = mgr.probe, fields_probe
    f = mkflow(mgr)
    r = await f.async_step_add_battery({"name": "Venus", "kind": "marstek_venus"})
    assert r["step_id"] == "local_host", r
    keys = [str(k) for k in r["data_schema"].schema]
    assert keys == ["host", "port", "unit_id", "model"], keys
    r = await f.async_step_local_host(r["data_schema"]({"host": "10.0.0.66", "model": "e_v3"}))
    assert r["errors"] == {"base": "cannot_connect"} and "no reply" in r["description_placeholders"]["error"], r
    r = await f.async_step_local_host(r["data_schema"]({"host": "10.0.0.67", "model": "e_v3"}))
    assert r["step_id"] == "battery_details", r
    r = await f.async_step_battery_details(r["data_schema"]({}))
    sv = mgr.devices["venus"]
    assert r["type"] == "create_entry" and sv["driver"] == "marstek" and sv["connection"] == {"host": "10.0.0.67", "port": 502, "unit_id": 1, "model": "e_v3"}, sv
    f = mkflow(mgr)
    r = await f.async_step_add_battery({"name": "Sessy", "kind": "sessy"})
    keys = [str(k) for k in r["data_schema"].schema]
    assert keys == ["host", "port", "username", "password"], keys
    r = await f.async_step_local_host(r["data_schema"]({"host": "10.0.0.68", "username": "abc", "password": "pw", "port": 80}))
    assert asked[-1]["connection"]["password"] == "pw" and r["step_id"] == "battery_details", r
    from custom_components.homepower.core import profiles as _P
    _P.DRIVERS["sessy"]["connection"].append({"k": "flag", "label": "A flag", "type": "bool", "req": False})
    try:                                                   # (a yes/no field: no profile of this form has one yet)
        r = await mkflow(mgr).async_step_add_battery({"name": "Sessy2", "kind": "sessy"})
        assert r["data_schema"]({"host": "10.0.0.69", "username": "a", "password": "b", "flag": True})["flag"] is True
    finally:
        _P.DRIVERS["sessy"]["connection"].pop()
    f = mkflow(mgr)
    r = await f.async_step_add_battery({"name": "Fox", "kind": "foxess_h3"})
    assert r["data_schema"]({"host": "10.0.0.70"})["model"] == "h3"          # the profile's own model is the default
    f = mkflow(mgr)
    r = await f.async_step_add_battery({"name": "Victron", "kind": "victron_gx_ess"})
    assert [str(k) for k in r["data_schema"].schema] == ["host", "port", "unit_id", "vebus_unit", "phases"]
    f = mkflow(mgr)
    r = await f.async_step_add_battery({"name": "HW", "kind": "homewizard_plugin_battery"})
    assert [str(k) for k in r["data_schema"].schema] == ["host", "battery_host"]
    mgr.probe = real_probe
    print("fields    :", sv["connection"])

    # ---- batteries through another integration's entities with a strategy of their own (#450, #452, #462)
    f = mkflow(mgr)
    r = await f.async_step_add_battery({"name": "Powerwall", "kind": "tesla_powerwall"})
    assert r["step_id"] == "entity_details" and "Tesla Fleet" in r["description_placeholders"]["help"], r
    keys = [str(k) for k in r["data_schema"].schema]
    assert "e_reserve" in keys and "invert_power" not in keys, keys
    r = await f.async_step_entity_details({"capacity_wh": 13500, "max_charge_w": 5000, "max_discharge_w": 5000, "min_soc": 20,
                                           "e_soc": "sensor.pw_charge", "e_power": "sensor.pw_power", "e_reserve": "number.pw_reserve"})
    pw = mgr.devices["powerwall"]
    assert r["type"] == "create_entry" and pw["driver"] == "tesla_powerwall" and pw["mode_map"] == {} and pw["power_control"] is False, pw
    f = mkflow(mgr)
    r = await f.async_step_add_battery({"name": "GoodWe", "kind": "goodwe"})
    sign = next(k for k in r["data_schema"].schema if str(k) == "invert_power")
    assert sign.default() is True                    # its battery power is + discharging (#763)
    r = await f.async_step_entity_details({"capacity_wh": 10000, "max_charge_w": 5000, "max_discharge_w": 5000, "min_soc": 10,
                                           "e_soc": "sensor.gw_soc", "e_power": "sensor.gw_power", "e_mode": "select.gw_mode",
                                           "e_set_power": "number.gw_eco_power"})
    assert r["step_id"] == "battery_modes" and [str(k) for k in r["data_schema"].schema] == ["mm_auto", "mm_charge", "mm_discharge", "mm_hold"], r
    r = await f.async_step_battery_modes({"mm_auto": "general", "mm_charge": "eco_charge", "mm_discharge": "eco_discharge", "mm_hold": "eco_discharge"})
    gw = mgr.devices["goodwe"]
    assert r["type"] == "create_entry" and gw["driver"] == "goodwe_entities", gw
    assert device_from_dict(gw).extra["strategy"] == "goodwe"
    # an EcoFlow through EcoFlow-Cloud: monitor only, its level alone is needed, no modes asked (#659)
    f = mkflow(mgr)
    r = await f.async_step_add_battery({"name": "DELTA Pro 3", "kind": "ecoflow_cloud_delta_pro_3"})
    assert r["step_id"] == "entity_details" and "EcoFlow-Cloud" in r["description_placeholders"]["help"], r
    r = await f.async_step_entity_details({"capacity_wh": 4096, "max_charge_w": 3000, "max_discharge_w": 4000, "min_soc": 10,
                                           "e_soc": "sensor.dp3_level", "e_total_in": "sensor.dp3_in", "e_total_out": "sensor.dp3_out"})
    dp = mgr.devices["delta_pro_3"]
    assert r["type"] == "create_entry" and dp["driver"] == "ecoflow_cloud_entities" and dp["mode_map"] == {}, dp
    assert device_from_dict(dp).caps.supported_modes == frozenset({Mode.AUTO})
    print("entities  :", pw["driver"], gw["driver"], dp["driver"])

    srv.close(); await srv.wait_closed()
    print("ALL FLOWS OK")

asyncio.run(main())
