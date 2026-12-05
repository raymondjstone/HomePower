"""The IHD tab's HomeWizard Wi-Fi P1 meter sensors (ihd_homewizard.py): its power now, its import and export registers
(for the Energy dashboard), gas, and per phase figures where the smart meter sends them. Unique ids "hw_<serial>_<what>";
one device per meter. Made once the meter has answered, for the figures it gives."""
from __future__ import annotations
from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import (PERCENTAGE, EntityCategory, UnitOfElectricCurrent, UnitOfElectricPotential, UnitOfEnergy,
                                 UnitOfPower, UnitOfVolume)
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .manager_ihd import HW_UID

if TYPE_CHECKING:
    from .coordinator import HomePowerCoordinator
    from .core.homewizard import HwReading
    from .ihd_homewizard import HwMeter

_E, _P, _V, _A, _G = SensorDeviceClass.ENERGY, SensorDeviceClass.POWER, SensorDeviceClass.VOLTAGE, SensorDeviceClass.CURRENT, SensorDeviceClass.GAS
_TOTAL, _NOW = SensorStateClass.TOTAL_INCREASING, SensorStateClass.MEASUREMENT
KWH, W, V, AMP = UnitOfEnergy.KILO_WATT_HOUR, UnitOfPower.WATT, UnitOfElectricPotential.VOLT, UnitOfElectricCurrent.AMPERE


def _value(r: HwReading, key: str) -> Any:
    """One figure of a reading, by the sensor's key: power, import, export, gas, tariff, wifi, power_l1, voltage_l2,
    current_l3, import_t1, export_t2..."""
    simple = {"power": r.power_w, "import": r.import_kwh, "export": r.export_kwh, "gas": r.gas_m3, "tariff": r.tariff,
              "wifi": r.wifi_strength}
    if key in simple:
        return simple[key]
    what, _, n = key.rpartition("_l")
    if what in ("power", "voltage", "current") and n.isdigit():
        return {"power": r.phases_w, "voltage": r.voltage_v, "current": r.current_a}[what].get(int(n))
    return r.tariff_kwh.get(key)                       # import_t1 ... export_t4


# key -> (device class, state class, unit, shown at first, diagnostic)
def _spec(key: str) -> tuple[Any, Any, Any, bool, bool]:
    if key == "power":
        return _P, _NOW, W, True, False
    if key in ("import", "export"):
        return _E, _TOTAL, KWH, True, False
    if key == "gas":
        return _G, _TOTAL, UnitOfVolume.CUBIC_METERS, True, False
    if key == "tariff":
        return None, None, None, True, True
    if key == "wifi":
        return None, _NOW, PERCENTAGE, False, True
    if key.startswith("power_l"):
        return _P, _NOW, W, False, False
    if key.startswith("voltage_l"):
        return _V, _NOW, V, False, False
    if key.startswith("current_l"):
        return _A, _NOW, AMP, False, False
    return _E, _TOTAL, KWH, False, False               # each tariff's register


def keys(r: HwReading) -> list[str]:
    """The sensors a reading has figures for."""
    out = [k for k in ("power", "import", "export", "gas", "tariff", "wifi") if _value(r, k) is not None]
    for what, got in (("power", r.phases_w), ("voltage", r.voltage_v), ("current", r.current_a)):
        out += [f"{what}_l{n}" for n in sorted(got)]
    return out + sorted(r.tariff_kwh)


class HomeWizardSensor(CoordinatorEntity["HomePowerCoordinator"], SensorEntity):
    _attr_has_entity_name = True

    def __init__(self, coord: HomePowerCoordinator, meter: HwMeter, key: str) -> None:
        super().__init__(coord)
        self._mid, self._key = meter.id, key
        self._attr_unique_id = f"{HW_UID}{meter.id}_{key}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, f"{HW_UID}{meter.id}")}, manufacturer="HomeWizard",
                                            model=str(meter.conf.get("product_name") or "Wi-Fi P1 meter"), name=meter.name,
                                            sw_version=str(meter.conf.get("firmware") or "") or None, serial_number=meter.id)
        dc, sc, unit, shown, diag = _spec(key)
        self._attr_device_class, self._attr_state_class, self._attr_native_unit_of_measurement = dc, sc, unit
        self._attr_entity_registry_enabled_default = shown
        if diag:
            self._attr_entity_category = EntityCategory.DIAGNOSTIC
        if dc in (_E, _G):
            self._attr_suggested_display_precision = 3
        base, _, n = key.rpartition("_l")
        if base in ("power", "voltage", "current") and n.isdigit():
            self._attr_translation_key, self._attr_translation_placeholders = f"hw_{base}_phase", {"phase": n}
        elif key[:7] in ("import_", "export_"):
            self._attr_translation_key, self._attr_translation_placeholders = f"hw_{key[:6]}_tariff", {"tariff": key[-1]}
        else:
            self._attr_translation_key = f"hw_{key}"

    def _meter(self) -> HwMeter | None:
        hws = getattr(self.coordinator.manager, "homewizard", None)
        return hws.meter(self._mid) if hws is not None else None

    @property
    def available(self) -> bool:
        m = self._meter()
        if m is None or m.reading is None:
            return False
        # power and the like are "now": not shown once the meter has stopped answering; registers keep their last value
        return m.fresh() or self._attr_state_class == _TOTAL or self._key == "tariff"

    @property
    def native_value(self) -> Any:
        m = self._meter()
        return _value(m.reading, self._key) if m is not None and m.reading is not None else None


def homewizard_sensors(coord: HomePowerCoordinator, made: set[str]) -> list[SensorEntity]:
    """The P1 meters' sensors not made yet (made: their unique ids, kept by the caller)."""
    hws = getattr(coord.manager, "homewizard", None)
    out: list[SensorEntity] = []
    for m in hws.meters if hws is not None else []:
        if m.reading is None:
            continue
        for key in keys(m.reading):
            uid = f"{HW_UID}{m.id}_{key}"
            if uid not in made:
                made.add(uid)
                out.append(HomeWizardSensor(coord, m, key))
    return out
