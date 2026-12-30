"""Hoymiles micro-storage (MS-A2, HiBattery 1920 AC, HiBattery 4020 AC / X) through the S-Miles Home MQTT service (#457).

Switch the MQTT service on for the battery in the S-Miles Home app and point it at the broker Home Assistant already uses:
it publishes Home Assistant discovery-style topics there. HomePower uses Home Assistant's own MQTT connection (as for the
Glow's local MQTT), never a second broker connection, and stores no broker credentials.

  homeassistant/sensor/<id>/quick/state    JSON: sys_soc (%), sys_bat_p (W, + discharging), sys_plug_p (W, its AC port,
                                           + giving power out), sys_pv_p (W), bat_sts
  homeassistant/sensor/<id>/device/state   JSON: bat_temp (degC), bat_v, bat_i, pack_num
  homeassistant/sensor/<id>/system/state   JSON: ems_mode, chg_e / dchg_e (today's Wh)
  homeassistant/select/<id>/ems_mode/command      "mqtt_ctrl" (follow the power set point) or "general" (its own mode)
  homeassistant/number/<id>/power_ctrl/set        the AC set point in W: + gives power out, - charges

Control switches the EMS mode to mqtt_ctrl and sends the set point, again every 30 s while HomePower holds the battery
(the battery wants to hear it). Auto puts it back on "general" (its own energy management). In a paired system only the
master takes commands.

The topics are from Hoymiles' S-Miles MQTT service as Omnibattery's notes describe it (read for the protocol only, no code
taken). Not verified on hardware by HomePower: run Test control first.
"""
from __future__ import annotations
from typing import Any

import asyncio
import json
import logging
import time

from ..core.models import Actual, Desired, DeviceConfig, Mode
from ..core.reconcile import UNSAID
from .local_http import num, pct

_LOGGER = logging.getLogger(__name__)

STALE_S = 180.0
KEEP_S = 30.0
TOP_W = 2500
PROBE_WAIT_S = 15.0                 # how long setup waits for the battery's first message


def _loop_callback(fn: Any) -> Any:
    """Marked as Home Assistant's @callback does, so the message handler runs on the event loop (not in a worker thread)."""
    fn._hass_callback = True
    return fn


class HoymilesError(Exception):
    """Shown to the user as it is."""


