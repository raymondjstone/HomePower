"""Batteries found on the network, matched against the ones HomePower already has (HA-free).

A battery is found two ways: EcoFlow STREAM batteries (zeroconf `_ecoflow._tcp.local.`, the service EcoFlow's own
integration listens for), Anker devices (`_anker_power._udp.local.`, with their serial and part number) and Zendure
SolarFlows (`_zendure._tcp.local.`, named Zendure-<model>-<MAC>, their zenSDK local API) announce themselves, and Anker
batteries are also found by HomePower's scan of the local network. Either way the same question comes first: is this a battery HomePower already has? If so, and
it has moved to another address (a new DHCP lease), the stored address is put right; nothing is offered.
"""
from __future__ import annotations
from typing import Any

import re

from .meters import anker_product_code
from .profiles import PROFILE_BY_ID

# Batteries reached at an address on the local network: the address is what discovery can put right.
LOCAL_DRIVERS = ("anker_modbus", "ecoflow_modbus", "zendure")
VENDOR_DRIVERS = {"anker": ("anker_modbus",), "ecoflow": ("ecoflow_modbus", "ecoflow_stream"), "zendure": ("zendure",)}
DEFAULT_PORT = {"zendure": 80}             # what a saved battery's port means when it has none (else Modbus's 502)


def norm_serial(value: Any) -> str | None:
    s = str(value or "").strip().upper()
    return s or None


def _driver(dev: dict[str, Any]) -> str:
    return str(dev.get("driver") or (PROFILE_BY_ID.get(str(dev.get("kind"))) or {}).get("driver") or "")


def _serial(dev: dict[str, Any]) -> str | None:
    conn = dev.get("connection") or {}
    return norm_serial(conn.get("serial") or conn.get("sn"))      # sn: an EcoFlow battery added through the cloud API


def _port(dev: dict[str, Any]) -> int:
    return int((dev.get("connection") or {}).get("port") or DEFAULT_PORT.get(_driver(dev), 502))


def zendure_announced(name: str) -> tuple[str | None, str | None]:
    """A Zendure device's model and MAC address from the name it announces itself by: "Zendure-SolarFlow800Pro-A1B2C3D4E5F6"
    (the service's own suffix may follow). Neither when the name is not one of those."""
    base = str(name or "").split("._zendure.")[0].strip()
    parts = base.split("-")
    if len(parts) < 2 or parts[0].lower() != "zendure":
        return None, None
    mac = parts[-1].upper()
    if not re.fullmatch(r"[0-9A-F]{12}", mac):
        return "-".join(parts[1:]).strip() or None, None       # no MAC at the end: all of it is the model
    return "-".join(parts[1:-1]).strip() or None, mac


def is_zendure_meter(model: str | None) -> bool:
    """A Zendure smart meter (Smart Meter 3CT) announces itself the same way: not a battery."""
    return "meter" in str(model or "").lower()


def same_serial(a: str | None, b: str | None) -> bool:
    """Are two readings of a serial number the same device's? An Anker's over Modbus can lack the last characters, and one read as
    another model's (an X1 keeps it low byte first) comes with each pair of characters turned round."""
    if not a or not b or min(len(a), len(b)) < 6:
        return bool(a) and a == b
    turned = "".join(a[i:i + 2][::-1] for i in range(0, len(a), 2))
    return any(x.startswith(b) or b.startswith(x) for x in (a, turned))


def misplaced(devices: dict[str, dict[str, Any]], read: dict[str, str]) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """The batteries that are not at their own address any more, from the serial read at each one's (`read`; one not answering is
    not in it): (those that answer at another known battery's address, with their settings put right; those to be looked for)
    (#1322)."""
    moved: dict[str, dict[str, Any]] = {}
    lost: list[str] = []
    for did, d in devices.items():
        own, conn = _serial(d), d.get("connection") or {}
        if own is None or not conn.get("host") or did in read and same_serial(read[did], own):
            continue
        at = next((o for k, o in devices.items() if k != did and k in read and same_serial(read[k], own)
                   and not same_serial(_serial(o), own)), None)
        if at is not None:
            there = at.get("connection") or {}         # (its port too, unless another make's)
            port = {"port": there["port"]} if there.get("port") and _driver(at) == _driver(d) else {}
            moved[did] = {**d, "connection": {**conn, "host": there.get("host"), **port}}
        elif did in read:
            lost.append(did)
    return moved, lost


def match_known(devices: dict[str, dict[str, Any]], vendor: str, host: str, port: int, serial: str | None) -> tuple[str | None, dict[str, Any] | None]:
    """The battery HomePower already has for one found at host:port (with this serial, if it said), and the battery's settings
    to save when they need putting right, else None.

    By serial first: the same battery at another address gets its new address (discovery-update-info). Then by address: a
    battery saved before serials were kept gets its serial, so a later move of address is recognised too.
    """
    serial = norm_serial(serial)
    mine = {did: d for did, d in devices.items() if _driver(d) in VENDOR_DRIVERS.get(vendor, ())}
    if serial:
        for did, d in mine.items():
            if _serial(d) != serial:
                continue
            conn = d.get("connection") or {}
            if _driver(d) in LOCAL_DRIVERS and (conn.get("host"), _port(d)) != (host, int(port)):
                return did, {**d, "connection": {**conn, "host": host, "port": int(port)}}
            return did, None
    for did, d in mine.items():
        conn = d.get("connection") or {}
        if _driver(d) in LOCAL_DRIVERS and (conn.get("host"), _port(d)) == (host, int(port)):
            if serial and not _serial(d):
                return did, {**d, "connection": {**conn, "serial": serial}}
            if serial and _serial(d) != serial:
                return None, None       # another battery now has this address (the first one moved): it is a new one
            return did, None
    return None, None


