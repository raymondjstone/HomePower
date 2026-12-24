"""The IHD tab's Glow sensors (ihd_glow.py), as the Hildebrand Glow (DCC) integration made them (sensor.py, mqtt_sensor.py,
binary_sensor.py there; MIT licence, notice in drivers/glow_api.py): the same names, units, device and state classes, and
unique ids of "glow_" + its own, so taking over from it (manager_ihd.py) keeps the entity ids and their history.

Each entity finds its meter by id in the running account every time, so a login saved again (a new account object) or
an account still being read never leaves an entity pointing at an old one."""
from __future__ import annotations
from typing import TYPE_CHECKING, Any

import time
from datetime import datetime

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.components.sensor import RestoreSensor, SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import EntityCategory, UnitOfEnergy, UnitOfPower, UnitOfVolume
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .core import ihd
from .manager_ihd import GLOW_UID

if TYPE_CHECKING:
    from .coordinator import HomePowerCoordinator
    from .ihd_glow import GlowAccount, GlowMeter

CURRENCY = "GBP"
_FALLBACK = ("usage", "rate", "standing_charge", "power")     # with the MQTT feed on, from the API while it is quiet
MANUFACTURER, MODEL = "Hildebrand", "Glow (DCC)"


def _account(coord: HomePowerCoordinator) -> GlowAccount | None:
    acc = getattr(coord.manager, "glow", None)
    return acc if acc is not None and acc.ready else None


def _device(meter: GlowMeter) -> DeviceInfo:
    return DeviceInfo(identifiers={(DOMAIN, f"{GLOW_UID}{meter.resource.id}")}, manufacturer=MANUFACTURER, model=MODEL,
                      name=meter.name, serial_number=meter.serial_number)


class _Glow(CoordinatorEntity["HomePowerCoordinator"]):
    _attr_has_entity_name = True

    def __init__(self, coord: HomePowerCoordinator, uid: str, device: DeviceInfo) -> None:
        super().__init__(coord)
        self._attr_unique_id = f"{GLOW_UID}{uid}"
        self._attr_device_info = device
        conf = getattr(coord.manager, "ihd_conf", {}).get("glow") or {}
        if old := (conf.get("entity_ids") or {}).get(self._attr_unique_id):
            self.entity_id = old            # taken over: the Glow integration's entity id, and so its history


