"""HomePower sensors: whole-system totals plus per-battery target/decision."""
from __future__ import annotations
from typing import Any, cast

import logging
import time

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import MATCH_ALL, PERCENTAGE, EntityCategory, UnitOfElectricCurrent, UnitOfElectricPotential, UnitOfEnergy, UnitOfPower, UnitOfTemperature
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coord_base import MONEY_EXPORT, MONEY_SAVED
from .coordinator import HomePowerCoordinator
from .core.models import Actual, Mode, heating_w
from .drivers.anker import EPS_MODELS, TOTALS_MODELS
from .core.meters import KINDS as METER_KINDS, meter_energy_keys, meter_house_key, solar_only
from .entity import METER_SENSOR_SUFFIXES, HomePowerEntity, battery_device_name, battery_identifier, battery_unique_id, find_device, follow_setting, meter_device, meter_identifier, meter_unique_id

PARALLEL_UPDATES = 0    # read-only: the coordinator does the fetching
_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    coord: HomePowerCoordinator = entry.runtime_data.coordinator
    add([BatteryFlow(coord, entry), StoredEnergy(coord, entry), GridPower(coord, entry),
         EnergyTotal(coord, entry, "grid_in", "grid_energy_imported"), EnergyTotal(coord, entry, "grid_out", "grid_energy_exported"),
         EnergyTotal(coord, entry, "pv_in", "solar_energy"), EnergyTotal(coord, entry, "pv_used_in", "solar_energy_used"),
         EnergyTotal(coord, entry, "load_in", "house_energy"),
         Savings(coord, entry, "today"), Savings(coord, entry, "month"), PriceNow(coord, entry),
         MoneyTotal(coord, entry, MONEY_EXPORT, "export_earnings"), MoneyTotal(coord, entry, MONEY_SAVED, "battery_savings"),
         HomeBattery(coord, entry), DailyShare(coord, entry, "self_consumption"), DailyShare(coord, entry, "cheap_share"),
         ExtSolarPower(coord, entry), HousePower(coord, entry)])
    follow_setting(hass, entry, coord, add, "base_load_watch", lambda: [UnmeteredLoad(coord, entry)])
    follow_setting(hass, entry, coord, add, "good_time_sensors", lambda: [NextCheap(coord, entry)])
    known: set[str] = set()
    known_meters: dict[str, tuple[str, frozenset[str], bool]] = {}     # meter id -> (name, what it has sensors for, solar only)
    names: dict[str, str] = {}              # each battery's name when its sensors were made, to follow a rename

    def _rename(did: str, new: str) -> None:
        """Renamed in the panel: the battery's device is renamed, and its sensors' names follow (their entity ids stay, so
        automations keep working). A name the user gave the device in Home Assistant is left as it is."""
        try:
            registry = dr.async_get(hass)
            if device := find_device(registry, battery_identifier(entry.entry_id, did), entry.entry_id):
                registry.async_update_device(device.id, name=battery_device_name(new))
        except Exception:  # noqa: BLE001 - only a name: it must never stop the sensors updating
            _LOGGER.debug("could not rename the device of %s", did, exc_info=True)

    described_bats: dict[str, tuple[str | None, str | None]] = {}

    def _describe_battery(a: Any) -> None:
        """The battery's device page shows its firmware (and serial number) as the vendors' own integrations do, once read;
        a firmware update is followed."""
        did = a.config.device_id
        act = coord.shown_actual(did)
        firmware = str(act.firmware) if act is not None and act.firmware else None
        serial = str((a.config.extra.get("connection") or {}).get("serial") or "") or None
        if not (firmware or serial) or described_bats.get(did) == (firmware, serial):
            return
        try:
            registry = dr.async_get(hass)
            if device := find_device(registry, battery_identifier(entry.entry_id, did), entry.entry_id):
                registry.async_update_device(device.id, sw_version=firmware or device.sw_version,
                                             serial_number=serial or device.serial_number)
                described_bats[did] = (firmware, serial)
        except Exception:  # noqa: BLE001 - only how the device is described
            _LOGGER.debug("could not describe the device of %s", did, exc_info=True)

    def _sync_meters() -> None:
        """Each smart meter is a device of its own with its grid, solar and house power (an Anker meter: each clamp set's too;
        its circuits' energy are sockets' sensors). A
        meter that stops measuring something loses that sensor; its device gets the model, serial and firmware once read.
        A solar-only inverter (plug-in solar) is an inverter in Home Assistant: a meter that becomes one, or stops being one,
        has its sensors and device made again under the other name (#499)."""
        now = {m["meter_id"]: m for m, _src in coord.meters}
        for mid in list(known_meters):
            if mid not in now:
                known_meters.pop(mid)
        ents: list[SensorEntity] = []
        for mid, m in now.items():
            want = frozenset(c["role"] for c in m["channels"] if c["role"] not in ("none", "circuit"))
            if METER_KINDS[m["kind"]]["driver"] == "anker_meter":
                want |= {c["key"] for c in METER_KINDS[m["kind"]]["channels"]}       # CT1 and CT2; a P1 Meter's one figure
            want |= {"grid_in", "grid_out"} if "grid" in want else set()        # its energy, for the Energy dashboard
            want |= {"solar_in"} if "solar" in want else set()
            want |= {"house_in"} if "house" in want else set()
            solar = solar_only(m)
            was = known_meters.get(mid)
            if was is None:
                # first seen (this start): sensors and a device kept under the other name (a meter of solar alone made before
                # #499) are moved to this one, nothing of them loaded yet: entity ids, history and what the user changed stay
                _move_meter(mid, solar)
            elif was[2] != solar:
                # a meter now, an inverter before (or the other way round), edited while running: its sensors and device under
                # the other name go first, so the new ones can take the same entity ids (their history carries on)
                _drop_meter_sensors(mid, frozenset(METER_SENSOR_SUFFIXES), not solar)
                _drop_meter_device(mid, not solar)
                described.pop(mid, None)
                was = None
            if was is not None and was[0] != m["name"]:
                _rename_meter(mid, m["name"], solar)
            have = was[1] if was else frozenset()
            if gone := have - want:
                _drop_meter_sensors(mid, gone, solar)
            for suffix in sorted(want - have):
                ents.append(MeterChannelPower(coord, entry, m, suffix) if suffix in ("ct1", "ct2")
                            else MeterEnergy(coord, entry, m, suffix) if suffix in ("grid_in", "grid_out", "solar_in", "house_in")
                            else MeterPower(coord, entry, m, suffix))
            known_meters[mid] = (m["name"], want, solar)
            _describe_meter(mid, solar)
        if ents:
            add(ents)

    described: dict[str, tuple[Any, ...]] = {}

    def _describe_meter(mid: str, solar: bool) -> None:
        r = coord.meter_readings.get(mid)
        info = r.info if r is not None and r.online else {}
        what = (info.get("model"), info.get("serial"), info.get("firmware"))
        if not any(what) or described.get(mid) == what:
            return
        try:
            registry = dr.async_get(hass)
            if device := find_device(registry, meter_identifier(entry.entry_id, mid, solar), entry.entry_id):
                model, serial, firmware = (str(v) if v else None for v in what)
                registry.async_update_device(device.id, model=model or device.model, serial_number=serial or device.serial_number,
                                             sw_version=firmware or device.sw_version)
                described[mid] = what
        except Exception:  # noqa: BLE001 - only how the device is described
            _LOGGER.debug("could not describe the device of meter %s", mid, exc_info=True)

    def _drop_meter_sensors(mid: str, suffixes: frozenset[str], solar: bool) -> None:
        from homeassistant.helpers import entity_registry as er

        try:
            reg = er.async_get(hass)
            for suffix in suffixes:
                if eid := reg.async_get_entity_id("sensor", DOMAIN, meter_unique_id(entry.entry_id, mid, suffix, solar)):
                    reg.async_remove(eid)
        except Exception:  # noqa: BLE001 - a sensor left over is untidy, not harmful
            _LOGGER.debug("could not remove a sensor of meter %s", mid, exc_info=True)

    def _rename_meter(mid: str, new: str, solar: bool) -> None:
        try:
            registry = dr.async_get(hass)
            if device := find_device(registry, meter_identifier(entry.entry_id, mid, solar), entry.entry_id):
                registry.async_update_device(device.id, name=battery_device_name(new))
        except Exception:  # noqa: BLE001 - only a name
            _LOGGER.debug("could not rename the device of meter %s", mid, exc_info=True)

    def _move_meter(mid: str, solar: bool) -> None:
        from homeassistant.helpers import entity_registry as er

        try:
            reg, eid = er.async_get(hass), entry.entry_id
            for suffix in METER_SENSOR_SUFFIXES:
                old = reg.async_get_entity_id("sensor", DOMAIN, meter_unique_id(eid, mid, suffix, not solar))
                if old is None:
                    continue
                if reg.async_get_entity_id("sensor", DOMAIN, meter_unique_id(eid, mid, suffix, solar)):
                    reg.async_remove(old)           # (both kept: the one under this name stays)
                else:
                    reg.async_update_entity(old, new_unique_id=meter_unique_id(eid, mid, suffix, solar))
            registry = dr.async_get(hass)
            if device := find_device(registry, meter_identifier(eid, mid, not solar), eid):
                if find_device(registry, meter_identifier(eid, mid, solar), eid):
                    registry.async_remove_device(device.id)
                else:
                    registry.async_update_device(device.id, new_identifiers={meter_identifier(eid, mid, solar)})
        except Exception:  # noqa: BLE001 - left under the old name is untidy, not harmful
            _LOGGER.debug("could not move the sensors of meter %s", mid, exc_info=True)

    def _drop_meter_device(mid: str, solar: bool) -> None:
        try:
            registry = dr.async_get(hass)
            if device := find_device(registry, meter_identifier(entry.entry_id, mid, solar), entry.entry_id):
                registry.async_remove_device(device.id)
        except Exception:  # noqa: BLE001 - a device left over is untidy, not harmful
            _LOGGER.debug("could not remove the old device of meter %s", mid, exc_info=True)

    known_sockets: dict[str, SocketEnergy] = {}

    def _sync_sockets() -> None:
        """Each socket's energy (HomePower's own total of what it drew), on HomePower's device, for the Energy dashboard's
        individual devices. A renamed socket's sensor is renamed; a removed one's goes (manager_sockets)."""
        now = {s["socket_id"]: s for s in coord.sockets}
        for sid in [k for k in known_sockets if k not in now]:
            known_sockets.pop(sid)
        ents: list[SensorEntity] = []
        reg = er.async_get(hass)
        for sid, sk in now.items():
            had = known_sockets.get(sid)
            if had is not None and had.entity_id and reg.async_get(had.entity_id) is None:
                had = None          # removed and added again before this ran (manager_sockets dropped its sensor): a new one
            if had is None:
                known_sockets[sid] = SocketEnergy(coord, entry, sk)
                ents.append(known_sockets[sid])
            elif had.translation_placeholders.get("name") != sk["name"] or (had.icon or "") != (sk.get("icon") or ""):
                had.follow(sk)
        if ents:
            add(ents)

    ihd_made: set[str] = set()
    ihd_gen = [coord.manager.ihd_gen]

    def _sync_ihd() -> None:
        from .sensor_ihd import ihd_sensors

        if coord.manager.ihd_gen != ihd_gen[0]:
            ihd_made.clear()
            ihd_gen[0] = coord.manager.ihd_gen
        if ents := ihd_sensors(coord, ihd_made):
            add(ents)

    def _sync() -> None:
        try:
            _sync_ihd()
        except Exception:  # noqa: BLE001 - the IHD tab's sensors must never stop the batteries' being added
            _LOGGER.debug("could not add the Glow account's sensors", exc_info=True)
        try:
            _sync_sockets()
        except Exception:  # noqa: BLE001 - the sockets' sensors must never stop the batteries' being added
            _LOGGER.debug("could not add the sockets' sensors", exc_info=True)
        try:
            _sync_meters()
        except Exception:  # noqa: BLE001 - the meters' sensors must never stop the batteries' being added
            _LOGGER.debug("could not add the smart meters' sensors", exc_info=True)
        known.intersection_update({a.config.device_id for a in coord.adapters})   # a re-added battery gets fresh sensors
        for a in coord.adapters:
            did, n = a.config.device_id, a.config.name
            if did in known and names.get(did) not in (None, n):
                _rename(did, n)
            names[did] = n
            if did in known:
                _describe_battery(a)
        new = [a.config for a in coord.adapters if a.config.device_id not in known]
        known.update(c.device_id for c in new)
        ents = []
        for c in new:
            ents += [BatterySoc(coord, entry, c.device_id, c.name), BatteryDevicePower(coord, entry, c.device_id, c.name),
                     BatterySolarPower(coord, entry, c.device_id, c.name),
                     BatteryTarget(coord, entry, c.device_id, c.name),
                     EnergyTotal(coord, entry, f"bat:{c.device_id}_in", "energy_charged", c.device_id),
                     EnergyTotal(coord, entry, f"bat:{c.device_id}_out", "energy_discharged", c.device_id),
                     Efficiency(coord, entry, c.device_id, c.name), Cycles(coord, entry, c.device_id, c.name, c.caps.capacity_wh),
                     StateOfHealth(coord, entry, c.device_id, c.name), MeasuredCapacity(coord, entry, c.device_id, c.name)]
            if c.extra.get("driver") == "anker_modbus":      # Anker's published registers (as the Anker SOLIX Extras integration shows them)
                ents += [BatteryTemperature(coord, entry, c.device_id, c.name), OperatingStatus(coord, entry, c.device_id, c.name),
                         AvailablePower(coord, entry, c.device_id, c.name, "charge"), AvailablePower(coord, entry, c.device_id, c.name, "discharge")]
                if not c.extra.get("house_meter"):           # a Solarbank: its battery heating
                    ents.append(HeatingPower(coord, entry, c.device_id, c.name))
                if c.kind in EPS_MODELS or c.extra.get("house_meter"):     # the E5000 Pro and the X1: the backup port
                    ents.append(BackupPortPower(coord, entry, c.device_id, c.name))
                if c.kind in TOTALS_MODELS:                  # the models Anker publishes them for: its own lifetime totals
                    ents += [AnkerTotal(coord, entry, c.device_id, c.name, k) for k in ANKER_TOTALS]
            if c.extra.get("house_meter"):     # Anker X1: the inverter's own PV inputs
                ents.append(PvTotal(coord, entry, c.device_id, c.name))
                for i in range(8):
                    ents += [PvString(coord, entry, c.device_id, c.name, i, kind) for kind in ("voltage", "current", "power")]
            names[c.device_id] = c.name
        add(ents)

    _sync()
    entry.async_on_unload(coord.async_add_listener(_sync))


