"""Battery catalogue: which models HomePower can drive, and how it connects to them.

HomePower talks to the batteries directly; it does not use (or need) any other Home Assistant
integration. The open-source Anker and EcoFlow integrations were used only as a reference for the
protocols (register map / API) that the devices speak.

  anker_modbus    Anker SOLIX over local Modbus TCP (Solarbank Max/Max AC, XE/XE AC, E5000 Pro, Power Dock, X1)
  ecoflow_stream  EcoFlow STREAM family over EcoFlow's own developer API (Access Key + Secret Key)
  apsystems_ezhi  APsystems EZHI over its local HTTP API (Local Mode)
  alphaess, huawei, marstek, solis, sungrow, solax, foxess, victron, sunsynk, solaredge, sigenergy
                  inverters and batteries over their own Modbus TCP register maps (drivers/<name>.py)
  zendure, sessy, indevolt, homewizard_battery
                  batteries over their own local HTTP APIs
  hoymiles        Hoymiles micro-storage over the S-Miles MQTT service, through Home Assistant's MQTT
  tesla_powerwall, anker_solix_cloud, goodwe_entities, zendure_ha, ecoflow_cloud_entities
                  batteries through another Home Assistant integration's entities, each with a strategy of its own
  entities        Advanced: any other battery, via Home Assistant entities you choose

HA-free and JSON-serialisable (sent to the panel).
"""
from __future__ import annotations
from typing import Any

from .models import Mode

A, C, D, H = Mode.AUTO.value, Mode.CHARGE.value, Mode.DISCHARGE.value, Mode.HOLD.value
ALL_MODES = [A, C, D, H]


def _f(k: str, label: str, domains: list[str], req: bool = False, rx: str = "") -> dict[str, Any]:
    return {"k": k, "label": label, "domains": list(domains), "req": req, "keys": [], "rx": rx, "hint": ""}


def _m(k: str, label: str, entity: str, rx: str = "", optional: bool = False) -> dict[str, Any]:
    return {"k": k, "label": label, "entity": entity, "rx": rx, "optional": optional}


def _net(port: int, unit: int | None = None) -> list[dict[str, Any]]:
    """An address, a port and (for Modbus) a unit id."""
    out = [{"k": "host", "label": "IP address", "type": "text", "req": True},
           {"k": "port", "label": "Port", "type": "number", "req": False, "default": port}]
    return out + ([{"k": "unit_id", "label": "Modbus unit ID", "type": "number", "req": False, "default": unit}] if unit is not None else [])


def _sel(k: str, label: str, default: str, options: list[tuple[str, str]]) -> dict[str, Any]:
    return {"k": k, "label": label, "type": "select", "req": True, "default": default,
            "options": [{"value": v, "label": t} for v, t in options]}