class GlowMeterSensor(_Glow, RestoreSensor):
    """One value of one meter. key: usage | cost | export | standing_charge | rate | power | meter_reading |
    export_meter_reading | tariff | last_reading."""

    WRITE_EVERY_S = 60
    _shown: tuple[datetime, float] | None = None      # today's usage as last shown, and when
    _written: tuple[float, Any] | None = None         # a register: when it was written, and what

    @callback
    def _handle_coordinator_update(self) -> None:
        """A meter's register is written once a minute, as HomePower's own totals are (#794): it misses nothing by it. (Today's
        usage is written as it comes: it starts again at midnight, and what waited then would be lost.)"""
        if self._key in ("meter_reading", "export_meter_reading"):
            value, mono = self.native_value if self.available else None, time.monotonic()
            if self._written is not None:
                at, was = self._written
                if mono - at < self.WRITE_EVERY_S and (value == was or (value is not None and was is not None and value > was)):
                    return
            self._written = (mono, value)
        super()._handle_coordinator_update()

    def __init__(self, coord: HomePowerCoordinator, meter: GlowMeter, key: str, uid: str, mqtt: bool, register_energy: bool = False) -> None:
        super().__init__(coord, uid, _device(meter))
        self._rid, self._key, self._mqtt = meter.resource.id, key, mqtt
        self._attr_translation_key = "glow_gas_usage" if key == "usage" and meter.is_gas else f"glow_{key}"
        if key in ("usage", "export"):
            self._attr_device_class, self._attr_native_unit_of_measurement = SensorDeviceClass.ENERGY, UnitOfEnergy.KILO_WATT_HOUR
            self._attr_state_class = SensorStateClass.TOTAL_INCREASING
            if mqtt and key == "usage":
                self._attr_suggested_display_precision = 3
        elif key == "cost":
            self._attr_device_class, self._attr_native_unit_of_measurement = SensorDeviceClass.MONETARY, CURRENCY
            self._attr_state_class = SensorStateClass.TOTAL           # resets each day: with last_reset
        elif key == "standing_charge":
            self._attr_device_class, self._attr_native_unit_of_measurement = SensorDeviceClass.MONETARY, CURRENCY
            self._attr_suggested_display_precision = 4
        elif key == "rate":
            self._attr_native_unit_of_measurement = f"{CURRENCY}/{UnitOfEnergy.KILO_WATT_HOUR}"
            self._attr_suggested_display_precision = 4
        elif key == "power":
            self._attr_device_class, self._attr_state_class = SensorDeviceClass.POWER, SensorStateClass.MEASUREMENT
            self._attr_suggested_unit_of_measurement = UnitOfPower.WATT
            probed = ihd.unit_key(meter.current.units if meter.current else None)
            self._attr_native_unit_of_measurement = UnitOfPower.KILO_WATT if mqtt or probed == "kw" else UnitOfPower.WATT
        elif key in ("meter_reading", "export_meter_reading"):
            self._attr_state_class = SensorStateClass.TOTAL_INCREASING
            self._attr_suggested_display_precision = 3
            if mqtt:
                gas_volume = meter.is_gas and not register_energy
                self._attr_device_class = SensorDeviceClass.GAS if gas_volume else SensorDeviceClass.ENERGY
                self._attr_native_unit_of_measurement = UnitOfVolume.CUBIC_METERS if gas_volume else UnitOfEnergy.KILO_WATT_HOUR
                self._attr_entity_registry_enabled_default = key != "export_meter_reading"      # most homes do not export
            else:
                self._api_register_unit(meter)
        elif key == "tariff":
            self._attr_entity_category = EntityCategory.DIAGNOSTIC
        elif key == "last_reading":
            self._attr_device_class, self._attr_entity_category = SensorDeviceClass.TIMESTAMP, EntityCategory.DIAGNOSTIC
        if getattr(self, "_attr_device_class", None) == SensorDeviceClass.ENERGY and key in ("meter_reading", "export_meter_reading"):
            self._attr_suggested_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR

    def _api_register_unit(self, meter: GlowMeter) -> None:
        """The register's unit as the API gave it at setup (Wh on some meters, kWh on others), else the resource's."""
        units = meter.meter_read.units if meter.meter_read is not None else None
        self._units = units
        for u in (units, meter.resource.base_unit):
            key = ihd.unit_key(u)
            if key in ihd.ENERGY_KWH:
                self._attr_device_class = SensorDeviceClass.ENERGY
                self._attr_native_unit_of_measurement = {"wh": UnitOfEnergy.WATT_HOUR, "kwh": UnitOfEnergy.KILO_WATT_HOUR,
                                                         "mwh": UnitOfEnergy.MEGA_WATT_HOUR}[key]
                return
            if key in ihd.VOLUME_M3:
                self._attr_device_class = SensorDeviceClass.GAS
                self._attr_native_unit_of_measurement = UnitOfVolume.CUBIC_FEET if key.startswith("ft") else UnitOfVolume.CUBIC_METERS
                return

    def _meter(self) -> GlowMeter | None:
        acc = _account(self.coordinator)
        return next((m for m in acc.meters if m.resource.id == self._rid), None) if acc is not None else None

    @property
    def available(self) -> bool:
        m = self._meter()
        if m is None:
            return False
        acc = _account(self.coordinator)
        live = acc is not None and acc.feed_live(m)
        if self._key == "power":
            if self._mqtt and not live and acc is not None and acc.api_power_kw(m) is not None:
                return True                         # the feed quiet: the display's power through the API
            stamp = m.mqtt.received if self._mqtt and m.mqtt is not None else (m.power.timestamp if m.power is not None and not self._mqtt else None)
            return stamp is not None and (dt_util.utcnow() - stamp).total_seconds() < ihd.LIVE_STALE_S
        if self._mqtt and not live and self._key in _FALLBACK:
            # (today's usage: the feed's last day total while it is today's)
            return self._fallback(m) is not None or (m.mqtt is not None and (
                self._key != "usage" or dt_util.as_local(m.mqtt.received).date() == dt_util.now().date()))
        if self._mqtt and self._key in ("usage", "standing_charge", "rate", "meter_reading", "export_meter_reading"):
            return m.mqtt is not None
        return m.available or m.data.last_time is not None

    @property
    def native_value(self) -> Any:
        value = self._value()
        if self._key == "usage" and self._mqtt and isinstance(value, (int, float)):
            now = dt_util.now()
            value = ihd.day_total_shown(float(value), now, self._shown)
            self._shown = (now, value)
        return value

    async def async_added_to_hass(self) -> None:
        """What was shown before a restart: until the display's next message there is only the DCC's total, which is behind."""
        await super().async_added_to_hass()
        if self._key == "usage" and self._mqtt:
            data, last = await self.async_get_last_sensor_data(), await self.async_get_last_state()
            if data is not None and last is not None and isinstance(data.native_value, (int, float)):
                self._shown = (dt_util.as_local(last.last_updated), float(data.native_value))

    def _value(self) -> Any:
        m = self._meter()
        if m is None:
            return None
        d, q, k = m.data, m.mqtt, self._key
        acc = _account(self.coordinator)
        if self._mqtt and k in _FALLBACK and acc is not None and not acc.feed_live(m):
            fb = self._fallback(m)       # the feed quiet: Hildebrand's API (the DCC's half hours, the display through the API)
            if fb is not None:
                return fb
        if self._mqtt and q is not None and k in ("usage", "standing_charge", "rate", "power", "meter_reading", "export_meter_reading"):
            if k == "meter_reading":
                return q.volume_cumulative if self.device_class == SensorDeviceClass.GAS else q.import_cumulative
            return {"usage": ihd.scaled(q.import_day, 1, 3), "standing_charge": ihd.scaled(q.standing_charge, 1, 4),
                    "rate": ihd.scaled(q.unit_rate, 1, 4), "power": q.power, "export_meter_reading": q.export_cumulative}[k]
        if self._mqtt and k in ("usage", "standing_charge", "rate", "power", "meter_reading", "export_meter_reading"):
            return None
        if k == "usage":
            return ihd.scaled(d.usage, 1, 2)
        if k == "cost":
            return ihd.scaled(d.cost, 100, 2)
        if k == "export":
            return ihd.scaled(d.export, 1, 2)
        if k == "standing_charge":
            return ihd.scaled(d.rates.standing_charge if d.rates else None, 100, 4)
        if k == "rate":
            return ihd.scaled(d.rates.rate if d.rates else None, 100, 4)
        if k == "power":
            r = m.power
            if r is None or (ihd.unit_key(r.units) in ihd.POWER_KW
                             and (ihd.unit_key(r.units) == "kw") != (self._attr_native_unit_of_measurement == UnitOfPower.KILO_WATT)):
                return None         # a unit other than the one set up: never shown a thousand times out
            return r.value
        if k == "meter_reading":
            r = d.meter_read
            if r is None or ihd.unit_key(r.units) != ihd.unit_key(getattr(self, "_units", None)):
                return None         # the register's unit changed: wrong by a thousand for the statistics until reloaded
            return r.value
        if k == "tariff":
            cur = ihd.current_tariff(d.tariff_history, dt_util.utcnow())
            return cur.name if cur else None
        return d.last_time          # last_reading

    def _fallback(self, m: GlowMeter) -> Any:
        """A figure the display's feed gives, from Hildebrand's API instead (the feed quiet); None when it has none."""
        acc = _account(self.coordinator)
        if acc is None:
            return None
        rates, k = m.data.rates, self._key
        if k == "power":
            return acc.api_power_kw(m)
        if k in ("rate", "standing_charge"):
            return ihd.scaled(getattr(rates, "rate" if k == "rate" else "standing_charge") if rates else None, 100, 4)
        return ihd.scaled(acc.api_usage(m), 1, 3)

    @property
    def last_reset(self) -> datetime | None:
        m = self._meter()
        return m.data.cost_day_start if self._key == "cost" and m is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        m = self._meter()
        if m is None or self._key not in ("tariff", "last_reading"):
            return None
        if self._key == "last_reading":
            return {"data_available_from": m.first_time, "classifier": m.resource.classifier, "description": m.resource.description}
        cur = ihd.current_tariff(m.data.tariff_history, dt_util.utcnow())
        if cur is None:
            return {}
        return {"effective_from": cur.effective_from, "rate": ihd.scaled(cur.rate, 100, 4),
                "standing_charge": ihd.scaled(cur.standing_charge, 100, 4),
                "history": [{"name": e.name, "effective_from": e.effective_from, "rate": ihd.scaled(e.rate, 100, 4),
                             "standing_charge": ihd.scaled(e.standing_charge, 100, 4)} for e in m.data.tariff_history]}