class _Base(HomePowerEntity, SensorEntity):
    """A sensor written as it changes, but for a change that can wait (`_waits`): that is written within a minute. Each write
    is a row in Home Assistant's database, and a home with a few batteries wrote some 230,000 a day (#765, #767, #768)."""

    WRITE_EVERY_S = 60
    _written: tuple[float, bool, Any] | None = None        # when, and what was shown then: available, value

    def _step_w(self) -> int:
        """Settings > Home Assistant's database: the smallest change of a power that is written at once (0: any)."""
        return self.coordinator.settings.power_step_w

    def _may_wait(self) -> bool:
        return self._step_w() > 0 and self.device_class == SensorDeviceClass.POWER

    def _shown(self) -> Any:
        return self.native_value

    def _waits(self, value: Any, was: Any) -> bool:
        """Whether this change can wait. Starting and stopping (from or to 0 W) never do."""
        return bool(0 < abs(value - was) < self._step_w() and value and was)

    @callback
    def _handle_coordinator_update(self) -> None:
        if self._may_wait():
            available, mono = self.available, time.monotonic()
            value = self._shown() if available else None
            if self._written is not None:
                at, was_available, was = self._written
                if available == was_available and (value is None) == (was is None) and mono - at < self.WRITE_EVERY_S \
                        and (value is None or self._waits(value, was)):
                    return
            self._written = (mono, available, value)
        super()._handle_coordinator_update()


