"""Sockets (core/sockets.py): adding, changing and removing them, the sensors they may not use, and the sensors offered for
them.

Part of HomePowerManager (manager.py), kept in its own file so each file has one concern: the methods run on
the manager itself and use its state."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

import logging
import re

from .core.meters import meter_label
from .core.serde import ValidationError
from .coord_base import GLOW_DOMAIN
from .core.sockets import clash, socket_from_dict

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

    from .coordinator import HomePowerCoordinator

_LOGGER = logging.getLogger(__name__.rsplit(".", 1)[0] + ".manager")   # the manager's own logger
# sensors of the grid connection or a whole-house meter, by their names (a Glow display's MQTT sensors have no device to go
# by): offered as sockets they would make every total wrong
_METER_NAME = re.compile(r"(^|[._])(grid|smart_meter|electricity_meter|electricitymeter|glow)(_|$)")


class SocketsMixin:
    if TYPE_CHECKING:    # used here but defined on the class this is mixed into: declared for the type checker only
        _apply: Any
        _circuit_ids: Any
        coordinator: HomePowerCoordinator | None
        devices: dict[str, dict[str, Any]]
        hass: HomeAssistant
        meters: dict[str, dict[str, Any]]
        sockets: dict[str, dict[str, Any]]

    def build_sockets(self) -> list[dict[str, Any]]:
        """The sockets to read. One powered from a battery that has since been removed is drawn from the house (its setting is
        kept, so it is back under the battery if one with the same id is added again)."""
        out = []
        for raw in self.sockets.values():
            try:
                s = socket_from_dict(raw)
            except ValidationError:
                continue
            parent = self.devices.get(s["parent"]) if s["parent"] else None
            if s["parent"] and (parent is None or parent.get("backup_powers_house")):
                s = {**s, "parent": ""}          # battery gone, or its backup sockets are the house's supply: a house socket
            out.append(s)
        return out

    def used_sensors(self, but: str | None = None) -> dict[str, str]:
        """Sensors HomePower already uses for something else (sensor -> what uses it), which a socket may not use: the grid
        sensors, smart meters' channels, batteries' own sensors and the other sockets."""
        used: dict[str, str] = {}
        st = self.coordinator.settings if self.coordinator is not None else None
        for ent in (getattr(st, "grid_entity", ""), getattr(st, "grid_export_entity", "")):
            if ent:
                used[ent] = "the grid reading (Settings > Grid meter)"
        for m in self.meters.values():
            for c in m.get("channels", []):
                if c.get("entity"):
                    used[c["entity"]] = meter_label(m["name"])
        for d in self.devices.values():
            for ent in (d.get("entities") or {}).values():
                if isinstance(ent, str) and ent:
                    used[ent] = f"battery {d.get('name') or d.get('device_id')}"
        for s in self.sockets.values():
            if s["socket_id"] != but:
                used[s["entity"]] = f"socket {s['name']}"
        return used

    def check_not_a_socket(self, entities: Any, what: str) -> None:
        """A sensor a socket already measures may not also be a battery's, a smart meter's or the grid reading (it would be
        counted twice): the other side of the check a socket's own save makes (used_sensors)."""
        mine = {s["entity"]: s["name"] for s in self.sockets.values()}
        for ent in entities:
            if isinstance(ent, str) and ent in mine:
                raise ValidationError(f"{ent} is already used by socket {mine[ent]}: it cannot also be {what}")

    async def save_socket(self, raw: dict[str, Any], new: bool = False) -> dict[str, Any]:
        s = socket_from_dict(raw)
        if new and (s["socket_id"] in self.sockets or s["socket_id"] in self._circuit_ids()):     # (or a meter's circuit)
            raise ValidationError("A socket with that name already exists. Give this one a different name.")
        if why := clash(s, self.used_sensors(but=s["socket_id"])):
            raise ValidationError(why)
        if s["parent"] and s["parent"] not in self.devices:
            raise ValidationError("the battery this socket is powered from is not in HomePower")
        self.sockets[s["socket_id"]] = s
        await self._apply()
        return s

    async def delete_socket(self, socket_id: str) -> None:
        if socket_id not in self.sockets:
            raise ValidationError("unknown socket")
        self.sockets.pop(socket_id)
        c = self.coordinator
        if c is not None:                        # its figures: a new socket with the same name starts from zero
            from .coord_sockets import socket_energy_key
            for end in ("_in", "_out"):
                c.meter.totals.pop(socket_energy_key(socket_id) + end, None)
            c.meter.add(socket_energy_key(socket_id), 0.0, None)         # its last reading: one added again starts afresh
            c._socket_reader._c.pop(f"sock:{socket_id}", None)          # and its counter's last count
            c.socket_log.forget(socket_id)
        self._remove_socket_entities(socket_id)
        await self._apply()

    def socket_candidates(self) -> list[dict[str, Any]]:
        """Sensors that could be a socket: power or energy sensors not used for anything else, smart plugs' first. Only
        offered: nothing is added without the user."""
        from homeassistant.helpers import entity_registry as er

        used, reg = self.used_sensors(), er.async_get(self.hass)
        out = []
        for st in self.hass.states.async_all("sensor"):
            unit = str(st.attributes.get("unit_of_measurement") or "").strip().lower()
            if unit not in ("w", "kw", "wh", "kwh") or st.entity_id in used:
                continue
            ent = reg.async_get(st.entity_id)
            if ent is not None and ent.platform in ("homepower", GLOW_DOMAIN):
                continue
            if _METER_NAME.search(st.entity_id):
                continue                     # the grid connection or a whole-house meter (a Glow over MQTT, say): never a socket
            out.append({"entity": st.entity_id, "name": str(st.attributes.get("friendly_name") or st.entity_id),
                        "unit": st.attributes.get("unit_of_measurement"), "power": unit in ("w", "kw"),
                        "plug": bool(ent is not None and (ent.platform in ("shelly", "tplink", "tasmota", "zha", "mqtt", "tuya", "meross_lan", "hue")
                                                          or "plug" in st.entity_id or "socket" in st.entity_id))})
        out.sort(key=lambda x: (not x["power"], not x["plug"], str(x["name"]).lower()))
        return out

    def _remove_socket_entities(self, socket_id: str) -> None:
        """Drop the energy sensor of a removed socket."""
        from homeassistant.helpers import entity_registry as er

        c = self.coordinator
        if c is None:
            return
        try:  # cosmetic clean-up: it must never stop a socket being removed
            reg, eid = er.async_get(self.hass), cast("ConfigEntry[Any]", c.config_entry).entry_id
            if ent := reg.async_get_entity_id("sensor", "homepower", f"{eid}_socket_{socket_id}_energy"):
                reg.async_remove(ent)
        except Exception:  # noqa: BLE001
            _LOGGER.debug("could not remove the sensor of socket %s", socket_id, exc_info=True)
