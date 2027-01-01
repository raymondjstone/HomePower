"""A Hildebrand Glow account in HomePower (the panel's IHD tab): its smart meters' half-hourly DCC data, tariffs and costs,
a Glow display's power and meter register (through the API, or the display's own MQTT feed), its meter points and whether
each display is online. Sensors: sensor.py (_sync_ihd) and binary_sensor.py.

Ported from the Hildebrand Glow (DCC) integration (github.com/raymondjstone/ha-hildebrandglow-dcc: coordinator.py,
discovery.py, helpers.py, services.py; MIT licence, Copyright (c) 2019 Harley Watson, notice in drivers/glow_api.py).
Polling as it did: the DCC data every 5 minutes but asked for only in the half-hour windows, a display's power and
last-seen time once a minute.
"""
from __future__ import annotations
from collections.abc import Callable, Coroutine
from typing import TYPE_CHECKING, Any

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from homeassistant.core import callback
from homeassistant.util import dt as dt_util

from .core import ihd
from .core.glow import STALE_S
from .core.ihd import MeterData, MqttMeterData
from .drivers.glow_api import (plain, CurrentReading, GlowApiClient, GlowApiError, GlowAuthError, GlowDevice, GlowError, MeterPoint, Resource,
                               VirtualEntity)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)
MALFORMED = (AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError)     # a response not shaped as documented
RETRY_S = 300            # setup failed (not the password): tried again after this


@dataclass
class GlowMeter:
    """A smart meter: its usage resource and all that hangs off it."""
    resource: Resource
    home: VirtualEntity
    cost_resource: Resource | None = None
    export_resource: Resource | None = None
    serial_number: str | None = None
    mpxn: str | None = None
    current: CurrentReading | None = None          # found at setup: a display's power through the API
    meter_read: CurrentReading | None = None       # found at setup: the register through the API
    first_time: datetime | None = None
    data: MeterData = field(default_factory=MeterData)
    power: CurrentReading | None = None
    mqtt: MqttMeterData | None = None
    daily_ok: bool = False
    available: bool = False                        # the last poll got something
    power_ok: bool = False
    power_retry: bool = False                      # the power probe failed for a passing reason: tried again each poll

    @property
    def supply(self) -> str:
        c = self.resource.classifier
        return "electricity" if c.startswith("electricity.") else "gas" if c.startswith("gas.") else "unknown"

    @property
    def is_electricity(self) -> bool:
        return self.resource.classifier == ihd.ELECTRICITY_USAGE

    @property
    def is_gas(self) -> bool:
        return self.resource.classifier == ihd.GAS_USAGE

    @property
    def name(self) -> str:
        return f"{self.home.name} smart {self.supply} meter" if self.home.name else f"Smart {self.supply} meter"


@dataclass
class GlowMeterPoint:
    point: MeterPoint
    inventory: list[dict[str, Any]]
    meter: GlowMeter | None


class _Calls:
    """The calls of one poll: a refused login stops the account (AuthStop); any other failure costs only that call."""

    def __init__(self) -> None:
        self.made = self.failed = 0
        self.last_error: str | None = None

    async def __call__(self, coro: Coroutine[Any, Any, Any]) -> tuple[bool, Any]:
        self.made += 1
        try:
            return True, await coro
        except GlowAuthError:
            raise
        except GlowError as err:
            self.failed += 1
            self.last_error = str(err)
        except MALFORMED as err:
            self.failed += 1
            self.last_error = f"unexpected answer: {err!r}"
        return False, None

    @property
    def all_failed(self) -> bool:
        return self.made > 0 and self.failed == self.made


async def _probe(coro: Coroutine[Any, Any, Any], what: str) -> Any:
    """A call for something this account may not have (needs a Glow display): None if not."""
    try:
        return await coro
    except GlowAuthError:
        raise
    except GlowApiError as err:
        if err.status not in ihd.UNSUPPORTED_STATUSES:
            _LOGGER.warning("Glow: could not %s: %s", what, err)
    except (GlowError, *MALFORMED) as err:
        _LOGGER.warning("Glow: could not %s: %s", what, err)
    return None


