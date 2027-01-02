"""Copy the setup to another Home Assistant (#420). HA-free.

A backup (manager_backup.export_all) restores everything into the same install: the batteries' addresses and keys, the
meters and sockets with their sensors. A setup copy carries only what another house or a fresh install can use as it is:
the settings (no keys, passwords or user keys), schedules, goals and scenes, and each battery's name and kind so that
schedules and goals can be pointed at the batteries there. No addresses, serial numbers or keys are in it."""
from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

SECRET_SETTINGS = ("pushover_user", "pushover_token")
HOME_SETTINGS = ("dno", "dno_postcode", "dno_all", "dno_part", "octopus_region", "warn_country", "warn_place", "warn_all",
                 "map_satellite")     # where this house is (#886, #1314, #1358): neither another house's nor to be shared; the last tells a server where (#1459)
KIND = "homepower_setup"


def export_setup(devices: list[dict[str, Any]], schedules: list[dict[str, Any]], goals: list[dict[str, Any]],
                 scenes: list[dict[str, Any]], settings: dict[str, Any]) -> dict[str, Any]:
    return {"homepower_export": 1, "kind": KIND, "includes_secrets": False,
            "batteries": [{"device_id": str(d.get("device_id") or ""), "name": str(d.get("name") or ""), "kind": str(d.get("kind") or "")}
                          for d in devices if isinstance(d, dict)],
            "schedules": [dict(s) for s in schedules], "goals": [dict(g) for g in goals], "scenes": [dict(s) for s in scenes],
            "settings": {k: v for k, v in settings.items() if k not in SECRET_SETTINGS + HOME_SETTINGS}}


def is_setup(data: Any) -> bool:
    return isinstance(data, dict) and data.get("homepower_export") == 1 and data.get("kind") == KIND


def match(theirs: list[dict[str, Any]], ours: list[dict[str, Any]]) -> dict[str, str]:
    """{their battery id: ours}: by name (case ignored), else by kind where each side has exactly one of that kind. Several of
    the same name are matched one to one: the same id, else in order where both sides have as many (#1327)."""
    def called(rows: list[dict[str, Any]]) -> dict[str, list[str]]:
        names: dict[str, list[str]] = {}
        for d in rows:
            if isinstance(d, dict) and d.get("device_id"):
                names.setdefault(str(d.get("name") or "").strip().lower(), []).append(str(d["device_id"]))
        return names
    out: dict[str, str] = {}
    here = called(ours)
    for n, they in called(theirs).items():
        mine = here.get(n, []) if n else []
        same = [x for x in they if x in mine] if max(len(mine), len(they)) > 1 else []
        out.update({x: x for x in same})
        they, mine = [x for x in they if x not in same], [x for x in mine if x not in same]
        if len(mine) == len(they):
            out.update(zip(they, mine))
    used = set(out.values())
    for b in [x for x in theirs if isinstance(x, dict)]:
        bid, kind = str(b.get("device_id") or ""), str(b.get("kind") or "")
        if not bid or bid in out or not kind:
            continue
        mine = [str(d["device_id"]) for d in ours if d.get("kind") == kind and d.get("device_id") and str(d["device_id"]) not in used]
        same_kind_theirs = [x for x in theirs if isinstance(x, dict) and x.get("kind") == kind]
        if len(mine) == 1 and len(same_kind_theirs) == 1:
            out[bid] = mine[0]
            used.add(mine[0])
    return out


def remap(data: dict[str, Any], ours: list[dict[str, Any]]) -> tuple[dict[str, Any], list[str]]:
    """The setup copy as a restore file for this install: schedules' and goals' batteries pointed at the ones here, rows
    whose batteries are all missing left out (said in the second part). No batteries, meters or sockets are added."""
    ids = match(data.get("batteries") or [], ours)
    notes: list[str] = []
    out: dict[str, Any] = {"homepower_export": 1, "settings": {k: v for k, v in s.items() if k not in HOME_SETTINGS} if isinstance(s := data.get("settings"), dict) else {},
                           "scenes": data.get("scenes") or [], "devices": [], "meters": [], "sockets": []}
    names = {str(b.get("device_id")): str(b.get("name") or b.get("device_id")) for b in data.get("batteries") or [] if isinstance(b, dict)}
    zid = out["settings"].get("zero_import_device")
    if zid:                       # a battery's id in the settings too: pointed at the one here, or left as it is here
        out["settings"] = {k: v for k, v in out["settings"].items() if k != "zero_import_device"}
        if str(zid) in ids:
            out["settings"]["zero_import_device"] = ids[str(zid)]
    for kind in ("schedules", "goals"):
        rows = []
        for raw in data.get(kind) or []:
            if not isinstance(raw, dict):
                continue
            had = [str(x) for x in raw.get("device_ids") or []]
            mapped = [ids[x] for x in had if x in ids]
            if had and not mapped:
                notes.append(f"{kind[:-1]} {raw.get('id', '')}: none of its batteries ({', '.join(names.get(x, x) for x in had)}) is here")
                continue
            if len(mapped) < len(had):
                notes.append(f"{kind[:-1]} {raw.get('id', '')}: " + ", ".join(names.get(x, x) for x in had if x not in ids) + " left out (not here)")
            rows.append({**raw, "device_ids": sorted(set(mapped))})
        out[kind] = rows
    missing = [names.get(b, b) for b in names if b not in ids]
    if missing:
        notes.append("batteries not found here (add them, then import again): " + ", ".join(missing))
    return out, notes


def drop_missing(settings: dict[str, Any], entity_keys: tuple[str, ...], exists: Callable[[str], bool],
                 service_exists: Callable[[str], bool]) -> tuple[dict[str, Any], list[str]]:
    """Settings naming an entity (or a notify service) that is not in this Home Assistant are left out, so a copy from
    another house does not point the grid reading, say, at a sensor that is not here. The rest is kept; each left out is
    said."""
    out, notes = dict(settings), []
    for k in entity_keys:
        v = out.get(k)
        names = [p.strip() for p in str(v or "").split(",") if p.strip()]
        gone = [n for n in names if not exists(n)]
        if gone:
            del out[k]
            notes.append(f"settings: {k} left as it is here ({', '.join(gone)} is not in this Home Assistant)")
    rules = out.get("load_rules")
    if isinstance(rules, str):                 # (as the Configure form keeps them: JSON text)
        try:
            rules = json.loads(rules) if rules.strip() else []
        except ValueError:
            rules = None
    if isinstance(rules, list):                # each load rule names an entity too (#441): one whose entity is not here is left out
        keep = [r for r in rules if not isinstance(r, dict) or not str(r.get("entity") or "").strip() or exists(str(r["entity"]).strip())]
        if len(keep) < len(rules):
            gone_rules = [str(r.get("entity")).strip() for r in rules if r not in keep]
            out["load_rules"] = keep
            notes.append(f"settings: load_rules for {', '.join(gone_rules)} left out (not in this Home Assistant)")
    svc = str(out.get("notify_service") or "").strip()
    if svc and not service_exists(svc):
        del out["notify_service"]
        notes.append(f"settings: notify_service left as it is here ({svc} is not in this Home Assistant)")
    routes = str(out.get("notify_routes") or "")
    gone = sorted({t for line in routes.splitlines() if ":" in line for t in (x.strip() for x in line.split(":", 1)[1].split(","))
                   if t.startswith("notify.") and not service_exists(t)})
    if gone:
        del out["notify_routes"]
        notes.append(f"settings: notify_routes left as it is here ({', '.join(gone)} is not in this Home Assistant)")
    return out, notes