# Connection fields per driver (what the setup form asks for).
DRIVERS: dict[str, dict[str, Any]] = {
    "anker_modbus": {
        "modes": ALL_MODES,
        "connection": [
            {"k": "host", "label": "IP address of the battery", "type": "text", "req": True},
            {"k": "port", "label": "Modbus TCP port", "type": "number", "req": False, "default": 502},
            {"k": "unit_id", "label": "Modbus unit ID", "type": "number", "req": False, "default": 1},
        ],
        "discover": "network",   # can scan the LAN
        "setup_help": (
            "In the Anker app open the device > Settings > Three-Party Control Settings and switch on "
            "Modbus TCP. HomePower then finds the battery on your network and reads it directly. "
            "The battery accepts one controlling Modbus client, so switch off any other integration or tool "
            "that talks to it over Modbus (for example Anker's own Home Assistant integration)."
        ),
    },
    "ecoflow_stream": {
        "modes": [A, C, H],
        "power_control": False,   # Charge = raise the backup reserve; the battery charges at its own rate
        "connection": [
            {"k": "region", "label": "Region", "type": "select", "req": True, "default": "eu",
             "options": [{"value": "eu", "label": "Europe (api-e.ecoflow.com)"}, {"value": "america", "label": "Americas (api-a.ecoflow.com)"}, {"value": "global", "label": "Other / global (api.ecoflow.com)"}]},
            {"k": "access_key", "label": "Access Key", "type": "text", "req": True},
            {"k": "secret_key", "label": "Secret Key", "type": "password", "req": True},
            {"k": "sn", "label": "Device", "type": "device", "req": True},
        ],
        "discover": "account",   # lists the devices on the account
        "setup_help": (
            "Create an Access Key and Secret Key at developer.ecoflow.com (sign in with your EcoFlow account), "
            "then HomePower lists the batteries on your account. No other integration is needed."
        ),
    },
    "ecoflow_modbus": {
        "modes": ALL_MODES,
        "connection": [
            {"k": "host", "label": "IP address of the battery", "type": "text", "req": True},
            {"k": "port", "label": "Modbus TCP port", "type": "number", "req": False, "default": 502},
            {"k": "unit_id", "label": "Modbus unit ID", "type": "number", "req": False, "default": 1},
            {"k": "reverse_sign", "label": "Reverse the charge/discharge sign", "type": "bool", "req": False},
        ],
        "discover": None,
        "setup_help": (
            "In the EcoFlow app open the STREAM system > Energy management > Device integration > Third-party control "
            "and switch on Modbus TCP (it is off by default; the entry is not on the combined System settings page). "
            "HomePower then reads the battery every few seconds and sets its power in watts, directly on your network. "
            "Do not change the same setting in the app and in HomePower at the same time."
        ),
    },
    "apsystems_ezhi": {
        "modes": ALL_MODES,
        "form": "fields",        # its connection fields only: the panel's and Configure's plain form
        "connection": [
            {"k": "host", "label": "IP address of the EZHI", "type": "text", "req": True},
            {"k": "port", "label": "Port", "type": "number", "req": False, "default": 80},
        ],
        "discover": None,
        "setup_help": (
            "In the AP EasyPower app switch the EZHI to Local Mode (the local API answers only then). HomePower then reads it "
            "every few seconds and sets its power in watts, directly on your network. In Local Mode the EZHI has no energy "
            "management of its own: on Auto it holds 0 W, so to have it cover the house choose it as the zero-import battery in Settings."
        ),
    },
    **{k: {"form": "fields", "discover": None, **v} for k, v in {
        "alphaess": {"modes": ALL_MODES, "connection": _net(502, 85), "setup_help": (
            "Connect the AlphaESS inverter to your network by LAN and switch Modbus TCP on (AlphaCloud > System > Settings, or ask the "
            "installer). Its unit id is 85. HomePower takes over with the inverter's own dispatch command, which it renews every minute "
            "while it holds the battery: if HomePower stops, the inverter goes back to its own settings within minutes.")},
        "huawei": {"modes": ALL_MODES, "connection": _net(502, 1), "setup_help": (
            "Use the Smart Dongle (SDongleA): in FusionSolar switch Modbus TCP on for it (Settings > Communication configuration > "
            "Dongle parameter settings > Modbus TCP > Enable (unrestricted)), or ask the installer. Unit id 1 (some setups: 0 or 16). "
            "Only one Modbus client at a time: switch off any other integration that talks to it over Modbus.")},
        "marstek": {"modes": ALL_MODES, "connection": _net(502, 1) + [_sel("model", "Model", "e_v12", [
                ("e_v12", "Venus E v1/v2"), ("e_v3", "Venus E v3 / E Max"), ("a", "Venus A"), ("d", "Venus D")])], "setup_help": (
            "Connect a Modbus TCP gateway (an Elfin-EW11 or similar) to the Venus's RS485 port, or switch on the Venus E v3's own "
            "Modbus TCP. HomePower switches the battery to RS485 control while it holds it and back to its own mode on Auto.")},
        "solis": {"modes": [A, C, D], "connection": _net(502, 1), "setup_help": (
            "Connect a Modbus TCP gateway (an Elfin-EW11 or a Solis-compatible logger with Modbus TCP) to the inverter's COM port. "
            "HomePower uses the inverter's remote-control charge and discharge, which stop by themselves 5 minutes after the last "
            "command. Solis's own modes keep the battery otherwise, so there is no Hold.")},
        "sungrow": {"modes": ALL_MODES, "connection": _net(502, 1), "setup_help": (
            "Use the WiNet-S dongle's LAN port or the inverter's own LAN port (the WiNet-S Wi-Fi link does not answer Modbus on most "
            "firmware). Port 502, unit id 1. HomePower puts the inverter in its forced (external) EMS mode while it holds the "
            "battery and puts back the EMS mode it had on Auto.")},
        "solax": {"modes": ALL_MODES, "connection": _net(502, 1), "setup_help": (
            "Use the inverter's LAN port, or a Modbus TCP gateway on its COM port (the Pocket Wi-Fi dongle does not answer Modbus "
            "TCP). HomePower uses Remote Control mode, which ends by itself 3 minutes after the last command.")},
        "foxess": {"modes": ALL_MODES, "connection": _net(502, 247) + [_sel("model", "Model", "h1", [
                ("h1", "H1 / AC1 / AIO-H1 (single-phase)"), ("h3", "H3 / AC3 / AIO-H3 (three-phase)")])], "setup_help": (
            "Use the inverter's LAN port (Modbus TCP, unit id 247), or a Modbus TCP gateway on its RS485 port. HomePower uses "
            "the inverter's remote control, which ends by itself 5 minutes after the last command.")},
        "victron": {"modes": ALL_MODES, "connection": _net(502, 100) + [
                {"k": "vebus_unit", "label": "Unit id of the inverter (VE.Bus)", "type": "number", "req": False, "default": 227},
                _sel("phases", "Phases", "1", [("1", "Single-phase"), ("3", "Three-phase")])], "setup_help": (
            "Switch Modbus TCP on in the GX device (Settings > Services > Modbus TCP) and look up the VE.Bus inverter's unit id on "
            "its \"Available services\" page (often 227 or 228). ESS must be set up. HomePower sets ESS mode 3 (external control) "
            "and the grid setpoint per phase, every few seconds; on Auto it puts back the ESS mode it had.")},
        "sunsynk": {"modes": ALL_MODES, "connection": _net(502, 1) + [_sel("model", "Model", "auto", [
                ("auto", "Detect"), ("single", "Single-phase hybrid"), ("three", "Three-phase hybrid (low voltage)")])], "setup_help": (
            "Connect a Modbus TCP gateway (an Elfin-EW11, a USR-TCP232...) to the inverter's RS485 / BMS-485 port. HomePower steers "
            "the battery by rewriting the program (System Mode) slot in force, and on Auto puts every setting it changed back as it "
            "was. Only one tool may write to the inverter: stop the Sunsynk add-on or a Solarman integration writing at the same time.")},
        "solaredge": {"modes": ALL_MODES, "connection": _net(1502, 1), "setup_help": (
            "Switch Modbus TCP on in SetApp (Commissioning > Site communication > Modbus TCP: port 1502 on newer inverters, 502 on "
            "older ones). HomePower uses the storage remote-control mode and puts back the inverter's own storage settings on Auto.")},
        "sigenergy": {"modes": ALL_MODES, "connection": _net(502, 247), "setup_help": (
            "Switch the Modbus TCP server on for the Sigenergy system (Sigen app, or ask the installer). HomePower talks to the "
            "plant (unit id 247), which stands for all its inverters and batteries, and steers it with Remote EMS: on Auto it "
            "puts back remote EMS, its control mode and limits as they were, so the system's own EMS mode applies again.")},
        "zendure": {"modes": ALL_MODES, "connection": _net(80), "setup_help": (
            "Switch the SolarFlow's local API on first: in the Zendure app add HEMS for the device, then leave HEMS again (newer "
            "firmware keeps the local API off until then). HEMS must stay off: with HEMS on, the device's own loop overrides "
            "HomePower within seconds. Once its local API is on, HomePower finds a SolarFlow on your network by itself and offers "
            "it in Settings > Devices & services.")},
        "sessy": {"modes": ALL_MODES, "connection": _net(80) + [
                {"k": "username", "label": "Username (on the dongle)", "type": "text", "req": True},
                {"k": "password", "label": "Password (on the dongle)", "type": "password", "req": True}], "setup_help": (
            "The username and password are printed on the Sessy's dongle. HomePower switches the Sessy to its API strategy while it "
            "holds it, and back to the strategy it had on Auto.")},
        "indevolt": {"modes": ALL_MODES, "connection": _net(8080), "setup_help": (
            "In the Indevolt app switch the local API on and set it to HTTP (not HTTP Digest), and put the battery in Realtime mode "
            "(HomePower never changes the work mode itself: it is kept in the battery's flash). In Realtime mode the battery has no "
            "energy management of its own, so Auto stops it: choose it as the zero-import battery in Settings to have it cover the house.")},
        "homewizard_battery": {"modes": [A, C, H], "power_control": False, "connection": [
                {"k": "host", "label": "IP address of the P1 meter", "type": "text", "req": True},
                {"k": "battery_host", "label": "IP address of a battery (for its charge level)", "type": "text", "req": False}], "setup_help": (
            "The Plug-In Batteries are steered through the P1 meter they are linked to. Press the button on the P1 meter (and on "
            "the battery), then Test connection within 30 seconds: HomePower pairs with them over HomeWizard's local API v2 (a meter "
            "already paired on the IHD tab is used as it is).")},
        "hoymiles": {"modes": ALL_MODES, "connection": [
                {"k": "device_id", "label": "Device id (from its MQTT topics)", "type": "text", "req": True}], "setup_help": (
            "In the S-Miles Home app switch the MQTT service on for the battery and point it at the MQTT broker Home Assistant uses "
            "(MQTT must be set up in Home Assistant). The device id is the <id> in its homeassistant/sensor/<id>/quick/state topic.")},
    }.items()},
    # batteries driven through another Home Assistant integration's entities: the entity form, with a strategy of their own
    "tesla_powerwall": {
        "modes": [A, C, H], "power_control": False, "form": "entities", "connection": [],
        "fixed_sign": True,       # Tesla's battery power is always + discharging: the driver turns it round itself
        "entities": [
            _f("soc", "Percentage charged (%)", ["sensor"], True, r"percentage.?charged|charge|soc|battery.?level"),
            _f("power", "Battery power (W or kW, + discharging)", ["sensor"], True, r"battery.?power"),
            _f("reserve", "Backup reserve (number)", ["number"], True, r"backup.?reserve|reserve"),
            _f("mode", "Operation mode (select, optional)", ["select"], False, r"operation|mode"),
            _f("grid_charge", "Allow charging from grid (switch, optional)", ["switch"], False, r"grid.?charg|charg.*grid"),
            _f("grid", "Grid power (optional)", ["sensor"], False, r"grid.?power"),
            _f("solar", "Solar power (optional)", ["sensor"], False, r"solar.?power"),
        ],
        "mode_map": [],
        "setup_help": ("Set up Home Assistant's Tesla Fleet or Teslemetry integration first (Tesla's gateway no longer takes "
                       "settings locally), then pick its entities for the Powerwall here."),
    },
    "zendure_ha": {
        "modes": ALL_MODES, "form": "entities", "connection": [],
        "fixed_sign": True,       # power is charge power less discharge power: two sensors, each never negative
        "entities": [
            _f("soc", "Battery level (%)", ["sensor"], True, r"electric.?level|battery \(soc\)"),   # (not soc_status)
            _f("charge", "Battery charge power (W)", ["sensor"], True, r"output.?pack.?power|battery.?charge.?power"),
            _f("discharge", "Battery discharge power (W)", ["sensor"], True, r"pack.?input.?power|battery.?discharge.?power"),
            _f("ac_mode", "AC operation mode (select)", ["select"], True, r"ac.?mode|ac.?operation"),
            _f("input_limit", "AC input limit (number)", ["number"], True, r"input.?limit"),
            _f("output_limit", "Output limit (number)", ["number"], True, r"output.?limit"),
            _f("solar", "Solar input power (optional)", ["sensor"], False, r"solar.?input.?power"),
            _f("grid_in", "Grid input power (optional)", ["sensor"], False, r"grid.?input.?power"),
            _f("home_out", "Output home power (optional)", ["sensor"], False, r"output.?home.?power"),
        ],
        "mode_map": [],
        "setup_help": ("Set up Zendure's own Home Assistant integration (Zendure-HA) first, then choose the device under Auto-fill. "
                       "Set its Zendure Manager > Operation to Off: in any other mode its own power manager changes the limits "
                       "HomePower sets. Zendure-HA 2 (a pre-release) can only be read, not steered: use 1.4. Max charge and discharge: the device's (Hyper 2000 1200 / 1200 W, Hub 1200 and 2000 "
                       "0 / 1200 W: no charging from the grid)."),
    },
    "anker_solix_cloud": {
        "modes": [A, D, H], "form": "entities", "strategy": "anker_solix", "connection": [],
        "entities": [
            _f("soc", "State of charge (%)", ["sensor"], True, r"state.?of.?charge|soc|battery.?level"),
            _f("power", "Battery power (W, + charging)", ["sensor"], True, r"battery.*power|charging.?power"),
            _f("mode", "Usage mode (select)", ["select"], True, r"usage.?mode|mode"),
            _f("set_power", "System output preset (number)", ["number"], True, r"output.?preset|preset"),
        ],
        "mode_map": [
            _m("auto", "Auto (its own usage mode)", "mode", r"smart|self|auto|use_time|time"),
            _m("discharge", "Discharge (manual output)", "mode", r"manual"),
            _m("hold", "Hold (manual output at 0 W)", "mode", r"manual"),
        ],
        "setup_help": ("Set up the community Anker Solix integration (thomluther/ha-anker-solix) first, then pick its usage mode "
                       "and output preset entities here. Its readings come through Anker's cloud, about once a minute."),
    },
    "ecoflow_cloud_entities": {
        "modes": [A], "power_control": False, "form": "entities", "strategy": "ecoflow_cloud", "connection": [],
        "entities": [
            # the whole unit's level ("Battery Level", a Smart Home Panel's "Combined Battery Level"), never one pack's: not the main
            # pack alone, an extra battery ("Slave 1 Battery Level", given its own sensors in EcoFlow-Cloud 1.9) or a precise copy
            _f("soc", "Battery level (%)", ["sensor"], True,
               r"^(?!.*(main|slave.?\d*|extra).?battery.?level)(?!.*battery.?level.?.?.?(soc|precise)\b).*battery.?level"),
            _f("power", "Battery power (W, + charging; optional)", ["sensor"], False, r"battery.?power"),
            _f("storage_out", "Storage output power (W, + discharging; optional)", ["sensor"], False, r"storage.?output"),
            _f("total_in", "Total in power (optional)", ["sensor"], False, r"total.?in.?power"),
            _f("total_out", "Total out power (optional)", ["sensor"], False, r"total.?out.?power"),
            _f("solar", "Solar power (optional)", ["sensor"], False, r"total.?solar|solar.?in.?power|solar.?\(?1\)?.?in.?power|solar.?high"),
            _f("solar2", "Second solar input (optional)", ["sensor"], False,
               r"solar.?low|solar.?\(?2\)?.?in.?power|solar.?input.?power.?.?.?mppt.?2"),
        ],
        "mode_map": [],
        "setup_help": ("Set up the EcoFlow-Cloud integration (tolwi/hassio-ecoflow-cloud) first, then choose the device under "
                       "Auto-fill. HomePower only reads it: nothing is sent to it, and it keeps running its own way. Give the "
                       "battery power where it has one; otherwise HomePower works it out from the total in and out power."),
    },
    "goodwe_entities": {
        "modes": ALL_MODES, "form": "entities", "strategy": "goodwe", "connection": [],
        "sign_flipped": True,     # its battery power is + discharging: the form's box for that starts ticked (#763)
        "entities": [
            _f("soc", "Battery state of charge (%)", ["sensor"], True, r"battery.?state.?of.?charge|soc"),
            _f("power", "Battery power (W)", ["sensor"], True, r"battery.?power"),
            _f("mode", "Inverter operation mode (select)", ["select"], True, r"operation.?mode|work.?mode"),
            _f("set_power", "Eco mode power (%)", ["number"], True, r"eco.?mode.?power"),
            _f("target_soc", "Eco mode SoC (%)", ["number"], False, r"eco.?mode.?soc"),
        ],
        "mode_map": [
            _m("auto", "Auto (general)", "mode", r"general"),
            _m("charge", "Charge (eco charge)", "mode", r"eco.?charge"),
            _m("discharge", "Discharge (eco discharge)", "mode", r"eco.?discharge"),
            _m("hold", "Hold (eco discharge at 0 %)", "mode", r"eco.?discharge"),
        ],
        "setup_help": ("Set up the community GoodWe integration first (mletenay/home-assistant-goodwe-inverter, from HACS; it talks to "
                       "the inverter on your network), then pick its operation mode and eco mode entities here. The GoodWe "
                       "integration that comes with Home Assistant does not have the eco mode power, so it is not enough. The eco mode power is a percentage of the inverter's power, "
                       "so set the battery's max charge and discharge power right."),
    },
    "modbus_generic": {
        "modes": ALL_MODES,   # narrowed to Auto when the map is read-only
        "connection": [
            {"k": "host", "label": "IP address of the device", "type": "text", "req": True},
            {"k": "port", "label": "Modbus TCP port", "type": "number", "req": False, "default": 502},
            {"k": "unit_id", "label": "Modbus unit ID", "type": "number", "req": False, "default": 1},
            {"k": "map", "label": "Register map (JSON)", "type": "json", "req": False},
        ],
        "discover": None,
        "setup_help": (
            "Describe where the battery keeps its charge level and power as a small JSON register map "
            "(see the README). Without a setpoint and mode entry it is read-only: monitored, never controlled."
        ),
    },
    "entities": {
        "modes": ALL_MODES,
        "connection": [],
        "entities": [
            _f("soc", "State of charge (%)", ["sensor"], True, r"soc|state.?of.?charge|battery.?level"),
            _f("power", "Battery power (W, + charging)", ["sensor"], True, r"battery.*power|power"),
            _f("mode", "Operating mode (select)", ["select", "input_select"], True, r"mode|work|strateg"),
            _f("set_power", "Charge/discharge power setpoint", ["number", "input_number"], True, r"power|watt"),
            _f("set_power_discharge", "Discharge power setpoint, if it has its own (optional)", ["number", "input_number"]),
            _f("target_soc", "Target SOC (optional)", ["number", "input_number"], False, r"target|upper|max.*soc"),
            _f("reserve_soc", "Reserve SOC (optional)", ["number", "input_number"], False, r"reserve|backup|lower|min.*soc"),
            _f("protected", "Protection flag (optional)", ["binary_sensor"], False, r"protect|calibrat"),
        ],
        "mode_map": [
            _m("auto", "Auto / self-consumption", "mode", r"auto|self|smart|default"),
            _m("charge", "Charge", "mode", r"^(?!.*dis).*charg"),
            _m("discharge", "Discharge", "mode", r"discharg"),
            _m("hold", "Hold / idle", "mode", r"hold|idle|standby|stop|pause", optional=True),
        ],
        "setup_help": ("For batteries HomePower has no driver for: point it at the entities that read and control the battery. "
                       "Leave Hold unused where the battery has no such mode."),
    },
}

