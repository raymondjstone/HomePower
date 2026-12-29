"""HomeWizard Wi-Fi P1 meter (HA-free): what its local API answers, read into one reading.

The P1 meter plugs into a smart meter's P1 (DSMR) port and answers on the home network (api-documentation.homewizard.com):
API v1 over plain HTTP once "Local API" is switched on for it in the HomeWizard app (GET /api/v1/data), and API v2 over
HTTPS with a token got by pressing its button (GET /api/measurement). The two name the same figures differently; both are
read here into one HwReading. Every figure is optional: the meter leaves out what its smart meter does not send. Power is
negative while exporting, as the grid reading's sign is in HomePower (+ importing)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

POLL_S = 5                  # read every 5 s (HomeWizard asks for no more than one read each 500 ms; DSMR 5 sends each second)
STALE_S = 30.0              # no good reading for this long: its power is no longer "now" (not used as the grid reading)
SAME_S = 120                    # the smart meter's own time not moving for this long: it has stopped sending (#984)
PAIR_NAME = "local/homepower"
TOKEN_RX = re.compile(r"^[A-Fa-f0-9]{32}$")
_HOST_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-]{0,252}$|^\[?[0-9A-Fa-f:]+\]?$")
P1_TYPE = "HWE-P1"

# v1 name -> the v2 name it is read as (v2's names are the ones kept)
_V1 = {"total_power_import_kwh": "energy_import_kwh", "total_power_export_kwh": "energy_export_kwh",
       "active_power_w": "power_w", "active_frequency_hz": "frequency_hz", "smr_version": "protocol_version",
       "active_tariff": "tariff"}
for _n in ("1", "2", "3", "4"):
    _V1[f"total_power_import_t{_n}_kwh"] = f"energy_import_t{_n}_kwh"
    _V1[f"total_power_export_t{_n}_kwh"] = f"energy_export_t{_n}_kwh"
for _n in ("1", "2", "3"):
    _V1[f"active_power_l{_n}_w"] = f"power_l{_n}_w"
    _V1[f"active_voltage_l{_n}_v"] = f"voltage_l{_n}_v"
    _V1[f"active_current_l{_n}_a"] = f"current_l{_n}_a"


class HwError(ValueError):
    pass


def valid_host(host: str) -> bool:
    """A host name or IP address (no scheme, path or port)."""
    return bool(_HOST_RX.fullmatch(host or ""))


def _list(v: Any) -> list[Any]:
    """A list from the answer, or none: a number or text where a list belongs is an answer to skip, not an error."""
    return v if isinstance(v, list) else []


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    try:
        f = float(v)
    except OverflowError:                # (a whole number too large for one, #1011)
        return None
    return f if f == f and abs(f) != float("inf") else None


def stamp(v: Any) -> datetime | None:
    """A meter's time: v1's YYMMDDhhmmss number (210606140010 = 2021-06-06 14:00:10), or v2's ISO text. Local time, as the
    meter sends it (no zone)."""
    try:
        if isinstance(v, bool):
            return None
        if isinstance(v, (int, float)):
            return datetime.strptime(f"{int(v):012d}", "%y%m%d%H%M%S")
        if isinstance(v, str) and v:
            return datetime.fromisoformat(v).replace(tzinfo=None)
    except (ValueError, OverflowError):
        pass
    return None


@dataclass
class HwReading:
    power_w: float | None = None
    phases_w: dict[int, float] = field(default_factory=dict)       # 1-3: each phase's power
    voltage_v: dict[int, float] = field(default_factory=dict)
    current_a: dict[int, float] = field(default_factory=dict)
    import_kwh: float | None = None
    export_kwh: float | None = None
    tariff_kwh: dict[str, float] = field(default_factory=dict)      # "import_t1"...: each tariff's register
    tariff: int | None = None
    frequency_hz: float | None = None
    gas_m3: float | None = None
    gas_at: datetime | None = None
    meter_model: str | None = None
    protocol: float | None = None
    wifi_strength: float | None = None
    power_fails: float | None = None
    sent: datetime | None = None                  # when the smart meter sent these, by its own clock (v2 only)

    def view(self) -> dict[str, Any]:
        return {"power_w": self.power_w, "phases_w": {str(k): v for k, v in self.phases_w.items()},
                "import_kwh": self.import_kwh, "export_kwh": self.export_kwh, "tariff": self.tariff,
                "gas_m3": self.gas_m3, "gas_at": self.gas_at.isoformat() if self.gas_at else None,
                "meter_model": self.meter_model, "wifi_strength": self.wifi_strength,
                "voltage_v": {str(k): v for k, v in self.voltage_v.items()}}


def parse(raw: Any) -> HwReading:
    """A v1 /api/v1/data or v2 /api/measurement answer as one reading. Raises HwError for an answer that is not one."""
    if not isinstance(raw, dict):
        raise HwError("the meter's answer is not a reading")
    d = {_V1.get(k, k): v for k, v in raw.items()}
    r = HwReading(power_w=_num(d.get("power_w")), import_kwh=_num(d.get("energy_import_kwh")),
                  export_kwh=_num(d.get("energy_export_kwh")), frequency_hz=_num(d.get("frequency_hz")),
                  protocol=_num(d.get("protocol_version")), wifi_strength=_num(d.get("wifi_strength")),
                  power_fails=_num(d.get("any_power_fail_count")), sent=stamp(d.get("timestamp")))
    t = _num(d.get("tariff"))
    r.tariff = int(t) if t is not None else None
    model = d.get("meter_model")
    r.meter_model = model.strip()[:80] or None if isinstance(model, str) else None
    for n in (1, 2, 3):
        for key, into in ((f"power_l{n}_w", r.phases_w), (f"voltage_l{n}_v", r.voltage_v), (f"current_l{n}_a", r.current_a)):
            if (v := _num(d.get(key))) is not None:
                into[n] = v
    if not r.voltage_v and (v := _num(d.get("voltage_v"))) is not None:
        r.voltage_v[1] = v                    # (v2: a single-phase meter's voltage)
    for way in ("import", "export"):
        for tn in ("1", "2", "3", "4"):
            if (v := _num(d.get(f"energy_{way}_t{tn}_kwh"))) is not None:
                r.tariff_kwh[f"{way}_t{tn}"] = v
    gas = [x for x in _list(d.get("external")) if isinstance(x, dict) and x.get("type") == "gas_meter"
           and str(x.get("unit") or "").lower().replace("³", "3") == "m3" and _num(x.get("value")) is not None]
    if gas:
        r.gas_m3, r.gas_at = _num(gas[0]["value"]), stamp(gas[0].get("timestamp"))
    elif (g := _num(d.get("total_gas_m3"))) is not None:
        r.gas_m3, r.gas_at = g, stamp(d.get("gas_timestamp"))      # (v1's own gas figures, from before "external")
    if r.power_w is None and r.phases_w:
        r.power_w = sum(r.phases_w.values())
    if r.power_w is None and r.import_kwh is None and r.export_kwh is None and r.gas_m3 is None:
        raise HwError("the meter's answer has no readings in it")
    return r


def device_info(raw: Any) -> dict[str, str]:
    """GET /api: the device's product type, name, serial (its MAC), firmware and API version."""
    if not isinstance(raw, dict):
        raise HwError("the device's answer is not a HomeWizard one")
    out: dict[str, str] = {k: str(raw.get(k) or "").strip()[:64] for k in ("product_type", "product_name", "serial", "firmware_version", "api_version")}
    if not out["product_type"] or not re.fullmatch(r"[0-9A-Fa-f]{6,16}", out["serial"]):
        raise HwError("the device's answer is not a HomeWizard one")
    out["serial"] = out["serial"].lower()
    return out