class GlowMeterPointSensor(_Glow, SensorEntity):
    """A meter point (MPAN / MPRN): whether it is verified, until when the data may be read, the DCC's devices behind it."""
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coord: HomePowerCoordinator, mpxn: str, kind: str, meter: GlowMeter | None) -> None:
        device = _device(meter) if meter is not None else DeviceInfo(
            identifiers={(DOMAIN, f"{GLOW_UID}meterpoint-{mpxn}")}, manufacturer=MANUFACTURER, model=MODEL, name=f"Meter point {mpxn}")
        super().__init__(coord, f"meterpoint-{mpxn}", device)
        self._mpxn = mpxn
        self._attr_translation_key = f"glow_{kind}" if kind in ("mpan", "mprn") else "glow_meter_point"

    def _point(self) -> Any:
        acc = _account(self.coordinator)
        return next((mp for mp in acc.meter_points if mp.point.mpxn == self._mpxn), None) if acc is not None else None

    @property
    def available(self) -> bool:
        return self._point() is not None

    @property
    def native_value(self) -> str | None:
        return self._mpxn if self._point() is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        mp = self._point()
        if mp is None:
            return None
        p = mp.point
        return {"type": p.kind.upper(), "verified": p.is_verified, "consent_valid_until": p.valid_until,
                "inventory": [{"device_type": e.get("DeviceType"), "manufacturer": e.get("DeviceManufacturer"), "model": e.get("DeviceModel"),
                               "firmware_version": e.get("DeviceFirmwareVersion"), "status": e.get("DeviceStatus"), "eui": e.get("EUI"),
                               "smets_version": e.get("SmetsVersion"), "date_commissioned": e.get("DateCommissioned")} for e in mp.inventory]}


