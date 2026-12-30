"""The batteries of #450-#468 through the real manager: each profile builds its own driver, HomeWizard tokens are kept by
HomePower (never in the battery's settings), and a battery's password is never sent to the panel, a backup or diagnostics."""
import _home  # noqa: F401 - sets up the paths first
import asyncio
import dataclasses
import sys

import custom_components.homepower.manager as M
from custom_components.homepower.core.models import Actual
from custom_components.homepower.core.serde import device_from_dict

M.async_get_clientsession = lambda hass: None          # (no web session needed: nothing is contacted)

CONN = {
    "alphaess": {"host": "10.0.0.1"}, "huawei_luna2000": {"host": "10.0.0.2"}, "marstek_venus": {"host": "10.0.0.3", "model": "e_v3"},
    "solis_hybrid": {"host": "10.0.0.4"}, "zonneplan_nexus": {"host": "10.0.0.4"}, "sungrow_sh": {"host": "10.0.0.5"},
    "solax_hybrid": {"host": "10.0.0.6"}, "foxess_h1": {"host": "10.0.0.7"}, "foxess_h3": {"host": "10.0.0.7"},
    "victron_gx_ess": {"host": "10.0.0.8", "phases": "3"}, "sunsynk_hybrid": {"host": "10.0.0.9"},
    "solaredge_storedge": {"host": "10.0.0.10"}, "sigenergy": {"host": "10.0.0.16"}, "zendure_solarflow": {"host": "10.0.0.11"},
    "sessy": {"host": "10.0.0.12", "username": "abc", "password": "pw"}, "indevolt": {"host": "10.0.0.13"},
    "homewizard_plugin_battery": {"host": "10.0.0.14"}, "hoymiles_ms_a2": {"device_id": "hm1"}, "hoymiles_hibattery": {"device_id": "hm2"},
}
CLASSES = {"alphaess": "AlphaEssDriver", "huawei_luna2000": "HuaweiDriver", "marstek_venus": "MarstekDriver", "solis_hybrid": "SolisDriver",
           "zonneplan_nexus": "SolisDriver", "sungrow_sh": "SungrowDriver", "solax_hybrid": "SolaxDriver", "foxess_h1": "FoxEssDriver",
           "foxess_h3": "FoxEssDriver", "victron_gx_ess": "VictronDriver", "sunsynk_hybrid": "SunsynkDriver",
           "solaredge_storedge": "SolarEdgeDriver", "sigenergy": "SigenergyDriver", "zendure_solarflow": "ZendureDriver", "sessy": "SessyDriver",
           "indevolt": "IndevoltDriver", "homewizard_plugin_battery": "HomeWizardBatteryDriver", "hoymiles_ms_a2": "HoymilesDriver",
           "hoymiles_hibattery": "HoymilesDriver", "tesla_powerwall": "PowerwallDriver",
           "apsystems_ezhi": "EzhiDriver"}

LOADED = set(sys.modules)          # what importing HomePower alone loads