VENDORS: dict[str, dict[str, Any]] = {
    "Anker": {"regions": (
        "Works in every region: HomePower connects to the battery on your own network (Modbus TCP, no cloud). "
        "Grid feed-in is off by default in Italy, Spain, Thailand, Vietnam and the Philippines, which affects "
        "export/zero-import behaviour. The Anker app's Backup SOC, SOC calibration, Fast Charging and Storm Guard "
        "override commands sent by HomePower.")},
    "EcoFlow": {"regions": (
        "Pick the region of your EcoFlow account: Europe uses api-e.ecoflow.com, the Americas use api-a.ecoflow.com, anywhere else api.ecoflow.com. "
        "STREAM batteries have no charge or discharge power setpoint in EcoFlow's API, so HomePower offers Auto, Hold and "
        "Charge (on/off: the battery charges from the grid at its own rate up to the target) but never Discharge.")},
    "APsystems": {"regions": (
        "Works in every region: HomePower talks to the EZHI on your own network (its local API, no cloud). Its power limit is "
        "1200 W each way.")},
    "AlphaESS": {"regions": "Works in every region: HomePower talks to the inverter on your own network (Modbus TCP, no cloud)."},
    "FoxESS": {"regions": "Works in every region: HomePower talks to the inverter on your own network (Modbus TCP, no cloud)."},
    "GoodWe": {"regions": "Works wherever the community GoodWe integration (from HACS) does: it talks to the inverter on your own network."},
    "HomeWizard": {"regions": ("Works where HomeWizard sells the Plug-In Battery (the Netherlands, Belgium and nearby): it is "
                               "steered through the HomeWizard P1 meter on your own network, no cloud.")},
    "Hoymiles": {"regions": "Works in every region: the battery publishes to your own MQTT broker, no cloud."},
    "Huawei": {"regions": ("Works in every region: HomePower talks to the Smart Dongle on your own network (Modbus TCP). Grid "
                           "charging needs the inverter's grid-charge setting allowed by the installer where the grid code limits it.")},
    "Indevolt": {"regions": "Works in every region: HomePower talks to the battery on your own network (its local API, no cloud)."},
    "Marstek": {"regions": "Works in every region: HomePower talks to the battery over Modbus TCP on your own network."},
    "Sessy": {"regions": "Works in every region: HomePower talks to the Sessy's dongle on your own network (its local API, no cloud)."},
    "Sigenergy": {"regions": "Works in every region: HomePower talks to the Sigenergy system on your own network (Modbus TCP, no cloud)."},
    "SolarEdge": {"regions": "Works in every region: HomePower talks to the inverter on your own network (Modbus TCP, no cloud)."},
    "Solis": {"regions": ("Works in every region: HomePower talks to the inverter through a Modbus TCP gateway on your own network. "
                          "Zonneplan's Nexus battery is a Solis hybrid: the same settings apply.")},
    "SolaX": {"regions": "Works in every region: HomePower talks to the inverter on your own network (Modbus TCP, no cloud)."},
    "Sungrow": {"regions": "Works in every region: HomePower talks to the inverter on your own network (Modbus TCP, no cloud)."},
    "Sunsynk / Deye": {"regions": ("Works in every region: HomePower talks to the inverter through a Modbus TCP gateway on its RS485 "
                                   "port. Sunsynk, Deye, Sol-Ark (LV hybrids) and other rebadges share the register map.")},
    "Tesla": {"regions": ("Works wherever Tesla's cloud API does, through Home Assistant's Tesla Fleet or Teslemetry integration. "
                          "Charging from the grid is only allowed where the utility and Tesla allow it.")},
    "Victron": {"regions": "Works in every region: HomePower talks to the GX device on your own network (Modbus TCP, no cloud)."},
    "Zendure": {"regions": "Works in every region: HomePower talks to the SolarFlow on your own network (its local API, no cloud)."},
    "Other": {"regions": "Any battery that exposes a mode select and a power number in Home Assistant."},
}