class GlowConnectivity(_Glow, BinarySensorEntity):
    """Whether a Glow display is sending to Hildebrand (it last sent within 10 minutes)."""
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coord: HomePowerCoordinator, device_id: str, description: str | None) -> None:
        name = description or "Glow gateway"
        super().__init__(coord, f"{device_id}-connectivity",
                         DeviceInfo(identifiers={(DOMAIN, f"{GLOW_UID}{device_id}")}, manufacturer=MANUFACTURER, model=name, name=name))
        self._did = device_id

    @property
    def available(self) -> bool:
        acc = _account(self.coordinator)
        return acc is not None and any(g.id == self._did for g in acc.gateways)

    @property
    def is_on(self) -> bool | None:
        acc = _account(self.coordinator)
        return acc.gateway_online(self._did) if acc is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        acc = _account(self.coordinator)
        return {"last_seen": acc.last_seen.get(self._did)} if acc is not None else None


def _register_is_energy(coord: HomePowerCoordinator, uid: str) -> bool:
    """Whether the meter's register sensor already exists in energy units (the API gives some gas registers in kWh): it
    stays so with the MQTT feed, or its statistics would break."""
    reg = er.async_get(coord.hass)
    eid = reg.async_get_entity_id("sensor", DOMAIN, f"{GLOW_UID}{uid}")
    e = reg.async_get(eid) if eid else None
    return e is not None and e.original_device_class == SensorDeviceClass.ENERGY


def ihd_sensors(coord: HomePowerCoordinator, made: set[str]) -> list[SensorEntity]:
    """The IHD tab's sensors not made yet (made: their unique ids, kept by the caller): the HomeWizard P1 meters', the
    Octopus Home Mini's, then the Glow account's."""
    from .sensor_homewizard import homewizard_sensors
    from .sensor_geo import geo_sensors
    from .sensor_n3rgy import n3rgy_sensors
    from .sensor_octopus import octopus_sensors
    from .sensor_tibber import tibber_sensors

    hws = homewizard_sensors(coord, made) + octopus_sensors(coord, made) + n3rgy_sensors(coord, made) + tibber_sensors(coord, made) + geo_sensors(coord, made)
    acc = _account(coord)
    if acc is None:
        return hws
    mq = acc.mqtt_mode
    want: list[tuple[str, Any]] = []
    for m in acc.meters:
        rid = m.resource.id

        def add(key: str, uid: str, meter: GlowMeter = m, energy: bool = False) -> None:
            want.append((uid, lambda: GlowMeterSensor(coord, meter, key, uid, mq, energy)))

        add("usage", rid)
        add("standing_charge", f"{rid}-tariff")
        add("rate", f"{rid}-rate")
        if mq:
            add("meter_reading", f"{rid}-meterread", energy=m.is_gas and _register_is_energy(coord, f"{rid}-meterread"))
            if m.is_electricity:
                add("power", f"{rid}-power")
                add("export_meter_reading", f"{rid}-export-meterread")
        else:
            if m.current is not None:
                add("power", f"{rid}-power")
            if m.meter_read is not None:
                add("meter_reading", f"{rid}-meterread")
        if m.cost_resource is not None:
            add("cost", m.cost_resource.id)
            add("tariff", f"{m.cost_resource.id}-tariff-history")
        if m.export_resource is not None:
            add("export", m.export_resource.id)
        add("last_reading", f"{rid}-last-time")
    for mp in acc.meter_points:
        want.append((f"meterpoint-{mp.point.mpxn}", lambda mp=mp: GlowMeterPointSensor(coord, mp.point.mpxn, mp.point.kind, mp.meter)))
    out = hws
    for uid, make in want:
        if uid not in made:
            made.add(uid)
            out.append(make())
    return out


def ihd_binary_sensors(coord: HomePowerCoordinator, made: set[str]) -> list[BinarySensorEntity]:
    acc = _account(coord)
    out: list[BinarySensorEntity] = []
    for g in acc.gateways if acc is not None else []:
        if g.id not in made:
            made.add(g.id)
            out.append(GlowConnectivity(coord, g.id, g.description))
    return out
