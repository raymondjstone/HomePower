"""Adapter that drives an *existing* HA integration's entities.

We deliberately don't reimplement Anker/EcoFlow protocols. All integration-specific logic
(how to read a state and which services to call) lives in core/strategies.py, which is
HA-free and unit tested; this class only performs the I/O.
"""
from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from ..core import strategies
from ..core.models import Actual, Desired, DeviceConfig, Mode
from .base import DeviceAdapter


class HaEntityAdapter(DeviceAdapter):
    def __init__(self, hass: HomeAssistant, config: DeviceConfig) -> None:
        super().__init__(config)
        self.hass = hass
        self.ent: dict[str, str] = config.extra["entities"]

    def _kw(self, key: str) -> bool:
        """Is this power entity in kW? HomePower works in W; a kW sensor read as W would be 1000 times too small."""
        st = self.hass.states.get(self.ent.get(key, ""))
        return st is not None and str(st.attributes.get("unit_of_measurement") or "").strip().lower() == "kw"

    def _states(self) -> dict[str, str | None]:
        out: dict[str, str | None] = {}
        for key, eid in self.ent.items():
            st = self.hass.states.get(eid)
            out[key] = st.state if st else None
            if key in POWER_KEYS and self._kw(key) and (v := strategies.num(out[key])) is not None:
                out[key] = str(v * 1000)
        return out

    async def read(self) -> Actual:
        return strategies.interpret(self.config.extra, self.config.caps, self._states())

    async def apply(self, desired: Desired) -> None:
        for domain, service, data in strategies.plan(self.config.extra, self.config.caps, desired):
            if service == "set_value" and data.get("entity_id") == self.ent.get("set_power") and self._kw("set_power"):
                data = {**data, "value": round(data["value"] / 1000, 3)}          # the setpoint entity takes kW
            if service == "set_value":
                power = data.get("entity_id") == self.ent.get("set_power")
                value = self._in_range(data["entity_id"], data["value"], may_raise=not power or desired.mode in (Mode.CHARGE, Mode.DISCHARGE))
                if value is None:
                    continue                                                    # below its min, and the mode says it: not sent
                data = {**data, "value": value}
            await self.hass.services.async_call(domain, service, data, blocking=True)

    def _limit(self, st: Any, key: str) -> float | None:
        raw = st.attributes.get(key) if st is not None else None
        return None if isinstance(raw, bool) else strategies.num(raw)          # (True is not a limit of 1)

    def _in_range(self, entity_id: str, value: float, may_raise: bool) -> float | None:
        """Within the number entity's own min and max: Home Assistant refuses a value outside them, and the refusal would fail
        the whole command, the mode change after it too, every time. Above its max: the most it takes. Below its min: the least
        it takes (a charge of 40 W where 100 W is the least is sent as 100 W; a reserve below the lowest it allows, as that),
        except a power under Hold or Auto (may_raise False): the mode says it, so nothing is sent (None) rather than 0 W
        becoming a charge."""
        st = self.hass.states.get(entity_id)
        hi, lo = self._limit(st, "max"), self._limit(st, "min")
        if hi is not None and value > hi:
            return hi
        if lo is not None and value < lo and (hi is None or lo <= hi):
            return lo if may_raise else None
        return value


POWER_KEYS = ("power", "set_power")
