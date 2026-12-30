"""Tesla Powerwall 2 / 3 through the entities of Home Assistant's Tesla Fleet or Teslemetry integration (#452).

Tesla's gateway no longer takes settings from its local API on current firmware (and a Powerwall 3's local API is read-only
and limited), so control goes through Tesla's own cloud API, which those integrations already speak: HomePower drives their
backup reserve, operation mode and grid-charging entities, and reads the charge level and power from their sensors (or the
local Powerwall integration's).

There is no power setpoint, so control is coarse, as for EcoFlow's cloud batteries:
  Hold    operation mode self-consumption, backup reserve = the charge level now, grid charging off (it does not discharge
          and does not charge from the grid; solar still charges)
  Charge  operation mode self-consumption, backup reserve = the target, grid charging on: it charges from the grid at its
          own rate (where the utility allows grid charging)
  Auto    the backup reserve, operation mode and grid-charging switch as they were before HomePower changed them (kept
          across a restart)

Tesla takes a backup reserve of 0-80 % or 100 %: anything between is reset to 80 % (NetZero's API notes, #752), which would
drain a battery held at 92 % to 80 %. So a Hold above 80 % is a reserve of 100 % (with grid charging off only solar adds to it),
and a charge to 81-99 % is one to 100 % whose grid charging is switched off when the target is reached.

Tesla's battery power sensor reads + while discharging; HomePower turns it round (+ charging). A kW sensor is read as W.
"""
from __future__ import annotations
from collections.abc import Callable, Iterable
from typing import Any

import logging
import math
import time

from ..core.meter import watts_per
from ..core.models import Actual, Desired, DeviceConfig, Mode
from ..core.reconcile import other_level
from ..core.reserve import IN_USE, Reserve, percent
from ..core.strategies import BAD, num

_LOGGER = logging.getLogger(__name__)

SELF = "self_consumption"
LAG_S = 180.0                 # Tesla's cloud may go on giving HomePower's own settings this long after a hand-back (#1145)
AGAIN_S = 600.0               # held, but its settings read otherwise this long after they were sent: sent again (#1194)
HOLD_STEP_PCT = 3             # held, and the sun has added this much: held at the new level (#1200)
GIVING_W = 100                # held, but giving this much: held at the new level from 1 % on, or a cloud takes back what was added
TOP_RESERVE = 80              # the highest backup reserve below 100 % that Tesla takes


class PowerwallError(Exception):
    """Shown to the user as it is."""


