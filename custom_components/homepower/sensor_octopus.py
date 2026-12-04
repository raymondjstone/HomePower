"""The IHD tab's Octopus Home Mini sensors (ihd_octopus.py): per electricity meter its power now, today's usage and its
import and export registers (for the Energy dashboard). Unique ids "octo_<device id>_<what>"; one device per meter. Made
once the meter has a reading, for the figures it gives."""
from __future__ import annotations
from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import UnitOfEnergy, UnitOfPower
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .manager_ihd import OCTO_UID

if TYPE_CHECKING:
    from .coordinator import HomePowerCoordinator
    from .core.octopus import OctoReading
    from .ihd_octopus import OctoMeterState

KEYS = ("power", "today", "import", "export")


def _value(r: OctoReading, key: str) -> Any:
    return {"power": r.power_w, "today": r.today_kwh, "import": r.import_kwh, "export": r.export_kwh}[key]


class OctopusSensor(CoordinatorEntity["HomePowerCoordinator"], SensorEntity):
    _attr_has_entity_name = True

    def __init__(self, coord: HomePowerCoordinator, meter: OctoMeterState, key: str) -> None:
        super().__init__(coord)
        self._did, self._key = meter.device_id, key
        self._attr_unique_id = f"{OCTO_UID}{meter.device_id}_{key}"
        self._attr_translation_key = f"octo_{key}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, f"{OCTO_UID}{meter.device_id}")}, manufacturer="Octopus Energy",
                                            model="Home Mini", name=meter.name, serial_number=meter.serial or None)
        if key == "power":
            self._attr_device_class, self._attr_state_class = SensorDeviceClass.POWER, SensorStateClass.MEASUREMENT
            self._attr_native_unit_of_measurement = UnitOfPower.WATT
        else:
            self._attr_device_class, self._attr_state_class = SensorDeviceClass.ENERGY, SensorStateClass.TOTAL_INCREASING
            self._attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
            self._attr_suggested_display_precision = 3
        self._attr_entity_registry_enabled_default = key != "export"     # (switch it on if you export)

    def _meter(self) -> OctoMeterState | None:
        acc = getattr(self.coordinator.manager, "octopus", None)
        return acc.meter(self._did) if acc is not None else None

    @property
    def available(self) -> bool:
        m = self._meter()
        if m is None or m.reading is None or _value(m.reading, self._key) is None:
            return False
        return m.live() if self._key == "power" else True       # (registers and today's total keep their last value)

    @property
    def native_value(self) -> Any:
        m = self._meter()
        return _value(m.reading, self._key) if m is not None and m.reading is not None else None


def octopus_sensors(coord: HomePowerCoordinator, made: set[str]) -> list[SensorEntity]:
    """The Home Mini meters' sensors not made yet (made: their unique ids, kept by the caller)."""
    acc = getattr(coord.manager, "octopus", None)
    out: list[SensorEntity] = []
    for m in acc.meters if acc is not None else []:
        if m.reading is None:
            continue
        for key in KEYS:
            uid = f"{OCTO_UID}{m.device_id}_{key}"
            if uid not in made and _value(m.reading, key) is not None:
                made.add(uid)
                out.append(OctopusSensor(coord, m, key))
    return out