def _where(dev: dict[str, Any]) -> tuple[Any, ...] | None:
    """What tells one battery from every other: its address (with the unit id behind a gateway, and which battery of a P1
    meter), its device id or, over EcoFlow's cloud, its serial. None for one read through Home Assistant's sensors."""
    conn = dev.get("connection") or {}
    if host := str(conn.get("host") or "").strip().lower():
        return ("at", host, _port(dev), conn.get("unit_id"), str(conn.get("battery_host") or "").strip().lower())
    own = norm_serial(conn.get("device_id") or conn.get("sn"))
    return ("id", own) if own else None


POWER_ROLES = ("power", "charge", "discharge", "storage_out", "total_in", "total_out")


def same_battery(new: dict[str, Any], devices: dict[str, dict[str, Any]]) -> str | None:
    """The name of the battery HomePower already has that this new one is again, or None: it would be counted twice, and get
    two sets of commands (#1007). Not the same: another unit id at one address, another register map on one device (an
    inverter with two batteries), or another serial at an address (a battery that moved left it)."""
    where, serial, driver = _where(new), _serial(new), _driver(new)
    power = {e for k, e in (new.get("entities") or {}).items() if k in POWER_ROLES and e}
    for did, d in devices.items():
        if did == new.get("device_id"):
            continue
        name = str(d.get("name") or did)
        other, theirs = _driver(d), _serial(d)
        if power & {e for k, e in (d.get("entities") or {}).items() if k in POWER_ROLES and e}:
            return name
        if where is not None and where == _where(d):
            maps = [(x.get("connection") or {}).get("map") for x in (new, d) if "modbus_generic" in (driver, other)]
            if (not maps or maps[0] == maps[1]) and not (serial and theirs and serial != theirs):
                return name
        # (an EcoFlow over its cloud and over local Modbus. Not an Anker: its Modbus serial lacks the last character)
        if serial and serial == theirs and {driver, other} <= set(VENDOR_DRIVERS["ecoflow"]):
            return name
    return None


def commanded_at(dev: dict[str, Any]) -> tuple[Any, ...]:
    """Where a battery's commands go: another answer after an edit means the one held until now is no longer managed (#1012)."""
    controls = {k: e for k, e in (dev.get("entities") or {}).items() if e and not str(e).startswith(("sensor.", "binary_sensor."))}
    return _driver(dev), _where(dev), controls


def another_battery(old: dict[str, Any], new: dict[str, Any]) -> bool:
    """The settings saved from the old one mean nothing to the new one: another make (or way in), or another serial number."""
    was, now = _serial(old), _serial(new)
    return _driver(old) != _driver(new) or bool(was and now and was != now)


def known_hosts(devices: dict[str, dict[str, Any]]) -> set[str]:
    """Addresses of the local batteries HomePower already talks to: the network scan leaves them alone (an Anker battery takes
    one Modbus client at a time, and HomePower is it)."""
    return {str((d.get("connection") or {}).get("host")) for d in devices.values()
            if _driver(d) in LOCAL_DRIVERS and (d.get("connection") or {}).get("host")}


# The product code in an Anker serial (core/meters.anker_product_code) -> HomePower's model (Anker's integration, product_info
# of each model's file, v1.6.0)
ANKER_PRODUCT_KINDS = {
    **dict.fromkeys(("DMWH", "DMXU", "E25H"), "anker_solarbank_max_ac"), **dict.fromkeys(("DNMS", "DPP4", "DNN3"), "anker_xe_ac"),
    **dict.fromkeys(("DMY6", "DN9U", "DPTK"), "anker_solarbank_max"), **dict.fromkeys(("DNMT", "DPP5", "DNN4", "DRE4", "E3DS"), "anker_xe"),
    **dict.fromkeys(("DN7M", "DPM4"), "anker_e5000_pro"), **dict.fromkeys(("DLSF", "DKL5", "DM4F"), "anker_power_dock"),
}


def anker_kinds(x1: bool, serial: str | None = None) -> tuple[list[dict[str, Any]], str | None]:
    """The Anker models to choose from for a found battery, and the one to start on: an X1 says it is one; a Solarbank by the
    product code in its serial where Anker's integration lists it; otherwise the user picks."""
    kinds = [{"value": p["id"], "label": p["label"]} for p in PROFILE_BY_ID.values() if p["driver"] == "anker_modbus"]
    return kinds, ("anker_x1" if x1 else ANKER_PRODUCT_KINDS.get(anker_product_code(serial) or ""))


ECOFLOW_LOCAL_KIND = "ecoflow_stream_5000_local"
ZENDURE_KIND = "zendure_solarflow"


def new_device_id(name: str, devices: dict[str, Any]) -> str:
    """An id for a battery being added, from its name, that no battery already has (two of the same name must not overwrite
    each other). Letters, digits and _ only, as the options flow makes them."""
    base = re.sub(r"[^a-z0-9]+", "_", str(name or "").lower()).strip("_")[:80] or "battery"
    did, n = base, 2
    while did in devices:
        did, n = f"{base}_{n}", n + 1
    return did


def discovered_name(vendor: str, model: str | None, serial: str | None) -> str:
    """What a found battery is called until the user names it: its model, and the end of its serial to tell two apart."""
    base = (model or "").strip() or {"ecoflow": "EcoFlow STREAM", "zendure": "Zendure SolarFlow"}.get(vendor, "Anker battery")
    return f"{base} {serial[-4:]}" if serial and len(serial) >= 4 else base
