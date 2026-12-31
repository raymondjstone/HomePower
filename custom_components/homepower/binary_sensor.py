"""HomePower binary sensors: whether each Glow display (the IHD tab's Glow account, sensor_ihd.py) is online; and a good
time to use power (Settings > Advice and extras, #414): now is one of the cheap half-hours, one of the greener ones, or solar
is spare. Those three are there while the setting is on."""
from __future__ import annotations

import logging

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import HomePowerCoordinator
from .entity import HomePowerEntity, follow_setting
from .sensor_ihd import ihd_binary_sensors

PARALLEL_UPDATES = 0    # read-only: the coordinator does the fetching
_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    coord: HomePowerCoordinator = entry.runtime_data.coordinator
    follow_setting(hass, entry, coord, add, "good_time_sensors", lambda: [GoodTime(coord, entry, k) for k in ("cheap", "green", "surplus")])
    made: set[str] = set()
    gen = [coord.manager.ihd_gen]

    def _sync() -> None:
        if coord.manager.ihd_gen != gen[0]:
            made.clear()
            gen[0] = coord.manager.ihd_gen
        try:
            if ents := ihd_binary_sensors(coord, made):
                add(ents)
        except Exception:  # noqa: BLE001 - a display's sensor must never stop the cycle
            _LOGGER.debug("could not add the Glow displays' sensors", exc_info=True)

    _sync()
    entry.async_on_unload(coord.async_add_listener(_sync))


class GoodTime(HomePowerEntity, BinarySensorEntity):
    """On while now is a good time to use power (#414): "cheap" (one of the cheap half-hours), "green" (in the lowest third of
    the coming day's carbon intensity) or "surplus" (solar to spare). Unknown when HomePower cannot tell (no prices, no
    carbon forecast, no grid reading)."""

    def __init__(self, coord: HomePowerCoordinator, entry: ConfigEntry, what: str) -> None:
        super().__init__(coord, entry)
        self._what = what
        self._attr_translation_key = f"good_time_{what}"
        self._attr_unique_id = f"{entry.entry_id}_good_time_{what}"

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.settings.good_time_sensors

    @property
    def is_on(self) -> bool | None:
        if not self.coordinator.settings.good_time_sensors:
            return None
        try:
            v = self.coordinator.good_time()[self._what]
        except Exception:  # noqa: BLE001 - only a hint for automations: never in the way of the update
            _LOGGER.debug("good time to use power: %s failed", self._what, exc_info=True)
            return None
        return None if v is None else bool(v)
