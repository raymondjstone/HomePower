"""Coordinator mixin: ready for a power cut, and through one. Each part is off until it is switched on in Settings > Backup & away
or beside what it goes by:

- backup mode by itself before planned work the network operator lists for the postcode, or an orange or red weather warning that can
  bring lines down (#1440);
- the sockets and switches marked as not needed are switched off while a battery runs the house without the grid, and those that were on
  are switched on again after it (#1443);
- a message after a long power cut that the network operator may owe a payment for (#1444)."""
from __future__ import annotations

import asyncio
import time as _time
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.util import dt as dt_util

from .coord_base import _LOGGER
from .core import cutnews, meteoalarm as ma

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from homeassistant.core import HomeAssistant

    from .core.insights import GridEvents
    from .core.powercuts import Cut
    from .core.settings import AppSettings
    from .manager import HomePowerManager

SWITCH_S = 15            # a switch that never answers holds nothing up for longer
SHED_AFTER_S = 15        # the grid is taken to be down once it has been reported for this long, and back after ...
BACK_AFTER_S = 60        # ... this long: it often comes and goes a few times first
TRY_S = 600              # a switch that does not do it is tried again for this long


class OutageMixin:
    if TYPE_CHECKING:    # defined on the class this is mixed into: declared for the type checker only
        hass: HomeAssistant
        settings: AppSettings
        manager: HomePowerManager
        grid_events: GridEvents
        _event_state: dict[str, Any]
        _snap: Any
        _wx_mine: tuple[tuple[Any, ...], list[ma.Row]] | None
        _pc_mine: Callable[[], list[Cut]]
        _log: Callable[[str, str], None]
        _notify: Callable[[str, str, bool], Awaitable[None]]
        run_has: Callable[..., bool]

        @property
        def paused(self) -> bool: ...

    def _init_outage(self) -> None:
        self._shed_busy = False
        self._off_grid = False                                   # the grid is down, and has been for a little: what may run off the batteries goes by it (#1453)
        self._grid_since: tuple[bool, float] | None = None       # (is the grid down?, since when it has been told so: monotonic)

    # ------------------------------------------------------------------ ready for it (#1440)

    def _listed_cuts(self) -> list[cutnews.Span]:
        """The planned power cuts the operator lists for the postcode, for backup mode; none with the option off."""
        return cutnews.planned(self._pc_mine(), dt_util.DEFAULT_TIME_ZONE) if self.settings.dno_prepare else []

    def _warning_on(self) -> bool:
        """Is a weather warning for the home that can bring lines down in force, or near enough to get ready for?"""
        s = self.settings
        if not s.warn_prepare or not s.warn_country or self._wx_mine is None or self._wx_mine[0][0] != s.warn_country:
            return False
        now = _time.time()
        return any(r["level"] >= 3 and r["type"] in ma.LINES_DOWN and not ma.over(r, now) and ma.stamp(r["onset"], now) - s.outage_lead_h * 3600 <= now
                   and now < ma.stamp(r["expires"], ma.stamp(r["onset"], ma.stamp(r["sent"], now)) + cutnews.MOST_H * 3600) for r in self._wx_mine[1])

    # ------------------------------------------------------------------ through it (#1443), and after (#1444)

    async def _refresh_outage(self) -> None:
        """Each cycle."""
        if self._shed_busy:
            return
        self._shed_busy = True
        try:
            await self._shed()
            await self._claim()
        finally:
            self._shed_busy = False

    def _grid_down(self) -> bool | None:
        """True: a battery reports the grid down. False: one that can tell reports it there, and none that it is down. None: nobody can tell."""
        says = [st.actual.off_grid for st in self._snap.devices.values() if st.actual is not None and st.actual.online and st.actual.off_grid is not None]
        return any(says) if says else None

    async def _shed(self) -> None:
        down, mono = self._grid_down(), _time.monotonic()
        if down is None:                      # (not read now: as it was)
            return
        if self._grid_since is None:
            self._off_grid = down
        if self._grid_since is None or self._grid_since[0] != down:
            self._grid_since = (down, mono)
        lasted = mono - self._grid_since[1]
        if lasted >= (SHED_AFTER_S if down else BACK_AFTER_S):
            self._off_grid = down
        rec = self._event_state.get("shed")
        rec = rec if isinstance(rec, dict) and isinstance(rec.get("off"), list) and isinstance(rec.get("todo"), list) else None
        if down:
            if rec is None:
                if not self.settings.shed_entities or self.settings.dry_run or self.paused or lasted < SHED_AFTER_S:
                    return
                rec = {"off": [], "todo": [e for e in self.settings.shed_entities if self._is(e, "on")]}
                self._event_state["shed"] = rec           # (also with nothing on: what is switched on later in the power cut is the user's own choice)
                await self.manager.save_runtime()
            if rec["todo"] and lasted < TRY_S:
                await self._shed_off(rec)
        elif rec is not None and lasted >= BACK_AFTER_S:
            await self._shed_on(rec, lasted >= TRY_S)

    def _is(self, entity: str, state: str) -> bool:
        st = self.hass.states.get(entity)
        return st is not None and st.state == state

    async def _turn(self, entity: str, how: str) -> bool:
        """Switch it, and say whether it is so now."""
        try:
            await asyncio.wait_for(self.hass.services.async_call("homeassistant", f"turn_{how}", {"entity_id": entity}, blocking=True), SWITCH_S)
        except Exception:  # noqa: BLE001 - one that fails or never answers: tried again at the next cycle
            _LOGGER.debug("%s could not be switched %s", entity, how, exc_info=True)
        return self._is(entity, how)

    async def _shed_off(self, rec: dict[str, Any]) -> None:
        for e in list(rec["todo"]):
            # (one that runs for an appliance or takes the spare solar is switched by those: not on again from here)
            other = self.run_has(e) or e == self.settings.divert_entity
            if self._is(e, "on"):
                if not other and e not in rec["off"]:
                    rec["off"].append(e)                      # before it is switched: a restart half way still puts it back
                    await self.manager.save_runtime()
                if not await self._turn(e, "off"):
                    continue
                self._log("events", f"{e} switched off: the grid is down")
            rec["todo"].remove(e)
        await self.manager.save_runtime()

    async def _shed_on(self, rec: dict[str, Any], give_up: bool) -> None:
        for e in list(rec["off"]):
            if self._is(e, "off") and await self._turn(e, "on"):
                self._log("events", f"{e} switched on again: the grid is back")
            elif not self._is(e, "on"):
                if not give_up:
                    continue
                self._log("events", f"{e} could not be switched on again after the power cut: switch it on yourself")
            rec["off"].remove(e)
        if not rec["off"]:
            self._event_state.pop("shed", None)
        await self.manager.save_runtime()

    async def _claim(self) -> None:
        if not self.settings.outage_claim:
            return
        from homeassistant.core import CoreState          # (here: the tests' stand-in for Home Assistant has none)
        now = dt_util.now()
        if self.hass.state is not CoreState.running or self._grid_down() is not False:
            return
        found = cutnews.claim(self.grid_events.spans((now - timedelta(days=366)).isoformat(), now), now, str(self._event_state.get("claim_told") or ""))
        if found is None:
            return
        self._event_state["claim_told"] = found[0]
        await self.manager.save_runtime()                    # before sending: a restart half way does not send again
        self._log("events", "A long power cut: your network operator may owe you a payment")
        await self._notify("event_claim", found[1], True)
