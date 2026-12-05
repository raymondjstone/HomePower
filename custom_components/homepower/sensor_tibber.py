"""The IHD tab's Tibber Pulse sensors (ihd_tibber.py): its power now, the import and export registers (for the Energy
dashboard) and the power per phase where the meter sends it. Unique ids "tibber_<bridge>_<what>"; one device."""
from __future__ import annotations
from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import UnitOfEnergy, UnitOfPower
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .manager_ihd import TIBBER_UID

if TYPE_CHECKING:
    from .coordinator import HomePowerCoordinator
    from .core.tibber import TibberReading

KEYS = ("power", "import", "export")


def _value(r: TibberReading, key: str) -> Any:
    if key.startswith("power_l"):
        return r.phases_w.get(int(key[-1]))
    return {"power": r.power_w, "import": r.import_kwh, "export": r.export_kwh}[key]


class TibberSensor(CoordinatorEntity["HomePowerCoordinator"], SensorEntity):
    _attr_has_entity_name = True

    def __init__(self, coord: HomePowerCoordinator, uid: str, key: str) -> None:
        super().__init__(coord)
        self._key = key
        self._attr_unique_id = f"{TIBBER_UID}{uid}_{key}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, f"{TIBBER_UID}{uid}")}, manufacturer="Tibber",
                                            model="Pulse IR", name="Tibber Pulse")
        if key.startswith("power"):
            self._attr_device_class, self._attr_state_class = SensorDeviceClass.POWER, SensorStateClass.MEASUREMENT
            self._attr_native_unit_of_measurement = UnitOfPower.WATT
        else:
            self._attr_device_class, self._attr_state_class = SensorDeviceClass.ENERGY, SensorStateClass.TOTAL_INCREASING
            self._attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
            self._attr_suggested_display_precision = 3
        if key.startswith("power_l"):
            self._attr_translation_key, self._attr_translation_placeholders = "tibber_power_phase", {"phase": key[-1]}
            self._attr_entity_registry_enabled_default = False
        else:
            self._attr_translation_key = f"tibber_{key}"

    @property
    def available(self) -> bool:
        p = getattr(self.coordinator.manager, "tibber", None)
        if p is None or p.reading is None or _value(p.reading, self._key) is None:
            return False
        return p.fresh() or self._attr_state_class == SensorStateClass.TOTAL_INCREASING

    @property
    def native_value(self) -> Any:
        p = getattr(self.coordinator.manager, "tibber", None)
        return _value(p.reading, self._key) if p is not None and p.reading is not None else None


def tibber_sensors(coord: HomePowerCoordinator, made: set[str]) -> list[SensorEntity]:
    p = getattr(coord.manager, "tibber", None)
    if p is None or p.reading is None:
        return []
    out: list[SensorEntity] = []
    for key in [*KEYS, *(f"power_l{n}" for n in sorted(p.reading.phases_w))]:
        uid = f"{TIBBER_UID}{p.uid}_{key}"
        if uid not in made and _value(p.reading, key) is not None:
            made.add(uid)
            out.append(TibberSensor(coord, p.uid, key))
    return out
