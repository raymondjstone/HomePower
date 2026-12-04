"""Reading the smart meters (core/meters.py): an Anker Smart Meter Gen 2 over Modbus TCP, or the Home Assistant sensors of a
Shelly or any other meter. Each read returns a MeterReading; a failure is a reading that says so, never an exception."""
from __future__ import annotations
from typing import TYPE_CHECKING, Any

import asyncio
import logging
import time

from .core.meter import MeterReader
from .core.meters import (ANKER_METER_BLOCKS, KINDS, X1_METER_BLOCKS, MeterReading, combine, decode_anker_meter, decode_x1_meter,
                          shelly_channels, word_order)
from .drivers.modbus import ModbusError, ModbusTcpClient, describe_failure

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)
READ_TIMEOUT_S = 15
RETRY_FIRST_S, RETRY_MAX_S = 30.0, 300.0    # a meter that does not answer is asked again after 30 s, then less often (5 min at most)


class AnkerMeterSource:
    """Anker SOLIX Smart Meter Gen 2: three reads of its input registers each cycle (Anker's own integration reads the same
    three blocks)."""

    def __init__(self, cfg: dict[str, Any], client: ModbusTcpClient | None = None) -> None:
        self.cfg = cfg
        c = cfg["connection"]
        self.client = client or ModbusTcpClient(c["host"], int(c.get("port", 502)), int(c.get("unit_id", 1)))
        self._retry_at = 0.0                 # monotonic time before which a meter that stopped answering is not asked again
        self._wait = 0.0
        self._last_error = ""
        self.order: str | None = None        # the word order the meter's readings last told (a reading near 0 W cannot)

    async def read(self, force: bool = False) -> MeterReading:
        """One read. A meter that did not answer is not asked again for a while: a meter that is switched off would otherwise
        cost every control cycle the seconds a connection attempt takes (the cycle waits for every reading)."""
        now = time.monotonic()
        if not force and now < self._retry_at:
            return MeterReading(online=False, error=f"{self._last_error}; trying again in {round(self._retry_at - now)} s")
        regs: dict[int, int] = {}
        try:
            for addr, n in ANKER_METER_BLOCKS:
                vals = await asyncio.wait_for(self.client.read_input(addr, n), READ_TIMEOUT_S)
                regs.update(zip(range(addr, addr + n), vals))
        except (ModbusError, asyncio.TimeoutError, OSError) as err:
            self._last_error = describe_failure(err).replace("the battery", "the meter")
            self._wait = min(RETRY_MAX_S, max(RETRY_FIRST_S, self._wait * 2))
            self._retry_at = time.monotonic() + self._wait
            return MeterReading(online=False, error=self._last_error)
        self._wait, self._retry_at = 0.0, 0.0
        self.order = word_order(regs, default=self.order)
        raw, info = decode_anker_meter(regs, self.order)
        info["age_s"] = 0.0
        return combine(self.cfg, raw, info)

    async def close(self) -> None:
        await self.client.close()


class X1MeterSource:
    """The meter wired to an Anker X1, read through the X1: the X1's own copy of the meter's registers. The X1's driver
    (`driver` finds it now) reads them right after its own registers each cycle, so the meter adds no requests alongside the
    battery's (a slow X1 queueing both made its own reads run late and its figures go stale). The Test button (force) reads
    them at once. Nothing to close: the connection is the X1's."""

    FRESH_S = 60.0                           # the X1's last copy older than this (its reads failing): no reading

    def __init__(self, cfg: dict[str, Any], driver: Any) -> None:
        self.cfg = cfg
        self._driver = driver
        self.order: str | None = None        # the word order the meter's readings last told

    async def read(self, force: bool = False) -> MeterReading:
        drv = self._driver(self.cfg["connection"]["battery"])
        client = getattr(drv, "client", None)
        if client is None:
            return MeterReading(online=False, error="its X1 is not in HomePower")
        if not force:
            drv.meter_wanted = True                        # read with the X1's own registers from its next read on
            pending = getattr(drv, "read_pending", None)
            if isinstance(pending, asyncio.Future) and not pending.done():
                try:                                       # this cycle's read of the X1 under way: its registers, not the last cycle's
                    await asyncio.wait_for(asyncio.shield(pending), READ_TIMEOUT_S)
                except asyncio.TimeoutError:
                    pass
            regs_now: dict[int, int] | None = getattr(drv, "meter_regs", None)
            if regs_now is None:
                return MeterReading(online=False, error=getattr(drv, "meter_error", None) or "waiting for the X1's next reading")
            age = time.monotonic() - float(getattr(drv, "meter_at", 0.0))
            if age > self.FRESH_S:
                return MeterReading(online=False, error=f"the X1 has not been read for {round(age)} s")
            return self._decode(regs_now, age, getattr(drv, "_order", None))
        regs: dict[int, int] = {}                          # the Test button: now, over the X1's connection
        try:
            for addr, n in X1_METER_BLOCKS:
                vals = await asyncio.wait_for(client.read_input(addr, n), READ_TIMEOUT_S)
                regs.update(zip(range(addr, addr + n), vals))
        except (ModbusError, asyncio.TimeoutError, OSError) as err:
            return MeterReading(online=False, error="its X1 did not answer: " + describe_failure(err))
        return self._decode(regs, 0.0, getattr(drv, "_order", None))

    def _decode(self, regs: dict[int, int], age: float, x1_order: str | None) -> MeterReading:
        """The X1's copy of its meter, in the X1's own word order (learnt from its own registers: low word first on the X1s
        seen), else the order the copy last told. Read by itself a reading near 0 W cannot tell, and read high word first
        it is 65536 W or more, and its kWh counters thousands."""
        status = regs.get(10631)
        if status not in (None, 0):          # 1 offline, 3 fault: the X1 has no reading from its meter, only its last numbers
            return MeterReading(online=False, error="the X1 says its meter is " + {1: "offline", 3: "at fault"}.get(status, f"in state {status}"))
        self.order = x1_order or word_order(regs, default=self.order)
        raw, info = decode_x1_meter(regs, self.order)
        info["age_s"] = round(age, 1)
        return combine(self.cfg, raw, info)

    async def close(self) -> None:
        return None