class PowerwallDriver:
    QUOTA_NAMES: dict[str, tuple[str, str, str]] = {
        "soc": ("Percentage charged", "%", "live"), "power": ("Battery power (+ discharging)", "W", "live"),
        "grid": ("Grid power", "W", "live"), "solar": ("Solar power", "W", "live"), "reserve": ("Backup reserve", "%", "live"),
        "mode": ("Operation mode", "", "live"), "grid_charge": ("Allow charging from grid", "", "live")}

    def __init__(self, config: DeviceConfig, hass: Any, orig: dict[str, Any] | None = None,
                 on_orig: Callable[[dict[str, Any] | None], None] | None = None) -> None:
        self.config = config
        self.hass = hass
        self.ent: dict[str, str] = config.extra.get("entities") or {}
        self.last_quota: dict[str, Any] = {}
        self.last_error: str | None = None
        self.orig: dict[str, Any] | None = dict(orig) if isinstance(orig, dict) and orig else None
        self._on_orig = on_orig
        self._wrote: int | None = None                                   # the reserve HomePower last set
        self._put_at = -AGAIN_S                                          # and when
        self._stopped_at = -LAG_S                                        # when its grid charging was last switched off at the target
        self._back: tuple[dict[str, Any], int | None, float] | None = None   # what was last put back, over which reserve, and when

    async def close(self) -> None:
        """Nothing to release."""

    def _state(self, key: str) -> Any:
        eid = self.ent.get(key)
        return self.hass.states.get(eid) if eid else None

    def _value(self, key: str) -> str | None:
        st = self._state(key)
        return None if st is None or st.state in BAD else str(st.state)

    def _no_value(self, keys: Iterable[str]) -> str | None:
        """The first of these entities, chosen for this battery, that has no value now."""
        return next((self.ent[k] for k in keys if self.ent.get(k) and self._value(k) is None), None)

    def _put_back_just_now(self) -> dict[str, Any] | None:
        """The user's own settings just put back, while the reserve still reads as the one HomePower had set."""
        if self._back is None or time.monotonic() - self._back[2] > LAG_S or num(self._value("reserve")) != self._back[1]:
            return None
        return self._back[0]

    def _watts(self, key: str) -> float | None:
        st = self._state(key)
        v = num(st.state) if st is not None else None
        return v if v is None or st is None else v * watts_per(st.attributes.get("unit_of_measurement"))

    def remember(self, value: dict[str, Any] | None) -> None:
        self.orig = dict(value) if value else None
        if self._on_orig is not None:
            try:
                self._on_orig(self.orig)
            except Exception:  # noqa: BLE001 - failing to save must never stop a command
                _LOGGER.debug("could not save the Powerwall's own settings", exc_info=True)

    async def read(self) -> Actual:
        soc = num(self._value("soc"))
        if soc is None or self._value("reserve") is None:
            self.last_error = "the Tesla integration's charge level or backup reserve entity has no value"
            return Actual(online=False)
        self.last_error = None
        power, grid, solar = self._watts("power"), self._watts("grid"), self._watts("solar")
        q: dict[str, Any] = {"soc": soc, "power": power, "grid": grid, "solar": solar,
             "reserve": num(self._value("reserve")), "mode": self._value("mode"), "grid_charge": self._value("grid_charge")}
        self.last_quota = q
        held = (self.orig or {}).get("held")
        mode = Mode(held) if held in ("hold", "charge") else Mode.AUTO
        # (the backup reserve is how HomePower holds or charges this battery, not the plan's floor: it is not reported as the
        # reserve to compare, or a plan's Hold with its own floor would be sent again every cooldown, #489; it is on the sheet)
        return Actual(online=True, soc=soc if 0 <= soc <= 100 else None, power_w=None if power is None else -power,
                      grid_w=grid, pv_w=solar, mode=mode)

    async def probe(self) -> dict[str, Any]:
        a = await self.read()
        if not a.online:
            raise PowerwallError(self.last_error or "no readings")
        return {"soc": a.soc, "power_w": a.power_w, "grid_w": a.grid_w, "pv_w": a.pv_w, "load_w": None, "ac_w": None,
                "mode": None, "model": "Tesla Powerwall", "serial": None, "firmware": None, "capacity_wh": None,
                "max_charge_w": None, "max_discharge_w": None, "min_soc": None, "control": True}

    async def _call(self, domain: str, service: str, data: dict[str, Any]) -> None:
        await self.hass.services.async_call(domain, service, data, blocking=True)

    async def reserve(self) -> Reserve | None:
        """The backup reserve (#788): the user's own, which is the saved one while HomePower has it raised."""
        now = percent(num(self._value("reserve")))
        if now is None:
            return None
        if self.orig is not None:
            return Reserve(percent(self.orig.get("reserve")), raised=now, locked=IN_USE)
        return Reserve(now, note="Tesla takes 0-80 % or 100 %.")

    def kept_back(self) -> int:
        return percent(num(self._value("reserve")) if self.orig is None else self.orig.get("reserve")) or 0

    async def set_reserve(self, level: int, on: bool | None = None) -> None:
        if TOP_RESERVE < level < 100:
            raise ValueError(f"Tesla takes a reserve of 0-{TOP_RESERVE} % or 100 %")
        await self._call("number", "set_value", {"entity_id": self.ent["reserve"], "value": level})

    def behind(self, desired: Desired, soc: float | None = None) -> str | None:
        """Told to charge, but to another level (#1208)."""
        o = self.orig or {}
        if desired.mode is not Mode.CHARGE or o.get("held") != "charge":
            return None
        return other_level(num(o.get("stop") or o.get("wrote")), int(desired.target_soc or 100), desired.mode, soc)

    async def renew(self) -> None:
        """Each cycle while HomePower may write: a charge to 81-99 % has its grid charging switched off at the target, and a
        reserve lowered or an operation mode changed elsewhere (the Tesla app) is set again while HomePower holds the battery
        (#1194). One raised there (a storm coming) stays: it is held, or charged, all the same."""
        soc, now = num(self._value("soc")), num(self._value("reserve"))
        step = 1 if (self._watts("power") or 0) >= GIVING_W else HOLD_STEP_PCT
        if ((self.orig or {}).get("held") == "hold" and (at := num((self.orig or {}).get("wrote"))) is not None and soc is not None
                and at + step <= soc <= 100 and (now is None or now < soc) and time.monotonic() - self._put_at >= LAG_S):
            await self.apply(Desired(Mode.HOLD))                # what the sun adds while it is held is held too (#1200)
            return
        wrote, mode = num((self.orig or {}).get("wrote")), self._value("mode")
        if wrote is not None and now is not None and time.monotonic() - self._put_at >= AGAIN_S and (now < wrote or mode not in (None, SELF)):
            _LOGGER.info("%s: its reserve or mode was changed elsewhere (%s %%, %s): set again", self.config.device_id, now, mode)
            self._put_at = time.monotonic()
            if mode not in (None, SELF):
                await self._call("select", "select_option", {"entity_id": self.ent["mode"], "option": SELF})
            if now < wrote:
                await self._call("number", "set_value", {"entity_id": self.ent["reserve"], "value": int(wrote)})
        stop = num((self.orig or {}).get("stop"))
        if stop is not None and soc is not None and soc >= stop and self._value("grid_charge") == "on" and time.monotonic() - self._stopped_at >= LAG_S:
            self._stopped_at = time.monotonic()                # (Tesla may show it on for minutes: not said at every cycle, #1201)
            await self._call("switch", "turn_off", {"entity_id": self.ent["grid_charge"]})

    async def apply(self, desired: Desired) -> None:
        if desired.mode not in self.config.caps.supported_modes:
            raise ValueError(f"cannot {desired.mode.value}")
        if desired.mode is Mode.AUTO:
            # unavailable, its entities take the commands without an error and do nothing: not handed back, tried again (#829)
            if not (await self.read()).online:
                raise PowerwallError(f"not handed back: {self.last_error}")
            o = self.orig or {}
            if none := self._no_value(k for k in ("mode", "grid_charge") if o.get(k)):
                raise PowerwallError(f"not handed back: {none} has no value")
            if o.get("reserve") is not None:
                await self._call("number", "set_value", {"entity_id": self.ent["reserve"], "value": o["reserve"]})
            if o.get("mode") and self.ent.get("mode"):
                await self._call("select", "select_option", {"entity_id": self.ent["mode"], "option": o["mode"]})
            if o.get("grid_charge") in ("on", "off") and self.ent.get("grid_charge"):
                await self._call("switch", "turn_" + o["grid_charge"], {"entity_id": self.ent["grid_charge"]})
            if self.orig:
                self._back = (self.orig, self._wrote, time.monotonic())
            self.remember(None)
            return
        if none := self._no_value(("reserve", "mode", "grid_charge")):           # (the same: its own setting could not be put back, #1143)
            raise PowerwallError(f"nothing changed: {none} has no value, so what it was set to could not be put back afterwards")
        again = None if self.orig else self._put_back_just_now()       # (all put back, whatever is shown yet: everything sent again)
        # sent something a moment ago: what is shown may be from before it, so everything is sent (#1201)
        unsure = again is not None or time.monotonic() - self._put_at < LAG_S or time.monotonic() - self._stopped_at < LAG_S
        own = self.orig or again or {"reserve": num(self._value("reserve")), "mode": self._value("mode"),
                                     "grid_charge": self._value("grid_charge")}
        soc = num(self._value("soc"))
        soc = soc if soc is not None and 0 <= soc <= 100 else None          # (a nonsense reading is no reading)
        if desired.mode is Mode.HOLD:
            reserve = max(self.config.caps.min_soc, int(math.ceil(soc))) if soc is not None else int(own.get("reserve") or 0)
        else:
            reserve = int(desired.target_soc or 100)
        kept: dict[str, Any] = {**{k: v for k, v in own.items() if k not in ("held", "stop", "wrote")}, "held": desired.mode.value}
        if TOP_RESERVE < reserve < 100:
            if desired.mode is Mode.CHARGE:
                kept["stop"] = reserve
            # (held with no switch to keep it off the grid: 80 %, rather than buying the rest at any price)
            reserve = 100 if desired.mode is Mode.CHARGE or self.ent.get("grid_charge") else TOP_RESERVE
        kept["wrote"] = self._wrote = min(100, reserve)
        self.remember(kept)
        self._put_at = time.monotonic()
        if self.ent.get("mode") and (unsure or self._value("mode") != SELF):
            await self._call("select", "select_option", {"entity_id": self.ent["mode"], "option": SELF})
        grid_on = desired.mode is Mode.CHARGE              # Hold: never from the grid, whatever the user's own setting
        if self.ent.get("grid_charge") and (unsure or self._value("grid_charge") != ("on" if grid_on else "off")):
            await self._call("switch", "turn_" + ("on" if grid_on else "off"), {"entity_id": self.ent["grid_charge"]})
        await self._call("number", "set_value", {"entity_id": self.ent["reserve"], "value": self._wrote})
