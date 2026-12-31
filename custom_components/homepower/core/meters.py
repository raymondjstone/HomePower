"""Smart meters: devices that measure the grid connection, a solar system, the house's use or a circuit, without being a
battery (HA-free).

A house with solar from another inverter (not wired through a battery) has that solar only where a meter measures it. HomePower
reads such meters as devices of their own, next to the batteries:

  anker_smart_meter_gen2  Anker SOLIX Smart Meter Gen 2, read directly over Modbus TCP. Two clamp sets: CT1 (usually the grid
                          connection) and CT2 (usually the other solar inverter). Register map from Anker's own integration
                          (ha-anker-solix-official, config/42bcf12f...yaml); the same block as the X1's external meter.
  anker_p1_meter          Anker SOLIX P1 Meter (reads a Dutch / Belgian smart meter's P1 port), over Modbus TCP: the Gen 2's
                          registers with one figure, the grid connection's (Anker's integration v1.6.0, config/1a190d08...yaml).
  anker_x1_meter          The meter wired to an Anker SOLIX X1 at the grid connection, read through the X1 itself (the X1
                          keeps its own copy of the meter's registers, the same block as the Gen 2's CT1): over the X1's own
                          Modbus connection, which HomePower already has, so there is no address to give and no second client.
  shelly                  A Shelly energy meter (Pro 3EM, Pro EM, 3EM, EM...), read through Home Assistant's Shelly integration,
                          e.g. the one an EcoFlow STREAM is paired with. Each clamp / phase is a channel.
  apsystems_ez1           An APsystems EZ1 microinverter (plug-in solar, no battery), read over its own local API (#496).
  opendtu                 Hoymiles microinverters through an OpenDTU radio bridge, read over OpenDTU's web API (#497).
  zendure_solarflow_solar A Zendure SolarFlow 800 / 800 Pro with no battery pack, as a plug-in solar inverter, over its local
                          API (#502).
  entities                Any other meter or solar inverter that Home Assistant already shows as power (or energy) sensors;
                          found by themselves when another integration reads them (integration_meters: OpenDTU / AhoyDTU over
                          MQTT, Hoymiles Wi-Fi, APsystems, EcoFlow PowerStream, Enphase, Anker and EcoFlow meters).

A solar inverter may also take an output limit (core/curtail.py, #498): an EZ1 and OpenDTU natively, any other through a
number entity ("limit_entity", in W, or in % of "rated_w"). HomePower only lowers it, with that setting on, while exporting
costs money or goes over the export limit, and puts it back afterwards.

Each channel measures the grid (+ importing), solar, the house's whole use (a clamp on the house's own supply, after the
batteries), one circuit, or nothing HomePower uses. The meter's grid reading is the sum of its grid channels; its solar the
sum of its solar channels; its house figure the sum of its house channels. A circuit is read as a socket is (core/sockets.py):
each circuit channel is a socket of its own (circuit_sockets), its own branch on the Flow chart, with its energy and cost.
Neither a house nor a circuit channel is ever a grid reading. Solar is read as a size, whichever way the clamp faces: a solar clamp is often
fitted the other way round, and an inverter takes only a few watts at night (under SOLAR_FLOOR_W, counted as none).

A battery's own "3rd party PV power" (Anker Solarbank, register 10004: the solar its paired Anker meter measures) is used when no
meter here measures solar, so the same solar is never counted twice.
"""
from __future__ import annotations
from collections.abc import Iterable
from typing import Any

import re
from dataclasses import dataclass, field

from .address import bad_dots, PORT_APART, tidy, with_port
from .meter import possible
from .serde import ValidationError, _flag, _int


def _u32(a: int, b: int, order: str) -> int:
    return (a << 16) | b if order == "big" else (b << 16) | a


def _i32(a: int, b: int, order: str) -> int:
    v = _u32(a, b, order)
    return v - (1 << 32) if v & 0x80000000 else v


def _text(words: list[int]) -> str:
    raw = bytes(b for w in words for b in (w >> 8 & 0xFF, w & 0xFF))
    return "".join(c for c in raw.decode("latin-1") if c.isprintable()).strip()


ORDER_ADDRS = (10638, 10640, 10642, 10644, 10669, 10671, 10673, 10675)     # the power pairs the word order is told from


def word_order(regs: dict[int, int], addrs: tuple[int, ...] = ORDER_ADDRS, default: str | None = "big") -> str | None:
    """Anker documents big-endian words (high word first), and its own integration reads the meter so; the X1 keeps its copy
    the other way round. A power that is a house's in one order (under 65536 W) and not in the other is read in the first;
    readings that cannot tell (0 W, or -1 W, read the same either way; a few watts make 65536 W the other way round, which is
    still a plausible meter) give `default`: the order last told (meter_sources keeps it), never a guess."""
    big = little = 0
    for a in addrs:
        hi, lo = regs.get(a), regs.get(a + 1)
        if hi is None or lo is None:
            continue
        vb, vl = _i32(hi, lo, "big"), _i32(hi, lo, "little")
        if vb == vl:
            continue
        big += abs(vb) < HOUSE_MAX_W <= abs(vl)
        little += abs(vl) < HOUSE_MAX_W <= abs(vb)
    return "little" if little > big else "big" if big > little else default

ROLES = ("grid", "solar", "house", "circuit", "none")
SOLAR_FLOOR_W = 10.0          # an inverter's standby draw, or a clamp's noise: not solar
MAX_METER_W = 200_000.0       # anything bigger is a misread, not a house
HOUSE_MAX_W = 65_536          # a house's power is under this: a 32-bit pair read in the wrong order is a multiple of it
_ENTITY_ID = re.compile(r"[a-z0-9_]+\.[a-z0-9_]+")
NETWORK_DRIVERS = ("anker_meter", "ez1", "opendtu", "zendure_solar")      # read at an address on the network
RATED_MAX_W = 20000