_ANKER = ("Connects directly over Modbus TCP. Control uses the device's third-party control mode and a signed power "
          "setpoint; HomePower hands the battery back to its previous mode when no schedule applies.")
_EF = ("Uses EcoFlow's developer API. Auto = the battery's own settings, exactly as they were before HomePower changed them; Hold = backup reserve raised to the current charge level so the battery will "
       "not discharge (solar can still charge it); Charge = backup reserve raised to the target so it charges from the grid at its own "
       "rate (the power cannot be set, and it is not tested on hardware yet). Force discharge is not available.")
_EFC = ("Reads it through the EcoFlow-Cloud integration's entities: its charge level, battery power and solar, for the house "
        "figures, plans and reports. Monitor only: HomePower never sends it anything, so it keeps running on its own settings. "
        "Not verified on hardware by HomePower yet.")


def _p(pid: str, vendor: str, label: str, driver: str, notes: str = "", **extra: Any) -> dict[str, Any]:
    return {"id": pid, "vendor": vendor, "label": label, "driver": driver, "notes": notes, **extra}


PROFILES: list[dict[str, Any]] = [
    _p("anker_solarbank_max_ac", "Anker", "Anker SOLIX Solarbank Max AC", "anker_modbus", _ANKER, watchdog=False),
    _p("anker_solarbank_max", "Anker", "Anker SOLIX Solarbank Max", "anker_modbus", _ANKER, watchdog=False),
    _p("anker_xe_ac", "Anker", "Anker SOLIX XE AC", "anker_modbus", _ANKER, watchdog=False),
    _p("anker_xe", "Anker", "Anker SOLIX XE", "anker_modbus", _ANKER, watchdog=False),
    _p("anker_e5000_pro", "Anker", "Anker SOLIX Solarbank 4 E5000 Pro", "anker_modbus", _ANKER, watchdog=False),
    # the Dock answers as the whole system paired with it, at the Solarbank Max AC's registers (Anker's integration v1.6.0)
    _p("anker_power_dock", "Anker", "Anker SOLIX Power Dock (and the Solarbanks paired with it)", "anker_modbus",
       _ANKER + " The Power Dock reads and controls the whole system paired with it as one battery: the Solarbank E1600, "
       "Solarbank 2 E1600 Pro / Plus / AC and Solarbank 3 E2700 Pro (which cannot be reached on their own), and a Solarbank 4, "
       "Max or Max AC in its system. Add the Dock only, not those batteries as well, or they are counted twice. Needs the Dock's "
       "firmware 1.0.3.0 or later and the Anker app 3.27.0 or later; switch on Modbus TCP on the Dock's Home Setup page in the app.",
       watchdog=False),
    _p("anker_x1", "Anker", "Anker SOLIX X1", "anker_modbus",
       _ANKER + " X1 also gets a comms watchdog so it reverts to the app's mode if HomePower stops talking to it.",
       watchdog=True, house_meter=True),   # installed at the grid connection: its meter sees the whole house
    # (default_charge_w: the AC charging input. Not the 2300 W their sockets pass on from the grid, as it was, #1127)
    _p("ecoflow_stream_ac", "EcoFlow", "EcoFlow STREAM AC", "ecoflow_stream", _EF, default_charge_w=800),
    _p("ecoflow_stream_pro", "EcoFlow", "EcoFlow STREAM Pro", "ecoflow_stream", _EF, default_charge_w=1050),
    _p("ecoflow_stream_ultra", "EcoFlow", "EcoFlow STREAM Ultra", "ecoflow_stream", _EF, default_charge_w=1050),
    _p("ecoflow_stream_ultra_x", "EcoFlow", "EcoFlow STREAM Ultra X", "ecoflow_stream", _EF, default_charge_w=1200),
    _p("ecoflow_stream_max", "EcoFlow", "EcoFlow STREAM Max", "ecoflow_stream", _EF, default_charge_w=1050),
    _p("ecoflow_stream_ac_5000", "EcoFlow", "EcoFlow STREAM AC 5000 / ES5000 (model to confirm)", "ecoflow_stream",
       _EF + " This model uses EcoFlow's \"STREAM 5000 Series\" settings: Hold and Charge move its backup reserve switch and level, and "
       "HomePower puts it in Self-consumption while it manages it (your own operating mode is restored on Auto). Control is "
       "experimental and untested on hardware; the ES22 (AC) variant may be refused by EcoFlow's API.", default_charge_w=3000),
    _p("ecoflow_stream_5000_local", "EcoFlow", "EcoFlow STREAM 5000 / AC 5000 (ES5000) - local Modbus", "ecoflow_modbus",
       "Talks to the battery directly over Modbus TCP (EcoFlow's \"third-party control\", firmware 1.1.7.28 or later) instead of the cloud: "
       "readings every few seconds, no rate limit, and Charge/Discharge are set in watts. Switch Modbus TCP on in the EcoFlow app first. "
       "The register map is EcoFlow's own; the sign of the power setpoint is assumed (+ charging) until confirmed on hardware, so use "
       "Test control and, if it does the opposite, tick \"Reverse the charge/discharge sign\"."),
    _p("apsystems_ezhi", "APsystems", "APsystems EZHI", "apsystems_ezhi",
       "Talks to the EZHI directly over its local API (Local Mode in the AP EasyPower app). Charge, Discharge and Hold are set in watts "
       "on its grid-side port (up to 1200 W): its own solar still charges the battery while it holds. It has no energy management "
       "of its own in Local Mode, so Auto holds 0 W: pick it as the zero-import battery for it to cover the house. Not verified on "
       "hardware yet: run Test control first."),
    _p("anker_solarbank_cloud", "Anker", "Anker SOLIX Solarbank 2 / 3 (through the Anker Solix integration)", "anker_solix_cloud",
       "For Solarbanks without local Modbus: drives the community Anker Solix integration's usage mode and output preset, through "
       "Anker's cloud. Discharge sets the output preset in watts, Hold sets it to 0 W (its solar still charges the battery), Auto "
       "puts it back in the usage mode you pick. It cannot be told to charge from the grid. Readings arrive about once a minute. Not verified on hardware by HomePower yet: run Test control first."),
    _p("homewizard_plugin_battery", "HomeWizard", "HomeWizard Plug-In Battery", "homewizard_battery",
       "Steers the batteries linked to a HomeWizard P1 meter over HomeWizard's local API v2: Auto is their own zero-on-the-meter "
       "mode, Hold puts them on standby and Charge charges them to full at their own rate. There is no power setpoint, and no "
       "Discharge (on Auto they cover the house themselves). Not verified on hardware by HomePower yet: run Test control first."),
    _p("tesla_powerwall", "Tesla", "Tesla Powerwall 2 / 3 (through Tesla Fleet or Teslemetry)", "tesla_powerwall",
       "Drives the Powerwall's backup reserve, operation mode and grid charging through Home Assistant's Tesla Fleet or Teslemetry "
       "integration. Hold raises the backup reserve to the charge level now, Charge raises it to the target with grid charging on "
       "(it charges at its own rate), Auto puts back your own settings. No Discharge: the Powerwall decides that itself. Not verified on hardware by HomePower yet: run Test control first."),
    _p("indevolt", "Indevolt", "Indevolt SolidFlex / PowerFlex", "indevolt",
       "Talks to the battery over its local API: Charge and Discharge in watts through its realtime command, which is kept in its "
       "working memory only (nothing written to its flash). The battery must be in Realtime mode in the Indevolt app. Not verified on hardware by HomePower yet: run Test control first."),
    _p("zendure_solarflow", "Zendure", "Zendure SolarFlow (800 / 1600 / 2400 / Mix, local API)", "zendure",
       "Talks to the SolarFlow over its local HTTP API: Charge and Discharge in watts, Hold at 0 W (its solar still charges it), "
       "kept in working memory (smartMode) so its flash is not worn. Shows each battery pack's charge and temperature. Switch the local API on and HEMS off in the Zendure app first (see below). Not verified on hardware by HomePower yet: run Test control first."),
    _p("zendure_ha", "Zendure", "Zendure Hub 1200 / 2000, Hyper 2000, ACE 1500, AIO 2400 (through Zendure-HA)", "zendure_ha",
       "Drives Zendure's own Home Assistant integration (Zendure-HA), which talks to these older devices over MQTT: Charge "
       "and Discharge in watts through its AC input and output limits and AC mode, Hold as output at 0 W (its solar still "
       "charges it), Auto puts back the mode and limits it had. A Hub or AIO cannot charge from the grid. Not verified on "
       "hardware by HomePower yet: run Test control first."),
    _p("marstek_venus", "Marstek", "Marstek Venus E / A / D", "marstek",
       "Talks to the Venus over Modbus TCP (a gateway on its RS485 port, or the Venus E v3's own Modbus TCP) and steers it with its "
       "RS485 control mode in watts. Pick your model: the register map differs. Not verified on hardware by HomePower yet: run Test control first."),
    _p("sessy", "Sessy", "Sessy home battery", "sessy",
       "Talks to the Sessy's dongle over its local API: Charge and Discharge in watts through its API strategy, up to 2.2 kW "
       "charging and 1.7 kW discharging. Not verified on hardware by HomePower yet: run Test control first."),
    _p("hoymiles_ms_a2", "Hoymiles", "Hoymiles MS-A2", "hoymiles",
       "Reads and steers the battery through the S-Miles MQTT service on Home Assistant's own MQTT broker: Charge, Discharge and "
       "Hold in watts on its AC port. Not verified on hardware by HomePower yet: run Test control first."),
    _p("hoymiles_hibattery", "Hoymiles", "Hoymiles HiBattery 1920 AC / 4020 AC / X", "hoymiles",
       "Reads and steers the battery through the S-Miles MQTT service on Home Assistant's own MQTT broker: Charge, Discharge and "
       "Hold in watts on its AC port. In a paired system add only the master. Not verified on hardware by HomePower yet: run Test control first."),
    _p("huawei_luna2000", "Huawei", "Huawei SUN2000 with LUNA2000", "huawei",
       "Talks to the inverter through its Smart Dongle (Modbus TCP) and steers the battery with forcible charge and discharge in "
       "watts, which HomePower renews every few minutes. Hold is a forcible charge at 0 W. Not verified on hardware by HomePower yet: run Test control first."),
    _p("foxess_h1", "FoxESS", "FoxESS H1 / AC1 / AIO-H1", "foxess",
       "Talks to the inverter over Modbus TCP and steers the battery with its remote control in watts. Not verified on hardware by HomePower yet: run Test control first.", model="h1"),
    _p("foxess_h3", "FoxESS", "FoxESS H3 / AC3 / AIO-H3", "foxess",
       "Talks to the inverter over Modbus TCP and steers the battery with its remote control in watts. Not verified on hardware by HomePower yet: run Test control first.", model="h3"),
    _p("sungrow_sh", "Sungrow", "Sungrow SH hybrid (SH-RS / SH-RT)", "sungrow",
       "Talks to the inverter over Modbus TCP and steers the battery with its forced charge / discharge (external EMS) in watts; "
       "Auto puts back the EMS mode it had. Not verified on hardware by HomePower yet: run Test control first."),
    _p("solax_hybrid", "SolaX", "SolaX hybrid (X1 / X3 Hybrid G4, Gen5)", "solax",
       "Talks to the inverter over Modbus TCP and steers the battery with Remote Control mode in watts, which ends by itself 3 "
       "minutes after the last command. Not verified on hardware by HomePower yet: run Test control first."),
    _p("ecoflow_cloud_delta_pro_3", "EcoFlow", "EcoFlow DELTA Pro 3 (through EcoFlow-Cloud, monitor only)", "ecoflow_cloud_entities",
       _EFC + " Its battery power is worked out from its Total In and Total Out Power; give both solar inputs."),
    _p("ecoflow_cloud_delta", "EcoFlow", "EcoFlow DELTA 2 / DELTA 3 (through EcoFlow-Cloud, monitor only)", "ecoflow_cloud_entities",
       _EFC + " For the DELTA 2, 2 Max, DELTA 3, 3 Plus, 3 Classic, 3 1500, 3 1000 Air and 3 Max Plus. Its battery power is worked "
       "out from its Total In and Total Out Power; on a DELTA 2 Max or DELTA 3 Plus give its second solar input too."),
    _p("ecoflow_cloud_river", "EcoFlow", "EcoFlow RIVER 2 / RIVER 3 (through EcoFlow-Cloud, monitor only)", "ecoflow_cloud_entities",
       _EFC + " Its battery power is worked out from its Total In and Total Out Power."),
    _p("ecoflow_cloud_ocean_pro", "EcoFlow", "EcoFlow OCEAN Pro (through EcoFlow-Cloud, monitor only)", "ecoflow_cloud_entities",
       _EFC + " Pick the OCEAN Pro inverter's Battery Power and Total Solar. Its Smart Panel's grid power is offered on the Meters tab."),
    _p("ecoflow_cloud_smart_home_panel", "EcoFlow", "EcoFlow Smart Home Panel 2 / 3 batteries (through EcoFlow-Cloud, monitor only)",
       "ecoflow_cloud_entities",
       _EFC + " The panel's batteries as one: their combined level and, on a Smart Home Panel 3, its Storage Output Power. "
       "The panel's grid power is offered on the Meters tab."),
    _p("goodwe", "GoodWe", "GoodWe ET / EH / BT / BH hybrid (through the GoodWe integration)", "goodwe_entities",
       "Drives the community GoodWe integration (from HACS): eco charge and eco discharge with the power as a percentage of the "
       "inverter's, general mode on Auto. Not verified on hardware by HomePower yet: run Test control first."),
    _p("victron_gx_ess", "Victron", "Victron GX with ESS (control)", "victron",
       "Steers an ESS system through the GX device over Modbus TCP: ESS mode 3 (external control) with the grid setpoint per phase "
       "worked out every few seconds, so the battery charges or discharges the watts asked. Auto puts back the ESS mode it had. Not verified on hardware by HomePower yet: run Test control first."),
    _p("sigenergy", "Sigenergy", "Sigenergy SigenStor / Sigen hybrid", "sigenergy",
       "Talks to the Sigenergy system over Modbus TCP (the plant, unit id 247) and steers it with Remote EMS: Charge and "
       "Discharge in watts through its charging and discharging limits, Hold as standby. Auto hands it back to its own EMS mode. "
       "Not verified on hardware by HomePower yet: run Test control first."),
    _p("solaredge_storedge", "SolarEdge", "SolarEdge StorEdge / Home Battery", "solaredge",
       "Talks to the inverter over Modbus TCP and steers the battery with the storage remote-control mode: Charge from solar and "
       "grid at a limit in watts, Discharge as maximum export at a limit, Hold as charge from excess solar only. Not verified on hardware by HomePower yet: run Test control first."),
    _p("alphaess", "AlphaESS", "AlphaESS SMILE (SMILE5, SMILE-G3, Hi5...)", "alphaess",
       "Talks to the inverter over Modbus TCP and steers the battery with its dispatch command in watts, renewed every minute; it "
       "ends by itself if HomePower stops. Not verified on hardware by HomePower yet: run Test control first."),
    _p("solis_hybrid", "Solis", "Solis hybrid (RHI / S5 / S6)", "solis",
       "Talks to the inverter through a Modbus TCP gateway and steers the battery with its remote-control charge and discharge in "
       "watts, which end by themselves 5 minutes after the last command. No Hold. Not verified on hardware by HomePower yet: run Test control first."),
    _p("zonneplan_nexus", "Solis", "Zonneplan Nexus (Solis hybrid)", "solis",
       "The Nexus is a Solis hybrid with a Zonneplan battery: HomePower talks to the inverter through a Modbus TCP gateway on its COM "
       "port. Zonneplan steers it from its own cloud too, so HomePower and Zonneplan would undo each other: use HomePower's control "
       "only with Zonneplan's own steering off. No Hold. Not verified on hardware by HomePower yet: run Test control first."),
    _p("sunsynk_hybrid", "Sunsynk / Deye", "Sunsynk / Deye hybrid inverter (single- or three-phase LV)", "sunsynk",
       "Talks to the inverter through a Modbus TCP gateway on its RS485 port and steers the battery by rewriting the program slot in "
       "force: Hold keeps the charge level, Charge charges from the grid to the target, Discharge sells at the power asked. Auto "
       "puts back every setting it changed. High-voltage three-phase models are not supported yet. Not verified on hardware by HomePower yet: run Test control first."),
    _p("victron_gx", "Other", "Victron GX system (read-only)", "modbus_generic",
       "Reads the GX system registers over Modbus TCP (enable it in the GX device: Settings > Services > Modbus/TCP). "
       "Read-only: shown and recorded, never controlled. Unverified on hardware.",
       default_unit=100, preset_map={
           "soc": {"addr": 843, "type": "u16", "fc": 3},
           "power": {"addr": 842, "type": "i16", "fc": 3, "positive_is": "charging"},
           "grid": {"addrs": [820, 821, 822], "type": "i16", "fc": 3, "positive_is": "import"}}),
    _p("modbus_map", "Other", "Other battery via Modbus register map (advanced)", "modbus_generic"),
    _p("custom", "Other", "Other battery (use Home Assistant entities)", "entities"),
]
PROFILE_BY_ID = {p["id"]: p for p in PROFILES}


def catalogue() -> dict[str, Any]:
    return {"profiles": PROFILES, "drivers": DRIVERS, "vendors": VENDORS}


# what HomePower filled in for these before (#1127)
_OLD_CHARGE_W = {"ecoflow_stream_ac": 1200, "ecoflow_stream_pro": 1500, "ecoflow_stream_ultra": 2300, "ecoflow_stream_ultra_x": 2300,
                 "ecoflow_stream_max": 1500}


def right_charge_w(d: dict[str, Any]) -> dict[str, Any]:
    """A saved battery that has the charging power once filled in for its model, which it cannot reach: with the right one."""
    kind = d.get("kind")
    if isinstance(kind, str) and kind in _OLD_CHARGE_W and d.get("max_charge_w") == _OLD_CHARGE_W[kind]:
        return {**d, "max_charge_w": PROFILE_BY_ID[kind]["default_charge_w"]}
    return d
