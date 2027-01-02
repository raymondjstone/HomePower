"""The debug file and the copy-debug text promise: no keys, serial numbers or addresses. Check it with a battery that fails,
because error messages are where addresses end up."""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

import asyncio, json, tempfile
import conftest  # noqa: F401
import _harness  # noqa: F401 - Python 3.12+ server shutdown (see _harness.py)
from homeassistant.core import HomeAssistant
from homeassistant.config_entries import ConfigEntry
from homeassistant.util import dt as dt_util
from custom_components.homepower.manager import HomePowerManager
from custom_components.homepower.coordinator import HomePowerCoordinator

ENTITIES = ["washer_secret", "dryer_secret", "cuts_secret"]   # entity ids: never in the debug file (#406)
SECRETS = ["10.1.2.3", "AKSECRET9876", "SKSECRET5432", "BKSERIAL0001", "AZVSERIAL777"]   # the last: an Anker serial, kept since discovery


async def main():
    dt_util.set_default_time_zone(dt_util.get_time_zone("Europe/London"))
    tmp = tempfile.mkdtemp(); hass = HomeAssistant(tmp); hass.config.config_dir = tmp
    entry = ConfigEntry(data={}, disabled_by=None, discovery_keys={}, domain="homepower", entry_id="e1", minor_version=1,
                        options={"appliance_energy_entities": "sensor.washer_secret, sensor.dryer_secret", "outage_calendar": "calendar.cuts_secret"},
                        pref_disable_new_entities=False, pref_disable_polling=False, source="user", subentries_data=[],
                        title="HomePower", unique_id="homepower", version=1)
    mgr = HomePowerManager(hass); await mgr.async_load()
    coord = HomePowerCoordinator(hass, entry, mgr, *mgr.build()); mgr.coordinator = coord
    import custom_components.homepower.manager as M
    M.async_get_clientsession = lambda _h: None       # (no web session here: its reads are made to fail below anyway)
    mgr.devices["anker"] = {"device_id": "anker", "name": "Anker", "kind": "anker_e5000_pro", "control_enabled": True, "capacity_wh": 10000,
                            "max_charge_w": 3000, "max_discharge_w": 3000, "min_soc": 10, "connection": {"host": "10.1.2.3", "port": 1, "unit_id": 1, "serial": "AZVSERIAL777"}}
    mgr.devices["eco"] = {"device_id": "eco", "name": "Eco", "kind": "ecoflow_stream_ultra_x", "control_enabled": True, "capacity_wh": 5000,
                          "max_charge_w": 2300, "max_discharge_w": 0, "min_soc": 10,
                          "connection": {"sn": "BKSERIAL0001", "access_key": "AKSECRET9876", "secret_key": "SKSECRET5432", "region": "eu"}}
    from custom_components.homepower.core.serde import device_from_dict, device_to_dict
    mgr.devices["eco"] = device_to_dict(device_from_dict(mgr.devices["eco"]))     # (saved as the panel saves it)
    # a plug-in solar meter followed by its MAC address (#503): an id of the home's hardware, hidden like a serial
    from custom_components.homepower.core.meters import meter_from_dict
    mgr.meters["zsol"] = meter_from_dict({"meter_id": "zsol", "name": "Solar", "kind": "zendure_solarflow_solar",
                                          "connection": {"host": "10.1.2.3", "serial": "ZSERIAL55", "mac": "A1B2C3D4E5F6"}})
    SECRETS.append("A1B2C3D4E5F6")
    mgr.devices["hoy"] = {"device_id": "hoy", "name": "Hoy", "kind": "hoymiles_ms_a2", "control_enabled": False, "capacity_wh": 5000,
                          "max_charge_w": 1000, "max_discharge_w": 1000, "min_soc": 10, "connection": {"device_id": "HMSERIAL9001"}}
    SECRETS.append("HMSERIAL9001")                     # a Hoymiles' id from its MQTT topics: its serial
    mgr.devices["hwb"] = {"device_id": "hwb", "name": "HWB", "kind": "homewizard_plugin_battery", "control_enabled": False, "capacity_wh": 2700,
                          "max_charge_w": 800, "max_discharge_w": 800, "min_soc": 10, "connection": {"host": "p1-secret.lan", "battery_host": "hwbat-secret.lan"}}
    SECRETS.extend(["p1-secret.lan", "hwbat-secret.lan"])       # host names, not only IP addresses
    coord.set_config(*mgr.build())
    # make errors that mention the secrets, the way a failing library or server might
    for a in coord.adapters:
        if a.config.device_id == "eco":
            async def boom(*_a, **_k):
                raise RuntimeError("cannot reach EcoFlow: sn=BKSERIAL0001 key=AKSECRET9876 secret=SKSECRET5432 at 10.1.2.3")
            a.driver.api.quota = boom
    for _ in range(2):
        await coord.async_refresh()
    coord._log("anker", "apply failed: Connection to 10.1.2.3:1 refused (AZVSERIAL777)")
    for a in coord.adapters:
        st = coord._snap.devices.get(a.config.device_id)
        if st:
            st.last_error = "failed for BKSERIAL0001 at 10.1.2.3 with AKSECRET9876"
    coord._log("hwb", "cannot reach the battery at hwbat-secret.lan")        # an error naming a battery's own host name

    # a raw reading naming a pack's serial in EcoFlow's camelCase (packSn, bmsSn): left out like "sn" and "serial" are
    for a in coord.adapters:
        if a.config.device_id == "eco":
            a.driver.last_quota = {"packSn": "PACKSERIAL42", "bmsSn": "BMSSERIAL43", "bpSoc": 50}
    SECRETS.extend(["PACKSERIAL42", "BMSSERIAL43"])
    bundle = json.dumps(coord.debug_bundle(), default=str)
    assert not mgr.unusable and len(coord.adapters) == 4, mgr.unusable    # (all built: the cloud EcoFlow too)    # (both built: the cloud EcoFlow too)
    assert "\"bpSoc\": 50" in bundle, "the other raw readings are still there"
    leaks = [s for s in SECRETS + ENTITIES if s in bundle]
    import re
    for sec in SECRETS:
        for m in re.finditer(re.escape(sec), bundle):
            print("   LEAK", sec, "in:", bundle[max(0, m.start() - 70):m.end() + 30])
            break
    print("debug file leaks:", leaks or "none", "|", len(bundle), "bytes")
    # the on-screen diagnostics show the user's own address and serial (they are troubleshooting), but never keys
    diag = json.dumps(coord.scrub(coord.diagnostics()), default=str)
    leaks2 = [s for s in ("AKSECRET9876", "SKSECRET5432") if s in diag]
    print("diagnostics (on screen) leaks keys:", leaks2 or "none")
    assert not leaks and not leaks2, (leaks, leaks2)
    # Home Assistant's own diagnostics download (Settings > Devices & services > HomePower > Download diagnostics)
    from custom_components.homepower import diagnostics
    from custom_components.homepower.runtime import HomePowerData
    entry.runtime_data = HomePowerData(mgr, coord)
    downloaded = json.dumps(await diagnostics.async_get_config_entry_diagnostics(hass, entry), default=str)
    leaks3 = [s for s in SECRETS if s in downloaded]
    print("diagnostics (download) leaks:", leaks3 or "none")
    assert not leaks3, leaks3
    # a version number or a short dotted value is not an address
    assert "1.2.3.4x" in coord.scrub("v1.2.3.4x", strict=True)
    # the Octopus integration's entities are named after the supply number, the meter's serial, the account or the device (#1451)
    for ent, kept in (("event.octopus_energy_electricity_21l1234567_1200012345678_current_day_rates", "event.octopus_energy_electricity_<hidden>_current_day_rates"),
                      ("sensor.octopus_energy_gas_e6s12345612345_7712345678_previous_cost", "sensor.octopus_energy_gas_<hidden>_previous_cost"),
                      ("calendar.octopus_energy_a_1a2b3c4d_octoplus_saving_sessions", "calendar.octopus_energy_<hidden>_octoplus_saving_sessions"),
                      ("binary_sensor.octopus_energy_00000000_0009_4000_8020_000000012345_intelligent_dispatching", "binary_sensor.octopus_energy_<hidden>_intelligent_dispatching")):
        assert coord.scrub(f"'{ent}' is not there", strict=True) == f"'{kept}' is not there" and coord.scrub(ent) == ent
    coord.apply_settings({"rates_entity": "event.octopus_energy_electricity_21l1234567_1200012345678_current_day_rates"})
    assert "1200012345678" not in json.dumps(await diagnostics.async_get_config_entry_diagnostics(hass, entry), default=str)
    print("E2E10 OK")


asyncio.run(main())
