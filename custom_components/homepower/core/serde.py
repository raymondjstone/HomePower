"""JSON <-> model conversion for persisted batteries and schedules (HA-free)."""
from __future__ import annotations

import json
import re
from dataclasses import replace
from datetime import date, time
from collections.abc import Container
from typing import Any

from .address import bad_dots, PORT_APART, impossible, tidy, with_port
from .models import Capabilities, Desired, DeviceConfig, Mode
from .modbus_map import MapError, has_control, parse_map
from .profiles import DRIVERS, PROFILE_BY_ID
from .schedule import ALL_DAYS, ScheduleEntry


_ENTITY_ID = re.compile(r"[a-z0-9_]+\.[a-z0-9_]+")      # Home Assistant's own entity id form


class ValidationError(ValueError):
    pass


def _int(v: Any, name: str, lo: int, hi: int, default: int | None = None) -> int:
    if v in (None, ""):
        if default is None:
            raise ValidationError(f"{name} is required")
        return default
    try:
        n = int(float(v))
    except (TypeError, ValueError, OverflowError) as e:
        raise ValidationError(f"{name} must be a number") from e
    if not lo <= n <= hi:
        raise ValidationError(f"{name} must be between {lo} and {hi}")
    return n


KW_TOP = 30.0          # nobody limits a battery or a house to this few watts: it is kilowatts
WATT_FIELDS = {"max_charge_w": "max charge", "max_discharge_w": "max discharge", "power_w": "power", "total_power_w": "total power",
               "max_power_w": "max power", "import_limit_w": "the house import limit", "export_limit_w": "the export limit",
               "total_charge_limit_w": "the total charge limit", "total_discharge_limit_w": "the total discharge limit",
               "frost_load_w": "the frost heater's power"}


def check_watts(new: dict[str, Any], old: dict[str, Any] | None = None) -> None:
    """Kilowatts typed where watts belong, refused as they are saved (#1015). A figure saved before is left alone."""
    for key, label in WATT_FIELDS.items():
        try:
            w = float(new.get(key) or 0)
        except (TypeError, ValueError, OverflowError):
            continue                     # (no number: said by the check of the field itself)
        if 0 < w <= KW_TOP and w != (old or {}).get(key):
            raise ValidationError(f"{label} is in watts: for {w:g} kW enter {w * 1000:g}")


def _flag(v: Any, name: str, default: bool) -> bool:
    """An on/off field. Words are read as words: "false" or "off" (e.g. in a hand-edited backup file) is off, not on."""
    if v is None or v == "":
        return default
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v != 0
    t = str(v).strip().lower()
    if t in ("true", "on", "yes", "1"):
        return True
    if t in ("false", "off", "no", "0"):
        return False
    raise ValidationError(f"{name} must be true or false")


def _ids(v: Any) -> frozenset[Any]:
    """Device ids from a list of strings. A bare string or a list of other things is rejected (a string would be split into characters)."""
    if v in (None, "", []):
        return frozenset()
    if not isinstance(v, (list, tuple, set, frozenset)) or not all(isinstance(x, str) for x in v):
        raise ValidationError("device_ids must be a list of battery ids")
    return frozenset(v)


def _opt_int(v: Any, name: str, lo: int, hi: int) -> int | None:
    return None if v in (None, "") else _int(v, name, lo, hi)


def _time(s: Any, name: str) -> time:
    try:
        h, m = str(s).split(":")[:2]
        return time(int(h), int(m))
    except (ValueError, TypeError) as e:
        raise ValidationError(f"{name} must be HH:MM") from e


def _host(raw: Any, label: str) -> str:
    """The address of a device read over Modbus: whatever could be one (a name in any alphabet), as it was pasted or typed."""
    host = tidy(str(raw or ""))
    if not host:
        raise ValidationError(f"{label} is required")
    if with_port(host):
        raise ValidationError(f"{label} {PORT_APART}")
    if impossible(host) or len(host) > 253:
        raise ValidationError(f"{label} must be an IP address or a host name")
    return host