# Anker SOLIX Smart Meter Gen 2: input registers (FC04), big-endian words; power in W (+ from the grid), energy in 0.1 kWh.
ANKER_METER_BLOCKS = ((10620, 28), (10648, 48), (10696, 17))
ANKER_METER: dict[str, Any] = {
    "model": 10620, "type": 10630, "status": 10631, "voltage": 10632, "ct1_current": 10635, "ct1_phases": (10638, 10640, 10642),
    "ct1_w": 10644, "ct1_pf": 10648, "freq": 10649, "ct1_import_kwh": 10656, "ct1_export_kwh": 10664,
    "ct2_current": 10666, "ct2_phases": (10669, 10671, 10673), "ct2_w": 10675, "ct2_pf": 10679,
    "ct2_import_kwh": 10686, "ct2_export_kwh": 10694, "firmware": 10696, "serial": 10702,
}

# The X1's copy of its external meter (10620-10664): the Gen 2's CT1 block, with no second clamp set, firmware or serial.
X1_METER_BLOCKS = ((10620, 28), (10648, 17))

KINDS: dict[str, dict[str, Any]] = {
    "anker_smart_meter_gen2": {
        "vendor": "Anker", "label": "Anker SOLIX Smart Meter Gen 2", "driver": "anker_meter",
        "connection": [
            {"k": "host", "label": "IP address of the meter", "type": "text", "req": True},
            {"k": "port", "label": "Modbus TCP port", "type": "number", "req": False, "default": 502},
            {"k": "unit_id", "label": "Modbus unit ID", "type": "number", "req": False, "default": 1},
        ],
        "channels": [{"key": "ct1", "label": "Clamp set 1 (CT1)", "role": "grid"},
                     {"key": "ct2", "label": "Clamp set 2 (CT2)", "role": "solar"}],
        "setup_help": (
            "In the Anker app open the Smart Meter > Settings and switch on Modbus TCP, then give the meter's IP address here. "
            "CT1 is normally on the grid connection and CT2 on the other solar inverter: change them below if yours are wired "
            "differently. The meter may accept one Modbus client at a time, so switch off any other integration that reads it."),
    },
    "anker_p1_meter": {
        "vendor": "Anker", "label": "Anker SOLIX P1 Meter", "driver": "anker_meter",
        "connection": [
            {"k": "host", "label": "IP address of the meter", "type": "text", "req": True},
            {"k": "port", "label": "Modbus TCP port", "type": "number", "req": False, "default": 502},
            {"k": "unit_id", "label": "Modbus unit ID", "type": "number", "req": False, "default": 1},
        ],
        "channels": [{"key": "ct1", "label": "The grid connection (P1 port)", "role": "grid"}],
        "setup_help": (
            "Needs the meter's firmware 3.0.0.2 or later and the Anker app 3.27.0 or later. In the Anker app open the P1 Meter > "
            "Settings and switch on Modbus TCP, then give the meter's IP address here. The meter may accept one Modbus client at "
            "a time, so switch off any other integration that reads it."),
    },
    "anker_x1_meter": {
        "vendor": "Anker", "label": "Anker SOLIX X1's own meter (read through the X1)", "driver": "x1_meter",
        "connection": [{"k": "battery", "label": "The X1 it is wired to", "type": "x1", "req": True}],
        "channels": [{"key": "ct1", "label": "The X1's meter (grid connection)", "role": "grid"}],
        "setup_help": (
            "The meter wired to your Anker X1 at the grid connection. HomePower reads it through the X1 itself, over the "
            "connection it already has to the X1: there is no address to give, and nothing else connects to it."),
    },
    "shelly": {
        "vendor": "Shelly", "label": "Shelly energy meter (Pro 3EM, Pro EM, 3EM, EM...)", "driver": "entities", "platform": "shelly",
        "setup_help": (
            "Add the Shelly to Home Assistant's own Shelly integration first. Then pick it here: HomePower lists its clamps "
            "and phases, and you say which measures the grid connection and which the solar."),
    },
    "apsystems_ez1": {
        "vendor": "APsystems", "label": "APsystems EZ1 microinverter (plug-in solar, local API)", "driver": "ez1", "limit": True,
        "connection": [
            {"k": "host", "label": "IP address of the EZ1", "type": "text", "req": True},
            {"k": "port", "label": "Port", "type": "number", "req": False, "default": 8050},
        ],
        "channels": [{"key": "pv", "label": "Solar output (both panels)", "role": "solar"}],
        "setup_help": (
            "In the AP EasyPower app switch the EZ1 to Local Mode (its local API answers only then) and give its IP address here. "
            "HomePower reads its solar output every few seconds. With 'Limit plug-in solar output' on in Settings it may lower "
            "the EZ1's output limit while exporting costs money or goes over your export limit, and puts it back afterwards."),
    },
    "opendtu": {
        "vendor": "Hoymiles", "label": "Hoymiles microinverters through OpenDTU (plug-in solar)", "driver": "opendtu", "limit": True,
        "connection": [
            {"k": "host", "label": "IP address of the OpenDTU", "type": "text", "req": True},
            {"k": "port", "label": "Port", "type": "number", "req": False, "default": 80},
            {"k": "password", "label": "Admin password (only to limit the output)", "type": "password", "req": False},
        ],
        "channels": [{"key": "pv", "label": "Solar output (all its inverters)", "role": "solar"}],
        "setup_help": (
            "OpenDTU is the radio bridge most Hoymiles HM / HMS microinverters are read through. Give its IP address: every "
            "inverter on it is added up. The admin password is needed only for 'Limit plug-in solar output' in Settings, which "
            "uses OpenDTU's non-persistent limit (the inverter's working memory, never its EEPROM). If OpenDTU already sends to "
            "Home Assistant over MQTT, 'Look for meters' offers each inverter from there instead."),
    },
    "zendure_solarflow_solar": {
        "vendor": "Zendure", "label": "Zendure SolarFlow with no battery pack (plug-in solar, local API)", "driver": "zendure_solar",
        "limit": True,
        "connection": [
            {"k": "host", "label": "IP address of the SolarFlow", "type": "text", "req": True},
            {"k": "port", "label": "Port", "type": "number", "req": False, "default": 80},
        ],
        "channels": [{"key": "pv", "label": "Solar output (what it gives the house)", "role": "solar"}],
        "setup_help": (
            "A SolarFlow 800 or 800 Pro used as the inverter alone, with no battery pack yet. Switch its local API on first: in "
            "the Zendure app add HEMS for the device, then leave HEMS again. With a battery pack it is a battery: add it under "
            "Inverters > With a battery instead. With 'Limit plug-in solar output' on in Settings HomePower may lower its output "
            "limit (in its working memory only) while exporting costs money or goes over your export limit."),
    },
    "entities": {
        "vendor": "Other", "label": "Other meter or solar inverter (Home Assistant sensors)", "driver": "entities",
        "setup_help": (
            "Pick the Home Assistant sensors that measure the grid connection and/or your solar, in W or kW (a kWh counter "
            "works too, a little slower). Grid: + while importing; tick Reverse if yours reads the other way."),
    },
}