class EntityMeterSource:
    """A meter Home Assistant already reads (Shelly, or any other power / energy sensors): each channel is one sensor."""

    def __init__(self, hass: HomeAssistant, cfg: dict[str, Any], reader: MeterReader | None = None) -> None:
        self.hass, self.cfg = hass, cfg
        self.reader = reader or MeterReader()

    async def read(self) -> MeterReading:
        from homeassistant.util import dt as dt_util

        now = time.monotonic()
        raw: dict[str, float | None] = {}
        ages: dict[str, list[float]] = {}
        each: dict[str, float] = {}           # each channel's age (a circuit's, read as a socket is: core/meters.circuit_sockets)
        counting = False          # a kWh counter that has not moved yet: its power is not known until it does
        averaged = False          # a grid channel is a kWh counter: its power is an average over minutes, not a moment
        for c in self.cfg.get("channels", []):
            st = self.hass.states.get(c["entity"])
            if st is None:
                raw[c["key"]] = None
                continue
            unit = st.attributes.get("unit_of_measurement")
            raw[c["key"]] = self.reader.read(f"{self.cfg['meter_id']}:{c['key']}", st.state, unit, now)
            energy = str(unit or "").strip().lower() in ("wh", "kwh", "mwh")
            counting |= raw[c["key"]] is None and energy and _number(st.state)
            averaged |= energy and c["role"] == "grid"
            seen = getattr(st, "last_reported", None) or st.last_updated
            each[c["key"]] = max(0.0, (dt_util.utcnow() - seen).total_seconds())
            ages.setdefault(c["role"], []).append(each[c["key"]])
        # how old the grid reading is: only its grid sensors count (a phase that is not used, or a solar sensor that sits at
        # 0 W all night, may go a long time without an update; that does not make the grid figure old)
        used = ages.get("grid") or ages.get("house") or ages.get("solar")
        r = combine(self.cfg, raw, {"age_s": max(used) if used else None, "averaged": averaged or None,
                                    "channel_age_s": {k: round(v) for k, v in each.items()} or None})
        r.waiting = counting and (not r.online or bool(r.missing))
        if not r.online:
            r.error = ("its sensors are energy (kWh) counters: the power is worked out once they move (15 minutes still counts as none)"
                       if counting else "its sensors have no reading (unavailable, or not found)")
        return r

    async def close(self) -> None:
        return None


def _number(state: Any) -> bool:
    try:
        float(state)
    except (TypeError, ValueError):
        return False
    return True


MeterSource = AnkerMeterSource | X1MeterSource | EntityMeterSource


def make_source(hass: HomeAssistant, cfg: dict[str, Any], x1_driver: Any = None) -> MeterSource:
    """A meter's reader. `x1_driver(device_id)`: the X1 battery's driver now (an X1's meter is read through it)."""
    driver = KINDS[cfg["kind"]]["driver"]
    if driver == "anker_meter":
        return AnkerMeterSource(cfg)
    if driver == "x1_meter":
        return X1MeterSource(cfg, x1_driver or (lambda _did: None))
    return EntityMeterSource(hass, cfg)


