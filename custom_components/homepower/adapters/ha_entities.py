"""Adapter that drives an *existing* HA integration's entities.

We deliberately don't reimplement Anker/EcoFlow protocols. All integration-specific logic
(how to read a state and which services to call) lives in core/strategies.py, which is
HA-free and unit tested; this class only performs the I/O.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any

from homeassistant.core import HomeAssistant

from ..core import strategies
from ..core.meter import watts_per
from ..core.models import Actual, Desired, DeviceConfig, Mode
from .base import DeviceAdapter


class HaEntityAdapter(DeviceAdapter):
    def __init__(self, hass: HomeAssistant, config: DeviceConfig) -> None:
        super().__init__(config)
        self.hass = hass
        self.ent: dict[str, str] = config.extra["entities"]
        self._target: tuple[float, float] | None = None       # what its target entity said before HomePower set it, and what it was set to

    def _scale(self, key: str) -> float:
        """Watts in one of this power entity's units. HomePower works in W; a kW sensor read as W would be 1000 times too small."""
        st = self.hass.states.get(self.ent.get(key, ""))
        return watts_per(st.attributes.get("unit_of_measurement")) if st is not None else 1.0

    def _states(self) -> dict[str, str | None]:
        out: dict[str, str | None] = {}
        for key, eid in self.ent.items():
            st = self.hass.states.get(eid)
            out[key] = st.state if st else None
            if key in POWER_KEYS and (k := self._scale(key)) != 1 and (v := strategies.num(out[key])) is not None:
                out[key] = str(v * k)
        return out

    async def read(self) -> Actual:
        a = strategies.interpret(self.config.extra, self.config.caps, self._states())
        if a.set_power_w is None or a.set_power_step_w is not None:
            return a
        step = self._step(self._power_key(a.mode))                          # (a device may round to it, #738)
        return replace(a, set_power_step_w=step) if step else a

    def _step(self, key: str) -> float:
        """The steps its power entity takes, in watts; 0 when it does not say."""
        return max(0.0, self._limit(self.hass.states.get(self.ent.get(key, "")), "step") or 0.0) * self._scale(key)

    def _power_key(self, mode: Mode | None) -> str:
        return "set_power_discharge" if mode is Mode.DISCHARGE and self.ent.get("set_power_discharge") else "set_power"

    def fit(self, desired: Desired) -> Desired:
        """Its power, target and reserve within what their number entities take (as apply sends them): else a power above the
        entity's max reads back as that max, never as what was asked, and is sent again for ever (#738)."""
        def within(key: str, value: int | None, k: float = 1.0) -> int | None:
            if value is None or not self.ent.get(key):
                return value
            got = self._in_range(self.ent[key], value / k, may_raise=True)
            return value if got is None else int(round(got * k))

        power, caps = desired.power_w, self.config.caps
        if desired.mode in (Mode.CHARGE, Mode.DISCHARGE) and self.ent.get(key := self._power_key(desired.mode)):
            if power is None:                                               # its most, not the power set last (#1219)
                power = caps.max_charge_w if desired.mode is Mode.CHARGE else caps.max_discharge_w
            if self.config.extra.get("strategy") == "goodwe":               # (a whole percentage of the inverter's power)
                step = max(caps.max_charge_w, caps.max_discharge_w) / 100
            else:
                power, step = within(key, power, self._scale(key)) or 0, self._step(key)
            mm = self.config.extra.get("mode_map") or {}
            if power <= step / 2 and mm.get("hold") and mm["hold"] == mm.get(desired.mode.value):
                desired, power = replace(desired, mode=Mode.HOLD, target_soc=None), None          # it would be 0 there, which is its Hold (#1220)
        target = desired.target_soc
        if target is None and desired.mode is Mode.CHARGE and self.ent.get("target_soc"):       # not the last charge's (#1209)
            target = 100 if self.config.extra.get("strategy") == "goodwe" else self._own_target()
        return replace(desired, power_w=power, target_soc=within("target_soc", target),
                       reserve_soc=within("reserve_soc", desired.reserve_soc))

    def _own_target(self) -> int | None:
        """The target its entity had before HomePower changed it; None when HomePower has not, or it was set elsewhere since."""
        now = strategies.num(self._states().get("target_soc"))
        return int(self._target[0]) if self._target is not None and now is not None and abs(now - self._target[1]) < 1 else None

    async def apply(self, desired: Desired) -> None:
        if desired.mode is Mode.AUTO and not (await self.read()).online:
            # unavailable, its entities take the commands without an error and do nothing: not handed back, tried again (#829)
            raise RuntimeError("not handed back: its entities have no value in Home Assistant now")
        mm = self.config.extra.get("mode_map") or {}
        runs = desired.mode in (Mode.CHARGE, Mode.DISCHARGE) or (               # its option would go on at the power set last (#1215)
            desired.mode is Mode.HOLD and bool(mm.get("hold")) and mm["hold"] in (mm.get("charge"), mm.get("discharge")))
        for domain, service, data in strategies.plan(self.config.extra, self.config.caps, desired):
            power = service == "set_value" and data.get("entity_id") in (self.ent.get("set_power"), self.ent.get("set_power_discharge"))
            if power and (k := self._scale("set_power" if data["entity_id"] == self.ent.get("set_power") else "set_power_discharge")) != 1:
                data = {**data, "value": round(data["value"] / k, 6)}          # the setpoint entity takes kW
            if service == "set_value":
                value = self._in_range(data["entity_id"], data["value"], may_raise=not power or runs)
                if value is None:
                    continue                                                    # below its min, and the mode says it: not sent
                data = {**data, "value": value}
                if data["entity_id"] == self.ent.get("target_soc"):
                    own, now = self._own_target(), strategies.num(self._states().get("target_soc"))
                    before = now if own is None else own
                    self._target = None if before is None else (before, value)
            await self.hass.services.async_call(domain, service, data, blocking=True)

    def _limit(self, st: Any, key: str) -> float | None:
        raw = st.attributes.get(key) if st is not None else None
        return None if isinstance(raw, bool) else strategies.num(raw)          # (True is not a limit of 1)

    def _in_range(self, entity_id: str, value: float, may_raise: bool) -> float | None:
        """Within the number entity's own min and max: Home Assistant refuses a value outside them, and the refusal would fail
        the whole command, the mode change after it too, every time. Above its max: the most it takes. Below its min: the least
        it takes (a charge of 40 W where 100 W is the least is sent as 100 W; a reserve below the lowest it allows, as that),
        except a power under Hold or Auto (may_raise False): the mode says it, so nothing is sent (None) rather than 0 W
        becoming a charge (but where Hold is the option of Charge or Discharge, the least it takes)."""
        st = self.hass.states.get(entity_id)
        hi, lo = self._limit(st, "max"), self._limit(st, "min")
        if hi is not None and value > hi:
            return hi
        if lo is not None and value < lo and (hi is None or lo <= hi):
            return lo if may_raise else None
        return value


POWER_KEYS = ("power", "set_power", "set_power_discharge", "storage_out", "total_in", "total_out", "solar", "solar2")
