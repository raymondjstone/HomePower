"""Zendure Hub 1200 / 2000, Hyper 2000, ACE 1500 and AIO 2400 through the entities of Zendure's own Home Assistant
integration, Zendure-HA (domain zendure_ha) (#501).

These older devices have no local HTTP API (zenSDK): they talk MQTT only, to Zendure's cloud or to a local broker Zendure-HA
points them at. Zendure-HA already speaks that, so HomePower drives its entities, per device:
  sensors  electricLevel (%), outputPackPower (W into the batteries), packInputPower (W out of them), solarInputPower,
           gridInputPower (W taken in on its AC side), outputHomePower (W given out on it)
  select   acMode: "input" (charge from its AC side) / "output" (give power out)
  numbers  inputLimit / outputLimit (W)

  Charge     inputLimit P, then acMode input
  Discharge  outputLimit P, then acMode output
  Hold       outputLimit 0, then acMode output (its own solar still charges it)
  Auto       the AC mode and both limits as they were before HomePower changed them (kept across a restart)

Zendure-HA's own power manager (the Zendure Manager device's Operation select) must be Off: in any other mode it sets the
limits itself whenever the P1 meter changes. HomePower refuses to steer while it is on, and says so; and it notices a setting
changed back behind its back (the manager, or the Zendure app) and says that too.

Zendure-HA 2 (pre-releases since December 2026) has no acMode select, so nothing in Home Assistant can tell the device to
charge or to give power: with it the battery is read only, and a command says so (#932). Its manager's select is `mode` on
its Distribution device (unique id "Zendure_mode").

Names and values from Zendure-HA's source (read for the entities only, no code taken). Not verified on hardware by HomePower:
run Test control first.
"""
from __future__ import annotations
from collections.abc import Callable
from typing import Any

import logging
import time

from ..core.meter import watts_per
from ..core.models import Actual, Desired, DeviceConfig, Mode
from ..core.strategies import BAD, num

_LOGGER = logging.getLogger(__name__)

INPUT, OUTPUT = "input", "output"
MANAGER_V2 = "Zendure_mode"               # the unique id of the power manager's select in Zendure-HA 2
V2_ERROR = ("Zendure-HA 2 has no AC operation mode to set, so HomePower can read this battery but not steer it: "
            "use Zendure-HA 1.4 to steer it")
MANAGER_LOOK_S = 300.0                    # how often to look again for Zendure-HA's power manager when it was not there


class ZendureHaError(Exception):
    """Shown to the user as it is."""


