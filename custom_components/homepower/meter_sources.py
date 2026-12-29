"""Reading the smart meters (core/meters.py): an Anker Smart Meter Gen 2 over Modbus TCP, an APsystems EZ1 or an OpenDTU over
their local APIs, or the Home Assistant sensors of a Shelly or any other meter. Each read returns a MeterReading; a failure is
a reading that says so, never an exception.

A solar inverter that takes an output limit (core/curtail.py, #498) has `limit_get()` (its limit now, and the range it takes,
in W) and `limit_set(watts)`; `can_limit()` says whether this one can."""
from __future__ import annotations
from typing import TYPE_CHECKING, Any

import asyncio
import logging
import math
import time

from .core.meter import _ENERGY_KWH, MeterReader, unit_key
from .core.meters import (ANKER_METER_BLOCKS, KINDS, P1_INFO, X1_METER_BLOCKS, MeterReading, combine, decode_anker_meter, decode_x1_meter,
                          shelly_channels, word_order)
from .drivers.modbus import ModbusError, ModbusTcpClient, describe_failure
from .drivers.local_http import err_words

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)
READ_TIMEOUT_S = 15
LOW_SUN_DEG, FADED_W = 15.0, 25.0     # a plug-in inverter that stops answering with the sun this low, its output under this: asleep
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
        if self.cfg.get("kind") == "anker_p1_meter":
            raw = {"ct1": raw["ct1"]}
            info = {k: v for k, v in info.items() if k in P1_INFO}
        info["age_s"] = 0.0
        return combine(self.cfg, raw, info)

    async def close(self) -> None:
        await self.client.close()


class X1MeterSource:
    """The meter wired to an Anker X1, read through the X1: the X1's own copy of the meter's registers. The X1's driver
    (`driver` finds it now) reads them right after its own registers each cycle, so the meter adds no requests alongside the
    battery's (a slow X1 queueing both made its own reads run late and its figures go stale). The Test button (force) reads
    them at once. Nothing to close: the connection is the X1's."""

    BRIEF_S = 2.0                            # how long it waits for an X1 whose last read failed: it must not hold up the cycle (#1020)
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
                    await asyncio.wait_for(asyncio.shield(pending), self.BRIEF_S if getattr(drv, "last_error", None) else READ_TIMEOUT_S)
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


class _HttpSolarSource:
    """A plug-in solar inverter read over its own local API (an EZ1, an OpenDTU): one request or two each cycle, asked again
    less often while it does not answer (an inverter switches itself off at night)."""

    def __init__(self, cfg: dict[str, Any], night: Any = None) -> None:
        self.cfg = cfg
        self.night = night or (lambda: (False, None))   # the sun now: (below the horizon, its elevation in degrees or None)
        self._last_w: float | None = None              # its last output read (W)
        self._retry_at = 0.0
        self._wait = 0.0
        self._last_error = ""
        self._info: dict[str, Any] = {}

    async def _read(self) -> tuple[float | None, dict[str, Any]]:
        raise NotImplementedError  # pragma: no cover - each reader has its own

    async def read(self, force: bool = False) -> MeterReading:
        now = time.monotonic()
        key = self.cfg["channels"][0]["key"] if self.cfg.get("channels") else "pv"
        if not force and now < self._retry_at:
            return self._asleep(key) or MeterReading(online=False, error=f"{self._last_error}; trying again in {round(self._retry_at - now)} s")
        try:
            power, info = await asyncio.wait_for(self._read(), READ_TIMEOUT_S)
        except Exception as err:  # noqa: BLE001 - the drivers' own errors and anything else: no reading
            self._last_error = err_words(err)
            self._wait = min(RETRY_MAX_S, max(RETRY_FIRST_S, self._wait * 2))
            self._retry_at = time.monotonic() + self._wait
            return self._asleep(key) or MeterReading(online=False, error=self._last_error)
        self._wait, self._retry_at = 0.0, 0.0
        self._last_w = power
        return combine(self.cfg, {key: power}, {**self._info, **info, "age_s": 0.0})

    async def probe(self) -> MeterReading:
        """The form's Test: a real answer or the real failure, never 'asleep' (that would pass a wrong address at night)."""
        night, self.night = self.night, lambda: (False, None)
        try:
            r = await self.read(force=True)
        finally:
            self.night = night
        if not r.online and self._asleep("pv") is not None:
            r.error = f"{r.error} (with the sun this low it may be asleep: try again when its panels have sun)"
        return r

    def _asleep(self, key: str) -> MeterReading | None:
        """No answer with the sun down, or with the sun low and its output faded away before it stopped answering: an EZ1
        runs on its panels and switches off at dusk until some time after dawn. That is 0 W of solar, not a meter gone (no
        daily 'no reading' alert); in daylight, or after stopping while it made power, it is a failed read."""
        try:
            below, elevation = self.night()
            dark = bool(below) or (elevation is not None and float(elevation) < LOW_SUN_DEG
                                   and (self._last_w is None or self._last_w < FADED_W))
        except Exception:  # noqa: BLE001 - no sun to go by: a failed read, as before
            dark = False
        return combine(self.cfg, {key: 0.0}, {**self._info, "asleep": True, "age_s": 0.0}) if dark else None

    def can_limit(self) -> bool:
        return True

    async def close(self) -> None:
        return None


