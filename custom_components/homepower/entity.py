"""What every HomePower entity has in common: it follows the coordinator and sits on the one HomePower device."""
from __future__ import annotations
from collections.abc import Callable, Iterable
from typing import Any, cast

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import HomePowerCoordinator
from .core.models import DeviceConfig
from .core.profiles import PROFILE_BY_ID

_LOGGER = logging.getLogger(__name__)


def system_device(entry_id: str) -> DeviceInfo:
    """HomePower itself: the totals, prices and switches (its device page shows the version installed)."""
    from . import VERSION

    return DeviceInfo(
        identifiers={(DOMAIN, entry_id)}, name="HomePower", manufacturer="HomePower", entry_type=DeviceEntryType.SERVICE, sw_version=VERSION,
        configuration_url="homeassistant://homepower",  # "Visit" button on the device page
    )


def battery_identifier(entry_id: str, device_id: str) -> tuple[str, str]:
    return (DOMAIN, f"{entry_id}_{device_id}")


def battery_device_name(name: str) -> str:
    """With each sensor's own name after it this reads as the sensors always have: "HomePower Garage charge"."""
    return f"HomePower {name}"


def find_device(registry: dr.DeviceRegistry, identifier: tuple[str, str], entry_id: str) -> dr.DeviceEntry | None:
    """One of HomePower's devices. Newer Home Assistant releases look it up by identifier and config entry."""
    if by_identifier := getattr(registry, "async_get_device_by_identifier", None):
        return cast("dr.DeviceEntry | None", by_identifier(identifier, entry_id))
    return registry.async_get_device(identifiers={identifier})


def _under_system(hass: HomeAssistant, entry_id: str) -> dict[str, Any]:
    """"Connected via HomePower": newer releases want the parent device's id, older ones its identifier."""
    if "via_device_id" not in DeviceInfo.__annotations__:
        return {"via_device": (DOMAIN, entry_id)}
    try:
        parent = find_device(dr.async_get(hass), (DOMAIN, entry_id), entry_id)
    except Exception:  # noqa: BLE001 - only how devices are shown
        _LOGGER.debug("could not find HomePower's device", exc_info=True)
        return {}
    return {"via_device_id": parent.id} if parent else {}


def battery_device(hass: HomeAssistant, entry_id: str, config: DeviceConfig) -> DeviceInfo:
    profile = PROFILE_BY_ID.get(config.kind) or {}
    return DeviceInfo(
        identifiers={battery_identifier(entry_id, config.device_id)}, name=battery_device_name(config.name),
        manufacturer=profile.get("vendor"), model=profile.get("label"),
        configuration_url="homeassistant://homepower", **cast(DeviceInfo, _under_system(hass, entry_id)),
    )


HOME_SENSOR_IDS = ("battery_power", "house_power", "grid_power", "external_solar_power")     # sensor.py's own, not a battery's


def battery_unique_id(entry_id: str, device_id: str, suffix: str) -> str:
    """A battery's sensor. The power of one named "Battery", "House" or "Grid" would be the home's own sensor of that id, so
    it gets another (#717): the ":" keeps it apart from every other battery's."""
    uid = f"{device_id}_{suffix}"
    return f"{entry_id}_{'bat:' if uid in HOME_SENSOR_IDS else ''}{uid}"


METER_SENSOR_SUFFIXES = ("grid", "solar", "house", "ct1", "ct2", "grid_in", "grid_out", "solar_in", "house_in")   # sensor.py's per-meter sensors


def _meter_ns(solar: bool) -> str:
    """A solar-only inverter (plug-in solar, a meter of solar alone: core/meters.solar_only) is an inverter in Home Assistant,
    not a meter (#499)."""
    return "inverter" if solar else "meter"


def meter_identifier(entry_id: str, meter_id: str, solar: bool = False) -> tuple[str, str]:
    """A smart meter's device, or a solar-only inverter's. The ":" keeps it apart from every battery's (battery ids are letters,
    digits and _ only)."""
    return (DOMAIN, f"{entry_id}_{_meter_ns(solar)}:{meter_id}")