async def main():
    h = await _home.Home().start(batteries=())
    mgr, coord = h.mgr, h.coord
    try:
        # their modules are loaded with the integration, off the event loop: Home Assistant reports a late one as a blocking call (#854)
        late = [d for d, (cls, _needs) in M.VENDOR_DRIVERS.items() if cls.__module__ not in LOADED]
        assert late == [], late
        # every profile builds its own driver
        for kind, conn in {**CONN, "apsystems_ezhi": {"host": "10.0.0.18"}}.items():
            cfg = device_from_dict({"device_id": kind, "name": kind, "kind": kind, "capacity_wh": 5000, "max_charge_w": 2000,
                                    "max_discharge_w": 2000, "connection": conn})
            a = mgr.make_adapter(cfg)
            assert type(a.driver).__name__ == CLASSES[kind], (kind, a)
            await a.close()
        pw = device_from_dict({"device_id": "pw", "name": "PW", "kind": "tesla_powerwall", "capacity_wh": 13500, "max_charge_w": 5000, "max_discharge_w": 5000,
                               "entities": {"soc": "sensor.c", "power": "sensor.p", "reserve": "number.r"}})
        a = mgr.make_adapter(pw)
        assert type(a.driver).__name__ == "PowerwallDriver" and a.driver.orig is None
        a.driver.remember({"reserve": 20, "held": "hold"})
        await asyncio.sleep(0)
        assert mgr.ecoflow_orig["pw"]["reserve"] == 20                     # kept across a restart, as EcoFlow's are
        gw = device_from_dict({"device_id": "gw", "name": "GW", "kind": "goodwe", "capacity_wh": 10000, "max_charge_w": 5000,
                               "max_discharge_w": 5000, "entities": {"soc": "sensor.s", "power": "sensor.p", "mode": "select.m",
                                                                     "set_power": "number.e"},
                               "mode_map": {"auto": "general", "charge": "eco_charge", "discharge": "eco_discharge", "hold": "eco_discharge"}})
        assert type(mgr.make_adapter(gw)).__name__ == "HaEntityAdapter" and gw.extra["strategy"] == "goodwe"
        # Zendure through Zendure-HA (#501): its own driver, its settings kept, and Zendure-HA's power manager found in the registry
        from homeassistant.helpers import entity_registry as er
        zh = device_from_dict({"device_id": "zh", "name": "Hyper", "kind": "zendure_ha", "capacity_wh": 2000, "max_charge_w": 1200,
                               "max_discharge_w": 1200, "entities": {"soc": "sensor.s", "charge": "sensor.c", "discharge": "sensor.d",
                                                                     "ac_mode": "select.m", "input_limit": "number.i", "output_limit": "number.o"}})
        a = mgr.make_adapter(zh)
        assert type(a.driver).__name__ == "ZendureHaDriver" and a.driver.orig is None
        a.driver.remember({"ac_mode": "output", "input_limit": 0, "output_limit": 100})
        await asyncio.sleep(0)
        assert mgr.ecoflow_orig["zh"]["output_limit"] == 100
        assert a.driver._manager_mode() is None                             # Zendure-HA not set up: nothing to check
        from homeassistant.helpers import device_registry as dr
        ce = h.hass.config_entries                                         # (what newer releases ask of it while loading them)
        for name, fn in (("async_wait_initialized", lambda: asyncio.sleep(0)), ("async_get_entry", lambda i: None),
                         ("async_get_known_entry", lambda i: None), ("async_entries", lambda *a, **k: [])):
            if not hasattr(ce, name):
                setattr(ce, name, fn)
        for mod, loaded in ((dr, "devices"), (er, "entities")):      # the device registry first: the entity registry needs it
            try:
                got = mod.async_get(h.hass)
            except Exception:  # noqa: BLE001 - newer releases set each registry up before it can be had
                mod.async_setup(h.hass)
                got = mod.async_get(h.hass)
            if not hasattr(got, loaded):
                await got.async_load()                                      # (the harness makes them without loading them)
        reg = er.async_get(h.hass)
        op = reg.async_get_or_create("select", "zendure_ha", "zendure_manager_operation", suggested_object_id="zendure_manager_operation")
        h.hass.states.async_set(op.entity_id, "smart")
        a.driver._manager, a.driver._manager_looked = None, None        # (looked for before it was made: look again now)
        assert a.driver._manager_eid() == op.entity_id and a.driver._manager_mode() == "smart"
        await a.close()

        # HomeWizard tokens: paired ones kept by HomePower, a P1 meter paired on the IHD tab used as it is
        assert mgr._hw_token("10.0.0.14") is None
        mgr.ihd_conf["homewizard"] = [{"serial": "x", "host": "10.0.0.14", "token": "IHDTOKEN"}, "junk"]
        assert mgr._hw_token("10.0.0.14") == "IHDTOKEN"
        mgr._keep_hw_token("10.0.0.15", "BATTOKEN")
        await asyncio.sleep(0)
        assert mgr._hw_token("10.0.0.15") == "BATTOKEN" and mgr.hw_tokens == {"10.0.0.15": {"token": "BATTOKEN"}}
        mgr.ihd_conf = {}
        assert mgr._hw_token("10.0.0.14") is None
        mgr._keep_hw_token("10.0.0.16", "TMP")
        mgr._keep_hw_token("10.0.0.16", "")                # refused by the device (#483): forgotten
        mgr._keep_hw_token("10.0.0.17", "")                # (never kept: nothing to do)
        await asyncio.sleep(0)
        assert "10.0.0.16" not in mgr.hw_tokens and "10.0.0.17" not in mgr.hw_tokens
        await mgr._save()
        again = type(mgr)(h.hass)
        await again.async_load()
        assert again.hw_tokens == {"10.0.0.15": {"token": "BATTOKEN"}}

        # a Sunsynk as the zero-import battery: it does that by itself, and each power sent wears its memory (#1199)
        sun, other = "sunsynk_hybrid", "victron_gx_ess"
        given, was, own = [], coord.adapters, coord.settings
        coord.adapters = [mgr.make_adapter(device_from_dict({"device_id": k, "name": k, "kind": k, "capacity_wh": 5000, "max_charge_w": 2000,
                                                             "max_discharge_w": 2000, "connection": CONN[k]})) for k in (sun, other)]
        for a in coord.adapters:
            a.read = lambda: asyncio.sleep(0, Actual(online=False))
        import custom_components.homepower.coordinator as C
        real = C.compute
        C.compute = lambda w, *a, **k: given.append(w.settings.zero_import_device) or real(w, *a, **k)
        for did in (sun, other):
            coord.settings = dataclasses.replace(own, engine=dataclasses.replace(own.engine, zero_import_device=did))
            await coord.async_refresh()
        C.compute, coord.settings = real, own
        for a in coord.adapters:
            await a.close()
        coord.adapters = was
        assert given == [None, other], given
        # a battery's password: kept, never shown
        await mgr.save_device({"device_id": "sessy", "name": "Sessy", "kind": "sessy", "capacity_wh": 5000, "max_charge_w": 2200,
                               "max_discharge_w": 1700, "connection": {"host": "10.0.0.12", "username": "abc", "password": "pw"}})
        shown = next(d for d in mgr.public_devices() if d["device_id"] == "sessy")
        assert shown["connection"]["password"] == "" and shown["connection"]["secret_saved"] is True, shown
        kept = mgr._with_saved_secret({"device_id": "sessy", "connection": {"host": "10.0.0.12", "username": "abc", "password": ""}})
        assert kept["connection"]["password"] == "pw"
        exported = mgr.export_all({})
        assert next(d for d in exported["devices"] if d["device_id"] == "sessy")["connection"]["password"] == ""
        await coord.async_refresh()
        diag = coord.diagnostics()
        assert diag["sessy"]["connection"]["password"] == "***", diag["sessy"]

        # a deleted HomeWizard battery's paired tokens go with it (#486), unless another battery uses that address
        hw = {"kind": "homewizard_plugin_battery", "capacity_wh": 2700, "max_charge_w": 800, "max_discharge_w": 800}
        await mgr.save_device({**hw, "device_id": "hw1", "name": "HW1", "connection": {"host": "10.0.0.20", "battery_host": "10.0.0.21"}})
        await mgr.save_device({**hw, "device_id": "hw2", "name": "HW2", "connection": {"host": "10.0.0.20"}})
        for host in ("10.0.0.20", "10.0.0.21"):
            mgr._keep_hw_token(host, "T" + host[-1])
        await mgr.delete_device("hw1")
        assert "10.0.0.21" not in mgr.hw_tokens and mgr.hw_tokens["10.0.0.20"] == {"token": "T0"}     # (hw2's meter stays)
        await mgr.delete_device("hw2")
        assert "10.0.0.20" not in mgr.hw_tokens and mgr.hw_tokens == {"10.0.0.15": {"token": "BATTOKEN"}}
    finally:
        await h.stop()
    print("VENDOR BATTERIES OK")


asyncio.run(main())