class _EveryMinute(_Base):
    """A sensor written at most once a minute. A lifetime total moves by a watt-hour or so every cycle: these alone were some
    80,000 rows a day (#765). A total misses nothing by it (the next write has it all). One that goes back, or a reading that
    comes or goes, is written at once."""

    def _may_wait(self) -> bool:
        return True

    def _waits(self, value: Any, was: Any) -> bool:
        return not (self.state_class == SensorStateClass.TOTAL_INCREASING and value < was)


class _AnyBattery(_Base):
    """A total over the batteries' readings: unavailable when not one battery can be read."""

    @property
    def available(self) -> bool:
        shown = self.coordinator.shown_actuals().values()
        return super().available and (not self.coordinator.adapters or any(a.online for a in shown))


class BatteryFlow(_AnyBattery):
    """Net power across all batteries: + charging, - discharging."""

    _attr_translation_key = "battery_power"
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfPower.WATT

    def __init__(self, coord: HomePowerCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coord, entry)
        self._attr_unique_id = f"{entry.entry_id}_battery_power"

    @property
    def native_value(self) -> int | None:
        vals = [a.power_w for a in self.coordinator.shown_actuals().values() if a.online and a.power_w is not None]
        return round(sum(vals)) if vals else None


class StoredEnergy(_AnyBattery):
    _attr_translation_key = "stored_energy"
    _attr_device_class = SensorDeviceClass.ENERGY_STORAGE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR

    def __init__(self, coord: HomePowerCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coord, entry)
        self._attr_unique_id = f"{entry.entry_id}_stored_energy"

    @property
    def native_value(self) -> float | None:
        total, seen = 0.0, False
        for a in self.coordinator.adapters:
            act = self.coordinator.shown_actual(a.config.device_id)
            if act and act.online and act.soc is not None:
                total += act.soc / 100 * a.config.caps.capacity_wh
                seen = True
        return round(total / 1000, 2) if seen else None