def _connection(driver: str, raw: Any, profile: dict[str, Any] | None = None) -> dict[str, Any]:
    raw = raw or {}
    if not isinstance(raw, dict):
        raise ValidationError("the connection settings are not valid")
    profile = profile or {}
    if driver == "modbus_generic":
        host = _host(raw.get("host"), "the device's IP address")
        try:
            parsed = parse_map(raw.get("map") or profile.get("preset_map"))
        except MapError as err:
            raise ValidationError(str(err)) from err
        return {"host": host, "port": _int(raw.get("port"), "port", 1, 65535, 502),
                "unit_id": _int(raw.get("unit_id"), "unit id", 0, 255, int(profile.get("default_unit", 1))),
                "map": raw.get("map") or profile.get("preset_map"), "_parsed": parsed}
    if driver in ("anker_modbus", "ecoflow_modbus"):
        host = _host(raw.get("host"), "the battery's IP address")
        out = {"host": host, "port": _int(raw.get("port"), "port", 1, 65535, 502),
               "unit_id": _int(raw.get("unit_id"), "unit id", 0, 255, 1)}
        if driver == "ecoflow_modbus" and _flag(raw.get("reverse_sign"), "reverse sign", False):
            out["reverse_sign"] = True
        if serial := str(raw.get("serial") or "").strip()[:64]:
            out["serial"] = serial      # kept so a battery that moves to another address is recognised (see core/found.py)
        return out
    if DRIVERS.get(driver, {}).get("form") == "fields":      # a battery described by its connection fields alone (#450-#468)
        return _fields(DRIVERS[driver]["connection"], raw, profile or {})
    if driver == "ecoflow_stream":
        region = str(raw.get("region") or "eu")
        if region not in ("eu", "america", "global"):
            raise ValidationError("region must be eu, america or global")
        out = {"region": region}
        for k, label in (("access_key", "Access Key"), ("secret_key", "Secret Key"), ("sn", "device")):
            v = str(raw.get(k) or "").strip()
            if not v:
                raise ValidationError(f"{label} is required")
            out[k] = v
        return out
    return {}


def check_new_device(raw: dict[str, Any], existing: Container[str]) -> None:
    """A new battery's id becomes part of entity ids and saved keys ("x1lim:<id>:..."): the panel and Configure always make
    it from the name (a-z, 0-9, _), so anything else comes from a hand-made request or file and is refused. A battery saved
    before keeps its id. A very long name would make entity ids Home Assistant cannot register."""
    if len(str(raw.get("name") or "")) > 80:              # first: a long name makes a long id, which nobody typed (#1290)
        raise ValidationError("the battery name is too long (80 characters at most)")
    did = str(raw.get("device_id") or "").strip()
    if did not in existing and not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", did):
        raise ValidationError("the battery id may only use letters, digits, _ and - (96 at most)")


def fill_from_probe(raw: dict[str, Any], info: dict[str, Any]) -> dict[str, Any]:
    """Use what the battery itself reports for anything the user didn't enter (capacity, limits, min SOC)."""
    out = dict(raw)
    for key in ("capacity_wh", "max_charge_w", "max_discharge_w", "min_soc"):
        if out.get(key) in (None, "") and info.get(key) is not None:
            out[key] = info[key]
    return out


def with_safe_floor(raw: dict[str, Any]) -> dict[str, Any]:
    """No minimum typed, and none the battery reports: 10 %, never 0 (an empty box is sent as "", #1133)."""
    return {**raw, "min_soc": 10} if raw.get("min_soc") in (None, "") else raw


_HOST = re.compile(r"[A-Za-z0-9.:-]{1,253}")              # an IP address (v4 or v6) or a host name: nothing else may ride along
_TEXT = re.compile(r"[A-Za-z0-9._@-]{1,128}")             # an id or a user name, as it is put into a topic or a header (no MQTT wildcard)


