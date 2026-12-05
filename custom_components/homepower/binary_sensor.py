"""HomePower binary sensors: whether each Glow display (the IHD tab's Glow account, sensor_ihd.py) is online."""
from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import HomePowerCoordinator
from .sensor_ihd import ihd_binary_sensors

PARALLEL_UPDATES = 0    # read-only: the coordinator does the fetching
_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    coord: HomePowerCoordinator = entry.runtime_data.coordinator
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