class BatteryTarget(_Base):
    """What HomePower currently wants this battery to do (state) and why (attributes)."""

    _attr_translation_key = "target"
    _unrecorded_attributes = frozenset({MATCH_ALL})   # they change every cycle and have sensors of their own: keep the database small
    # an enum, so Home Assistant shows its states in words ("Monitor only", not monitor_only) and offers them in automations (#403)
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [m.value for m in Mode] + ["paused", "monitor_only", "unmanaged"]

    def __init__(self, coord: HomePowerCoordinator, entry: ConfigEntry, device_id: str, name: str) -> None:
        super().__init__(coord, entry)
        self._did = device_id
        self._on_battery(device_id)
        self._attr_unique_id = f"{entry.entry_id}_{device_id}_target"

    @property
    def native_value(self) -> str | None:
        st = self.coordinator._snap.devices.get(self._did)
        if not st:
            return None
        if self.coordinator.paused:
            return "paused"
        a = next((x for x in self.coordinator.adapters if x.config.device_id == self._did), None)
        if a is not None and not a.config.extra.get("control_enabled", True):
            return "monitor_only"           # what the plan would want is never sent to it: don't show it as if it were
        return st.desired.mode.value if st.desired else "unmanaged"

    # Its charge level and power move all the time and have sensors of their own: they wait. What HomePower decides does not.
    def _may_wait(self) -> bool:
        return True

    def _shown(self) -> Any:
        v = self.coordinator.devices_view(only=self._did).get(self._did) or {}
        return str([self.native_value, self._not_sent()] + [v.get(k) for k in ("decision", "desired_power_w", "mode", "online", "stale", "active_schedules",
                                                             "override", "last_error")])

    def _waits(self, value: Any, was: Any) -> bool:
        return bool(value == was)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        v = self.coordinator.devices_view(only=self._did).get(self._did, {})
        why = self._not_sent()
        return {**{k: v.get(k) for k in ("decision", "desired_power_w", "mode", "soc", "power_w", "online", "stale",
                                         "active_schedules", "override", "last_error", "reason")}, "sent": not why, "not_sent_because": why or None}

    def _not_sent(self) -> str:
        """Why what it shows is only planned (#1279): a test run, say. The words are the decision log's own keys."""
        c = self.coordinator
        st, a = c._snap.devices.get(self._did), next((x for x in c.adapters if x.config.device_id == self._did), None)
        why = "" if st is None or a is None else c._why_unsent(a, st, st.actual or Actual(online=False))
        return "" if why == "offline" and st is not None and st.link != "offline" else why     # (one missed reading is not offline yet)


class GridPower(_Base):
    """House grid power as seen by the batteries / your grid sensor: + importing, - exporting."""

    _attr_translation_key = "grid_power"
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfPower.WATT

    def __init__(self, coord: HomePowerCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coord, entry)
        self._attr_unique_id = f"{entry.entry_id}_grid_power"

    @property
    def native_value(self) -> int | None:
        v = self.coordinator.last_grid
        return None if v is None else round(v)


class _BatteryBase(_Base):
    def __init__(self, coord: HomePowerCoordinator, entry: ConfigEntry, device_id: str, name: str, suffix: str, translation_key: str) -> None:
        super().__init__(coord, entry)
        self._did = device_id
        self._on_battery(device_id)
        self._attr_translation_key = translation_key      # the name is in strings.json (entity.sensor.<key>.name)
        self._attr_unique_id = battery_unique_id(entry.entry_id, device_id, suffix)

    def _actual(self) -> Actual | None:
        return self.coordinator.shown_actual(self._did)     # the last reading while the readings are only stale


class _LiveReading(_BatteryBase):
    """A reading taken from the battery itself: unavailable once the battery is shown offline. (HomePower's own records for it,
    such as energy totals and cycles, stay available.)"""

    @property
    def available(self) -> bool:
        a = self._actual()
        return super().available and a is not None and a.online


class BatterySoc(_LiveReading):
    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = PERCENTAGE

    def __init__(self, coord: HomePowerCoordinator, entry: ConfigEntry, device_id: str, name: str) -> None:
        super().__init__(coord, entry, device_id, name, "soc", "charge")

    @property
    def native_value(self) -> float | None:
        a = self._actual()
        return None if a is None or a.soc is None else round(a.soc, 1)


class StateOfHealth(_LiveReading):
    """The state of health the battery reports (X1, EcoFlow); unknown for a battery that does not report one."""

    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coord: HomePowerCoordinator, entry: ConfigEntry, device_id: str, name: str) -> None:
        super().__init__(coord, entry, device_id, name, "soh", "state_of_health")

    @property
    def native_value(self) -> float | None:
        a = self._actual()
        return None if a is None else a.soh


class MeasuredCapacity(_BatteryBase):
    """What the battery really holds, measured by HomePower from long charges and discharges (core/capacity.py); unknown
    until it has seen a few. HomePower's own record, so it stays available while the battery is offline."""

    _attr_device_class = SensorDeviceClass.ENERGY_STORAGE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coord: HomePowerCoordinator, entry: ConfigEntry, device_id: str, name: str) -> None:
        super().__init__(coord, entry, device_id, name, "measured_capacity", "measured_capacity")

    @property
    def native_value(self) -> float | None:
        m = self.coordinator.capacity.measured(self._did)
        return None if m is None else round(m / 1000, 2)


class BatteryTemperature(_LiveReading):
    """The battery temperature the battery reports (Anker 10156)."""

    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coord: HomePowerCoordinator, entry: ConfigEntry, device_id: str, name: str) -> None:
        super().__init__(coord, entry, device_id, name, "temperature", "battery_temperature")

    @property
    def native_value(self) -> float | None:
        a = self._actual()
        return None if a is None else a.temp_c