def _fields(fields: list[dict[str, Any]], raw: dict[str, Any], profile: dict[str, Any]) -> dict[str, Any]:
    """Each field by its type: an address, a port or a number, one of its options, a flag, or plain text (a password as it is)."""
    out: dict[str, Any] = {}
    for f in fields:
        k, kind, label = f["k"], f.get("type", "text"), str(f.get("label") or f["k"])
        default = profile.get(k, f.get("default"))
        value = raw.get(k)
        if kind == "number":
            top = 65535 if k in ("port",) else 255
            out[k] = _int(value, label, 0 if k != "port" else 1, top, int(default if default is not None else 0))
        elif kind == "select":
            opts = {o["value"] for o in f["options"]}
            got = str(value if value not in (None, "") else default)
            if got not in opts:
                raise ValidationError(f"{label} must be one of: {', '.join(sorted(opts))}")
            out[k] = got
        elif kind == "bool":
            out[k] = _flag(value, label, bool(default))
        else:
            text = str(value or "").strip() if kind != "password" else str(value or "")
            if not text:
                if f.get("req"):
                    raise ValidationError(f"{label} is required")
                continue
            if len(text) > 253:
                raise ValidationError(f"{label} is too long")
            if k.endswith("host") and with_port(text := tidy(text)):
                raise ValidationError(f"{label} {PORT_APART}")
            if k.endswith("host") and (not _HOST.fullmatch(text) or bad_dots(text)):
                raise ValidationError(f"{label} must be an IP address or a host name (letters, digits, dots and dashes)")
            if kind == "text" and not k.endswith("host") and not _TEXT.fullmatch(text):
                raise ValidationError(f"{label} may hold only letters, digits and . _ @ -")
            out[k] = text
    if serial := str(raw.get("serial") or "").strip()[:64]:
        out["serial"] = serial          # kept so a battery that moves to another address is recognised (see core/found.py)
    return out