class Ez1MeterSource(_HttpSolarSource):
    """An APsystems EZ1 microinverter (drivers/apsystems_ez1.py): its output, its details once an hour, its output limit."""

    INFO_EVERY_S = 3600.0

    def __init__(self, cfg: dict[str, Any], session: Any, night: Any = None) -> None:
        from .drivers.apsystems_ez1 import Ez1Client

        super().__init__(cfg, night)
        c = cfg["connection"]
        self.client = Ez1Client(session, c["host"], int(c.get("port") or 8050))
        self._info_at = -1e18

    async def _read(self) -> tuple[float | None, dict[str, Any]]:
        power, info = await self.client.output()
        if time.monotonic() - self._info_at >= self.INFO_EVERY_S:
            try:
                self._info = await self.client.device()
                self._info_at = time.monotonic()
            except Exception:  # noqa: BLE001 - only its details: the output is what counts
                _LOGGER.debug("could not read the EZ1's details", exc_info=True)
        return power, info

    async def limit_get(self) -> tuple[float | None, float, float]:
        if "max_w" not in self._info:
            self._info = await self.client.device()
            self._info_at = time.monotonic()
        return await self.client.limit(), float(self._info["min_w"]), float(self._info["max_w"])

    async def limit_set(self, watts: float) -> None:
        await self.client.set_limit(int(round(watts)))


class OpenDtuMeterSource(_HttpSolarSource):
    """Hoymiles microinverters through OpenDTU (drivers/opendtu.py): their output added up; a limit shared out by their size."""

    MIN_PCT = 3.0                 # the lowest relative limit a Hoymiles inverter keeps working at

    def __init__(self, cfg: dict[str, Any], session: Any, night: Any = None) -> None:
        from .drivers.opendtu import OpenDtuClient

        super().__init__(cfg, night)
        c = cfg["connection"]
        self.client = OpenDtuClient(session, c["host"], int(c.get("port") or 80), str(c.get("password") or ""))

    async def _read(self) -> tuple[float | None, dict[str, Any]]:
        return await self.client.live()

    def can_limit(self) -> bool:
        return bool(self.client.password)

    async def limit_get(self) -> tuple[float | None, float, float]:
        lim = await self.client.limits()
        if not lim:
            return None, 0.0, 0.0
        top = sum(t for _p, t in lim.values())
        return sum(p / 100 * t for p, t in lim.values()), top * self.MIN_PCT / 100, top

    async def limit_set(self, watts: float) -> None:
        lim = await self.client.limits()
        top = sum(t for _p, t in lim.values())
        if not top:
            from .drivers.opendtu import OpenDtuError

            raise OpenDtuError("OpenDTU reports no inverter to limit")
        for serial in lim:                       # the same share of each inverter's own size
            await self.client.set_limit(serial, watts / top * 100)