async def _probe_passing(coro: Coroutine[Any, Any, Any], what: str, tries: int = 0) -> tuple[Any, bool]:
    """As _probe, and whether a failure was a passing one (worth asking again later): anything but an answer that the
    account does not have it. tries: how often it was asked again already. A passing failure is a warning once, when the first
    of those tries fails too (one that is over by then needs nobody, #1270); any other is one at once."""
    try:
        return await coro, False
    except GlowAuthError:
        raise
    except (GlowError, *MALFORMED) as err:
        gone = isinstance(err, GlowApiError) and err.status in ihd.UNSUPPORTED_STATUSES
        passing = not gone and not isinstance(err, MALFORMED)
        if not gone:
            _LOGGER.log(logging.WARNING if tries == int(passing) else logging.DEBUG,
                        "Glow: could not %s%s: %s", what, " (asked again in the next half hour)" if passing else "", err)
        return None, passing


class GlowAccount:
    """One Hildebrand Glow (Bright app) login and what it finds."""

    def __init__(self, hass: HomeAssistant, conf: dict[str, Any], client: GlowApiClient | None = None) -> None:
        from homeassistant.helpers.aiohttp_client import async_get_clientsession

        self.hass, self.conf = hass, conf
        self.client = client or GlowApiClient(async_get_clientsession(hass), conf["username"], conf["password"])
        self.mqtt_mode = bool(conf.get("mqtt"))
        self.status, self.error = "starting", ""          # starting | ok | auth_failed | error
        self.meters: list[GlowMeter] = []
        self.meter_points: list[GlowMeterPoint] = []
        self.gateways: list[GlowDevice] = []
        self._gw_tries = 0
        self.gateways_retry: list[GlowDevice] | None = []      # devices to ask about again (None: the device list itself)
        self._gw_window: Any = None
        self.last_seen: dict[str, datetime] = {}
        self.points_window: Any = None
        self.points_ok = False
        self.points_found = True               # the account's meter points could be listed (False: tried again each half hour)
        self.ready = False                     # discovery done: the sensors can be made
        self.mqtt_messages = 0
        self.mqtt_unroutable: set[str] = set()
        self._ticks = 0
        self._lock = asyncio.Lock()
        self._stopped = False
        self._unsub: Callable[[], None] | None = None
        self._next_try: float | None = None       # (monotonic time: the clock may be put right meanwhile, #1226)
        self._task: asyncio.Task[None] | None = None
        self._mqtt_unsub: Callable[[], None] | None = None
        self._mqtt_trying = False
        self.changed: Callable[[], None] | None = None     # told when there is something new for the sensors

    # --- life ---------------------------------------------------------------------------------------------------------

    def start(self) -> None:
        from homeassistant.helpers.event import async_track_time_interval

        self._unsub = async_track_time_interval(self.hass, self._tick, timedelta(seconds=ihd.ACCOUNT_POLL_S))
        self._spawn(self._setup())
        self._ensure_mqtt()

    def stop(self) -> None:
        self._stopped = True
        if self._unsub is not None:
            self._unsub()
            self._unsub = None
        if self._mqtt_unsub is not None:
            self._mqtt_unsub()
            self._mqtt_unsub = None
        if self._task is not None and not self._task.done():
            self._task.cancel()

    def _own_topic(self) -> str | None:
        """The feed's topic filter when its prefix has more than one level ("home/glow"): glow_local listens on +/+/SENSOR/+,
        which only a one-level prefix matches, so the account listens itself (the Glow integration's {prefix}/+/SENSOR/+)."""
        prefix = str(self.conf.get("prefix") or "").strip("/")
        return f"{prefix}/+/SENSOR/+" if self.mqtt_mode and "/" in prefix else None

    def _ensure_mqtt(self) -> None:
        """Listen on the feed's own topic if it needs one, once MQTT is set up (tried again each minute until then)."""
        if self._mqtt_unsub is None and not self._mqtt_trying and not self._stopped and self._own_topic() is not None \
                and "mqtt" in self.hass.config.components:
            self._mqtt_trying = True
            self.hass.async_create_background_task(self._subscribe(), "homepower glow mqtt")

    async def _subscribe(self) -> None:
        from homeassistant.components import mqtt
        from homeassistant.core import callback

        @callback
        def _msg(msg: Any) -> None:
            self.on_mqtt(msg.topic, msg.payload)

        try:
            unsub = await mqtt.async_subscribe(self.hass, str(self._own_topic()), _msg, 0)
        except Exception:  # noqa: BLE001 - tried again next minute
            _LOGGER.debug("Glow: could not listen on the display's MQTT feed", exc_info=True)
            return
        finally:
            self._mqtt_trying = False
        if self._stopped:           # stopped while subscribing: let it go, or it outlives the account
            unsub()
        else:
            self._mqtt_unsub = unsub

    def _spawn(self, coro: Coroutine[Any, Any, None]) -> None:
        if self._stopped or (self._task is not None and not self._task.done()):
            coro.close()
            return
        self._task = self.hass.async_create_background_task(coro, "homepower glow")

    @callback
    def _tick(self, _now: Any = None) -> None:
        # (a callback: run on the event loop. Without it Home Assistant runs the timer's function in a worker thread, where
        # the update it starts is never run: only the first read after a restart ever happened)
        self._ensure_mqtt()
        if self.status == "auth_failed":
            return                 # until the login is saved again: never try a refused password every minute
        if not self.ready:
            if self._next_try is not None and time.monotonic() >= self._next_try:
                self._spawn(self._setup())
            return
        self._spawn(self.poll())

    async def _guarded(self, fn: Callable[[], Coroutine[Any, Any, None]]) -> None:
        async with self._lock:
            try:
                await fn()
            except GlowAuthError as err:
                self.status, self.error = "auth_failed", str(err)
                _LOGGER.warning("Glow: the login was refused: enter it again in HomePower's IHD tab")
            if self.changed is not None:
                self.changed()

    async def _setup(self) -> None:
        await self._guarded(self._discover_all)

    async def _discover_all(self) -> None:
        try:
            await self.client.authenticate()
            meters = await self._discover_meters()
        except GlowAuthError:
            raise
        except (GlowError, *MALFORMED) as err:
            self.status, self.error = "error", str(err)
            self._next_try = time.monotonic() + RETRY_S
            _LOGGER.warning("Glow: could not read the account (tried again in 5 minutes): %s", err)
            return
        self.meters = meters
        self.meter_points = await self._discover_meter_points()
        self.gateways = await self._discover_gateways()
        self.points_ok, self.points_window = bool(self.meter_points), ihd.current_window(dt_util.now())
        self._gw_window = self.points_window
        self.ready, self.status, self.error = True, "ok", ""
        self._ticks = 0
        await self._poll()

    # --- discovery ----------------------------------------------------------------------------------------------------

    async def _discover_meters(self) -> list[GlowMeter]:
        meters: list[GlowMeter] = []
        for home in await self.client.get_virtual_entities():
            try:
                resources = await self.client.get_resources(home.id)
            except GlowApiError as err:
                if err.status not in ihd.UNSUPPORTED_STATUSES:
                    raise
                _LOGGER.warning("Glow: skipping a home the API will not serve: %s", err)     # an old one left on the account
                continue
            by_classifier: dict[str, GlowMeter] = {}       # within one home: a cost never paired with another home's meter
            for r in resources:
                if r.classifier in ihd.USAGE_CLASSIFIERS:
                    meter = GlowMeter(resource=r, home=home)
                    by_classifier[r.classifier] = meter
                    meters.append(meter)
            for r in resources:
                if r.classifier in ihd.COST_CLASSIFIERS and (m := by_classifier.get(r.classifier.removesuffix(".cost"))):
                    m.cost_resource = r
                elif r.classifier == ihd.ELECTRICITY_EXPORT and (m := by_classifier.get(ihd.ELECTRICITY_USAGE)):
                    m.export_resource = r
        for meter in meters:
            await self._probe_meter(meter)
        return meters

    async def _probe_meter(self, meter: GlowMeter) -> None:
        rid = meter.resource.id
        device = await _probe(self.client.get_device_for_resource(rid), "find the meter's device")
        if device is not None and device.hardware_id:
            meter.serial_number = device.hardware_id
        meter.first_time = await _probe(self.client.get_first_time(rid), "read how far back the data goes")
        if meter.is_electricity:
            # (with the MQTT feed too: its power is read through the API while the feed is quiet)
            await self._probe_power(meter)
        if self.mqtt_mode:
            return            # the register comes from the display's feed only (from two sources it could seem to go back)
        meter.meter_read = await _probe(self.client.get_meter_read(rid), "read the meter register")
        meter.data.meter_read = meter.meter_read

    async def _probe_power(self, meter: GlowMeter) -> None:
        """Whether the API gives this meter a display's power. Only an answer that the account has none rules it out; a
        passing failure (an outage, no answer) is tried again on the next poll (#240)."""
        try:
            current = await self.client.get_current(meter.resource.id)
        except GlowAuthError:
            raise
        except (GlowError, *MALFORMED) as err:
            gone = isinstance(err, GlowApiError) and err.status in ihd.UNSUPPORTED_STATUSES
            if not gone and not meter.power_retry:
                _LOGGER.warning("Glow: could not read the power (tried again each minute): %s", err)
            meter.power_retry = not gone
            return
        meter.power_retry = False
        # without a display the endpoint repeats the last stored reading, in kWh: an energy unit rules power out
        if current is not None and ihd.unit_key(current.units) not in ihd.ENERGY_KWH:
            meter.current = meter.power = current
            meter.power_ok = True

    async def _discover_meter_points(self) -> list[GlowMeterPoint]:
        out: list[GlowMeterPoint] = []
        points = await _probe(self.client.get_meter_points(), "read the meter points")
        self.points_found = points is not None
        for point in points or []:
            rids = await _probe(self.client.get_meter_point_resources(point.mpxn), "read a meter point's resources") or []
            meter = next((m for m in self.meters if m.resource.id in rids), None)
            supply = {"mpan": "electricity", "mprn": "gas"}.get(point.kind)
            if meter is None and supply is not None:
                same = [m for m in self.meters if m.supply == supply]
                meter = same[0] if len(same) == 1 else None
            inventory = await _probe(self.client.get_meter_point_inventory(point.mpxn), "read a meter point's devices") or []
            if meter is not None:
                meter.mpxn = point.mpxn
                if meter.serial_number is None:
                    wanted = "ESME" if meter.is_electricity else "GSME"
                    meter.serial_number = next((str(e["EUI"]) for e in inventory if e.get("DeviceType") == wanted and e.get("EUI")), None)
            out.append(GlowMeterPoint(point=point, inventory=inventory, meter=meter))
        return out

    async def _discover_gateways(self, tries: int = 0) -> list[GlowDevice]:
        """The Glow displays: the devices that report when they last sent anything (the meters themselves never do). A
        device whose status failed for a passing reason (Hildebrand answering 500), or a device list that could not be
        read, is asked about again in the next half-hour window: otherwise the display would be missing until a restart."""
        gateways: list[GlowDevice] = []
        self._gw_tries = tries
        devices, passing = await _probe_passing(self.client.get_devices(), "read the devices", tries)
        self.gateways_retry = None if passing else []
        for device in devices or []:
            gateways += await self._probe_gateway(device, tries)
        return gateways

    async def _probe_gateway(self, device: GlowDevice, tries: int = 0) -> list[GlowDevice]:
        """[device] if it is a display (it says when it was last seen), else []; kept to ask again if that failed for now."""
        seen, passing = await _probe_passing(self.client.get_device_last_seen(device.id), "read when a display was last seen", tries)
        if seen is not None:
            self.last_seen[device.id] = seen
            return [device]
        if passing and self.gateways_retry is not None:
            self.gateways_retry.append(device)
        return []

    async def _retry_gateways(self) -> None:
        """The devices (or the device list) that failed for a passing reason, asked about again (#244)."""
        self._gw_tries += 1
        if self.gateways_retry is None:
            known = {g.id for g in self.gateways}
            self.gateways += [g for g in await self._discover_gateways(self._gw_tries) if g.id not in known]
            return
        again, self.gateways_retry = self.gateways_retry, []
        for device in again:
            self.gateways += await self._probe_gateway(device, self._gw_tries)

    # --- polling ------------------------------------------------------------------------------------------------------

    async def poll(self, force_daily: bool = False) -> None:
        async def run() -> None:
            if force_daily:
                self._ticks = 0
                for m in self.meters:
                    m.daily_ok = False
            await self._poll()
        await self._guarded(run)

    async def _poll(self) -> None:
        """Each minute: the displays (and the power through the API); every 5th, each meter's data."""
        due = self._ticks % (ihd.METER_POLL_S // ihd.ACCOUNT_POLL_S) == 0
        self._ticks += 1
        for meter in self.meters:
            if meter.power_retry:
                await self._probe_power(meter)
            elif meter.current is not None and not self.feed_live(meter):     # (the feed's power, while it sends, is newer)
                await self._poll_power(meter)
            if due:
                await self._poll_meter(meter)
        await self._poll_account()

    async def _poll_power(self, meter: GlowMeter) -> None:
        calls = _Calls()
        ok, reading = await calls(self.client.get_current(meter.resource.id))
        if ok and reading is not None:
            meter.power = reading
        meter.power_ok = ok

    async def _poll_meter(self, meter: GlowMeter) -> None:
        calls = _Calls()
        now = dt_util.now()
        if not meter.daily_ok or ihd.should_update(now):      # (a failed one is tried again next time, not next window)
            meter.daily_ok = await self._poll_daily(meter, calls, now)
        ok, last = await calls(self.client.get_last_time(meter.resource.id))
        if ok and last is not None:
            meter.data.last_time = last
        if not self.mqtt_mode and meter.meter_read is not None:
            ok, reading = await calls(self.client.get_meter_read(meter.resource.id))
            if ok and reading is not None:
                meter.data.meter_read = reading
        meter.available = not calls.all_failed
        if calls.all_failed:
            _LOGGER.debug("Glow: %s: %s", meter.name, calls.last_error)

    async def _poll_daily(self, meter: GlowMeter, calls: _Calls, now: datetime) -> bool:
        """Today's totals and the tariff; a failure keeps the last value of what failed. True: worth no retry."""
        day_start, t_to = ihd.day_span(now, dt_util.start_of_local_day)
        await calls(self.client.catchup(meter.resource.id))        # ask Hildebrand to fetch from the DCC: covers the meter
        results: list[bool] = []
        targets: list[tuple[str, Resource]] = [("usage", meter.resource)]       # (with the feed too: for when it is quiet)
        targets += [(a, r) for a, r in (("cost", meter.cost_resource), ("export", meter.export_resource)) if r is not None]
        for attr, res in targets:
            ok, readings = await calls(self.client.get_readings(res.id, day_start, t_to, "P1D", "sum"))
            results.append(ok)
            if ok and readings:
                setattr(meter.data, attr, float(sum(v for _, v in readings[:2])))       # a clock change can split the day in two
                if attr == "cost":
                    meter.data.cost_day_start = day_start
                if attr == "usage":
                    meter.data.usage_day = dt_util.as_local(day_start).date()
        ok, rates = await calls(self.client.get_tariff(meter.resource.id))
        if ok and rates is not None:
            meter.data.rates = rates
        if meter.cost_resource is not None:
            ok, history = await calls(self.client.get_tariff_list(meter.cost_resource.id))
            if ok and history:
                meter.data.tariff_history = history
        # one resource the API keeps refusing (an export it does not serve) must not repeat the catchup each poll
        return not results or any(results)

    async def _poll_account(self) -> None:
        calls = _Calls()
        for g in self.gateways:
            ok, seen = await calls(self.client.get_device_last_seen(g.id))
            if ok and seen is not None:
                self.last_seen[g.id] = seen
        window = ihd.current_window(dt_util.now())
        if (self.gateways_retry is None or self.gateways_retry) and window is not None and window != self._gw_window:
            self._gw_window = window
            await self._retry_gateways()          # (a display found: its sensor is made once the poll has told the sensors)
        if not self.points_found and window is not None and window != self.points_window:
            # they could not be listed when the account was read (a moment's outage): their sensors, and the MPAN / MPRN
            # the display's messages are routed by, would otherwise never come until a restart
            self.points_window = window
            self.meter_points = await self._discover_meter_points()
            self.points_ok = bool(self.meter_points)
        elif self.meter_points and (not self.points_ok or (window is not None and window != self.points_window)):
            ok, points = await calls(self.client.get_meter_points())
            self.points_ok = ok
            if ok:
                self.points_window = window
                for p in points or []:
                    for mp in self.meter_points:
                        if mp.point.mpxn == p.mpxn:
                            mp.point = p

    # --- the display's MQTT feed --------------------------------------------------------------------------------------

    def on_mqtt(self, topic: str, payload: Any) -> None:
        """A message on <prefix>/<device>/SENSOR/<kind> (glow_local listens): merged into its meter's MQTT data."""
        if not self.mqtt_mode or not self.ready:
            return
        kind = str(topic).rsplit("/", 1)[-1]
        if kind not in ("electricitymeter", "gasmeter"):
            return
        prefix = str(self.conf.get("prefix") or "")
        if prefix and not str(topic).startswith(prefix.rstrip("/") + "/"):
            return
        try:
            data = json.loads(payload) if isinstance(payload, (str, bytes, bytearray)) else payload
        except ValueError:
            return
        body = data.get(kind) if isinstance(data, dict) else None
        if not isinstance(body, dict):
            return
        self.mqtt_messages += 1
        imported = body.get("energy", {}).get("import", {}) if isinstance(body.get("energy"), dict) else {}
        mpxn = imported.get("mpan" if kind == "electricitymeter" else "mprn") if isinstance(imported, dict) else None
        meter = ihd.mqtt_route(self.meters, kind, str(mpxn) if mpxn not in (None, "") else None)
        if meter is None:
            if topic not in self.mqtt_unroutable:
                self.mqtt_unroutable.add(topic)
                _LOGGER.warning("Glow: messages on %s match no meter on the account: left out", plain(topic))
            return
        now = dt_util.utcnow()
        new = ihd.parse_meter_payload(body, now)
        if new.timestamp is not None and (now - new.timestamp).total_seconds() > STALE_S:
            # an old one (the broker's retained copy, handed over on subscribing): its power is not the grid now, and an
            # old day total taken as today's would stop the real one, lower, from replacing it after 02:00
            return
        meter.mqtt = ihd.merge_meter_data(meter.mqtt, new, dt_util.as_local)

    # --- actions ------------------------------------------------------------------------------------------------------

    async def action(self, what: str) -> dict[str, Any]:
        """'catchup' (fetch the newest from the DCC) or 'clear_cache' (drop Hildebrand's cached data) for every meter,
        then read the data again at once. Returns how many resources failed."""
        if not self.ready:
            raise GlowError("the account is not read yet")
        failed: list[str] = []
        for meter in self.meters:
            rids = [meter.resource.id] if what == "catchup" else \
                [r.id for r in (meter.resource, meter.cost_resource, meter.export_resource) if r is not None]
            for rid in rids:
                try:
                    await getattr(self.client, what)(rid)
                except GlowAuthError as err:
                    self.status, self.error = "auth_failed", str(err)
                    raise
                except GlowError:
                    failed.append(rid)
        await self.poll(force_daily=True)
        return {"failed": len(failed)}

    # --- what is shown ------------------------------------------------------------------------------------------------

    def feed_live(self, m: GlowMeter) -> bool:
        """The display's MQTT feed is on and has sent for this meter in the last FEED_QUIET_S."""
        return (self.mqtt_mode and m.mqtt is not None
                and (dt_util.utcnow() - m.mqtt.received).total_seconds() < ihd.FEED_QUIET_S)

    def api_usage(self, m: GlowMeter) -> float | None:
        """Today's usage from the API (the DCC's half hours), only once it is today's (until 01:05 it is yesterday's)."""
        return m.data.usage if m.data.usage_day == dt_util.now().date() else None

    def api_power_kw(self, m: GlowMeter) -> float | None:
        """The display's power through the API (kW), while up to date."""
        r = m.power
        if m.current is None or r is None or ihd.unit_key(r.units) not in ihd.POWER_KW:
            return None
        if (dt_util.utcnow() - r.timestamp).total_seconds() >= ihd.LIVE_STALE_S:
            return None
        return float(r.value) * ihd.POWER_KW[ihd.unit_key(r.units)]

    def source(self, m: GlowMeter) -> str:
        """Where a meter's live figures come from now: "mqtt" (the display's feed), "api" (Hildebrand's servers)."""
        return "mqtt" if self.feed_live(m) else "api"

    def power_w(self) -> tuple[float, float] | None:
        """The electricity meter's power now (W, + importing) and its age (s), from the display, while up to date: its MQTT
        feed while that sends, else through the API, else the feed's last power while it is still recent."""
        now = dt_util.utcnow()
        for m in self.meters:
            if not m.is_electricity:
                continue
            feed = None
            if m.mqtt is not None and m.mqtt.power is not None:
                age = (now - m.mqtt.received).total_seconds()
                feed = (m.mqtt.power * 1000.0, age) if age < ihd.LIVE_STALE_S else None
            if feed is not None and self.feed_live(m):
                return feed
            if self.api_power_kw(m) is not None and m.power is not None:
                return float(m.power.value) * 1000.0 * ihd.POWER_KW[ihd.unit_key(m.power.units)], (now - m.power.timestamp).total_seconds()
            if feed is not None:
                return feed
        return None

    def gateway_online(self, device_id: str) -> bool | None:
        seen = self.last_seen.get(device_id)
        return None if seen is None else (dt_util.utcnow() - seen).total_seconds() < ihd.GATEWAY_OFFLINE_S

    def view(self) -> dict[str, Any]:
        def t(d: datetime | None) -> str | None:
            return d.isoformat() if d is not None else None

        meters = []
        for m in self.meters:
            d, q = m.data, m.mqtt
            rates = d.rates
            live = self.feed_live(m)
            meters.append({
                # (as its sensors: the last poll got something, or there is data from before or from the feed; one failed
                # call must not show "no data yet" over a meter full of figures)
                "id": m.resource.id, "name": m.name, "supply": m.supply, "available": m.available or d.last_time is not None or q is not None,
                "usage_kwh": ihd.scaled(q.import_day, 1, 3) if live and q else ihd.scaled(self.api_usage(m) if self.mqtt_mode else d.usage, 1, 2),
                "cost": ihd.scaled(d.cost, 100, 2), "export_kwh": ihd.scaled(d.export, 1, 2) if m.export_resource else None,
                "rate": q.unit_rate if live and q and q.unit_rate is not None else ihd.scaled(rates.rate if rates else None, 100, 4),
                "standing": q.standing_charge if live and q and q.standing_charge is not None else ihd.scaled(rates.standing_charge if rates else None, 100, 4),
                "source": self.source(m) if self.mqtt_mode else "api",
                "tariff": (cur.name if (cur := ihd.current_tariff(d.tariff_history, dt_util.utcnow())) else None),
                "power_w": self._meter_power_w(m),
                "register": self._register(m), "last_reading": t(d.last_time), "first_reading": t(m.first_time),
                "mqtt_at": t(q.received) if q else None, "supplier": q.supplier if q else None,
                "has_cost": m.cost_resource is not None, "has_export": m.export_resource is not None,
            })
        return {
            "kind": "glow", "status": self.status, "error": self.error, "username": self.conf.get("username", ""),
            "mqtt": self.mqtt_mode, "prefix": self.conf.get("prefix", ""), "mqtt_messages": self.mqtt_messages,
            "meters": meters,
            "meter_points": [{"kind": mp.point.kind.upper(), "verified": mp.point.is_verified, "valid_until": t(mp.point.valid_until),
                              "meter": mp.meter.name if mp.meter else None, "devices": len(mp.inventory)} for mp in self.meter_points],
            "displays": [{"name": g.description or "Glow display", "online": self.gateway_online(g.id), "last_seen": t(self.last_seen.get(g.id))}
                         for g in self.gateways],
        }

    def _meter_power_w(self, m: GlowMeter) -> float | None:
        if m.mqtt is not None and m.mqtt.power is not None and (self.feed_live(m) or m.current is None or m.power is None):
            return round(m.mqtt.power * 1000.0)
        if m.power is not None and m.current is not None:
            return round(m.power.value * 1000.0 * ihd.POWER_KW.get(ihd.unit_key(m.power.units), 0.001))
        return None

    def _register(self, m: GlowMeter) -> dict[str, Any] | None:
        if m.mqtt is not None and (m.mqtt.import_cumulative or m.mqtt.volume_cumulative):
            if m.is_gas and m.mqtt.volume_cumulative:
                return {"value": round(m.mqtt.volume_cumulative, 3), "unit": "m³"}
            return {"value": round(m.mqtt.import_cumulative or 0.0, 3), "unit": "kWh"}
        r = m.data.meter_read
        if r is None:
            return None
        unit = r.units or m.resource.base_unit
        if (f := ihd.ENERGY_KWH.get(ihd.unit_key(unit))) is not None:      # some meters give Wh: in kWh, as its sensor shows it
            return {"value": round(r.value * f, 3), "unit": "kWh"}
        return {"value": r.value, "unit": unit}