class OperatingStatus(_LiveReading):
    """The battery system's own status (Anker 10000): on-grid, off-grid, standby or fault."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["on_grid", "off_grid", "standby", "fault"]
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coord: HomePowerCoordinator, entry: ConfigEntry, device_id: str, name: str) -> None:
        super().__init__(coord, entry, device_id, name, "status", "operating_status")

    @property
    def native_value(self) -> str | None:
        a = self._actual()
        return None if a is None else a.status


class AvailablePower(_LiveReading):
    """The charging or discharging power the battery says it can take now (Anker 10036 / 10038); it falls when it is cold."""

    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfPower.WATT
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coord: HomePowerCoordinator, entry: ConfigEntry, device_id: str, name: str, way: str) -> None:
        super().__init__(coord, entry, device_id, name, f"available_{way}", f"available_{way}_power")
        self._way = way

    @property
    def native_value(self) -> float | None:
        a = self._actual()
        return None if a is None else (a.avail_charge_w if self._way == "charge" else a.avail_discharge_w)


class BackupPortPower(_LiveReading):
    """What an Anker's off-grid (backup) port gives now (10233-10234; the E5000 Pro and the X1 have it)."""

    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfPower.WATT

    def __init__(self, coord: HomePowerCoordinator, entry: ConfigEntry, device_id: str, name: str) -> None:
        super().__init__(coord, entry, device_id, name, "backup_port", "backup_port_power")

    @property
    def native_value(self) -> float | None:
        a = self._actual()
        return None if a is None else a.eps_w


class HeatingPower(_LiveReading):
    """A Solarbank heating its battery (core/models.heating_w): what goes in that does not charge the battery, while it takes
    power in on its AC side. 0 otherwise."""

    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfPower.WATT
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coord: HomePowerCoordinator, entry: ConfigEntry, device_id: str, name: str) -> None:
        super().__init__(coord, entry, device_id, name, "heating", "heating_power")

    @property
    def native_value(self) -> float | None:
        a = self._actual()
        return None if a is None else heating_w(a)


ANKER_TOTALS = ("charge", "discharge", "load", "grid_in", "grid_out")


class AnkerTotal(_EveryMinute, _LiveReading):
    """A Solarbank's own lifetime energy total (Anker 10022-10034): what it has charged and discharged, and what the house
    used, bought and sent to the grid as it measures them."""

    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coord: HomePowerCoordinator, entry: ConfigEntry, device_id: str, name: str, key: str) -> None:
        super().__init__(coord, entry, device_id, name, f"own_total_{key}", f"own_total_{key}")
        self._key = key

    @property
    def native_value(self) -> float | None:
        a = self._actual()
        return None if a is None or a.totals is None else a.totals.get(self._key)


class BatteryDevicePower(_LiveReading):
    """+ charging, - discharging."""

    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfPower.WATT

    def __init__(self, coord: HomePowerCoordinator, entry: ConfigEntry, device_id: str, name: str) -> None:
        super().__init__(coord, entry, device_id, name, "power", "battery_device_power")

    @property
    def native_value(self) -> int | None:
        a = self._actual()
        return None if a is None or a.power_w is None else round(a.power_w)


class BatterySolarPower(_LiveReading):
    """The solar power the battery itself reports: the "Solar" figure on the side panel's battery cards
    (Solarbank: its PV power; EcoFlow: its PV sum; Anker X1: the total of its PV inputs, because its "PV power" register
    reads low, so it matches "PV input power" below).
    """

    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfPower.WATT
    def __init__(self, coord: HomePowerCoordinator, entry: ConfigEntry, device_id: str, name: str) -> None:
        super().__init__(coord, entry, device_id, name, "solar", "solar_power")

    @property
    def native_value(self) -> int | None:
        a = self._actual()
        return None if a is None or a.pv_w is None else round(a.pv_w)


class PvTotal(_LiveReading):
    """X1: total solar power at the inverter's PV inputs (register 10183)."""

    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfPower.WATT

    def __init__(self, coord: HomePowerCoordinator, entry: ConfigEntry, device_id: str, name: str) -> None:
        super().__init__(coord, entry, device_id, name, "pv_total", "pv_total")

    @property
    def native_value(self) -> int | None:
        a = self._actual()
        return None if a is None or a.pv_total_w is None else round(a.pv_total_w)


class PvString(_LiveReading):
    """X1: one PV string's voltage, current or power (V x A). Strings 5-8 are off until you enable them."""

    _KINDS = {"voltage": (SensorDeviceClass.VOLTAGE, UnitOfElectricPotential.VOLT, 1),
              "current": (SensorDeviceClass.CURRENT, UnitOfElectricCurrent.AMPERE, 2),
              "power": (SensorDeviceClass.POWER, UnitOfPower.WATT, 0)}
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coord: HomePowerCoordinator, entry: ConfigEntry, device_id: str, name: str, index: int, kind: str) -> None:
        super().__init__(coord, entry, device_id, name, f"pv{index + 1}_{kind}", f"pv_string_{kind}")
        self._attr_translation_placeholders = {"index": str(index + 1)}
        self._i, self._kind = index, kind
        self._attr_device_class, self._attr_native_unit_of_measurement, self._digits = self._KINDS[kind]
        self._attr_entity_registry_enabled_default = index < 4
        if kind != "power":
            self._attr_entity_category = EntityCategory.DIAGNOSTIC

    def _may_wait(self) -> bool:
        return self._kind != "power" or super()._may_wait()        # its power is written as every other power is

    def _waits(self, value: Any, was: Any) -> bool:
        return self._kind != "power" or super()._waits(value, was)

    @property
    def native_value(self) -> float | None:
        a = self._actual()
        if a is None or len(a.pv_strings) <= self._i:
            return None
        v, amps = a.pv_strings[self._i]
        digits: int = self._digits
        return round({"voltage": v, "current": amps, "power": v * amps}[self._kind], digits)