def catalogue() -> dict[str, Any]:
    return {"kinds": KINDS, "roles": list(ROLES)}


def _field_text(v: Any, name: str) -> str:
    """A text field: text (or a number, as a hand-edited file may give a serial), never a list or a structure made into text."""
    if v is None or v == "":
        return ""
    if isinstance(v, bool) or not isinstance(v, (str, int, float)):
        raise ValidationError(f"the meter's {name} is not valid")
    return str(v).strip()


def _channel(raw: Any, by_entity: bool, known: dict[str, dict[str, Any]]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValidationError("a meter channel is not valid")
    role = str(raw.get("role") or "none")
    if role not in ROLES:
        raise ValidationError(f"'{role}' is not something a meter channel can measure ({', '.join(ROLES)})")
    if by_entity:
        ent = _field_text(raw.get("entity"), "sensor")
        if not ent and (label := str(raw.get("label") or "").strip()[:80]):
            raise ValidationError(f"choose the sensor of '{label}', or clear its name to leave it out")
        if not _ENTITY_ID.fullmatch(ent):
            raise ValidationError(f"'{ent}' is not a Home Assistant entity id")
        key = ent
    else:
        key = str(raw["key"])            # a clamp set of the meter (meter_from_dict checked it is one)
    out = {"key": key, "role": role, "invert": _flag(raw.get("invert"), "reverse", False),
           "label": (lbl.strip() if isinstance(lbl := raw.get("label"), str) else "")[:80] or str((known.get(key) or {}).get("label") or key)[:80]}
    if by_entity:
        out["entity"] = key
    return out


def meter_from_dict(raw: Any) -> dict[str, Any]:
    """A stored meter, checked and tidied. Raises ValidationError with a message for the user."""
    if not isinstance(raw, dict):
        raise ValidationError("the meter settings are not valid")
    mid = v if isinstance(v := raw.get("meter_id"), str) else ""
    if not re.fullmatch(r"[a-z0-9_]{1,80}", mid):
        raise ValidationError("the meter's id may only have lower-case letters, digits and _")
    name = v.strip() if isinstance(v := raw.get("name"), str) else ""
    if not name or len(name) > 80:
        raise ValidationError("give the meter a name (up to 80 characters)")
    kind = v if isinstance(v := raw.get("kind"), str) else ""
    spec = KINDS.get(kind)
    if spec is None:
        raise ValidationError(f"'{kind}' is not a meter HomePower knows")
    out: dict[str, Any] = {"meter_id": mid, "name": name, "kind": kind}
    if spec["driver"] in (*NETWORK_DRIVERS, "x1_meter"):
        conn = raw.get("connection") or {}
        if not isinstance(conn, dict):
            raise ValidationError("the connection settings are not valid")
        if spec["driver"] == "x1_meter":
            battery = _field_text(conn.get("battery"), "X1")[:200]
            if not battery:
                raise ValidationError("pick the X1 this meter is wired to")
            out["connection"] = {"battery": battery}
        else:
            host = tidy(_field_text(conn.get("host"), "IP address"))
            if not host:
                raise ValidationError("the meter's IP address is required")
            if with_port(host):
                raise ValidationError(f"the meter's IP address {PORT_APART}")
            if bad_dots(host) or spec["driver"] != "anker_meter" and (len(host) > 253 or not re.fullmatch(r"[A-Za-z0-9._:\-\[\]%]+", host)):
                # (it goes into a web address; an Anker meter's, saved before this check, is left as it was)
                raise ValidationError("the meter's IP address should be an address or a host name")
            port = next((f.get("default") for f in spec["connection"] if f["k"] == "port"), 502)
            out["connection"] = {"host": host, "port": _int(conn.get("port"), "port", 1, 65535, port)}
            if spec["driver"] == "anker_meter":
                out["connection"]["unit_id"] = _int(conn.get("unit_id"), "unit id", 0, 255, 1)
                if serial := _field_text(conn.get("serial"), "serial")[:64]:
                    out["connection"]["serial"] = serial
            if spec["driver"] == "zendure_solar":       # its identity, to follow it to a new address (#503)
                if serial := _field_text(conn.get("serial"), "serial")[:64]:
                    out["connection"]["serial"] = serial
                mac = _field_text(conn.get("mac"), "MAC address").upper()
                if re.fullmatch(r"[0-9A-F]{12}", mac):
                    out["connection"]["mac"] = mac
            if spec["driver"] == "opendtu":
                pw = conn.get("password")
                if pw not in (None, "") and (not isinstance(pw, str) or len(pw) > 64):
                    raise ValidationError("the OpenDTU admin password is not valid (up to 64 characters)")
                if pw:
                    out["connection"]["password"] = pw          # kept exactly as typed
        known = {c["key"]: c for c in spec["channels"]}
        chans = raw.get("channels") or []
        if not isinstance(chans, list) or not all(isinstance(c, dict) for c in chans):
            raise ValidationError("the meter's channels are not valid")
        given: dict[str, Any] = {}
        for c in chans:
            k = c.get("key")
            if not isinstance(k, str) or k not in known:
                raise ValidationError(f"'{k}' is not a channel of this meter")
            given[k] = c
        # every clamp set is kept, in its own order; one not given takes its usual role
        out["channels"] = [_channel(given.get(k, {"key": k, "role": c["role"]}), False, known) for k, c in known.items()]
    else:
        chans = raw.get("channels") or []
        if not isinstance(chans, list):
            raise ValidationError("the meter's channels are not valid")
        out["channels"] = [_channel(c, True, {}) for c in chans]
        keys = [c["key"] for c in out["channels"]]
        if twice := next((k for k in keys if keys.count(k) > 1), None):
            raise ValidationError(f"{twice} is chosen twice on this meter: each sensor can measure one thing")
        if device := _field_text(raw.get("ha_device"), "Home Assistant device")[:64]:
            out["ha_device"] = device       # the Shelly picked in the form (to list its channels again when editing)
        if limit := _field_text(raw.get("limit_entity"), "output limit"):
            if not re.fullmatch(r"(number|input_number)\.[a-z0-9_]+", limit):
                raise ValidationError("the output limit must be a number entity (number.* or input_number.*)")
            if not measures(out, "solar"):
                raise ValidationError("an output limit needs a solar sensor on the same meter (it limits that inverter)")
            out["limit_entity"] = limit
            if raw.get("rated_w") not in (None, ""):
                out["rated_w"] = _int(raw.get("rated_w"), "inverter's most output", 30, RATED_MAX_W, 800)
    if not any(c["role"] != "none" for c in out["channels"]):
        raise ValidationError("say what a channel measures (the grid, solar, the house or a circuit): this meter would measure "
                              "nothing HomePower uses")
    return out


def channel_watts(role: str, w: float | None, invert: bool) -> float | None:
    """One channel's reading as HomePower uses it: grid + importing, house and circuit + drawing (each reversed if asked),
    solar as a size."""
    if w is None or w != w or abs(w) > MAX_METER_W:
        return None
    if role == "solar":
        w = abs(w)
        return 0.0 if w < SOLAR_FLOOR_W else w
    return -w if invert else w


@dataclass(slots=True)
class MeterReading:
    """One read of a meter."""

    online: bool
    channels: dict[str, float | None] = field(default_factory=dict)     # each channel's reading as measured (W)
    grid_w: float | None = None
    solar_w: float | None = None
    house_w: float | None = None         # the house's whole use, from its house channels (never below 0)
    info: dict[str, Any] = field(default_factory=dict)                  # model, serial, firmware and the meter's other figures
    error: str | None = None
    missing: tuple[str, ...] = ()        # what it measures but has no figure for now ("grid", "solar"), though it reads
    kwh: dict[str, float] = field(default_factory=dict)      # what each channel that is an energy counter went up by since the last read
    waiting: bool = False                # no figure only because its kWh counters have not moved yet: not a fault


def combine(meter: dict[str, Any], raw: dict[str, float | None], info: dict[str, Any] | None = None) -> MeterReading:
    """A meter's grid, solar and house figures from its channels' readings. A role is None when a channel with it could not be
    read (half a sum would be a wrong figure, not a smaller one). A circuit is not summed: each is a socket of its own."""
    raw = {k: possible(v) for k, v in raw.items()}      # (a glitch is no reading: #744)
    sums: dict[str, float | None] = {}
    for c in meter.get("channels", []):
        role = c["role"]
        if role in ("none", "circuit"):
            continue
        w = channel_watts(role, raw.get(c["key"]), bool(c.get("invert")))
        if role in sums and sums[role] is None:
            continue                                  # another channel of this role had no reading
        sums[role] = None if w is None else (sums.get(role) or 0.0) + w
    # online: a part HomePower uses has a reading (a channel that is "not used" answering says nothing about the others)
    online = any(raw.get(c["key"]) is not None for c in meter.get("channels", []) if c["role"] != "none")
    missing: tuple[str, ...] = tuple(role for role in ("grid", "solar", "house") if role in sums and sums[role] is None) if online else ()
    if online and any(c["role"] == "circuit" and raw.get(c["key"]) is None for c in meter.get("channels", [])):
        missing += ("circuit",)
    house = sums.get("house")
    return MeterReading(online=online, channels=dict(raw), grid_w=sums.get("grid"), solar_w=sums.get("solar"),
                        house_w=None if house is None else max(0.0, house), info=dict(info or {}),
                        error=None if online else "no reading", missing=missing)


def counted(meter: dict[str, Any], kwh: dict[str, float]) -> dict[str, tuple[float, float]]:
    """The energy (+, and - of the Reversed channels) of each role whose channels are all energy counters (#848)."""
    out: dict[str, tuple[float, float]] = {}
    for role in ("grid", "solar", "house"):
        chans = [c for c in meter.get("channels", []) if c.get("role") == role]
        if chans and all(c["key"] in kwh for c in chans):
            plus, minus = (sum(kwh[c["key"]] for c in chans if bool(c.get("invert")) is rev) for rev in (False, True))
            # (solar as a size, a Reversed part of the house taken off, as channel_watts and combine do)
            out[role] = (plus, minus) if role == "grid" else (plus + minus, 0.0) if role == "solar" else (max(0.0, plus - minus), 0.0)
    return out


def measures(meter: dict[str, Any], role: str) -> bool:
    return any(c.get("role") == role for c in meter.get("channels", []))


def solar_only(m: dict[str, Any]) -> bool:
    """A meter of solar alone (every part it uses measures solar): a solar-only inverter, plug-in solar (#499). It is shown on
    the panel's Inverters tab, is an inverter in Home Assistant and is named one in messages (frontend: _solarOnly)."""
    chans = m.get("channels")
    roles = [c.get("role") for c in chans if isinstance(c, dict) and c.get("role") != "none"] if isinstance(chans, list) else []
    return bool(roles) and all(r == "solar" for r in roles)


def meter_label(name: str, solar: bool = False) -> str:
    """How a message names a meter: "smart meter House", but a name that already says it is a meter as it is ("Anker X1 meter",
    not "smart meter Anker X1 meter"); a solar-only inverter: "solar inverter Balcony" (or "Balcony inverter" as it is)."""
    word = "inverter" if solar else "meter"
    return name if word in name.lower() else f"{'solar inverter' if solar else 'smart meter'} {name}"


def meter_house_key(meter_id: str) -> str:
    """HomePower's own lifetime total of the house's use a meter measures ("<key>_in")."""
    return f"mhouse:{meter_id}"


def circuit_id(meter_id: str, key: str) -> str:
    """The socket id of a meter's circuit channel: the meter's and the channel's (a sensor, or a clamp set). A socket added by
    hand with the same id keeps it (all_sockets)."""
    return f"{meter_id}__{re.sub(r'[^a-z0-9_]', '_', key.lower())}"


def circuit_sockets(meters: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The meters' circuit channels as sockets (core/sockets.py): each by its channel's name, located under the meter's name,
    powered from the house. "meter" and "channel" say where its reading comes from (the meter's reading, not a sensor of its own).
    Two whose ids come out the same (meter "a" with "b__c", meter "a__b" with "c") are one socket: the first is kept."""
    out: list[dict[str, Any]] = []
    for m in meters:
        for c in m.get("channels", []):
            if c.get("role") == "circuit" and circuit_id(m["meter_id"], c["key"]) not in {x["socket_id"] for x in out}:
                out.append({"socket_id": circuit_id(m["meter_id"], c["key"]), "name": c.get("label") or c["key"],
                            "entity": c.get("entity") or "", "invert": bool(c.get("invert")), "group": m["name"][:40],
                            "icon": "", "feeds_battery": False, "parent": "", "meter": m["meter_id"], "channel": c["key"]})
    return out


def all_sockets(sockets: list[dict[str, Any]], circuits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The sockets added by hand, then the meters' circuits (one whose id a hand-added socket has already is left out)."""
    ids = {s["socket_id"] for s in sockets}
    return list(sockets) + [c for c in circuits if c["socket_id"] not in ids]


def meter_energy_keys(meter_id: str) -> tuple[str, str]:
    """HomePower's own lifetime totals for a meter (core/energy.EnergyMeter keys): its grid power and its solar power,
    added up each cycle. "<key>_in" is import (or solar made), "<key>_out" export."""
    return f"mgrid:{meter_id}", f"msolar:{meter_id}"


def decode_anker_meter(regs: dict[int, int], order: str | None = None) -> tuple[dict[str, float | None], dict[str, Any]]:
    """The Smart Meter Gen 2's registers (address -> value) as channel readings (W) and its details, in the given word order
    (else the order these registers tell, else big-endian)."""
    order = order or word_order(regs) or "big"

    def u16(a: int) -> int | None:
        return regs.get(a)

    def i32(a: int) -> float | None:
        hi, lo = regs.get(a), regs.get(a + 1)
        return None if hi is None or lo is None else float(_i32(hi, lo, order))

    def kwh(a: int) -> float | None:
        hi, lo = regs.get(a), regs.get(a + 1)
        return None if hi is None or lo is None else round(_u32(hi, lo, order) / 10, 1)

    def text(a: int, n: int) -> str | None:
        words = [regs.get(a + i) for i in range(n)]
        return None if any(w is None for w in words) else (_text([w for w in words if w is not None]) or None)

    def i16(a: int, scale: float) -> float | None:
        v = regs.get(a)
        return None if v is None else round((v - 0x10000 if v & 0x8000 else v) * scale, 3)

    def pf(a: int) -> float | None:
        """A power factor; 0 is a register the meter leaves empty (the X1's copy of its meter: 0 while 1.5 kW flows), not a
        reading (#570)."""
        return i16(a, 0.001) or None

    fw = regs.get(10696), regs.get(10697)
    phases = u16(10630)
    info = {
        "model": text(10620, 10), "serial": text(10702, 10),
        "firmware": None if None in fw else ".".join(str(b) for w in fw if w is not None for b in (w >> 8, w & 0xFF)),
        "phases": {1: "single phase", 2: "three phase"}.get(phases or 0, phases),
        "voltage": [None if regs.get(a) is None else round((regs.get(a) or 0) / 10, 1) for a in (10632, 10633, 10634)],
        "ct1_phase_w": [i32(a) for a in ANKER_METER["ct1_phases"]], "ct2_phase_w": [i32(a) for a in ANKER_METER["ct2_phases"]],
        "ct1_current": [i16(a, 0.01) for a in (10635, 10636, 10637)], "ct2_current": [i16(a, 0.01) for a in (10666, 10667, 10668)],
        "ct1_pf": pf(10648), "ct2_pf": pf(10679),
        "ct1_import_kwh": kwh(10656), "ct1_export_kwh": kwh(10664), "ct2_import_kwh": kwh(10686), "ct2_export_kwh": kwh(10694),
    }
    return {"ct1": i32(10644), "ct2": i32(10675)}, info


def x1_whole_amps(volts: Iterable[int | None], amps: Iterable[int | None]) -> bool:
    """Whether the X1 gives its meter's current in whole amps, not 0.01 A: firmware 1.0.20.5, which gives the voltage in whole
    volts too, does, rounded down (checked against a Gen 2 meter on the same supply: 5 for 5.6 A, 3 for 3.9 A; #719). A figure
    over 100 is hundredths whatever the volts say: no house's phase carries that many amps."""
    return (any(v is not None and 80 <= v <= 500 for v in volts)
            and all(a is None or abs(a - 0x10000 if a & 0x8000 else a) <= 100 for a in amps))


def _x1_volts(v: int | None) -> float | None:
    """The X1's meter voltage: whole volts on some firmware (1.0.19.16), tenths of a volt on older (anker-x1-ha issue #7). Mains
    is 100-500 V, so a figure in that range is whole volts and a figure ten times it is tenths."""
    if v is None:
        return None
    return float(v) if 80 <= v <= 500 else round(v / 10, 1)


def decode_x1_meter(regs: dict[int, int], order: str | None = None) -> tuple[dict[str, float | None], dict[str, Any]]:
    """The X1's copy of its external meter (X1_METER_BLOCKS), as the Gen 2's CT1: its grid power (+ from the grid) and details.
    Its energy counters count in 0.01 kWh (the Gen 2's in 0.1 kWh: every X1 firmware reported so far, anker-x1-ha / cbource)."""
    raw, info = decode_anker_meter(regs, order)
    for k in ("ct1_import_kwh", "ct1_export_kwh"):
        if isinstance(info.get(k), (int, float)):
            info[k] = round(info[k] / 10, 2)
    model = [regs.get(10620 + i) for i in range(10)]          # each word's two letters the other way round from the Gen 2's (#720)
    if all(w is not None for w in model):
        info["model"] = _text([(w & 0xFF) << 8 | w >> 8 for w in model if w is not None]) or None
    info["voltage"] = [_x1_volts(regs.get(a)) for a in (10632, 10633, 10634)]
    if x1_whole_amps([regs.get(a) for a in (10632, 10633, 10634)], [regs.get(a) for a in (10635, 10636, 10637)]):
        info["ct1_current"] = [None if v is None else float(round(v * 100)) for v in info["ct1_current"]]
    for k in ("ct2_phase_w", "ct2_current", "ct2_pf", "ct2_import_kwh", "ct2_export_kwh", "serial", "firmware"):
        info.pop(k, None)                                  # not in the X1's copy
    return {"ct1": raw["ct1"]}, info


# ---- Shelly: which of a Shelly device's power sensors are its clamps / phases, and what each usually measures
_SHELLY_TOTAL = re.compile(r"-em:\d+-total_act_power$")                     # Pro 3EM (three-phase profile): the total
_SHELLY_PHASE = re.compile(r"-em:\d+-([abc])_act_power$")                   # Pro 3EM: each phase
_SHELLY_EM1 = re.compile(r"-em1:(\d+)-(?:power_em1|act_power)$")            # Pro EM, Pro 3EM (single-phase profile): each clamp
_SHELLY_GEN1 = re.compile(r"-emeter_(\d+)-power$")                          # EM, 3EM (first generation): each clamp / phase


def shelly_channels(sensors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The channels of one Shelly meter, from its power sensors ({entity_id, unique_id, name}), with the role each usually has:
    a three-phase total is the grid (its phases are left out, or the grid would be counted twice); with separate clamps the
    first is the grid and the second the solar (the usual Shelly EM wiring); a 3EM's three phases add up to the grid."""
    total = [s for s in sensors if _SHELLY_TOTAL.search(str(s.get("unique_id") or ""))]
    out: list[dict[str, Any]] = []
    for s in sensors:
        uid = str(s.get("unique_id") or "")
        role, order = "none", 9
        if _SHELLY_TOTAL.search(uid):
            role, order = "grid", 0
        elif m := _SHELLY_PHASE.search(uid):
            role, order = ("none" if total else "grid"), 1 + "abc".index(m.group(1))
        elif m := _SHELLY_EM1.search(uid) or _SHELLY_GEN1.search(uid):
            n = int(m.group(1))
            three = sum(1 for x in sensors if _SHELLY_GEN1.search(str(x.get("unique_id") or ""))) == 3
            role, order = ("grid" if n == 0 or three else "solar" if n == 1 else "none"), 4 + n
        out.append({"entity": s["entity_id"], "label": str(s.get("name") or s["entity_id"]), "role": role, "invert": False, "_o": order})
    out.sort(key=lambda c: (c.pop("_o"), c["entity"]))
    return out


def seen_solar(by_make: list[tuple[str, float]]) -> list[float]:
    """What the batteries' own meters say of another inverter's solar, as one figure: in one house they see the same solar,
    so the largest counts (#1005). Only Sessys each have a clamp of their own, as a rule on a phase of its own: added up."""
    sessy = [w for make, w in by_make if make == "sessy"]
    each = [w for make, w in by_make if make != "sessy"] + ([sum(sessy)] if sessy else [])
    return [max(each)] if each else []


def ext_solar(meters: list[tuple[dict[str, Any], MeterReading | None]], battery_ext: list[float]) -> tuple[float | None, str]:
    """Solar measured outside the batteries, and where it comes from: the meters that measure solar, else what the batteries
    report their paired meter measures (Anker's 3rd party PV power), never both (the same solar, measured twice)."""
    solar = [(m, r) for m, r in meters if measures(m, "solar")]
    if solar:
        vals = [r.solar_w for _m, r in solar if r is not None and r.online and r.solar_w is not None]
        names = ", ".join(m["name"] for m, r in solar if r is not None and r.online and r.solar_w is not None)
        return (sum(vals), names) if vals else (None, "")
    if battery_ext:
        return sum(battery_ext), "the batteries' paired meter"
    return None, ""


# ---- finding meters by themselves
ANKER_GEN2_CODES = ("DNSL", "DNSM")        # product codes of the Smart Meter Gen 2 in its serial (Anker's integration, product_info)
ANKER_P1_CODES = ("E33N", "DMGU")          # ... and of the P1 Meter (Anker's integration v1.6.0)
ANKER_METER_CODES = ANKER_GEN2_CODES + ANKER_P1_CODES
# What a P1 Meter answers for (Anker's register map for it): the rest of the Gen 2's block is not its, and is not shown
P1_INFO = ("model", "serial", "firmware", "ct1_import_kwh", "ct1_export_kwh")


def anker_meter_kind(serial: Any) -> str:
    """Which Anker smart meter a serial is: the P1 Meter's product codes, else the Smart Meter Gen 2 (the one found before
    the P1 Meter, and the one a serial that says neither has always been taken for)."""
    return "anker_p1_meter" if anker_product_code(serial) in ANKER_P1_CODES else "anker_smart_meter_gen2"


def anker_product_code(sn: Any) -> str | None:
    """The product code inside an Anker serial number: characters 4-7 of a 17-character serial, 4-6 of a 16-character one
    (as Anker's own integration reads it)."""
    s = str(sn or "").strip().upper()
    return s[3:7] if len(s) == 17 else s[3:6] if len(s) == 16 else None


def looks_like_anker_meter(model: str | None, serial: str | None, phases: int | None) -> bool:
    """Is this what an Anker Smart Meter Gen 2 answers at its meter registers? Its serial says so; failing that, a model name
    and a meter type (1 single phase, 2 three phase) where a meter keeps them."""
    if anker_product_code(serial) in ANKER_METER_CODES:
        return True
    return bool(model) and phases in (1, 2) and all(c.isalnum() or c in " -_." for c in str(model))


# Meters and solar inverters another integration already reads: their sensors are used as they are (that integration keeps its
# connection; an Anker meter takes one Modbus client). Each: the platform, the unique_id patterns of its channels and, for a
# solar inverter, of a non-persistent output limit (core/curtail.py) where it has one. A persistent limit (Hoymiles Wi-Fi's,
# written to the inverter's EEPROM) is never offered: frequent writes would wear it out.
_HEX_SERIAL = r"^[0-9a-f]{8,16}"
_OTHER_INTEGRATIONS: tuple[dict[str, Any], ...] = (
    {"platform": "anker_solix_official", "source": "Anker SOLIX integration", "channels": (
        (re.compile(r"_primary_total_active_power$"), "CT1", "grid"), (re.compile(r"_secondary_total_active_power$"), "CT2", "solar"))},
    # its P1 Meter (v1.6.0): one figure, the grid's, under the bare key (the Gen 2's carry primary_ / secondary_)
    {"platform": "anker_solix_official", "source": "Anker SOLIX integration", "channels": (
        (re.compile(r"(?<!primary)(?<!secondary)_total_active_power$"), "Grid", "grid"),)},
    # EcoFlow-Cloud's unique ids are "ecoflow-[api-]<serial>-<key>" with the key's ".", "_", "[" and "]" made "-" (#658):
    # its developer-API devices (api-) and its app-login ones name the same figure differently
    {"platform": "ecoflow_cloud", "source": "EcoFlow-Cloud integration", "model": re.compile(r"smart.?meter", re.I), "channels": (
        (re.compile(r"-(powGetSysGrid|254-21-totalPower)$"), "Grid", "grid"),)},
    {"platform": "ecoflow_cloud", "source": "EcoFlow-Cloud integration", "model": re.compile(r"power.?stream", re.I), "channels": (
        # its two solar inputs, not its AC output: with an EcoFlow battery attached that is solar plus the battery
        (re.compile(r"-20-1-pv1InputWatts$"), "Solar input 1", "solar"), (re.compile(r"-20-1-pv2InputWatts$"), "Solar input 2", "solar"))},
    # Smart Home Panel 2 (developer API, its key quoted: 'wattInfo.gridWatt'), Smart Home Panel 3 and the OCEAN Smart Panel
    # (app login): the panel sits on the grid connection (#662, #661). (The OCEAN Pro inverter's own grid figure reads about
    # 1.8 times high, EcoFlow-Cloud says: not offered.)
    {"platform": "ecoflow_cloud", "source": "EcoFlow-Cloud integration", "model": re.compile(r"smart.?home.?panel|ocean.?smart.?panel", re.I),
     "channels": ((re.compile(r"-('?wattInfo-gridWatt'?|shp-grid-pwr)$"), "Grid", "grid"),)},
    # WAVE 3, an air conditioner: what it takes from the mains, as a circuit (#663)
    {"platform": "ecoflow_cloud", "source": "EcoFlow-Cloud integration", "model": re.compile(r"wave.?3", re.I), "channels": (
        (re.compile(r"-pow-get-ac-in$"), "Air conditioner (AC in)", "circuit"),)},
    # Smart Generator: its output, as a circuit (#664)
    {"platform": "ecoflow_cloud", "source": "EcoFlow-Cloud integration", "model": re.compile(r"smart.?generator", re.I), "channels": (
        (re.compile(r"-pd-totalPower$"), "Generator output", "circuit"),)},
    # OpenDTU (tbnobody/OpenDTU, MqttHandleHass.cpp: "<serial>_ch0_<field>") and AhoyDTU (lumapu/ahoy: "<serial hex>_ch0_P_AC"),
    # each inverter its own device; channel 0 is the AC side. OpenDTU's non-persistent absolute limit is in W.
    {"platform": "mqtt", "source": "OpenDTU / AhoyDTU (MQTT)", "channels": (
        (re.compile(_HEX_SERIAL + r"_ch0_(power|p_ac)$", re.I), "Solar output", "solar"),),
     "limit": re.compile(_HEX_SERIAL + r"_limit_nonpersistent_absolute$", re.I)},
    # suaveolent/ha-hoymiles-wifi: "hoymiles_<entry>_sgs_data[<n>].active_power" (tgs_ three-phase), one per inverter
    {"platform": "hoymiles_wifi", "source": "Hoymiles Wi-Fi integration", "channels": (
        (re.compile(r"_[st]gs_data\[\d+\]\.active_power$"), "Solar output", "solar"),)},
    # Home Assistant's own APsystems integration (EZ1): "<device id>_total_power", its output limit "<device id>_output_limit"
    # (W; working memory on current EZ1 firmware)
    {"platform": "apsystems", "source": "APsystems integration", "channels": (
        (re.compile(r"_total_power$"), "Solar output", "solar"),), "limit": re.compile(r"_output_limit$")},
    # Zendure-HA (Zendure's own integration): "<device name>_solar_input_power". Only a device with no battery pack is a
    # solar inverter ("<device name>_pack_num" reads 0: see integration_meters); its output limit is not offered (Zendure-HA
    # may write it to the device's flash, which frequent writes would wear out)
    {"platform": "zendure_ha", "source": "Zendure-HA integration", "channels": (
        (re.compile(r"_solar_input_power$"), "Solar input", "solar"),), "packs": re.compile(r"_pack_num$")},
    # Home Assistant's own Enphase Envoy integration: "<serial>_production", the solar made now
    {"platform": "enphase_envoy", "source": "Enphase Envoy integration", "channels": (
        (re.compile(r"^\d+_production$"), "Solar output", "solar"),)},
)
INTEGRATION_PLATFORMS = tuple(dict.fromkeys(spec["platform"] for spec in _OTHER_INTEGRATIONS))


def integration_meters(sensors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Meters and solar inverters set up in other integrations, from Home Assistant's entities ({entity_id, unique_id, platform,
    device_id, device_name, device_model, domain, state}: sensors, and number entities for an output limit), as meters ready
    to add. A device whose integration also reports its battery packs is offered only while it reads none (a Zendure with a
    pack is a battery: its solar is the battery's)."""
    by_dev: dict[str, dict[str, Any]] = {}
    limits: dict[str, str] = {}
    pack_counts: dict[str, float | None] = {}
    needs_no_pack: set[str] = set()
    for s in sensors:
        if not s.get("device_id"):
            continue
        uid = str(s.get("unique_id") or "")
        for spec in _OTHER_INTEGRATIONS:
            if spec["platform"] != s.get("platform"):
                continue
            if "model" in spec and not spec["model"].search(str(s.get("device_model") or "")):
                continue          # an EcoFlow battery has a grid figure too: only its Smart Meter is a meter
            if s.get("domain", "sensor") != "sensor":
                if "limit" in spec and spec["limit"].search(uid):
                    limits.setdefault(s["device_id"], s["entity_id"])
                continue
            if "packs" in spec:
                needs_no_pack.add(s["device_id"])
                if spec["packs"].search(uid):
                    try:
                        pack_counts[s["device_id"]] = float(str(s.get("state")))
                    except (TypeError, ValueError):
                        pack_counts[s["device_id"]] = None              # unknown: not offered (it may have packs)
            for rx, label, role in spec["channels"]:
                if rx.search(uid):
                    d = by_dev.setdefault(s["device_id"], {"kind": "entities", "name": s.get("device_name") or "Smart meter",
                                                           "source": spec["source"], "ha_device": s["device_id"], "channels": []})
                    if all(c["entity"] != s["entity_id"] for c in d["channels"]):
                        d["channels"].append({"entity": s["entity_id"], "label": label, "role": role, "invert": False})
    out = [d for dev, d in by_dev.items() if d["channels"] and (dev not in needs_no_pack or pack_counts.get(dev) == 0)]
    for d in out:
        if d["ha_device"] in limits and measures(d, "solar"):
            d["limit_entity"] = limits[d["ha_device"]]
    return out


def not_added(found: list[dict[str, Any]], meters: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The found meters HomePower does not read yet: not the same Home Assistant device, sensors, serial or address."""
    devs = {m.get("ha_device") for m in meters if m.get("ha_device")}
    ents = {c.get("entity") for m in meters for c in m.get("channels", []) if c.get("entity")}
    serials = {str((m.get("connection") or {}).get("serial") or "").upper() for m in meters} - {""}
    hosts = {(c["host"], int(c.get("port") or 502)) for m in meters if (c := m.get("connection") or {}).get("host")}
    x1s = {str((m.get("connection") or {}).get("battery")) for m in meters if m.get("kind") == "anker_x1_meter"}
    out = []
    for f in found:
        conn = f.get("connection") or {}
        if f.get("kind") == "anker_x1_meter" and str(conn.get("battery")) in x1s:
            continue                                       # that X1's meter is read already
        if (f.get("ha_device") and f["ha_device"] in devs) or any(c.get("entity") in ents for c in f.get("channels", [])):
            continue
        if (conn.get("serial") and str(conn["serial"]).upper() in serials) or (conn.get("host") and (conn["host"], int(conn.get("port") or 502)) in hosts):
            continue
        out.append(f)
    return out


def same_meter(new: dict[str, Any], meters: dict[str, dict[str, Any]]) -> str | None:
    """The name of the meter HomePower already has that this new one is again, or None: what it measures would be counted
    twice (#1007). A meter at an address: that address, port and unit id; one of Home Assistant sensors: a sensor that both
    say measures the same thing."""
    def at(m: dict[str, Any]) -> tuple[Any, ...] | None:
        c = m.get("connection") or {}
        host = str(c.get("host") or "").strip().lower()
        return (KINDS[m["kind"]]["driver"], host, c.get("port"), c.get("unit_id")) if host and m.get("kind") in KINDS else None

    def what(m: dict[str, Any]) -> set[tuple[Any, Any]]:
        return {(c["entity"], c.get("role")) for c in m.get("channels") or [] if c.get("entity") and c.get("role") in ("grid", "solar", "house")}
    for mid, m in meters.items():
        if mid != new.get("meter_id") and ((at(new) is not None and at(new) == at(m)) or what(new) & what(m)):
            return str(m.get("name") or mid)
    return None


def merge_found(found: list[dict[str, Any]], other: list[dict[str, Any]], meters: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The meters to offer: those found by HomePower itself (`found`) and those in other integrations (`other`, an Anker one
    with the "host" Anker's integration reads it at), less the ones HomePower reads already. One meter, two ways in: an Anker
    meter Anker's integration reads is offered through that integration only (it holds the meter's one Modbus connection),
    and not at all once HomePower reads it over Modbus (its solar would count twice)."""
    held = {f["host"] for f in other if f.get("host")}
    mine = {str((m.get("connection") or {}).get("host")) for m in meters if (m.get("connection") or {}).get("host")}
    out = [f for f in found if (f.get("connection") or {}).get("host") not in held]
    out += [f for f in other if f.get("host") not in mine]
    return [{k: v for k, v in f.items() if k != "host"} for f in not_added(out, meters)]
