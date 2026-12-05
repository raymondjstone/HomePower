"""The IHD tab's geo sensors (ihd_geo.py): per supply (electricity, gas) its power now, today's use and cost, the meter
register (for the Energy dashboard) and the unit rate. Unique ids "geo_<supply>_<what>"; one device per supply."""
from __future__ import annotations
from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import UnitOfEnergy, UnitOfPower, UnitOfVolume
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .manager_ihd import GEO_UID

if TYPE_CHECKING:
    from .coordinator import HomePowerCoordinator
    from .core.geo import GeoSupply

KEYS = ("power", "today", "cost", "register", "rate")


def _value(s: GeoSupply, key: str) -> Any:
    return {"power": s.power_w, "today": s.today_kwh, "cost": s.cost_today, "register": s.register, "rate": s.rate}[key]


class GeoSensor(CoordinatorEntity["HomePowerCoordinator"], SensorEntity):
    _attr_has_entity_name = True

    def __init__(self, coord: HomePowerCoordinator, supply: str, key: str) -> None:
        super().__init__(coord)
        self._supply, self._key = supply, key
        self._attr_unique_id = f"{GEO_UID}{supply}_{key}"
        self._attr_translation_key = f"geo_{key}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, f"{GEO_UID}{supply}")}, manufacturer="geo",
                                            model="Smart meter display", name=f"geo {supply}")
        if key == "power":
            self._attr_device_class, self._attr_state_class = SensorDeviceClass.POWER, SensorStateClass.MEASUREMENT
            self._attr_native_unit_of_measurement = UnitOfPower.WATT
        elif key in ("today", "register"):
            gas_m3 = key == "register" and supply == "gas"
            self._attr_device_class = SensorDeviceClass.GAS if gas_m3 else SensorDeviceClass.ENERGY
            self._attr_state_class = SensorStateClass.TOTAL_INCREASING
            self._attr_native_unit_of_measurement = UnitOfVolume.CUBIC_METERS if gas_m3 else UnitOfEnergy.KILO_WATT_HOUR
            self._attr_suggested_display_precision = 3
        elif key == "cost":
            self._attr_device_class, self._attr_native_unit_of_measurement = SensorDeviceClass.MONETARY, "GBP"
        else:
            self._attr_native_unit_of_measurement = "GBP/kWh"

    def _s(self) -> GeoSupply | None:
        acc = getattr(self.coordinator.manager, "geo", None)
        return acc.supply(self._supply) if acc is not None else None

    @property
    def available(self) -> bool:
        s = self._s()
        if s is None or _value(s, self._key) is None:
            return False
        acc = getattr(self.coordinator.manager, "geo", None)
        return self._key != "power" or (acc is not None and acc.fresh())

    @property
    def native_value(self) -> Any:
        s = self._s()
        return _value(s, self._key) if s is not None else None


def geo_sensors(coord: HomePowerCoordinator, made: set[str]) -> list[SensorEntity]:
    acc = getattr(coord.manager, "geo", None)
    out: list[SensorEntity] = []
    for supply, s in (acc.reading.supplies.items() if acc is not None and acc.reading is not None else []):
        for key in KEYS:
            uid = f"{GEO_UID}{supply}_{key}"
            if uid not in made and _value(s, key) is not None:
                made.add(uid)
                out.append(GeoSensor(coord, supply, key))
    return out
