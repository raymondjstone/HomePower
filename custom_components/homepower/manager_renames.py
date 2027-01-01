"""An entity renamed in Home Assistant is followed (#778): its new id is taken over wherever HomePower keeps the old one, so a
price or grid sensor stays read, and a battery controlled through entities can still be commanded and handed back.

Part of HomePowerManager (manager.py), kept in its own file so each file has one concern: the methods run on
the manager itself and use its state."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

import logging

from .core.renames import swap

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import Event, HomeAssistant

    from .coordinator import HomePowerCoordinator

_LOGGER = logging.getLogger(__name__.rsplit(".", 1)[0] + ".manager")   # the manager's own logger


class RenamesMixin:
    if TYPE_CHECKING:    # used here but defined on the class this is mixed into: declared for the type checker only
        _apply: Any
        coordinator: HomePowerCoordinator | None
        devices: dict[str, dict[str, Any]]
        divert_on: str
        goals: dict[str, dict[str, Any]]
        hass: HomeAssistant
        meters: dict[str, dict[str, Any]]
        schedules: dict[str, dict[str, Any]]
        sockets: dict[str, dict[str, Any]]

    async def on_entity_registry(self, event: Event[Any]) -> None:
        """Home Assistant's entity registry changed: only an entity given a new id matters here."""
        old, new = event.data.get("old_entity_id"), event.data.get("entity_id")
        if event.data.get("action") != "update" or not old or not new or old == new:
            return
        try:
            await self.follow_rename(old, new)
        except Exception:  # noqa: BLE001 - following a rename must never break Home Assistant's own event
            _LOGGER.warning("could not follow %s, renamed to %s: pick it again where it is used", old, new, exc_info=True)

    async def follow_rename(self, old: str, new: str) -> bool:
        """Take `new` over wherever `old` is kept. True when it was used anywhere."""
        c = self.coordinator
        if c is None:
            return False
        used = False
        for mid, m in list(self.meters.items()):
            if (moved := swap(m, old, new)) != m:
                self._move_circuits(m, moved)
                self.meters[mid], used = moved, True
        for table in (self.devices, self.schedules, self.goals, self.sockets):
            for key, row in list(table.items()):
                if (row2 := swap(row, old, new)) != row:
                    table[key], used = row2, True
        # what HomePower switched or changed itself, to be switched off or put back later
        if self.divert_on == old:
            self.divert_on, used = new, True
        if c._divert_entity == old:
            c._divert_entity = new
        if (held := c.heat_held.pop(old, None)) is not None:
            c.heat_held[new], used = held, True
        for waiting in cast("tuple[dict[str, Any], ...]", (c._divert_told_off, c._heat_sent, c._heat_maybe, c._heat_skip)):     # (not yet seen to be done, #941)
            if old in waiting:
                waiting[new] = waiting.pop(old)
        used = c.appliance_runs.move(old, new) or used
        for run in c.appliances.values():
            if run.entity_id == old:
                run.entity_id, used = new, True
        entry = cast("ConfigEntry[Any]", c.config_entry)
        saved = {**entry.data, **entry.options}
        options = {k: v2 for k, v in saved.items() if (v2 := swap(v, old, new)) != v}
        if not used and not options:
            return False
        if options:
            self.hass.config_entries.async_update_entry(entry, options={**entry.options, **options})
        c._log("setup", f"{old} was renamed {new} in Home Assistant: followed")
        await self._apply()
        return True

    def _move_circuits(self, was: dict[str, Any], now: dict[str, Any]) -> None:
        """A meter's circuit is known by its sensor's id: its energy so far goes with it to the new one."""
        from .coord_sockets import socket_energy_key
        from .core.meters import circuit_sockets

        c = cast("HomePowerCoordinator", self.coordinator)
        for a, b in zip(circuit_sockets([was]), circuit_sockets([now])):
            old, new = a["socket_id"], b["socket_id"]
            if old == new or old in self.sockets:
                continue
            for end in ("_in", "_out"):
                if (kwh := c.meter.totals.pop(socket_energy_key(old) + end, None)) is not None:
                    c.meter.totals[socket_energy_key(new) + end] = kwh
            c.meter.forget(socket_energy_key(old))
            c.socket_log.move(old, new)
            c._socket_gaps.move(old, new)
            c.nights.move(old, new)
            self._remove_socket_entities(old)

    if TYPE_CHECKING:
        _remove_socket_entities: Any