class ExtSolarPower(_Base):
    """Solar from another inverter (not a battery's own panels): what HomePower's smart meters measure, else what an Anker
    battery's paired meter measures. Counted in HomePower's solar energy and the house's use."""

    _attr_translation_key = "external_solar_power"
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfPower.WATT

    def __init__(self, coord: HomePowerCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coord, entry)
        self._attr_unique_id = f"{entry.entry_id}_external_solar_power"

    @property
    def native_value(self) -> int | None:
        v = self.coordinator.solar_ext_w
        return None if v is None else round(v)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"source": self.coordinator.solar_ext_source or None}


class _MeterBase(_Base):
    """A reading of one of HomePower's smart meters, on the meter's own device."""

    _attr_device_class: SensorDeviceClass | None = SensorDeviceClass.POWER
    _attr_state_class: SensorStateClass | str | None = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement: str | None = UnitOfPower.WATT

    def __init__(self, coord: HomePowerCoordinator, entry: ConfigEntry, meter: dict[str, Any], suffix: str) -> None:
        super().__init__(coord, entry)
        self._mid = meter["meter_id"]
        self._attr_device_info = meter_device(coord.hass, entry.entry_id, meter)
        self._attr_unique_id = meter_unique_id(entry.entry_id, self._mid, suffix, solar_only(meter))

    def _reading(self) -> Any:
        return self.coordinator.meter_readings.get(self._mid)

    @property
    def available(self) -> bool:
        r = self._reading()
        return super().available and any(m["meter_id"] == self._mid for m, _s in self.coordinator.meters) and r is not None and r.online


class MeterPower(_MeterBase):
    """The meter's grid power (+ importing), solar power or house power: the sum of its channels that measure it."""

    def __init__(self, coord: HomePowerCoordinator, entry: ConfigEntry, meter: dict[str, Any], role: str) -> None:
        super().__init__(coord, entry, meter, role)
        self._role = role
        if role == "grid":
            self._attr_translation_key = "meter_grid_power"
        elif role == "house":
            self._attr_translation_key = "meter_house_power"
        else:
            self._attr_translation_key = "meter_solar_power"

    @property
    def native_value(self) -> int | None:
        r = self._reading()
        v = None if r is None else getattr(r, f"{self._role}_w")
        return None if v is None else round(v)


class MeterChannelPower(_MeterBase):
    """Anker Smart Meter Gen 2: one clamp set's power as the meter measures it (+ from the grid side)."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coord: HomePowerCoordinator, entry: ConfigEntry, meter: dict[str, Any], key: str) -> None:
        super().__init__(coord, entry, meter, key)
        self._key = key
        self._attr_translation_key = "meter_ct1_power" if key == "ct1" else "meter_ct2_power"

    @property
    def native_value(self) -> int | None:
        r = self._reading()
        v = None if r is None else r.channels.get(self._key)
        return None if v is None else round(v)


class MeterEnergy(_EveryMinute, _MeterBase):
    """A meter's energy for the Energy dashboard: grid energy imported / exported (an Anker meter's own counters, which
    survive restarts; other meters' grid power added up by HomePower) and the solar energy it measures (added up)."""

    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_suggested_display_precision = 2

    def __init__(self, coord: HomePowerCoordinator, entry: ConfigEntry, meter: dict[str, Any], kind: str) -> None:
        super().__init__(coord, entry, meter, kind)
        self._kind = kind
        if kind == "grid_in":
            self._attr_translation_key = "meter_grid_energy_imported"
        elif kind == "grid_out":
            self._attr_translation_key = "meter_grid_energy_exported"
        elif kind == "house_in":
            self._attr_translation_key = "meter_house_energy"
        else:
            self._attr_translation_key = "meter_solar_energy"

    def _meter_cfg(self) -> dict[str, Any] | None:
        return next((m for m, _s in self.coordinator.meters if m["meter_id"] == self._mid), None)

    @property
    def available(self) -> bool:
        return super(_MeterBase, self).available and self._meter_cfg() is not None    # HomePower's own total: kept while offline

    @property
    def native_value(self) -> float | None:
        # HomePower's own totals (an Anker meter's: its counters' rises, coord_meters._count_meter_grid), which only go up
        if self._meter_cfg() is None:
            return None
        gkey, skey = meter_energy_keys(self._mid)
        if self._kind == "house_in":
            return round(self.coordinator.meter.get(f"{meter_house_key(self._mid)}_in"), 3)
        if self._kind == "solar_in":
            return round(self.coordinator.meter.get(f"{skey}_in"), 3)
        return round(self.coordinator.meter.get(f"{gkey}_{'in' if self._kind == 'grid_in' else 'out'}"), 3)


class SocketEnergy(_EveryMinute):
    """A socket's energy: what it has drawn, added up by HomePower from its sensor (core/sockets.py). Kept while the socket's
    sensor has no reading: it is a lifetime total."""

    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_suggested_display_precision = 2
    _attr_translation_key = "socket_energy"
    # its power changes with every reading (the socket's own sensor has it): recorded, each update wrote a new attributes row
    _unrecorded_attributes = frozenset({MATCH_ALL})

    def __init__(self, coord: HomePowerCoordinator, entry: ConfigEntry, sock: dict[str, Any]) -> None:
        super().__init__(coord, entry)
        self._sid = sock["socket_id"]
        self._attr_translation_placeholders = {"name": sock["name"]}
        self._attr_unique_id = f"{entry.entry_id}_socket_{self._sid}_energy"
        if sock.get("icon"):
            self._attr_icon = sock["icon"]

    def follow(self, sock: dict[str, Any]) -> None:
        """The socket's new name or icon (changed on the Sockets tab)."""
        self._attr_translation_placeholders = {"name": sock["name"]}
        self.__dict__.pop("name", None)          # Home Assistant keeps the name it worked out: it is worked out again
        self._attr_icon = sock.get("icon") or None    # none: the usual socket icon (icons.json)
        if self.hass is not None and self.entity_id:
            self.async_write_ha_state()

    @property
    def available(self) -> bool:
        return super().available and any(s["socket_id"] == self._sid for s in self.coordinator.sockets)

    @property
    def native_value(self) -> float:
        from .coord_sockets import socket_energy_key

        return round(self.coordinator.meter.get(socket_energy_key(self._sid) + "_in"), 3)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        from homeassistant.util import dt as dt_util

        d = self.coordinator.socket_log.day(dt_util.now().strftime("%Y-%m-%d"), self._sid)
        r = self.coordinator.socket_readings.get(self._sid) or {}
        return {"power_w": r.get("w"), "today_kwh": round(sum(d["kwh"]), 3) if d else 0.0,
                "today_cost": round(d["cost"], 2) if d and d["priced"] > 0 else None}