class ZendureSolarSource(_HttpSolarSource):
    """A Zendure SolarFlow with no battery pack, as a plug-in solar inverter (drivers/zendure.ZendureSolarClient, #502)."""

    def __init__(self, cfg: dict[str, Any], session: Any, night: Any = None) -> None:
        from .drivers.zendure import ZendureSolarClient

        super().__init__(cfg, night)
        c = cfg["connection"]
        self.client = ZendureSolarClient(session, c["host"], int(c.get("port") or 80))

    async def _read(self) -> tuple[float | None, dict[str, Any]]:
        return await self.client.output()

    async def limit_get(self) -> tuple[float | None, float, float]:
        return await self.client.limit()

    async def limit_set(self, watts: float) -> None:
        await self.client.set_limit(int(round(watts)))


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
        kwh: dict[str, float] = {}
        averaged = False          # a grid channel is a kWh counter: its power is an average over minutes, not a moment
        for c in self.cfg.get("channels", []):
            st = self.hass.states.get(c["entity"])
            if st is None:
                raw[c["key"]] = None
                continue
            unit = st.attributes.get("unit_of_measurement")
            raw[c["key"]] = self.reader.read(f"{self.cfg['meter_id']}:{c['key']}", st.state, unit, now)
            energy = unit_key(unit) in _ENERGY_KWH
            if (up := self.reader.take_kwh(f"{self.cfg['meter_id']}:{c['key']}")) is not None:
                kwh[c["key"]] = up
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
        r.kwh = kwh
        r.waiting = counting and (not r.online or bool(r.missing))
        if not r.online:
            r.error = ("its sensors are energy (kWh) counters: the power is worked out once they move (15 minutes still counts as none)"
                       if counting else "its sensors have no reading (unavailable, or not found)")
        return r

    # ---- an output limit through a number entity (core/curtail.py, #498): in W (or kW), or in % of the meter's rated_w
    def can_limit(self) -> bool:
        return bool(self.cfg.get("limit_entity"))

    def _limit_scale(self) -> tuple[Any, float]:
        """The limit entity's state and how many watts one of its units is (W 1, kW 1000, % rated_w / 100)."""
        from .core.curtail import CurtailError

        ent = str(self.cfg.get("limit_entity") or "")
        st = self.hass.states.get(ent)
        if st is None or st.state in ("unavailable", "unknown"):
            raise CurtailError(f"{ent} has no value")
        unit = str(st.attributes.get("unit_of_measurement") or "W").strip().lower()
        if unit == "%":
            rated = self.cfg.get("rated_w")
            if not rated:
                raise CurtailError(f"{ent} is in %: give the inverter's most output (W) in this meter's settings")
            return st, float(rated) / 100
        if unit not in ("w", "kw"):
            raise CurtailError(f"{ent} is in {unit}, not W, kW or %")
        return st, 1000.0 if unit == "kw" else 1.0

    async def limit_get(self) -> tuple[float | None, float, float]:
        st, scale = self._limit_scale()
        try:
            now: float | None = float(st.state) * scale
        except (TypeError, ValueError):
            now = None
        if now is not None and not math.isfinite(now):          # (#652)
            now = None                      # ("nan" or "inf" as a state: no reading, never a limit to work from)
        lo, hi = _attr_float(st, "min", 0.0), _attr_float(st, "max", 0.0)
        top = hi * scale if hi > 0 else float(self.cfg.get("rated_w") or 0) or (now or 0.0)
        # never below a few % of its size: a microinverter at 0 W (a Hoymiles' absolute limit takes 0) may stop and not restart
        return now, max(lo * scale, top * OpenDtuMeterSource.MIN_PCT / 100), top

    def limit_step(self) -> float:
        """The steps the limit goes in, in watts (10 % of an 800 W inverter: 80)."""
        st, scale = self._limit_scale()
        return max(0.0, _attr_float(st, "step", 0.0)) * scale

    async def limit_set(self, watts: float) -> None:
        st, scale = self._limit_scale()
        value = watts / scale
        step = _attr_float(st, "step", 0.0)
        if step > 0:
            value = round(round(value / step) * step, 6)
        lo, hi = _attr_float(st, "min", float("-inf")), _attr_float(st, "max", float("inf"))
        value = max(lo, min(hi, value))
        ent = str(self.cfg["limit_entity"])
        await self.hass.services.async_call(ent.split(".", 1)[0], "set_value", {"entity_id": ent, "value": value}, blocking=True)

    async def close(self) -> None:
        return None


