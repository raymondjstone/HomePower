"""Run a big appliance at the cheapest time before a deadline (core/appliance.py): planning, switching and cancelling.

Part of HomePowerCoordinator (coordinator.py), kept in its own file so each file has one concern: the methods run on
the coordinator itself and use its state."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

import asyncio
import math
import time as _time
import uuid
from datetime import datetime, time, timedelta

from homeassistant.util import dt as dt_util

from .core import appliance as ap
from .core.advice import delay_value as ap_delay
from .core.clock import local_at
from .core.rates import to_main_units
from .coord_base import _LOGGER

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .core.insights import Diverter
    from .manager import HomePowerManager

DOMAINS = ("switch", "input_boolean")
DELAY_DOMAINS = ("number", "input_number")   # an appliance's own delay-start setting (Settings > appliance extras, #262)
SWITCH_TIMEOUT_S = 20
NO_ANSWER = "its switch does not answer"
HELD = {"paused": "waits: HomePower is paused", "test_run": "waits: a test run is on"}      # (#1273)
WAITS = (NO_ANSWER, *HELD.values())        # why a run that is due has not begun
GUESSED = "by today's prices, until tomorrow's are out"
OFF_RETRY_S = 60            # a switch that would not go off: tried again at most this often (each try may wait SWITCH_TIMEOUT_S)


class ApplianceMixin:
    if TYPE_CHECKING:    # used here but defined on the class this is mixed into: declared for the type checker only
        hass: HomeAssistant
        manager: HomePowerManager
        settings: Any
        appliances: dict[str, ap.Run]
        _rates: Any
        _unit: Any
        _log: Any
        _off_tries: dict[str, float]
        _run_prices: dict[str, int | None]
        diverter: Diverter

    async def plan_appliance(self, entity_id: str, minutes: int, by: str, switch_off: bool = True) -> dict[str, Any]:
        """Find the cheapest `minutes` before the next `by` (HH:MM) and keep the run; the switch goes on then."""
        dom = entity_id.split(".", 1)[0]
        delay = dom in DELAY_DOMAINS and bool(self.settings.appliance_extras)
        if (dom not in DOMAINS and not delay) or self.hass.states.get(entity_id) is None:
            raise ValueError(f"'{entity_id}' is not a switch in Home Assistant" + (" (or, with Settings > appliance extras on, its "
                             "delay-start number)" if dom in DELAY_DOMAINS else ""))
        if not 15 <= minutes <= 720:
            raise ValueError("a run lasts 15 minutes to 12 hours")
        if sum(1 for r in self.appliances.values() if r.state in ap.ACTIVE) >= ap.MAX_RUNS:
            raise ValueError(f"at most {ap.MAX_RUNS} runs can wait at once")
        try:
            h, m = (int(x) for x in by.split(":")[:2])
            at = time(h, m)
        except (TypeError, ValueError) as err:
            raise ValueError("'finished by' is not a time (HH:MM)") from err
        now = dt_util.now()
        # the first of those times the run can be finished by (real minutes, as cheapest_start counts them): asked for just before
        # midnight that may be the day after tomorrow's (#920)
        deadline = next(t for i in range(3) if (t := local_at(now.date() + timedelta(days=i), at, now.tzinfo)).timestamp() > now.timestamp() + minutes * 60)
        rates = self._rates()
        slots, guessed = rates.slots_to(now, deadline) if rates is not None else ([], None)
        start, price = ap.cheapest_start(slots, now, deadline, minutes)
        note = GUESSED if guessed is not None and price is not None else ""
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
        if delay:
            await self._set_delay(run, now, start)
        self.appliances[run.id] = run
        self._log("appliance", f"{entity_id}: {minutes} min run planned from {dt_util.as_local(start):%a %H:%M}")
        await self.manager.save_runtime()
        return self._run_view(run)

    async def _set_delay(self, run: ap.Run, now: datetime, start: datetime) -> None:
        """The appliance starts itself: its own delay-start number is set so it starts at the cheapest time (rounded down to its
        step, so never later). The run is then done on HomePower's side; the programme is started on the appliance."""
        st = self.hass.states.get(run.entity_id)
        attrs = st.attributes if st is not None else {}
        unit = str(attrs.get("unit_of_measurement") or "h")

        def num(k: str, d: float) -> float:
            try:
                v = float(attrs.get(k, d))
            except (TypeError, ValueError):
                return d
            return v if math.isfinite(v) else d          # ("nan" or "inf": as if it gave none, #653)
        value, cut = ap_delay(start, now, unit, num("min", 0.0), num("max", 24.0), num("step", 1.0))
        try:
            if self._silent(run.entity_id):
                raise RuntimeError("it is unavailable in Home Assistant")
            await asyncio.wait_for(self.hass.services.async_call(run.entity_id.split(".", 1)[0], "set_value",
                                                                 {"entity_id": run.entity_id, "value": value}, blocking=True), SWITCH_TIMEOUT_S)
        except Exception as err:  # noqa: BLE001 - said in the panel: nothing is kept
            raise ValueError(f"could not set {run.entity_id}: {str(err) or 'no answer'}") from err
        run.state, run.switch_off = "done", False
        run.note = (f"delay start set to {value:g} {unit}" + {"long": " (its longest: it starts earlier than the cheapest time)",
                                                               "short": " (its shortest: it starts later than planned, and may not "
                                                                        "finish in time)"}.get(cut, "")
                    + ": start the programme on the appliance")

    async def cancel_appliance(self, run_id: str) -> None:
        run = self.appliances.get(run_id)
        if run is None or run.state not in ap.ACTIVE:
            raise ValueError("no such run is waiting")
        if run.state in ("running", "stopping") and run.switch_off and not self._shared(run) and not await self._switch_appliance(run, "off"):
            # not "cancelled" while the appliance may still be running: it is tried again each minute, and the panel says so
            run.note = f"cancelled, but {run.note}"
            await self.manager.save_runtime()
            raise ValueError(f"{run.note}: {run.entity_id} may still be on")
        run.state, run.note = "done", "cancelled"
        await self.manager.save_runtime()

    def _shared(self, run: ap.Run) -> bool:
        """Another run (#833) or the spare solar (#840) has the same switch on: it is not switched off under it."""
        return self.run_has(run.entity_id, run.id) or (self.diverter.on and self.settings.divert_entity == run.entity_id)

    def run_has(self, entity_id: str, but: str = "") -> bool:
        """Does a run (other than `but`) have this switch on now?"""
        return any(r.state == "running" and r.entity_id == entity_id and r.id != but for r in self.appliances.values())

    def _silent(self, entity_id: str) -> bool:
        """Unavailable (or gone): Home Assistant takes a command for it and does nothing, without an error (#828)."""
        st = self.hass.states.get(entity_id)
        return st is None or st.state == "unavailable"

    async def _switch_appliance(self, run: ap.Run, how: str) -> bool:
        try:
            if self._silent(run.entity_id):
                raise RuntimeError(NO_ANSWER)
            # a switch that never answers must not hold up the rest of the cycle's bookkeeping
            await asyncio.wait_for(self.hass.services.async_call("homeassistant", f"turn_{how}", {"entity_id": run.entity_id},
                                                                 blocking=True), SWITCH_TIMEOUT_S)
            return True
        except Exception as err:  # noqa: BLE001 - a missing, failing or silent switch: the run says so, control carries on
            _LOGGER.debug("appliance switch failed", exc_info=True)
            if how == "off":     # left on, it may run for hours at any price: tried again until it goes (a moment's outage)
                self._off_tried()[run.id] = _time.monotonic()
                run.state, run.note = "stopping", f"could not switch off: {str(err) or 'no answer'}; trying again"
            elif (st := self.hass.states.get(run.entity_id)) is not None and st.state == "on":
                return True          # it went on all the same: it runs, and is switched off at its end (#1150)
            elif run.note != "cancelled":            # (cancelled meanwhile: it stays that)
                run.state, run.note = "failed", f"could not switch on: {str(err) or 'no answer'}"
            return False

    def _off_tried(self) -> dict[str, float]:
        """When each run that would not switch off was last tried (monotonic): not kept over a restart."""
        if not hasattr(self, "_off_tries"):
            self._off_tries = {}
        return self._off_tries

    def _replan(self, now: datetime) -> bool:
        """A waiting run is planned again when the prices up to its deadline change: tomorrow's are published in the afternoon,
        after a run was asked for in the morning (#816). It moves only to a cheaper time."""
        waiting = [r for r in self.appliances.values() if r.state == "waiting"]
        if not hasattr(self, "_run_prices"):
            self._run_prices = {}
        self._run_prices = {r.id: self._run_prices.get(r.id) for r in waiting}
        if not waiting or (rates := self._rates()) is None:
            return False
        moved = False
        for run in waiting:
            by = datetime.fromisoformat(run.by)
            slots, guessed = rates.slots_to(now, by)
            known = hash(tuple((s.end, s.price) for s in slots[1:]))        # (the first is cut at now: another each cycle)
            before = self._run_prices.get(run.id)
            self._run_prices[run.id] = known
            if before == known or by - now <= timedelta(minutes=run.minutes):
                continue
            start, price = ap.cheapest_start(slots, now, by, run.minutes)
            cost = None if price is None else round(to_main_units(price, self._unit(rates)), 4)
            # (planned by the day before's prices, #912: what its time really costs, now that they are out)
            as_is = ap.run_price(slots, datetime.fromisoformat(run.start), run.minutes)
            if as_is is not None:
                was, run.price = (run.price, run.note), round(to_main_units(as_is, self._unit(rates)), 4)
                run.note = GUESSED if guessed is not None else "" if run.note == GUESSED else run.note
                moved |= was != (run.price, run.note)
            if cost is None or (run.price is not None and cost >= run.price):
                continue
            run.start, run.price, run.note, moved = start.isoformat(), cost, GUESSED if guessed is not None else "", True
            self._log("appliance", f"{run.entity_id}: cheaper prices known, its run is now planned from {dt_util.as_local(start):%a %H:%M}")
        return moved

    async def _run_appliances(self, now: datetime) -> None:
        """Each cycle: switch on the runs that are due, and off the ones that are over."""
        changed = self._replan(now)
        for run in list(self.appliances.values()):
            what = ap.due(run, now)
            if what is None:
                continue
            if run.state == "stopping" and what == "off" and _time.monotonic() - self._off_tried().get(run.id, -1e18) < OFF_RETRY_S:
                continue             # tried less than a minute ago
            # waited for, as long as the run can still finish in time: its switch (#828), or HomePower, which switches nothing on
            # while it is paused or in a test run (#1273; what is running already is still switched off at its end)
            why = "" if what != "on" else HELD["paused"] if self.manager.paused else HELD["test_run"] if self.settings.dry_run else \
                NO_ANSWER if self._silent(run.entity_id) else ""
            if why:
                if run.note != why:
                    run.note, changed = why, True
                    self._log("appliance", f"{run.entity_id}: {why}" + (", its run waits for it" if why == NO_ANSWER else ""))
                continue
            changed = True
            if what == "missed":
                run.state, run.note = "failed", ("missed: it could no longer finish in time"
                                                   + (f" ({run.note.removeprefix('waits: ')})" if run.note in WAITS else ""))
                continue
            if what == "finish" or what == "off" and self._shared(run):
                if run.state == "stopping":
                    self._off_tried().pop(run.id, None)
                    run.note = "cancelled" if run.note.startswith("cancelled") else ""
                run.state = "done"
                continue
            if what == "give_up":
                run.state, run.note = "failed", f"could not switch off: gave up after {ap.STOP_RETRY_H} hours; it may still be on"
                self._off_tried().pop(run.id, None)
                continue
            was_cancelled = run.note.startswith("cancelled")
            went = await self._switch_appliance(run, what)
            if what == "on" and run.note == "cancelled":        # cancelled while its switch was being turned on (#1083)
                run.state = "done"
                if went and not self._shared(run) and not await self._switch_appliance(run, "off"):
                    run.note = f"cancelled, but {run.note}"
                continue
            if went:
                if run.state == "stopping":
                    self._off_tried().pop(run.id, None)
                    run.note = "cancelled" if was_cancelled else "switched off late"
                if what == "on":
                    run.note = "" if run.note in WAITS else run.note
                    ap.started(run, now)
                else:
                    run.state = "done"
                self._log("appliance", f"{run.entity_id} switched {what}")
            elif was_cancelled and not run.note.startswith("cancelled"):
                run.note = f"cancelled, but {run.note}"
        ap.prune(self.appliances, now)
        if changed:
            await self.manager.save_runtime()

    def _run_view(self, r: ap.Run) -> dict[str, Any]:
        st = self.hass.states.get(r.entity_id)
        name = st.attributes.get("friendly_name") if st is not None else None
        return {**r.dump(), "name": name or r.entity_id}

    def appliances_view(self) -> list[dict[str, Any]]:
        return [self._run_view(r) for r in sorted(self.appliances.values(), key=lambda r: r.start)]