class EnergyTotal(_EveryMinute):
    """Lifetime kWh. Add these to the HA Energy dashboard (battery charged / discharged, grid, solar)."""

    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_suggested_display_precision = 2

    def __init__(self, coord: HomePowerCoordinator, entry: ConfigEntry, key: str, translation_key: str, device_id: str | None = None) -> None:
        super().__init__(coord, entry)
        if device_id is not None:
            self._on_battery(device_id)
        self._key = key
        self._attr_translation_key = translation_key
        self._attr_unique_id = f"{entry.entry_id}_energy_{key.replace(':', '_')}"

    @property
    def native_value(self) -> float:
        return round(self.coordinator.meter.get(self._key), 3)


class Savings(_Base):
    """Estimated money saved (avoided import minus the cost of grid charging). See the README for how.
    In Home Assistant's own currency, as MoneyTotal: shown as money, not as "0.0 £" (#1037)."""

    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = None
    _attr_suggested_display_precision = 2

    def __init__(self, coord: HomePowerCoordinator, entry: ConfigEntry, period: str) -> None:
        super().__init__(coord, entry)
        self._period = period
        self._attr_translation_key = "savings_today" if period == "today" else "savings_month"
        self._attr_unique_id = f"{entry.entry_id}_savings_{period}"

    @property
    def native_unit_of_measurement(self) -> str:
        return getattr(self.coordinator.hass.config, "currency", None) or "GBP"

    @property
    def native_value(self) -> float:
        from homeassistant.util import dt as dt_util

        now = dt_util.now()
        key = now.strftime("%Y-%m-%d") if self._period == "today" else now.strftime("%Y-%m")
        return round(self.coordinator.ledger.saved(key), 2) + 0.0   # + 0.0 turns -0.0 into 0.0


class MoneyTotal(_EveryMinute):
    """A lifetime money total Home Assistant keeps long-term statistics of: export earnings (every kWh sent to the grid at the
    export price then: usable as the Energy dashboard's export compensation) or the batteries' estimated savings. In Home
    Assistant's own currency (Settings > System > General), so the Energy dashboard accepts it."""

    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 2

    def __init__(self, coord: HomePowerCoordinator, entry: ConfigEntry, key: str, translation_key: str) -> None:
        super().__init__(coord, entry)
        self._key = key
        self._attr_translation_key = translation_key
        self._attr_unique_id = f"{entry.entry_id}_{key.replace(':', '_')}_total"

    @property
    def native_unit_of_measurement(self) -> str:
        return getattr(self.coordinator.hass.config, "currency", None) or "GBP"

    @property
    def native_value(self) -> float:
        return round(self.coordinator.meter.totals.get(self._key, 0.0), 4) + 0.0


class PriceNow(_Base):
    """The import price now. Its unit is in Home Assistant's own currency (GBP/kWh, not the panel's £ symbol): the Energy
    dashboard only takes a current-price entity in that unit (#398)."""

    _attr_translation_key = "price_now"

    def __init__(self, coord: HomePowerCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coord, entry)
        self._attr_unique_id = f"{entry.entry_id}_price_now"

    @property
    def native_unit_of_measurement(self) -> str:
        return f"{getattr(self.coordinator.hass.config, 'currency', None) or 'GBP'}/kWh"

    @property
    def native_value(self) -> float | None:
        from homeassistant.util import dt as dt_util

        p = self.coordinator._price_now(self.coordinator._rates(), dt_util.now())
        return None if p is None else round(p, 4)


class NextCheap(_Base):
    """When the next cheap period starts (#414: there with Settings > good time to use power on)."""

    _attr_translation_key = "next_cheap"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, coord: HomePowerCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coord, entry)
        self._attr_unique_id = f"{entry.entry_id}_next_cheap"

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.settings.good_time_sensors

    @property
    def native_value(self) -> Any:
        if not self.coordinator.settings.good_time_sensors:
            return None
        try:
            return self.coordinator.good_time()["next_cheap"]
        except Exception:  # noqa: BLE001 - only a hint for automations
            _LOGGER.debug("next cheap period failed", exc_info=True)
            return None


class Efficiency(_BatteryBase):
    """Round-trip efficiency over the weeks the Health card keeps (about six months): what came out or was kept over what
    went in, weeks marked as bad data left out, so a faulty spell does not drag it for good. Until a week can be judged,
    the same for this week so far, or over the battery's recorded life once that is many fillings (Health.so_far), as HomePower
    counts it on the battery's AC side; from the battery's own lifetime counters only while HomePower's counting is shown to miss energy (an X1 whose
    battery-power register reads 0 W while its charge falls): those count at the cells, so their round trip reads near
    100 % (#341, the same choice as the Health card's)."""

    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coord: HomePowerCoordinator, entry: ConfigEntry, device_id: str, name: str) -> None:
        super().__init__(coord, entry, device_id, name, "efficiency", "efficiency")

    @property
    def native_value(self) -> float | None:
        weeks = self.coordinator.health.overall(self._did)
        if weeks is not None:
            return weeks
        own = (self.coordinator.__dict__.get("_own_last") or {}).get(self._did)     # ((charged, discharged), when)
        from homeassistant.util import dt as dt_util

        if own is not None and self.coordinator._own_for_efficiency(self._did, dt_util.now().strftime("%Y-%m-%d")):
            cin, cout = float(own[0][0]), float(own[0][1])
            return round(100 * cout / cin, 1) if cin >= 1.0 else None   # needs >= 1 kWh of history
        m, act = self.coordinator.meter, self.coordinator.shown_actual(self._did)
        cap = next((a.config.caps.capacity_wh for a in self.coordinator.adapters if a.config.device_id == self._did), 0) / 1000
        return self.coordinator.health.so_far(self._did, m.get(f"bat:{self._did}_in"), m.get(f"bat:{self._did}_out"),
                                              act.soc / 100 * cap if act is not None and act.soc is not None else None, cap)