def _attr_float(st: Any, key: str, default: float) -> float:
    try:
        v = float(st.attributes.get(key))
    except (TypeError, ValueError):
        return default
    return v if math.isfinite(v) else default


def _number(state: Any) -> bool:
    try:
        float(state)
    except (TypeError, ValueError):
        return False
    return True


MeterSource = AnkerMeterSource | X1MeterSource | Ez1MeterSource | OpenDtuMeterSource | ZendureSolarSource | EntityMeterSource


def make_source(hass: HomeAssistant, cfg: dict[str, Any], x1_driver: Any = None, session: Any = None) -> MeterSource:
    """A meter's reader. `x1_driver(device_id)`: the X1 battery's driver now (an X1's meter is read through it). `session`:
    the web session for a meter read over HTTP (Home Assistant's own, if not given)."""
    driver = KINDS[cfg["kind"]]["driver"]
    if driver == "anker_meter":
        return AnkerMeterSource(cfg)
    if driver == "x1_meter":
        return X1MeterSource(cfg, x1_driver or (lambda _did: None))
    if driver in ("ez1", "opendtu", "zendure_solar"):
        if session is None:
            from homeassistant.helpers.aiohttp_client import async_get_clientsession

            session = async_get_clientsession(hass)
        def night() -> tuple[bool, float | None]:
            sun = hass.states.get("sun.sun")
            if sun is None:
                return False, None
            el = sun.attributes.get("elevation")
            return sun.state == "below_horizon", float(el) if isinstance(el, (int, float)) else None

        if driver == "ez1":
            return Ez1MeterSource(cfg, session, night)
        return OpenDtuMeterSource(cfg, session, night) if driver == "opendtu" else ZendureSolarSource(cfg, session, night)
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


def device_model(devices: Any, dev: Any) -> str | None:
    """A device's model; a child device (Home Assistant's parts of a device) has none of its own: its parent's."""
    if hasattr(dev, "parent_device_id"):
        dev = devices.async_get(dev.parent_device_id)
    return dev.model if dev is not None else None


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
        out.append({"device_id": did, "name": ((dev.name_by_user or dev.name) if dev else None) or "Shelly", "model": device_model(dreg, dev),
                    "channels": chans})
    return sorted(out, key=lambda d: str(d["name"]).lower())


def integration_meter_list(hass: HomeAssistant) -> list[dict[str, Any]]:
    """Meters and solar inverters other integrations already read (core/meters.integration_meters)."""
    from homeassistant.helpers import device_registry as dr, entity_registry as er

    from .core.meters import INTEGRATION_PLATFORMS, integration_meters

    ereg, dreg = er.async_get(hass), dr.async_get(hass)
    sensors = []
    for e in ereg.entities.values():
        if e.domain not in ("sensor", "number") or e.disabled_by or not e.device_id or e.platform not in INTEGRATION_PLATFORMS:
            continue
        dev = dreg.async_get(e.device_id)
        sensors.append({"entity_id": e.entity_id, "unique_id": e.unique_id, "platform": e.platform, "device_id": e.device_id,
                        "device_name": (dev.name_by_user or dev.name) if dev else None, "device_model": device_model(dreg, dev),
                        "domain": e.domain, "state": (st.state if (st := hass.states.get(e.entity_id)) is not None else None)})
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
