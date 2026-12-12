"""Backup and restore: the automatic daily copies, and exporting / importing everything to a file.

Part of HomePowerManager (manager.py), kept in its own file so each file has one concern: the methods run on
the manager itself and use its state."""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any, cast

import logging

from .core.insights import SceneError, clean_scene
from .core.meters import meter_from_dict, meter_label
from .core.sockets import clash, socket_from_dict
from .core.serde import (
    ValidationError,
    device_from_dict,
    device_to_dict,
    goal_from_dict,
    goal_to_dict,
    schedule_from_dict,
    schedule_to_dict,
)

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__.rsplit(".", 1)[0] + ".manager")   # the manager's own logger


class BackupMixin:
    if TYPE_CHECKING:    # used here but defined on the class this is mixed into: declared for the type checker only
        suppressed: dict[str, dict[str, Any]]
        setup_dismissed: set[str]
        devices: dict[str, dict[str, Any]]
        schedules: dict[str, dict[str, Any]]
        goals: dict[str, dict[str, Any]]
        scenes: dict[str, dict[str, Any]]
        meters: dict[str, dict[str, Any]]
        sockets: dict[str, dict[str, Any]]
        used_sensors: Any
        check_not_a_socket: Any
        _circuit_ids: Any
        _drop_circuits: Any
        _apply: Any
        _check_new_device: Any
        _hand_back: Any
        _with_saved_secret: Any
        hass: HomeAssistant

    def _backup_dir(self) -> str:
        return self.hass.config.path("homepower_backups")

    async def list_backups(self) -> list[dict[str, Any]]:
        def run() -> list[dict[str, Any]]:
            from pathlib import Path

            from . import backup_files

            d = Path(self._backup_dir())
            return [{"name": p.name, "size": p.stat().st_size} for p in sorted(backup_files(d), reverse=True)] if d.is_dir() else []

        return await self.hass.async_add_executor_job(run)

    async def restore_backup(self, name: str, entry: ConfigEntry[Any] | None) -> dict[str, Any]:
        import json as _json
        import re as _re
        from pathlib import Path

        if not _re.fullmatch(r"homepower-\d{4}-\d\d-\d\d\.json", name or ""):
            raise ValidationError("not one of HomePower's backup files")

        def run() -> dict[str, Any]:
            data: dict[str, Any] = _json.loads((Path(self._backup_dir()) / name).read_text(encoding="utf8"))
            return data

        try:
            data = await self.hass.async_add_executor_job(run)
        except (OSError, ValueError) as err:
            raise ValidationError(f"could not read that backup: {err}") from err
        return await self.import_all(data, entry)

    def export_all(self, settings: dict[str, Any], include_secrets: bool = False) -> dict[str, Any]:
        devices = []
        for d in self.devices.values():
            d = {**d, "connection": dict(d.get("connection", {}))}
            if not include_secrets:
                for k in ("secret_key", "access_key"):
                    if k in d["connection"]:
                        d["connection"][k] = ""
            devices.append(d)
        if not include_secrets:          # Pushover's keys (#294) blanked like the EcoFlow ones
            settings = {**settings, **{k: "" for k in ("pushover_user", "pushover_token") if settings.get(k)}}
        return {"homepower_export": 1, "includes_secrets": include_secrets, "devices": devices, "meters": list(self.meters.values()),
                "sockets": list(getattr(self, "sockets", {}).values()),
                "schedules": list(self.schedules.values()), "goals": list(self.goals.values()),
                "scenes": list(self.scenes.values()), "settings": settings,
                "suppressed": {k: dict(v) for k, v in getattr(self, "suppressed", {}).items()},
                "setup_dismissed": sorted(getattr(self, "setup_dismissed", set()))}

    def export_setup(self, settings: dict[str, Any]) -> dict[str, Any]:
        """A setup copy for another Home Assistant (#420): settings, schedules, goals and scenes, and each battery's name and
        kind only (no addresses, keys or serial numbers, no meters or sockets)."""
        from .core.setup_copy import export_setup

        return export_setup(list(self.devices.values()), list(self.schedules.values()), list(self.goals.values()),
                            list(self.scenes.values()), settings)

    async def import_all(self, data: dict[str, Any], entry: ConfigEntry[Any] | None) -> dict[str, Any]:
        """Restore from export_all(), or bring in a setup copy (export_setup, #420: its schedules and goals pointed at the
        batteries here, matched by name). Every row is validated on its own; bad ones are reported, never half-applied: if
        anything unexpected goes wrong the stored batteries, schedules, goals and scenes are put back as they were."""
        from .core.setup_copy import is_setup, remap

        notes: list[str] = []
        if is_setup(data):
            from .core.settings import ENTITY_KEYS
            from .core.setup_copy import drop_missing

            data, notes = remap(data, list(self.devices.values()))
            data["settings"], more = drop_missing(
                data["settings"], (*ENTITY_KEYS, "appliance_energy_entities"), lambda e: self.hass.states.get(e) is not None,
                lambda svc: "." in svc and self.hass.services.has_service(*svc.split(".", 1)))
            notes += more
        if not isinstance(data, dict) or data.get("homepower_export") != 1:
            raise ValidationError("this is not a HomePower export file")
        before = (dict(self.devices), dict(self.schedules), dict(self.goals), dict(self.scenes), dict(self.meters), dict(self.sockets))
        suppressed_before, dismissed_before = dict(self.suppressed), set(self.setup_dismissed)
        options_before = dict(entry.options) if entry is not None else None
        try:
            res = await self._import_rows(data, entry)
            res["skipped"] = notes + res["skipped"]
            return res
        except Exception as err:  # noqa: BLE001 - nothing may stay half restored
            self.devices, self.schedules, self.goals, self.scenes, self.meters, self.sockets = before
            self.suppressed, self.setup_dismissed = suppressed_before, dismissed_before
            if entry is not None and dict(entry.options) != options_before:
                self.hass.config_entries.async_update_entry(entry, options=cast("dict[str, Any]", options_before))   # the settings too
            if isinstance(err, ValidationError):
                raise
            _LOGGER.warning("restore failed, nothing was changed", exc_info=True)
            raise ValidationError(f"the file could not be restored ({type(err).__name__}); nothing was changed") from err

    @staticmethod
    def _row_name(raw: Any, *keys: str) -> str:
        return next((str(raw[k]) for k in keys if isinstance(raw, dict) and raw.get(k)), "?")

    async def _import_rows(self, data: dict[str, Any], entry: ConfigEntry[Any] | None) -> dict[str, Any]:
        added, skipped = {"devices": 0, "meters": 0, "sockets": 0, "schedules": 0, "goals": 0, "scenes": 0}, []
        circuits = self._circuit_ids()          # a meter restored over one may measure other circuits: the old ones' sensors go
        for raw in data.get("devices") or []:
            try:
                if not isinstance(raw, dict):
                    raise ValidationError("not a battery entry")
                raw = self._with_saved_secret(dict(raw))
                self._check_new_device(raw)
                d = device_to_dict(device_from_dict(raw))
                old = self.devices.get(d["device_id"])
                had = set((old or {}).get("entities", {}).values())         # a socket's sensor would be counted twice: as when saved
                self.check_not_a_socket([e for e in (d.get("entities") or {}).values() if e not in had], "a battery's sensor")
                if old and old.get("control_enabled", True) and not d["control_enabled"]:
                    await self._hand_back(d["device_id"])        # control is being revoked by the restore: do not leave it forced
                self.devices[d["device_id"]] = d
                added["devices"] += 1
            except (ValidationError, KeyError, TypeError, ValueError, AttributeError, OverflowError) as err:
                name = self._row_name(raw, "name", "device_id")
                skipped.append(f"battery {name}: {err} (re-add it, keys are not in the file)" if "required" in str(err) else f"battery {name}: {err}")
        for raw in data.get("meters") or []:
            try:
                m = meter_from_dict(raw)
                if check := getattr(self, "_check_x1_meter", None):
                    check(m)                               # an X1's meter: only an X1 that is here, one meter per X1
                had = {c.get("entity") for c in (self.meters.get(m["meter_id"]) or {}).get("channels", [])}
                self.check_not_a_socket([c.get("entity") for c in m.get("channels", []) if c.get("entity") not in had], "a smart meter's reading")
                self.meters[m["meter_id"]] = m
                added["meters"] += 1
            except (ValidationError, KeyError, TypeError, ValueError, AttributeError, OverflowError) as err:
                skipped.append(f"{meter_label(self._row_name(raw, 'name', 'meter_id'))}: {err}")
        self._drop_circuits(circuits - self._circuit_ids())
        for raw in data.get("sockets") or []:
            try:
                sk = socket_from_dict(raw)
                if why := clash(sk, self.used_sensors(but=sk["socket_id"])):
                    raise ValidationError(why)
                self.sockets[sk["socket_id"]] = sk
                added["sockets"] += 1
            except (ValidationError, KeyError, TypeError, ValueError, AttributeError, OverflowError) as err:
                skipped.append(f"socket {self._row_name(raw, 'name', 'socket_id')}: {err}")
        tables: tuple[tuple[str, dict[str, dict[str, Any]], Callable[[Any], Any], Callable[[Any], dict[str, Any]]], ...] = (
            ("schedules", self.schedules, schedule_from_dict, schedule_to_dict), ("goals", self.goals, goal_from_dict, goal_to_dict))
        for kind, coll, parse, dump in tables:
            for raw in data.get(kind) or []:
                try:
                    row = dump(parse(raw))
                    coll[row["id"]] = row
                    added[kind] += 1
                except (ValidationError, KeyError, TypeError, ValueError, AttributeError, OverflowError) as err:
                    skipped.append(f"{kind[:-1]} {self._row_name(raw, 'id')}: {err}")
        for raw in data.get("scenes") or []:
            try:
                s = clean_scene(raw)
                self.scenes[s["name"]] = s
                added["scenes"] += 1
            except (SceneError, KeyError, TypeError, ValueError, AttributeError, OverflowError) as err:
                skipped.append(f"scene {self._row_name(raw, 'name')}: {err}")
        sup = data.get("suppressed")
        for k, v in (sup.items() if isinstance(sup, dict) else ()):     # silenced alerts: added to the ones already silenced
            if isinstance(k, str) and k and len(k) <= 300 and isinstance(v, dict):
                self.suppressed.setdefault(k, {"label": str(v.get("label") or k)[:200], "at": str(v.get("at") or "")[:40],
                                               "until": str(v.get("until") or "")[:40]})
        dis = data.get("setup_dismissed")
        for k in dis if isinstance(dis, list) else ():                  # dismissed setup items: added to the ones already
            if isinstance(k, str) and k and len(k) <= 200:
                self.setup_dismissed.add(k)
        if isinstance(data.get("settings"), dict) and entry is not None:
            from .core.settings import SettingsError, clean

            new: dict[str, Any] = {}
            for key, value in data["settings"].items():
                if key in ("pushover_user", "pushover_token") and value in ("", None, "********"):
                    continue              # blanked in a backup without secrets: the saved key stays (#294)
                # one by one: a setting this version refuses (a check added since the backup was made) is skipped on its own,
                # not every other setting with it
                try:
                    new.update(clean({key: value}))
                except SettingsError as err:
                    skipped.append(f"settings: {err}")
            for pair in (("offpeak_start", "offpeak_end"), ("quiet_start", "quiet_end")):
                try:                   # (the checks between settings: a window's start and end, read together)
                    if any(k in new for k in pair):      # (one end alone is read with the other end already saved)
                        clean({k: new[k] if k in new else entry.options.get(k) or "" for k in pair})
                except SettingsError as err:
                    skipped.append(f"settings: {err}")
                    for k in pair:     # that pair only: not the other one, which was fine
                        new.pop(k, None)
            socks = {s["entity"]: s["name"] for s in self.sockets.values()}
            for k in ("grid_import_entity", "grid_export_entity"):
                if new.get(k) and new.get(k) != entry.options.get(k) and new[k] in socks:   # it would be counted twice
                    ent = new.pop(k)
                    skipped.append(f"settings: the grid reading {ent} is already used by socket {socks[ent]}")
            if new:
                self.hass.config_entries.async_update_entry(entry, options={**entry.options, **new})
                added["settings"] = len(new)
        await self._apply()
        return {"added": added, "skipped": skipped}