class ZendureHaDriver:
    QUOTA_NAMES: dict[str, tuple[str, str, str]] = {
        "soc": ("Battery (SoC)", "%", "live"), "charge": ("Battery charge power", "W", "live"),
        "discharge": ("Battery discharge power", "W", "live"), "solar": ("Solar input power", "W", "live"),
        "grid_in": ("Grid input power", "W", "live"), "home_out": ("Output home power", "W", "live"),
        "ac_mode": ("AC operation mode", "", "live"), "input_limit": ("AC input limit", "W", "live"),
        "output_limit": ("Output limit", "W", "live"), "manager": ("Zendure Manager operation", "", "live")}

    def __init__(self, config: DeviceConfig, hass: Any, orig: dict[str, Any] | None = None,
                 on_orig: Callable[[dict[str, Any] | None], None] | None = None) -> None:
        self.config = config
        self.hass = hass
        self.ent: dict[str, str] = config.extra.get("entities") or {}
        self.last_quota: dict[str, Any] = {}
        self.last_error: str | None = None
        self.orig: dict[str, Any] | None = dict(orig) if isinstance(orig, dict) and orig else None
        self._on_orig = on_orig
        self._sent: dict[str, Any] | None = None
        self._overridden = False
        self._manager: str | None = None          # Zendure-HA's Operation select, once found
        self._manager_there = False               # it had a state (one switched off in Home Assistant has none)
        self._v2 = False                          # ... and it is Zendure-HA 2's
        self._manager_looked: float | None = None  # when the registry was last searched for it without finding it

    async def close(self) -> None:
        """Nothing to release."""

    # ------------------------------------------------------------------ reading
    def _state(self, key: str) -> Any:
        eid = self.ent.get(key)
        return self.hass.states.get(eid) if eid else None

    def _value(self, key: str) -> str | None:
        st = self._state(key)
        return None if st is None or st.state in BAD else str(st.state)

    def _watts(self, key: str) -> float | None:
        st = self._state(key)
        v = num(st.state) if st is not None else None
        return v if v is None or st is None else v * watts_per(st.attributes.get("unit_of_measurement"))

    def _manager_eid(self) -> str | None:
        """Zendure-HA's power manager (the Zendure Manager device's Operation select), found in the entity registry."""
        # (the first time always: the monotonic clock counts from boot, so it can be under 5 minutes on a fresh start)
        if self._manager is not None:
            there = self.hass.states.get(self._manager) is not None
            if self._manager_there and not there:                  # renamed, or gone: looked for again (#932)
                self._manager, self._manager_looked = None, None
            self._manager_there = there
        if self._manager is None and (self._manager_looked is None or time.monotonic() - self._manager_looked >= MANAGER_LOOK_S):
            self._manager_looked = time.monotonic()     # (not every reading: the registry can hold thousands of entities)
            try:
                from homeassistant.helpers import entity_registry as er

                found = next((e for e in er.async_get(self.hass).entities.values() if e.platform == "zendure_ha" and e.domain == "select"
                              and (e.unique_id == MANAGER_V2 or str(e.unique_id).endswith("manager_operation"))), None)
                self._manager, self._v2 = (None, False) if found is None else (found.entity_id, found.unique_id == MANAGER_V2)
                self._manager_there = self._manager is not None and self.hass.states.get(self._manager) is not None
            except Exception:  # noqa: BLE001 - only a safety check: without the registry there is nothing to look at
                _LOGGER.debug("could not look for Zendure-HA's power manager", exc_info=True)
        return self._manager

    def _manager_mode(self) -> str | None:
        eid = self._manager_eid()
        st = self.hass.states.get(eid) if eid else None
        return None if st is None or st.state in BAD else str(st.state)

    def _no_mode(self) -> bool:
        """Zendure-HA 2: the AC mode select is gone (in 1.x it is there, "unavailable" while the device is offline)."""
        return self._state("ac_mode") is None and self._manager_eid() is not None and self._v2

    async def read(self) -> Actual:
        soc = num(self._value("soc"))
        mode_now = self._value("ac_mode")
        read_only = mode_now is None and self._no_mode()
        if soc is None or (mode_now is None and not read_only):
            self.last_error = "Zendure-HA's battery level or AC mode entity has no value (is the device online?)"
            return Actual(online=False)
        self.last_error = None
        into, out = self._watts("charge"), self._watts("discharge")
        ac_in, ac_out = self._watts("grid_in"), self._watts("home_out")
        lim_in, lim_out = num(self._value("input_limit")), num(self._value("output_limit"))
        self.last_quota = {"soc": soc, "charge": into, "discharge": out, "solar": self._watts("solar"), "grid_in": ac_in,
                           "home_out": ac_out, "ac_mode": mode_now, "input_limit": lim_in, "output_limit": lim_out,
                           "manager": self._manager_mode()}
        if self._sent and not read_only:
            # changed back behind HomePower's back: the AC mode, or a limit it set put to 0 (one trimmed to the device's own
            # maximum is not that)
            self._overridden = any(
                (mode_now != v if k == "ac_mode" else (bool(v) and num(self._value(k)) == 0)) for k, v in self._sent.items())
        mode: Mode | None = None
        set_w: int | None = None
        if read_only:
            mode = Mode.AUTO
        elif self.orig is not None:        # HomePower's setting (also after a restart while held): read as it is
            if mode_now == INPUT:          # (at 0 W too: a Hub or AIO, which cannot charge from the grid, asked to)
                mode, set_w = Mode.CHARGE, int(lim_in or 0)
            elif mode_now == OUTPUT:
                mode, set_w = (Mode.DISCHARGE, int(lim_out)) if lim_out else (Mode.HOLD, 0)
        else:
            mode = Mode.AUTO               # the device's own setting
        return Actual(online=True, soc=soc if 0 <= soc <= 100 else None,
                      power_w=None if into is None or out is None else into - out,
                      ac_w=None if ac_in is None or ac_out is None else ac_out - ac_in, pv_w=self._watts("solar"),
                      mode=mode, set_power_w=set_w,
                      set_power_top_w=self._top("input_limit" if mode is Mode.CHARGE else "output_limit"))       # (#760)

    def _top(self, key: str) -> int | None:
        st = self._state(key)
        v = num(st.attributes.get("max")) if st is not None and not isinstance(st.attributes.get("max"), bool) else None
        return None if v is None else int(v)

    async def probe(self) -> dict[str, Any]:
        a = await self.read()
        if not a.online:
            raise ZendureHaError(self.last_error or "no readings")
        return {"soc": a.soc, "power_w": a.power_w, "grid_w": None, "pv_w": a.pv_w, "load_w": None, "ac_w": a.ac_w,
                "mode": None, "model": "Zendure (through Zendure-HA)", "serial": None, "firmware": None, "capacity_wh": None,
                "max_charge_w": self._top("input_limit"), "max_discharge_w": self._top("output_limit"), "min_soc": None,
                "control": not self._no_mode()}

    # ------------------------------------------------------------------ control
    def remember(self, value: dict[str, Any] | None) -> None:
        self.orig = dict(value) if value else None
        if self._on_orig is not None:
            try:
                self._on_orig(self.orig)
            except Exception:  # noqa: BLE001 - failing to save must never stop a command
                _LOGGER.debug("could not save the Zendure's own settings", exc_info=True)

    async def _call(self, domain: str, service: str, data: dict[str, Any]) -> None:
        await self.hass.services.async_call(domain, service, data, blocking=True)

    async def _limit(self, key: str, watts: float) -> None:
        top = self._top(key)
        await self._call("number", "set_value", {"entity_id": self.ent[key], "value": int(min(watts, top) if top is not None else watts)})

    async def _mode(self, option: str) -> None:
        await self._call("select", "select_option", {"entity_id": self.ent["ac_mode"], "option": option})

    async def apply(self, desired: Desired) -> None:
        if desired.mode not in self.config.caps.supported_modes:
            raise ValueError(f"cannot {desired.mode.value}")
        if desired.mode is Mode.AUTO:
            # unavailable, its entities take the commands without an error and do nothing: not handed back, tried again (#829)
            if not (await self.read()).online:
                raise ZendureHaError(f"not handed back: {self.last_error}")
            o = self.orig or {}
            for key in ("input_limit", "output_limit"):
                if o.get(key) is not None and num(self._value(key)) is None:
                    raise ZendureHaError(f"not handed back: {self.ent.get(key)} has no value")
            for key in ("input_limit", "output_limit"):
                if o.get(key) is not None:
                    await self._limit(key, o[key])
            if o.get("ac_mode") in (INPUT, OUTPUT) and not self._no_mode():
                await self._mode(o["ac_mode"])
            self._sent, self._overridden = None, False
            self.remember(None)
            return
        if self._no_mode():
            raise ZendureHaError(V2_ERROR)
        manager = self._manager_mode()
        if manager not in (None, "off"):
            raise ZendureHaError(f"Zendure-HA's own power manager is on (Zendure Manager > Operation: {manager}): set it to "
                                 "Off, or it changes the limits HomePower sets")
        warn = self._overridden
        caps = self.config.caps
        if desired.mode is Mode.CHARGE:
            w = int(max(0, min(desired.power_w if desired.power_w is not None else caps.max_charge_w, caps.max_charge_w)))
            key, option = "input_limit", INPUT
        else:
            w = 0 if desired.mode is Mode.HOLD else int(max(0, min(
                desired.power_w if desired.power_w is not None else caps.max_discharge_w, caps.max_discharge_w)))
            key, option = "output_limit", OUTPUT
        for k in ("ac_mode", key):                 # (it would take the command without an error and do nothing, #1143)
            if self._value(k) is None:
                raise ZendureHaError(f"nothing changed: {self.ent.get(k)} has no value")
        if self.orig is None:
            self.remember({"ac_mode": self._value("ac_mode"), "input_limit": num(self._value("input_limit")),
                           "output_limit": num(self._value("output_limit"))})
        elif self.orig.get(key) is None:           # (it had no value when the others were saved)
            self.remember({**self.orig, key: num(self._value(key))})
        await self._limit(key, w)                  # the limit first, so the mode never runs on a stale one
        await self._mode(option)
        self._sent = {"ac_mode": option, key: w}
        if warn:
            raise ZendureHaError("the Zendure changed HomePower's setting back by itself: set Zendure Manager > Operation to "
                                 "Off in Zendure-HA, and leave the device's own schedule off in the Zendure app (one paired with a PowerHub is always "
                                 "steered by that: HomePower can only watch it)")