def reading_view(cfg: dict[str, Any], r: MeterReading | None) -> dict[str, Any]:
    """A meter for the panel: its readings, and each channel's (as measured, before roles)."""
    if r is None:
        return {"online": False, "pending": True, "channels": {}}
    return {"online": r.online, "grid_w": _round(r.grid_w), "solar_w": _round(r.solar_w), "house_w": _round(r.house_w),
            "error": r.error, "missing": list(r.missing),
            "channels": {k: _round(v) for k, v in r.channels.items()},
            "info": {k: v for k, v in r.info.items() if v is not None}}


def _round(v: float | None) -> int | None:
    return None if v is None else round(v)


def shelly_devices(hass: HomeAssistant) -> list[dict[str, Any]]:
    """The Shelly devices in Home Assistant that have power sensors, each with its channels and their usual roles."""
    from homeassistant.helpers import device_registry as dr, entity_registry as er

    ereg, dreg = er.async_get(hass), dr.async_get(hass)

    def up(dev: Any) -> str | None:
        """The device this one hangs under: a child device's parent (Home Assistant's child devices, which have no
        via_device_id), else the device it is connected via (older releases)."""
        if hasattr(dev, "parent_device_id"):
            return dev.parent_device_id   # type: ignore[no-any-return]
        return getattr(dev, "via_device_id", None)

    def root(device_id: str) -> str:
        """The Shelly itself: Home Assistant puts each clamp of a Pro EM, and each phase of a Pro 3EM, on a child device of
        its own ("Channel 1", "Phase A") under the Shelly. One meter is the whole Shelly."""
        seen = {device_id}
        dev = dreg.async_get(device_id)
        while dev is not None and (pid := up(dev)) and pid not in seen:
            parent = dreg.async_get(pid)
            if parent is None or not any(d == "shelly" for d, _ in parent.identifiers):
                break
            seen.add(parent.id)
            dev = parent
        return dev.id if dev is not None else device_id

    by_dev: dict[str, list[dict[str, Any]]] = {}
    for e in ereg.entities.values():
        if e.platform != "shelly" or e.domain != "sensor" or e.disabled_by or not e.device_id:
            continue
        if (e.device_class or e.original_device_class) != "power":
            continue
        st = hass.states.get(e.entity_id)
        name = (st.attributes.get("friendly_name") if st else None) or e.name or e.original_name or e.entity_id
        by_dev.setdefault(root(e.device_id), []).append({"entity_id": e.entity_id, "unique_id": e.unique_id, "name": name})
    out = []
    for did, sensors in by_dev.items():
        dev = dreg.async_get(did)
        chans = shelly_channels(sensors)
        if not any(c["role"] != "none" for c in chans):
            continue         # a relay or plug with a power reading: not a meter
        out.append({"device_id": did, "name": ((dev.name_by_user or dev.name) if dev else None) or "Shelly", "model": dev.model if dev else None,
                    "channels": chans})
    return sorted(out, key=lambda d: str(d["name"]).lower())


def integration_meter_list(hass: HomeAssistant) -> list[dict[str, Any]]:
    """Meters already in Anker's official integration or the EcoFlow-Cloud integration (core/meters.integration_meters)."""
    from homeassistant.helpers import device_registry as dr, entity_registry as er

    from .core.meters import integration_meters

    ereg, dreg = er.async_get(hass), dr.async_get(hass)
    sensors = []
    for e in ereg.entities.values():
        if e.domain != "sensor" or e.disabled_by or not e.device_id or e.platform not in ("anker_solix_official", "ecoflow_cloud"):
            continue
        dev = dreg.async_get(e.device_id)
        sensors.append({"entity_id": e.entity_id, "unique_id": e.unique_id, "platform": e.platform, "device_id": e.device_id,
                        "device_name": (dev.name_by_user or dev.name) if dev else None, "device_model": dev.model if dev else None})
    found = integration_meters(sensors)
    for f in found:      # the address Anker's integration reads the meter at: the same meter, found on the network too
        dev = dreg.async_get(f["ha_device"])
        # newer releases give each device one config_entry_id (and report reading the old config_entries); older ones the set
        ids = {dev.config_entry_id} if dev is not None and hasattr(dev, "config_entry_id") else set(getattr(dev, "config_entries", None) or ())
        for ce_id in (ids if dev else ()):
            ce = hass.config_entries.async_get_entry(ce_id)
            if ce is not None and ce.domain == "anker_solix_official" and ce.data.get("ip_address"):
                f["host"] = str(ce.data["ip_address"])
    return found