def device_from_dict(d: dict[str, Any]) -> DeviceConfig:
    did = str(d.get("device_id") or "").strip()
    if not did:
        raise ValidationError("device_id is required")
    name = str(d.get("name") or "").strip() or did
    kind = str(d.get("kind") or "custom")
    profile = PROFILE_BY_ID.get(kind) or PROFILE_BY_ID["custom"]
    driver = profile["driver"]
    spec = DRIVERS[driver]
    modes = frozenset(Mode(m) for m in (profile.get("modes") or spec["modes"]))
    by_entities = driver == "entities" or spec.get("form") == "entities"
    connection = _connection(driver, d.get("connection"), profile) if not by_entities else {}
    if driver == "modbus_generic":
        parsed = connection.pop("_parsed")
        if not has_control(parsed):
            modes = frozenset({Mode.AUTO})   # read-only map: monitored, never controlled
        elif not (_int(d.get("max_charge_w"), "max charge", 0, 50000, 0) and _int(d.get("max_discharge_w"), "max discharge", 0, 50000, 0)):
            raise ValidationError("a controllable register map needs the battery's max charge and max discharge power")
        if isinstance(connection["map"], str):
            connection["map"] = json.loads(connection["map"])
    if driver == "ecoflow_modbus" and not (_int(d.get("max_charge_w"), "max charge", 0, 50000, 0) and _int(d.get("max_discharge_w"), "max discharge", 0, 50000, 0)):
        raise ValidationError("the battery's max charge and max discharge power are needed (it did not report them: enter them from its specification)")
    caps = Capabilities(
        capacity_wh=_int(d.get("capacity_wh"), "capacity (Wh)", 100, 200000),
        max_charge_w=_int(d.get("max_charge_w"), "max charge", 0, 50000) or (
            int(profile.get("default_charge_w", 0)) if driver == "ecoflow_stream" else 0),   # saved before Charge existed: size it
        max_discharge_w=_int(d.get("max_discharge_w"), "max discharge", 0, 50000),
        min_soc=_int(d.get("min_soc"), "minimum SOC", 0, 100, 0),
        supported_modes=modes,
        power_control=bool(spec.get("power_control", True)),
    )
    extra: dict[str, Any] = {"driver": driver}
    if by_entities:
        valid_keys = {f["k"] for f in spec["entities"]}
        raw_ents, raw_mm = d.get("entities") or {}, d.get("mode_map") or {}
        if not isinstance(raw_ents, dict) or not isinstance(raw_mm, dict):
            raise ValidationError("the entities and mode names must be given as name: value pairs")
        ents = {k: v.strip() for k, v in raw_ents.items() if k in valid_keys and isinstance(v, str) and v.strip()}
        for v in ents.values():
            if not _ENTITY_ID.fullmatch(v):
                raise ValidationError(f"'{v[:60]}' is not an entity id (like sensor.battery_level)")
        for f in spec["entities"]:
            if f["req"] and f["k"] not in ents:
                raise ValidationError(f"entity '{f['label']}' is required")
        valid_mm = {m["k"] for m in spec["mode_map"]}
        # kept exactly as given: it is sent back to the select entity, whose option may really end in a space
        mode_map = {k: v for k, v in raw_mm.items() if k in valid_mm and isinstance(v, str) and v.strip()}
        if any(len(v) > 255 for v in mode_map.values()):
            raise ValidationError("a mode name is too long")
        for m in spec["mode_map"]:
            if not m["optional"] and m["k"] not in mode_map:
                raise ValidationError(f"select option for '{m['label']}' is required")
            if m["k"] not in mode_map:
                modes -= {Mode(m["k"])}         # a mode it does not have is never planned (#562)
        if mode_map.get("charge") and mode_map.get("charge") == mode_map.get("discharge") and not ents.get("set_power_discharge"):
            modes -= {Mode.DISCHARGE}           # nothing would tell it which way: a discharge would be sent as a charge (#1217)
        caps = replace(caps, supported_modes=modes)
        extra.update(strategy=str(spec.get("strategy") or "generic"), entities=ents, mode_map=mode_map,
                     invert_power=_flag(d.get("invert_power"), "invert power", False), control_enabled=_flag(d.get("control_enabled"), "control enabled", True))
    else:
        extra.update(connection=connection,
                     watchdog=bool(profile.get("watchdog", False)),
                     control_enabled=_flag(d.get("control_enabled"), "control enabled", False))  # monitor-only until the user opts in
    grid_meter = str(d.get("grid_meter") or "auto")
    if grid_meter not in ("auto", "yes", "no"):
        raise ValidationError("grid meter must be auto, yes or no")
    extra["grid_meter"] = grid_meter
    # its backup (EPS) sockets are what powers the house (a house wired to run from them): sockets on them are the house's
    extra["backup_powers_house"] = _flag(d.get("backup_powers_house"), "backup sockets power the house", False)
    # a cold Anker asked for its full power, so that it heats itself (#689)
    extra["self_heats"] = driver == "anker_modbus" and _flag(d.get("self_heats"), "heats itself when cold", False)
    extra["house_meter"] = bool(profile.get("house_meter", False))   # what 'auto' means for this model
    solar = str(d.get("solar") or "auto")
    if solar not in ("auto", "yes", "no"):
        raise ValidationError("solar must be auto, yes or no")
    extra["solar"] = solar
    role = str(d.get("role") or "normal")
    if role not in ("normal", "reserve"):
        raise ValidationError("role must be normal or reserve")
    extra["role"] = role
    return DeviceConfig(
        device_id=did, name=name, kind=kind, caps=caps,
        priority=_int(d.get("priority"), "priority", -100, 100, 0), extra=extra,
    )


def device_to_dict(c: DeviceConfig) -> dict[str, Any]:
    e = c.extra
    return {
        "device_id": c.device_id, "name": c.name, "kind": c.kind, "priority": c.priority,
        "capacity_wh": c.caps.capacity_wh, "max_charge_w": c.caps.max_charge_w,
        "max_discharge_w": c.caps.max_discharge_w, "min_soc": c.caps.min_soc,
        "supported_modes": sorted(m.value for m in c.caps.supported_modes), "power_control": c.caps.power_control,
        "driver": e.get("driver", "entities"), "connection": e.get("connection", {}),
        "control_enabled": _flag(e.get("control_enabled"), "control enabled", True),
        "entities": e.get("entities", {}), "mode_map": e.get("mode_map", {}),
        "invert_power": _flag(e.get("invert_power"), "invert power", False), "role": e.get("role", "normal"), "solar": e.get("solar", "auto"), "grid_meter": e.get("grid_meter", "auto"),
        "backup_powers_house": bool(e.get("backup_powers_house", False)), "self_heats": bool(e.get("self_heats", False)),
    }