def meter_unique_id(entry_id: str, meter_id: str, suffix: str, solar: bool = False) -> str:
    return f"{entry_id}_{_meter_ns(solar)}:{meter_id}_{suffix}"


def meter_device(hass: HomeAssistant, entry_id: str, meter: dict[str, Any], info: dict[str, Any] | None = None) -> DeviceInfo:
    from .core.meters import KINDS, solar_only

    kind = KINDS.get(meter.get("kind", "")) or {}
    info = info or {}
    extra: dict[str, Any] = {}
    if info.get("serial"):
        extra["serial_number"] = str(info["serial"])
    if info.get("firmware"):
        extra["sw_version"] = str(info["firmware"])
    return DeviceInfo(
        identifiers={meter_identifier(entry_id, meter["meter_id"], solar_only(meter))}, name=battery_device_name(meter["name"]),
        manufacturer=kind.get("vendor"), model=info.get("model") or kind.get("label"),
        configuration_url="homeassistant://homepower", **cast(DeviceInfo, {**_under_system(hass, entry_id), **extra}),
    )


def battery_ids(entry_id: str, stored: Iterable[str], meters: Iterable[str] = ()) -> set[tuple[str, str]]:
    """The device identifiers that belong to something HomePower still has: itself, each stored battery and each smart meter
    (as a meter or a solar-only inverter: the sensors drop the one it no longer is)."""
    return ({(DOMAIN, entry_id)} | {battery_identifier(entry_id, d) for d in stored}
            | {meter_identifier(entry_id, m, solar) for m in meters for solar in (False, True)})


def prepare_devices(hass: HomeAssistant, entry: ConfigEntry, stored: Iterable[str], meters: Iterable[str] = ()) -> None:
    """Before the sensors are added: HomePower's own device exists (the batteries hang off it), and devices of batteries
    deleted while HomePower was not loaded are gone. Cosmetic: it never stops setup."""
    try:
        registry = dr.async_get(hass)
        info = system_device(entry.entry_id)
        if from_info := getattr(registry, "async_get_or_create_from_info", None):
            from_info(config_entry_id=entry.entry_id, device_info=info)        # 2026.12+: a device info is no dict to unpack
        else:
            registry.async_get_or_create(config_entry_id=entry.entry_id, **info)
        keep = battery_ids(entry.entry_id, stored, meters)
        for device in list(dr.async_entries_for_config_entry(registry, entry.entry_id)):
            if not device.identifiers & keep:
                registry.async_remove_device(device.id)
    except Exception:  # noqa: BLE001
        _LOGGER.debug("could not tidy the device registry", exc_info=True)


def follow_setting(hass: HomeAssistant, entry: ConfigEntry, coord: HomePowerCoordinator, add: AddEntitiesCallback, setting: str,
                   make: Callable[[], list[Any]]) -> None:
    """The entities of an optional feature: there while its setting is on, gone while it is off (#1284: always there, they were
    for ever unavailable in a home that does not use it). Switched on again they are the same entities (their unique ids stay)."""
    shown: list[bool | None] = [None]

    def _sync() -> None:
        on = bool(getattr(coord.settings, setting))
        if on is shown[0]:
            return
        shown[0] = on
        ents = make()
        if on:
            add(ents)
            return
        try:
            registry, ids = er.async_get(hass), {e.unique_id for e in ents}
            for x in list(er.async_entries_for_config_entry(registry, entry.entry_id)):
                if x.unique_id in ids:
                    registry.async_remove(x.entity_id)
        except Exception:  # noqa: BLE001 - they are only unavailable then: it must never stop the cycle
            _LOGGER.debug("could not remove the entities of %s", setting, exc_info=True)

    _sync()
    entry.async_on_unload(coord.async_add_listener(_sync))


class HomePowerEntity(CoordinatorEntity[HomePowerCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coord: HomePowerCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coord)
        self._entry = entry
        self._attr_device_info = system_device(entry.entry_id)

    def _on_battery(self, device_id: str) -> None:
        """This entity belongs to one battery's own device."""
        config = next((a.config for a in self.coordinator.adapters if a.config.device_id == device_id), None)
        if config is not None:
            self._attr_device_info = battery_device(self.coordinator.hass, self._entry.entry_id, config)