class Cycles(_BatteryBase):
    # TOTAL, not TOTAL_INCREASING: the count follows edits to the capacity, so it can step down, and Home Assistant would read
    # a step down as a meter reset and add the whole count to its statistics again.
    _attr_state_class = SensorStateClass.TOTAL
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_native_unit_of_measurement = "cycles"

    def __init__(self, coord: HomePowerCoordinator, entry: ConfigEntry, device_id: str, name: str, capacity_wh: int) -> None:
        super().__init__(coord, entry, device_id, name, "cycles", "cycles")

    @property
    def native_value(self) -> float:
        a = next((x for x in self.coordinator.adapters if x.config.device_id == self._did), None)
        cap_kwh = max(a.config.caps.capacity_wh if a else 1, 1) / 1000   # follows edits to the capacity
        # what it has discharged: by its own lifetime counter where it reports one (HomePower's counting can miss some, as for
        # the efficiency), else HomePower's
        own = (self.coordinator.__dict__.get("_own_last") or {}).get(self._did)
        out = float(own[0][1]) if own is not None else self.coordinator.meter.get(f"bat:{self._did}_out")
        return round(out / cap_kwh, 1)


class HousePower(_Base):
    """What the house is using now (W): the Flow tab's house figure, from the grid, the batteries and solar."""

    _attr_translation_key = "house_power"
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfPower.WATT

    def __init__(self, coord: HomePowerCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coord, entry)
        self._attr_unique_id = f"{entry.entry_id}_house_power"

    @property
    def native_value(self) -> int | None:
        return self.coordinator._house_now(self.coordinator.shown_actuals())


class UnmeteredLoad(_Base):
    """The house's always-on night load that no socket measures (W): there with Settings > always-on load on (#259)."""

    _attr_translation_key = "unmetered_load"
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfPower.WATT

    def __init__(self, coord: HomePowerCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coord, entry)
        self._attr_unique_id = f"{entry.entry_id}_unmetered_load"

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.settings.base_load_watch

    @property
    def native_value(self) -> int | None:
        v = self.coordinator.unmetered_w()
        return None if v is None else int(v)


class HomeBattery(_Base):
    """All batteries as one: charge level (state) plus totals in the attributes (the Lovelace card reads these)."""

    _attr_translation_key = "home_battery"
    _unrecorded_attributes = frozenset({MATCH_ALL})   # live figures for the card; the charge level itself is recorded
    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = PERCENTAGE

    def __init__(self, coord: HomePowerCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coord, entry)
        self._attr_unique_id = f"{entry.entry_id}_home_battery"

    def _fig(self) -> dict[str, Any]:
        return self.coordinator._combined(self.coordinator.shown_actuals())

    # The card shows the powers in its attributes: they are written as they change, or with the setting as a power sensor's are.
    def _may_wait(self) -> bool:
        return self._step_w() > 0

    def _shown(self) -> Any:
        one = self.extra_state_attributes["batteries"]
        return (str([self.native_value] + [[b[k] for k in ("id", "name", "soc", "online", "stale", "mode")] for b in one]),
                [b["power_w"] for b in one])

    def _waits(self, value: Any, was: Any) -> bool:
        return value[0] == was[0] and all(p == q or (p is not None and q is not None and super(HomeBattery, self)._waits(p, q))
                                          for p, q in zip(value[1], was[1]))

    @property
    def native_value(self) -> float | None:
        return cast("float | None", self._fig()["soc"])

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        fig = self._fig()
        v = self.coordinator.devices_view()

        def shown(did: str) -> dict[str, Any]:
            """What is not sent to it is no reason for what it does: then what is in the way (a monitor-only one's card says it, #1246)."""
            x = v.get(did) or {}
            return x if self.coordinator._told(did) is not None else {**x, "reason": x.get("why") if x.get("control_enabled") else ""}
        return {**fig, "homepower": True, "batteries": [self._battery(a.config, shown(a.config.device_id)) for a in self.coordinator.adapters]}

    @staticmethod
    def _battery(cfg: Any, x: dict[str, Any]) -> dict[str, Any]:
        """One battery for the card (homepower-card.js): its charge and power, and for the one-battery card what it is
        doing and why."""
        mode = x.get("mode")
        return {"id": cfg.device_id, "name": cfg.name, "soc": x.get("soc"), "power_w": x.get("power_w"),
                "online": bool(x.get("online")), "stale": bool(x.get("stale")),
                "mode": getattr(mode, "value", mode), "reason": x.get("reason") or "",
                "capacity_kwh": round(cfg.caps.capacity_wh / 1000, 1) if cfg.caps.capacity_wh else None,
                "monitor_only": not cfg.extra.get("control_enabled", True)}


class DailyShare(_Base):
    """Today's solar self-consumption or cheap-rate share of imports, in percent. A measurement, so Home Assistant keeps its
    long-term statistics: the share over months, not only the last days of history."""

    _attr_device_class = None
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = PERCENTAGE

    def __init__(self, coord: HomePowerCoordinator, entry: ConfigEntry, key: str) -> None:
        super().__init__(coord, entry)
        self._key = key
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry.entry_id}_{key}_today"

    @property
    def native_value(self) -> float | None:
        from homeassistant.util import dt as dt_util

        day = dt_util.now().strftime("%Y-%m-%d")
        return cast("float | None", getattr(self.coordinator.daily, self._key)(day))