def schedule_from_dict(d: dict[str, Any]) -> ScheduleEntry:
    sid = str(d.get("id") or "").strip()
    if not sid:
        raise ValidationError("give the schedule a name")
    if len(sid) > 120:
        raise ValidationError("the name is too long (120 characters at most)")
    try:
        mode = Mode(d.get("mode"))  # type: ignore[arg-type]    # None or anything else: ValueError, refused below
    except ValueError as e:
        raise ValidationError("invalid mode") from e
    try:
        days = frozenset(int(x) for x in d.get("days", ALL_DAYS))
    except (TypeError, ValueError, OverflowError) as e:      # (OverflowError: Infinity, which a backup file can hold)
        raise ValidationError("invalid weekdays") from e
    if not days or not days <= ALL_DAYS:
        raise ValidationError("pick at least one weekday")

    def md(v: Any) -> tuple[int, int] | None:
        if not v:
            return None
        m, dd = (int(x) for x in str(v).split("-")[-2:])
        date(2000, m, dd)               # a real day of the year (2000 is a leap year, so 02-29 is allowed)
        return m, dd

    try:
        season = (md(d.get("season_start")), md(d.get("season_end")))
        on_date = date.fromisoformat(d["on_date"]) if d.get("on_date") else None
    except (ValueError, TypeError) as e:
        raise ValidationError("a season is a day of the year, day first (01-10 for 1 October), and a one-off date a real date") from e
    if (season[0] is None) != (season[1] is None):
        raise ValidationError("season needs both start and end")
    all_day = _flag(d.get("all_day"), "all day", False)
    presence = str(d.get("presence") or "any")
    if presence not in ("any", "home", "away"):
        raise ValidationError("presence must be any, home or away")
    source = str(d.get("source") or "grid")
    if source not in ("grid", "solar", "both"):
        raise ValidationError("charge source must be grid, solar or both")
    cond = str(d.get("condition_entity") or "").strip() or None
    if all_day and not cond:
        raise ValidationError("an all-day schedule needs a condition entity (otherwise it never stops)")
    for key in () if all_day else ("start", "end"):
        if key in d and d[key] in (None, ""):       # a box cleared: not midnight without a word (#1134)
            raise ValidationError(f"the {key} time is missing")
    start, end = _time(d.get("start") or "00:00", "start"), _time(d.get("end") or "23:59", "end")
    if start == end and not all_day:
        raise ValidationError("start and end must differ")
    return ScheduleEntry(
        id=sid, device_ids=_ids(d.get("device_ids")),
        start=start, end=end,
        desired=Desired(
            mode=mode,
            power_w=_opt_int(d.get("power_w"), "power", 0, 50000),
            target_soc=_opt_int(d.get("target_soc"), "target SOC", 0, 100),
            reserve_soc=_opt_int(d.get("reserve_soc"), "reserve SOC", 0, 100),
        ),
        days=days, priority=_int(d.get("priority"), "priority", -100, 100, 0),
        season_start=season[0], season_end=season[1], on_date=on_date,
        enabled=_flag(d.get("enabled"), "enabled", True), all_day=all_day, condition_entity=cond,
        total_power_w=_opt_int(d.get("total_power_w"), "total power", 0, 200000),
        presence=presence, source=source if mode is Mode.CHARGE else "grid",
    )