class HoymilesDriver:
    QUOTA_NAMES = {
        "sys_soc": ("Battery SOC", "%", "live"), "sys_bat_p": ("Battery power (+ discharging)", "W", "live"),
        "sys_plug_p": ("On-grid port power (+ out)", "W", "live"), "sys_pv_p": ("Solar power", "W", "live"),
        "bat_sts": ("Battery status", "", "live"), "bat_temp": ("Battery temperature", "°C", "live"),
        "ems_mode": ("EMS mode", "", "live"), "chg_e": ("Charged today", "Wh", "live"), "dchg_e": ("Discharged today", "Wh", "live")}

    def __init__(self, config: DeviceConfig, hass: Any, mqtt: Any = None) -> None:
        self.config = config
        self.conn: dict[str, Any] = config.extra["connection"]
        self.dev = str(self.conn["device_id"])
        self.hass = hass
        self._mqtt = mqtt
        self.last_quota: dict[str, Any] = {}
        self.last_error: str | None = None
        self._unsub: list[Any] = []
        self._heard = 0.0
        self._held: Desired | None = None
        self._sent_at = 0.0

    def _api(self) -> Any:
        if self._mqtt is None:
            from homeassistant.components import mqtt

            self._mqtt = mqtt
        return self._mqtt

    def _topic(self, component: str, obj: str, suffix: str) -> str:
        return f"homeassistant/{component}/{self.dev}/{obj}/{suffix}"

    @_loop_callback
    def _on_message(self, msg: Any) -> None:
        try:
            data = json.loads(msg.payload)
        except (TypeError, ValueError):
            return
        if isinstance(data, dict):
            for src, key in (("soc", "sys_soc"), ("bat_p", "sys_bat_p"), ("grid_on_p", "sys_plug_p"), ("pv_p", "sys_pv_p")):
                if key not in data and src in data:
                    data[key] = data[src]                       # (older firmware names them without "sys_")
            self.last_quota.update({k: v for k, v in data.items() if isinstance(v, (int, float, str)) and not isinstance(v, bool)})
            if not getattr(msg, "retain", False):        # (the broker's old copy, handed over on subscribing: not heard now, #1010)
                self._heard = time.monotonic()

    async def _subscribe(self) -> None:
        if self._unsub:
            return
        api = self._api()
        try:
            for obj in ("quick", "device", "system"):
                self._unsub.append(await api.async_subscribe(self.hass, self._topic("sensor", obj, "state"), self._on_message, qos=1))
        except Exception as err:  # noqa: BLE001 - MQTT not set up in Home Assistant
            await self.close()
            raise HoymilesError(f"could not subscribe to the battery's MQTT topics ({err}): is MQTT set up in Home Assistant?") from err

    async def close(self) -> None:
        for unsub in self._unsub:
            try:
                unsub()
            except Exception:  # noqa: BLE001
                _LOGGER.debug("unsubscribe failed", exc_info=True)
        self._unsub = []

    async def _publish(self, desired: Desired) -> None:
        api = self._api()
        if desired.mode is Mode.AUTO:
            await api.async_publish(self.hass, self._topic("number", "power_ctrl", "set"), "0", qos=1, retain=False)
            await api.async_publish(self.hass, self._topic("select", "ems_mode", "command"), "general", qos=1, retain=False)
            return
        w = self._watts(desired)
        wire = -w if desired.mode is Mode.CHARGE else w
        await api.async_publish(self.hass, self._topic("select", "ems_mode", "command"), "mqtt_ctrl", qos=1, retain=False)
        await api.async_publish(self.hass, self._topic("number", "power_ctrl", "set"), str(wire), qos=1, retain=False)

    def _watts(self, desired: Desired) -> int:
        if desired.mode not in (Mode.CHARGE, Mode.DISCHARGE):
            return 0
        caps = self.config.caps
        limit = caps.max_charge_w if desired.mode is Mode.CHARGE else caps.max_discharge_w
        return int(max(0, min(desired.power_w if desired.power_w is not None else limit, limit, TOP_W)))

    def behind(self, desired: Desired, soc: float | None = None) -> str | None:
        """A Hold read back after a restart was not sent since, so its set point would not be kept going (#1207)."""
        return UNSAID if self._held is None else None

    async def renew(self) -> None:
        """The set point again: the battery wants to hear it. Called by the controller only while it may write (#492)."""
        if self._held is not None and time.monotonic() - self._sent_at >= KEEP_S:
            await self._publish(self._held)
            self._sent_at = time.monotonic()

    async def read(self) -> Actual:
        try:
            await self._subscribe()
        except Exception as err:  # noqa: BLE001 - shown as offline with the reason
            self.last_error = str(err)
            return Actual(online=False)
        if not self._heard or time.monotonic() - self._heard > STALE_S:
            self.last_error = "nothing heard from the battery on MQTT: is its MQTT service on in the S-Miles Home app?"
            return Actual(online=False)
        self.last_error = None
        q = self.last_quota
        bat, plug = num(q.get("sys_bat_p")), num(q.get("sys_plug_p"))
        ems = str(q.get("ems_mode") or "")
        held = self._held
        mode: Mode | None
        if ems and ems != "mqtt_ctrl":
            mode, set_w = Mode.AUTO, None
        elif held is not None:
            mode, set_w = held.mode, self._watts(held)
        else:
            mode, set_w = (None, None) if not ems else (Mode.HOLD, 0)
        return Actual(online=True, soc=pct(q.get("sys_soc")), power_w=None if bat is None else -bat,
                      ac_w=plug, pv_w=num(q.get("sys_pv_p")), mode=mode, set_power_w=set_w, set_power_top_w=TOP_W, temp_c=num(q.get("bat_temp")))

    async def probe(self) -> dict[str, Any]:
        await self._subscribe()
        until = time.monotonic() + PROBE_WAIT_S
        while not self._heard and time.monotonic() < until:
            await asyncio.sleep(0.25)
        a = await self.read()
        if not a.online:
            raise HoymilesError(f"no readings yet: {self.last_error or 'nothing heard'}. Check the device id (the <id> in its "
                                "homeassistant/sensor/<id>/quick/state topic) and that its MQTT service is on")
        return {"soc": a.soc, "power_w": a.power_w, "grid_w": None, "pv_w": a.pv_w, "load_w": None, "ac_w": a.ac_w, "mode": None,
                "model": "Hoymiles micro-storage", "serial": self.dev, "firmware": None, "capacity_wh": None,
                "max_charge_w": None, "max_discharge_w": None, "min_soc": None, "control": True}

    async def apply(self, desired: Desired) -> None:
        if desired.mode not in self.config.caps.supported_modes:
            raise ValueError(f"cannot {desired.mode.value}")
        await self._subscribe()
        self._held = None                 # (#491) a command that fails part-way never has the previous one renewed over it
        await self._publish(desired)
        self._held = None if desired.mode is Mode.AUTO else desired
        self._sent_at = time.monotonic()
