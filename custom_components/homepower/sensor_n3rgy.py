"""The IHD tab's n3rgy sensors (ihd_n3rgy.py): per fuel (electricity, gas) today's usage so far, yesterday's (once
complete) and when the newest half hour began. Unique ids "n3rgy_<fuel>_<what>"; one device per fuel."""
from __future__ import annotations
from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import UnitOfEnergy, UnitOfVolume
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .manager_ihd import N3RGY_UID

if TYPE_CHECKING:
    from .coordinator import HomePowerCoordinator
    from .core.n3rgy import N3Reading

KEYS = ("today", "yesterday", "newest")


def _value(r: N3Reading, key: str) -> Any:
    return {"today": r.today, "yesterday": r.yesterday, "newest": r.newest_at}[key]


class N3rgySensor(CoordinatorEntity["HomePowerCoordinator"], SensorEntity):
    _attr_has_entity_name = True

    def __init__(self, coord: HomePowerCoordinator, fuel: str, key: str, unit: str) -> None:
        super().__init__(coord)
        self._fuel, self._key = fuel, key
        self._attr_unique_id = f"{N3RGY_UID}{fuel}_{key}"
        self._attr_translation_key = f"n3rgy_{key}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, f"{N3RGY_UID}{fuel}")}, manufacturer="n3rgy",
                                            model="Smart meter data (DCC)", name=f"n3rgy {fuel}")
        if key == "newest":
            self._attr_device_class = SensorDeviceClass.TIMESTAMP
            return
        gas_m3 = unit != "kWh"
        self._attr_device_class = SensorDeviceClass.GAS if gas_m3 else SensorDeviceClass.ENERGY
        self._attr_native_unit_of_measurement = UnitOfVolume.CUBIC_METERS if gas_m3 else UnitOfEnergy.KILO_WATT_HOUR
        self._attr_suggested_display_precision = 3
        if key == "today":
            self._attr_state_class = SensorStateClass.TOTAL_INCREASING      # (falls to 0 each day: a new cycle)

    def _reading(self) -> N3Reading | None:
        acc = getattr(self.coordinator.manager, "n3rgy", None)
        return acc.fuels.get(self._fuel) if acc is not None else None

    @property
    def available(self) -> bool:
        r = self._reading()
        return r is not None and _value(r, self._key) is not None

    @property
    def native_value(self) -> Any:
        r = self._reading()
        return _value(r, self._key) if r is not None else None


def n3rgy_sensors(coord: HomePowerCoordinator, made: set[str]) -> list[SensorEntity]:
    """The sensors for the fuels n3rgy has given readings for, not made yet (made: their unique ids)."""
    acc = getattr(coord.manager, "n3rgy", None)
    out: list[SensorEntity] = []
    for fuel, r in (acc.fuels.items() if acc is not None else []):
        if r is None:
            continue
        for key in KEYS:
            uid = f"{N3RGY_UID}{fuel}_{key}"
            if uid not in made:
                made.add(uid)
                out.append(N3rgySensor(coord, fuel, key, r.unit))
    return out