def schedule_to_dict(e: ScheduleEntry) -> dict[str, Any]:
    ds = e.desired
    return {
        "id": e.id, "device_ids": sorted(e.device_ids),
        "start": e.start.strftime("%H:%M"), "end": e.end.strftime("%H:%M"),
        "mode": ds.mode.value, "power_w": ds.power_w, "target_soc": ds.target_soc,
        "reserve_soc": ds.reserve_soc, "days": sorted(e.days), "priority": e.priority,
        "season_start": f"{e.season_start[0]:02d}-{e.season_start[1]:02d}" if e.season_start else None,
        "season_end": f"{e.season_end[0]:02d}-{e.season_end[1]:02d}" if e.season_end else None,
        "on_date": e.on_date.isoformat() if e.on_date else None, "enabled": e.enabled,
        "all_day": e.all_day, "condition_entity": e.condition_entity,
        "total_power_w": e.total_power_w, "presence": e.presence, "source": e.source,
    }


# ---------------------------------------------------------------- goals ("be at X% by HH:MM")
from .goals import Goal  # noqa: E402


def _goal_source(v: object) -> str:
    v = str(v or "grid")
    if v not in ("grid", "solar", "both"):
        raise ValidationError("charge source must be grid, solar or both")
    return v


def goal_from_dict(d: dict[str, Any]) -> Goal:
    gid = str(d.get("id") or "").strip()
    if not gid:
        raise ValidationError("give the goal a name")
    if len(gid) > 120:
        raise ValidationError("the name is too long (120 characters at most)")
    try:
        days = frozenset(int(x) for x in d.get("days", ALL_DAYS))
    except (TypeError, ValueError, OverflowError) as e:      # (OverflowError: Infinity, which a backup file can hold)
        raise ValidationError("invalid weekdays") from e
    if not days or not days <= ALL_DAYS:
        raise ValidationError("pick at least one weekday")
    return Goal(
        id=gid, device_ids=_ids(d.get("device_ids")),
        target_soc=_int(d.get("target_soc"), "target SOC", 1, 100),
        by=_time(d.get("by"), "deadline"), days=days,
        use_forecast=_flag(d.get("use_forecast"), "use forecast", False),
        # 0 is "no cap", as for HomePower's other limits (a cap of 0 W would quietly stop the goal ever charging)
        max_power_w=_opt_int(d.get("max_power_w"), "max power", 0, 200000) or None,
        enabled=_flag(d.get("enabled"), "enabled", True), auto_target=_flag(d.get("auto_target"), "auto target", False), source=_goal_source(d.get("source")),
    )


def sound_lists(row: dict[str, Any]) -> dict[str, Any]:
    """A saved goal or schedule with its lists as lists: the live view and the panel go through them without looking (#1229).
    A missing list has its default; one that is there but is not a list is damage, never "all batteries" or "every day"."""
    for name in ("device_ids", "days"):
        if name in row and not isinstance(row[name], list):
            raise ValidationError(f"{name} must be a list")
    try:
        days = sorted({int(x) for x in row.get("days", ALL_DAYS)})
    except (TypeError, ValueError, OverflowError) as e:
        raise ValidationError("invalid weekdays") from e
    return {**row, "device_ids": sorted(_ids(row.get("device_ids"))), "days": days}


def goal_to_dict(g: Goal) -> dict[str, Any]:
    return {
        "id": g.id, "device_ids": sorted(g.device_ids), "target_soc": g.target_soc,
        "by": g.by.strftime("%H:%M"), "days": sorted(g.days), "use_forecast": g.use_forecast,
        "max_power_w": g.max_power_w, "enabled": g.enabled, "auto_target": g.auto_target, "source": g.source,
    }


def current_abilities(saved: dict[str, Any]) -> dict[str, Any]:
    """What a saved battery can do now. Modes and limits come from its profile, not from the copy saved when it was added,
    so a new HomePower release shows new abilities without the battery being re-added. {} if it cannot be rebuilt."""
    try:
        cur = device_to_dict(device_from_dict(saved))
    except Exception:  # noqa: BLE001 - an unreadable saved battery is shown as saved
        return {}
    return {k: cur[k] for k in ("supported_modes", "power_control", "max_charge_w")}
