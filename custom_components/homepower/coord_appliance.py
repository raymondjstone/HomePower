"""Run a big appliance at the cheapest time before a deadline (core/appliance.py): planning, switching and cancelling.

Part of HomePowerCoordinator (coordinator.py), kept in its own file so each file has one concern: the methods run on
the coordinator itself and use its state."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

import asyncio
import uuid
from datetime import datetime, time, timedelta

from homeassistant.util import dt as dt_util

from .core import appliance as ap
from .core.clock import later, local_at
from .core.rates import to_main_units
from .coord_base import _LOGGER

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .manager import HomePowerManager

DOMAINS = ("switch", "input_boolean")
SWITCH_TIMEOUT_S = 20


class ApplianceMixin:
    if TYPE_CHECKING:    # used here but defined on the class this is mixed into: declared for the type checker only
        hass: HomeAssistant
        manager: HomePowerManager
        appliances: dict[str, ap.Run]
        _rates: Any
        _unit: Any
        _log: Any

    async def plan_appliance(self, entity_id: str, minutes: int, by: str, switch_off: bool = True) -> dict[str, Any]:
        """Find the cheapest `minutes` before the next `by` (HH:MM) and keep the run; the switch goes on then."""
        if entity_id.split(".", 1)[0] not in DOMAINS or self.hass.states.get(entity_id) is None:
            raise ValueError(f"'{entity_id}' is not a switch in Home Assistant")
        if not 15 <= minutes <= 720:
            raise ValueError("a run lasts 15 minutes to 12 hours")
        if sum(1 for r in self.appliances.values() if r.state in ("waiting", "running")) >= ap.MAX_RUNS:
            raise ValueError(f"at most {ap.MAX_RUNS} runs can wait at once")
        try:
            h, m = (int(x) for x in by.split(":")[:2])
            at = time(h, m)
        except (TypeError, ValueError) as err:
            raise ValueError("'finished by' is not a time (HH:MM)") from err
        now = dt_util.now()
        deadline = local_at(now.date(), at, now.tzinfo)
        if deadline <= later(now, timedelta(minutes=minutes)):              # (real minutes, as cheapest_start counts them)
            deadline = local_at(now.date() + timedelta(days=1), at, now.tzinfo)
        rates = self._rates()
        slots = rates.slots_between(now, deadline) if rates is not None else []
        start, price = ap.cheapest_start(slots, now, deadline, minutes)
        note = ""
        if price is None:
            # no prices for the run (a plain "price now" sensor): the cheap-rate hours, where they are known, else now
            if rates is not None and rates.windows:
                start, _ = ap.cheapest_start(ap.cheap_slots(now, deadline, rates.in_cheap_window), now, deadline, minutes)
                note = "no prices for those hours: in the cheap-rate hours"
            else:
                note = "no prices known: starts now"
        unit = self._unit(rates)
        run = ap.Run(uuid.uuid4().hex[:10], entity_id, minutes, deadline.isoformat(), start.isoformat(),
                     None if price is None else round(to_main_units(price, unit), 4), switch_off, note=note)
        self.appliances[run.id] = run
        self._log("appliance", f"{entity_id}: {minutes} min run planned from {dt_util.as_local(start):%a %H:%M}")
        await self.manager.save_runtime()
        return self._run_view(run)

    async def cancel_appliance(self, run_id: str) -> None:
        run = self.appliances.get(run_id)
        if run is None or run.state not in ("waiting", "running"):
            raise ValueError("no such run is waiting")
        if run.state == "running" and run.switch_off and not await self._switch_appliance(run, "off"):
            # the run says it could not switch off (not "cancelled": the appliance may still be running), and so does the panel
            await self.manager.save_runtime()
            raise ValueError(f"cancelled, but {run.note}: {run.entity_id} may still be on")
        run.state, run.note = "done", "cancelled"
        await self.manager.save_runtime()

    async def _switch_appliance(self, run: ap.Run, how: str) -> bool:
        try:
            # a switch that never answers must not hold up the rest of the cycle's bookkeeping
            await asyncio.wait_for(self.hass.services.async_call("homeassistant", f"turn_{how}", {"entity_id": run.entity_id},
                                                                 blocking=True), SWITCH_TIMEOUT_S)
            return True
        except Exception as err:  # noqa: BLE001 - a missing, failing or silent switch: the run says so, control carries on
            _LOGGER.debug("appliance switch failed", exc_info=True)
            run.state, run.note = "failed", f"could not switch {how}: {str(err) or 'no answer'}"
            return False

    async def _run_appliances(self, now: datetime) -> None:
        """Each cycle: switch on the runs that are due, and off the ones that are over."""
        changed = False
        for run in list(self.appliances.values()):
            what = ap.due(run, now)
            if what is None:
                continue
            changed = True
            if what == "missed":
                run.state, run.note = "failed", "missed: it could no longer finish in time"
                continue
            if what == "finish":
                run.state = "done"
                continue
            if await self._switch_appliance(run, what):
                run.state = "running" if what == "on" else "done"
                self._log("appliance", f"{run.entity_id} switched {what}")
        ap.prune(self.appliances, now)
        if changed:
            await self.manager.save_runtime()

    def _run_view(self, r: ap.Run) -> dict[str, Any]:
        st = self.hass.states.get(r.entity_id)
        name = st.attributes.get("friendly_name") if st is not None else None
        return {**r.dump(), "name": name or r.entity_id}

    def appliances_view(self) -> list[dict[str, Any]]:
        return [self._run_view(r) for r in sorted(self.appliances.values(), key=lambda r: r.start)]
