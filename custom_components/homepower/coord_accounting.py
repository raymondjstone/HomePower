"""Bookkeeping after each cycle: energy counters, the savings ledger and money totals, learned charge rates, plan against actual, command results, solar strings and the solar-surplus load.

Part of HomePowerCoordinator (coordinator.py), kept in its own file so each file has one concern: the methods run on
the coordinator itself and use its state."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

import time
from datetime import datetime

from .core.engine import own_charge_limit
from .core.meter import MeterReader
from .core.models import Actual, Desired, Mode
from .core.insights import RECENT_WEEKS, Diverter
from .core.rates import RateTable, to_main_units
from .coord_base import _LOGGER, MONEY_SAVED, MONEY_EXPORT, OTHER_SOLAR

DIVERT_AGAIN_S = 60.0             # a surplus load that still reads on after it was switched off is told again this often
OWN_COUNTERS_WAIT_S = 3600.0    # a battery's own lifetime counters not reported for this long: HomePower's own counting is used

if TYPE_CHECKING:
    from collections.abc import Callable

    from homeassistant.core import HomeAssistant

    from .adapters.base import DeviceAdapter
    from .coord_base import Snapshot
    from .core.energy import EnergyMeter
    from .core.energy import Ledger
    from .core.insights import DailyStats
    from .core.insights import Health
    from .core.insights import LoadProfile
    from .core.insights import PlanLog
    from .core.insights import UsageHistory
    from .core.meter import MeterReader
    from .core.pv_health import PvHealth
    from .core.sanity import RateLearner
    from .core.settings import AppSettings
    from .core.traces import CommandTrace
    from .manager import HomePowerManager


class AccountingMixin:
    if TYPE_CHECKING:    # used here but defined on the class this is mixed into: declared for the type checker only
        own_counters: Any
        _grid_down: Any
        _floor_pct: Any
        availability: Any
        _account_meters: Any
        _account_sockets: Any
        _divert_entity: Any
        _divert_told_off: dict[str, float]
        _divert_restored: bool
        diverter: Diverter
        _cheapest_price: Any
        _combined: Any
        _export_price_now: Any
        _grid_charging: Any
        _house_load: Any
        _whole_draw: Any
        _house_now: Callable[[dict[str, Any]], int | None]
        _divert_power: Any
        _meter: MeterReader
        _meter_counts: Any
        _grid_counter: int
        grid_source_key: str
        run_has: Any
        power_eff: Any
        meters: list[tuple[dict[str, Any], Any]]
        meter_readings: dict[str, Any]
        _solar_total: Any
        _solar_used_total: Any
        _is_cheap: Any
        _log: Any
        _price_now: Any
        _snap: Snapshot
        _told: Any
        _unit: Any
        adapters: list[DeviceAdapter]
        daily: DailyStats
        hass: HomeAssistant
        health: Health
        last_grid: float | None
        ledger: Ledger
        manager: HomePowerManager
        meter: EnergyMeter
        paused: Any
        plan_log: PlanLog
        profile: LoadProfile
        pv_health: PvHealth
        rate_learner: RateLearner
        settings: AppSettings
        shown_actuals: Any
        shadow: Any
        trials: dict[str, Any]
        firmware: Any
        _notify: Any
        _paid_per_kwh: dict[str, float]
        shadow_wants: dict[str, Desired]
        traces: CommandTrace
        usage: UsageHistory

    async def _divert(self, now_s: float, actuals: dict[str, Actual], grid: float | None) -> None:
        """Solar surplus: run a chosen load while the batteries are full and power is being exported."""
        s = self.settings
        if self._divert_entity and self._divert_entity != s.divert_entity:      # setting changed or cleared: release the old load
            if self.diverter.on:
                await self._divert_off(self._divert_entity, now_s)
            self.diverter, self._divert_told_on = Diverter(), None
        self._divert_entity = s.divert_entity
        await self._divert_left_on(now_s)
        if not s.divert_entity:
            await self._divert_power(now_s, False, grid)       # no surplus load any more: its diverter back to its lowest (#367)
            return
        # While paused, or in a test run (#859), HomePower switches nothing on, and lets go of the load if it is running.
        idle = self.paused or s.dry_run
        home = self._combined(self.shown_actuals())         # a short read failure does not flip the load
        soc = None if idle else home["soc"]
        enough = min(s.divert_min_soc, int((home.get("full_pct") or 100) - 1))        # at their own charge limits they are full (#1053)
        # what the batteries export (paid export at a peak) is not spare solar: added back, so only solar's export runs the load (#610)
        if grid is not None:
            grid += sum(max(0.0, -(a.power_w or 0.0)) for a in actuals.values() if a.online)
        # (not while the grid is down: what it costs there is the battery's charge, #1446)
        cheap = bool((s.divert_cheap and self._cheap_now or self._paid_now) and not idle and not self._grid_down())
        act = self.diverter.decide(now_s, soc, grid, s.divert_export_w, enough, cheap=cheap)
        load = self.hass.states.get(s.divert_entity)
        if self._divert_restored and load is not None and load.state in ("on", "off"):
            self._divert_restored = False
            if load.state == "off" and self.diverter.on:      # it went off after all: free to be switched on again (#826)
                self.diverter.on, self.manager.divert_on = False, ""
        if act == "on" and (load is None or load.state == "unavailable"):
            self.diverter.on, act = False, None         # its switch does not answer (#826), or is not there yet (#834): tried again
        if act:
            if act == "on":
                self._divert_told_off.pop(s.divert_entity, None)
                await self._switch(s.divert_entity, True)
                self._divert_told_on = now_s
                self.manager.divert_on = s.divert_entity
            else:
                await self._divert_off(s.divert_entity, now_s)
            self.hass.async_create_task(self.manager.save_runtime())
            left = act == "off" and s.divert_entity not in self._divert_told_off
            self._log("divert", f"{s.divert_entity} left on for its appliance run (no surplus)" if left else f"{s.divert_entity} switched {act} ({('paid to import' if self._paid_now else 'cheap rate' if s.divert_cheap and self._cheap_now else 'surplus solar') if act == 'on' else 'no surplus'})")
        elif self._divert_told_on is not None:
            await self._divert_left_off(s.divert_entity, load, now_s)
        # a diverter's power following the spare solar (#367); at full power while it runs for the cheap rate or paid import, and
        # while an appliance run has the load on (left at its lowest, the run would heat nothing, #840)
        run = self.run_has(s.divert_entity)
        await self._divert_power(now_s, self.diverter.on or run, grid, run or cheap and soc is not None, act == "on")

    async def _divert_off(self, ent: str, now_s: float) -> None:
        """The surplus load switched off, and remembered until its switch reads off: one that does not answer at that moment
        takes no command, without an error, and would run on the grid from then on (#826)."""
        if self.run_has(ent):          # an appliance run has it on: left to that run, which switches it off at its end (#840)
            self._divert_told_off.pop(ent, None)
            self.manager.divert_on = ""
            return
        self._divert_told_off[ent] = now_s
        await self._switch(ent, False)

    _divert_told_on: float | None = None           # told to switch on and not seen on yet: when

    async def _divert_left_off(self, ent: str, load: Any, now_s: float) -> None:
        """A load told to switch on that still reads off is told again, once a minute (#1148). Seen on, and then off: the user's."""
        if not self.diverter.on or load is not None and load.state == "on":
            self._divert_told_on = None
        elif load is not None and load.state == "off" and now_s - (self._divert_told_on or 0.0) >= DIVERT_AGAIN_S:
            self._log("divert", f"{ent} still off after it was switched on: switched on again")
            self._divert_told_on = now_s
            await self._switch(ent, True)

    async def _divert_left_on(self, now_s: float) -> None:
        """A load told to switch off that still reads on is told again, once a minute."""
        for ent, told in list(self._divert_told_off.items()):
            st = self.hass.states.get(ent)
            if st is not None and st.state in ("unavailable", "unknown"):
                continue                                 # told again when it is back
            if st is not None and st.state == "on":
                if now_s - told >= DIVERT_AGAIN_S:
                    self._log("divert", f"{ent} still on after it was switched off: switched off again")
                    await self._divert_off(ent, now_s)
                continue
            del self._divert_told_off[ent]               # off (or no longer there)
            if self.manager.divert_on == ent and not self.diverter.on:
                self.manager.divert_on = ""

    async def _switch(self, entity_id: str, on: bool) -> None:
        try:
            await self.hass.services.async_call("homeassistant", "turn_on" if on else "turn_off", {"entity_id": entity_id})
        except Exception:  # noqa: BLE001 - a missing entity must not affect battery control
            _LOGGER.debug("could not switch %s", entity_id, exc_info=True)

    _grid_from: tuple[str, int] = ("", 0)          # the grid's source last used, and its _grid_counter

    def _grid_counted(self, g_in: float, g_out: float) -> tuple[float, float]:
        """With a grid meter that counts energy (kWh sensors), the grid energy is what its counters went up by, not the power
        worked out from them added up again: that reads high with coarse steps and loses energy with slow ones (#848)."""
        imp, exp = self._meter.take_kwh("imp"), self._meter.take_kwh("exp")
        got: tuple[float | None, float | None] = (None, None)
        # (no reading at the moment, a counter that has only just begun to move again: still the meter used last)
        key, way = self._grid_from = (self.grid_source_key, self._grid_counter) if self.grid_source_key else self._grid_from
        if key.startswith("meter."):
            got = self._counts.get(key[6:], ({}, {}))[0].get("grid", got)
        elif way:
            got = (imp, exp) if way > 0 else (exp, imp)
        if not way:
            self._meter.elsewhere("imp", "exp")
        for m, src in getattr(self, "meters", []):
            if key != f"meter.{m['meter_id']}" and isinstance(reader := getattr(src, "reader", None), MeterReader):
                reader.elsewhere(*(f"{m['meter_id']}:{c['key']}" for c in m["channels"] if c.get("role") == "grid"))
        new = (g_in if got[0] is None else got[0], g_out if got[1] is None else got[1])
        totals = self.meter.totals
        for end, was, now_kwh in (("grid_in", g_in, new[0]), ("grid_out", g_out, new[1])):
            totals[end] = totals.get(end, 0.0) - was + now_kwh
        return new

    def _grid_from_glow(self, g_in: float, g_out: float) -> tuple[float, float]:
        """While a Glow display's live feed sends the meter's own cumulative kWh, the grid energy is what those counters add
        (the supplier's own figures) instead of the grid power added up. Only the counters' rises count, from the last
        counts kept with the totals (so energy used while Home Assistant was stopped is counted once the feed is back); while
        the power is added up instead (the feed quiet), the counters start afresh, so nothing is counted twice."""
        gl = getattr(self, "glow_local", None)
        counts = gl.live_counters() if gl is not None else None
        totals = self.meter.totals
        if counts is None:
            if g_in > 0 or g_out > 0:
                # the power is being counted meanwhile (the feed quiet, or not started yet after a restart): the counters'
                # next rise would cover this time again, so they start afresh when the feed is back
                totals.pop("mcount:glow:import", None)
                totals.pop("mcount:glow:export", None)
            return g_in, g_out
        totals["grid_in"] = totals.get("grid_in", 0.0) - g_in          # this step's power-based figure: replaced
        totals["grid_out"] = totals.get("grid_out", 0.0) - g_out
        from .coord_meters import METER_DIP_S

        # a count lower than the last is a misread until it has stayed lower a while (as an Anker meter's, coord_meters):
        # taken at once as a reset, the count's return would add it all again (a small export counter is under the jump guard)
        dips: dict[str, tuple[float, float]] = self.__dict__.setdefault("_glow_dips", {})
        mono = time.monotonic()
        rises = []
        for end, now_kwh in (("import", counts[0]), ("export", counts[1])):
            key = f"mcount:glow:{end}"
            last = totals.get(key)
            if last is not None and now_kwh < last:
                since, low = dips.setdefault(key, (mono, now_kwh))
                if mono - since < METER_DIP_S:
                    rises.append(0.0)                          # lower than before: a dip, the last count kept
                    continue
                last = low                                     # lower for long: a reset, counted from its first count
            dips.pop(key, None)
            totals[key] = now_kwh
            rise = now_kwh - last if last is not None else 0.0
            rises.append(0.0 if last is None or rise <= 0 or (rise > 50 and rise > 0.5 * last) else rise)
        totals["grid_in"] += rises[0]
        totals["grid_out"] += rises[1]
        return rises[0], rises[1]

    def _note_panels(self, actuals: dict[str, Actual]) -> None:
        """Which batteries have panels of their own, and which see another inverter's solar."""
        for did, act in actuals.items():
            if act.online and (act.pv_w or 0) > 50 and did not in self.manager.pv_seen:
                self.manager.pv_seen.add(did)      # this battery has panels: remembered for 'solar: auto'
            elif act.online and act.pv_w is None and act.pv_ext_w is not None:
                self.manager.pv_seen.discard(did)  # (a Sessy's: what was taken for its own panels until #996)
            if act.online and (act.pv_ext_w or 0) > 50 and f"~ext:{did}" not in self.manager.pv_seen:
                self.manager.pv_seen.add(f"~ext:{did}")   # its paired meter sees another inverter's solar (room for solar, at night too)

    def _account(self, now: datetime, wall: float, actuals: dict[str, Actual], grid: float | None, rates: RateTable | None) -> None:
        """Energy counters and the savings ledger (an estimate: see core/energy.py)."""
        self._paid_per_kwh = {}
        steps: dict[str, tuple[float, float]] = {}
        for did, act in actuals.items():
            steps[did] = self.meter.add(f"bat:{did}", wall, act.power_w if act.online else None, bridge=True)
        # the grid's reading missing for a moment is bridged too; one stuck on an old value (last_grid has it) is not: that energy may
        # never have flowed (#308)
        gone = grid is None and self.last_grid is None
        self._counts = self._meter_counts()
        g_in, g_out = self._grid_counted(*self.meter.add("grid", wall, grid, bridge=gone))
        g_in, g_out = self._grid_from_glow(g_in, g_out)
        self._note_panels(actuals)
        if (getattr(self, "solar_ext_w", None) or 0) > 50 and OTHER_SOLAR not in self.manager.pv_seen:
            self.manager.pv_seen.add(OTHER_SOLAR)  # solar from another inverter is measured: the forecast can be compared with it
        self._account_meters(wall)
        # a battery not read for a moment is still there: the house and the solar are counted with the reading shown for it
        # meanwhile, not without it (#1022); the others with this cycle's reading, taken with the grid's: the one shown may be
        # from after a command sent since
        shown = self.shown_actuals()
        seen = {did: a if a.online else shown.get(did, a) for did, a in actuals.items()}
        pv = self._solar_total(seen)       # the batteries' own panels and solar measured by a smart meter
        pv_in, _ = self.meter.add("pv", wall, pv)
        pv_used_in, _ = self.meter.add("pv_used", wall, self._solar_used_total(seen))     # (what the inverters passed on: no clipped solar)
        price = self._price_now(rates, now)
        self._cheap_now = self._is_cheap(rates, now, price)
        self._paid_now = bool(self.settings.engine.paid_import and price is not None and price < 0)   # paid to import
        self.daily.add(now.strftime("%Y-%m-%d"), pv_kwh=pv_in, export_kwh=g_out, import_kwh=g_in, cheap=self._is_cheap(rates, now, price),
                       pv_used_kwh=pv_used_in, battery_export_kwh=self._exported_share(actuals, grid) * sum(d_out for _in, d_out in steps.values()))
        load_w = self._house_load(seen, grid, pv or 0.0)
        l_in, _ = self.meter.add("load", wall, self._house_load(seen, grid, pv or 0.0, counted=True), bridge=gone, net=True)
        draw_w = self._whole_draw(seen, grid, load_w)
        port_in, _ = self.meter.add("ports", wall, None if draw_w is None or load_w is None else draw_w - load_w, bridge=gone)
        self.usage.add(now, g_in, g_out, l_in, pv_in, port_in)
        try:
            self._account_sockets(now, wall, price)
        except Exception:  # noqa: BLE001 - a socket's figures must never stop the house's
            _LOGGER.debug("could not count the sockets' energy", exc_info=True)
        self.profile.record(now, draw_w)               # (what the batteries feed: the backup sockets too, #784)
        caps = {a.config.device_id: a.config.caps.capacity_wh for a in self.adapters}

        def stored(did: str, act: Actual) -> float | None:   # kWh it holds now (the week's efficiency counts what it kept)
            return act.soc / 100 * caps[did] / 1000 if act.online and act.soc is not None and caps.get(did) else None
        own = self.__dict__.setdefault("_own_last", {})        # each battery's own lifetime counters, last reported (and when)
        waiting = self.__dict__.setdefault("_own_wait", {})     # since when a battery's own counters have been awaited
        mono_now = time.monotonic()
        for did, act in actuals.items():
            if act.online and act.own_kwh is not None:
                own[did] = (act.own_kwh, mono_now)
                waiting.pop(did, None)
            elif did in own and not act.online:
                own[did] = (own[did][0], mono_now)      # not read: that says nothing of its counters, the last ones stand (#695)
            elif did in own and mono_now - own[did][1] > OWN_COUNTERS_WAIT_S:
                own.pop(did)         # it has stopped reporting them (a firmware update): back to HomePower's counting

        day = now.strftime("%Y-%m-%d")

        def lifetime(did: str, act: Actual) -> tuple[Any, ...] | None:
            # its own counters only where HomePower's counting is shown to miss energy (an X1 that under-reports charging):
            # they count at the cells, so their round trip reads near 100 % where the house sees 80-90 % (#341)
            if self._own_for_efficiency(did, day):
                return (own[did][0][0], own[did][0][1], stored(did, act), True)
            if (did not in own and (self.health.base.get(did) or {}).get("own")
                    and mono_now - waiting.setdefault(did, mono_now) <= OWN_COUNTERS_WAIT_S):
                return None          # its week runs on its own counters, not reported yet since a restart: wait for them a while
            # (while it does report them but HomePower's counting no longer misses energy, its week moves back to that
            # counting now: waiting would never end, as the wait restarts at every reading of them)
            return (self.meter.get(f"bat:{did}_in"), self.meter.get(f"bat:{did}_out"), stored(did, act), False)
        totals = {did: lifetime(did, act) for did, act in actuals.items()}
        self.health.update(now.strftime("%G-W%V"), {did: v for did, v in totals.items() if v is not None})
        today, mono = now.strftime("%Y-%m-%d"), time.monotonic()
        log = getattr(self, "reading_log", None)
        if log is not None:
            log.add(now.isoformat(timespec="seconds"), wall, grid,
                    {did: (a.online, a.soc, a.power_w, a.pv_w, a.grid_w) for did, a in actuals.items()})
        for did, act in actuals.items():
            self.availability.update(today, did, act.online, mono, *steps.get(did, (0.0, 0.0)))
            if act.online:
                self.own_counters.update(today, did, act.own_kwh, (self.meter.get(f"bat:{did}_in"), self.meter.get(f"bat:{did}_out")),
                                         stored(did, act))
        self._account_savings(now, actuals, grid, rates, steps, g_out)

    def _own_for_efficiency(self, did: str, today: str) -> bool:
        """Is a battery's round-trip efficiency worked out from its own lifetime counters? Only while it reports them and
        HomePower's counting has been clearly short of them two whole days running (the energy check's gap): those counters
        count at the cells (an E5000 Pro's charging reads about 10 % below its AC side, its discharging about 15 % above),
        so their round trip is no AC round trip; HomePower counts the AC side the house sees (#341)."""
        return did in (self.__dict__.get("_own_last") or {}) and self.own_counters.gap(did, today) is not None

    @staticmethod
    def _exported_share(actuals: dict[str, Actual], grid: float | None) -> float:
        """How much of what the batteries give goes out to the grid (0-1)."""
        out_w = sum(max(0.0, -(a.power_w or 0.0)) for a in actuals.values() if a.online)
        return min(1.0, max(0.0, -grid) / out_w) if grid is not None and out_w > 0 else 0.0

    def _account_savings(self, now: datetime, actuals: dict[str, Actual], grid: float | None, rates: RateTable | None,
                         steps: dict[str, tuple[float, float]], g_out_kwh: float = 0.0) -> None:
        """Savings ledger (an estimate: see core/energy.py Ledger)."""
        on = {did: a for did, a in actuals.items() if a.online}
        # Charging a battery does from its own panels never passes the house meter and is free, whoever told it to charge (#1239):
        # only what it charges beyond its panels can have come from the grid.
        power = {d: (max(0.0, a.power_w or 0.0), max(0.0, (a.power_w or 0.0) - max(0.0, a.pv_w or 0.0))) for d, a in on.items()}
        # Of a battery told to charge from the grid (really told: not one only planned to be) all of that is bought. Solar-only
        # and grid + solar ones, and batteries charging by themselves, are judged from the grid reading: whatever is imported
        # beyond the forced charging is shared among them; with no reading their charging is counted as solar.
        forced = {did for did, st in self._snap.devices.items() if did in on and self._grid_charging(st) and self._told(did) is not None}
        forced_w = sum(power[d][1] for d in forced)
        free_np = sum(np_ for d, (_, np_) in power.items() if d not in forced)
        np_share = min(1.0, max(0.0, grid - forced_w) / free_np) if grid is not None and free_np > 0 else 0.0
        # (told, and 0 W or no reading just now: what went in since the last cycle was bought)
        shares = {d: (1.0 if d in forced else np_share) * np_ / p if p > 0 else float(d in forced) for d, (p, np_) in power.items()}
        # Battery energy that went out to the grid replaced no import: it earns the export price (if any) instead.
        exp_share = self._exported_share(on, grid)
        unit, price = self._unit(rates), self._price_now(rates, now)
        exp_price = self._export_price_now(rates, now) or 0.0
        cheapest = self._cheapest_price(rates, now)
        first = None if cheapest is None else to_main_units(cheapest, unit)
        caps = {a.config.device_id: a.config.caps.capacity_wh for a in self.adapters}
        day = now.strftime("%Y-%m-%d")
        saved = 0.0
        for did, act in actuals.items():
            d_in, d_out = steps.get(did, (0.0, 0.0))
            stored = act.soc / 100 * caps.get(did, 0) / 1000 if act.online and act.soc is not None and did in caps else None
            share = shares.get(did, 0.0)
            if price is not None:
                self._paid_per_kwh[did] = share * price      # (the battery losses' price, core/advice.py)
            saved += self.ledger.add(day, did, d_in, share, d_out, exp_share, price, exp_price, stored, first,
                                     caps.get(did, 0) / 1000, exp_price if self.settings.solar_at_export else 0.0) or 0.0
        self.ledger.forget(set(caps))
        # lifetime money counters (kept with the energy counters) for the 'total' sensors that Home Assistant keeps statistics of
        totals = self.meter.totals
        if saved == saved and abs(saved) < 1e6:
            totals[MONEY_SAVED] = totals.get(MONEY_SAVED, 0.0) + saved
        if g_out_kwh > 0 and exp_price:
            totals[MONEY_EXPORT] = totals.get(MONEY_EXPORT, 0.0) + g_out_kwh * exp_price

    def _record_plan(self, now: datetime, actuals: dict[str, Actual]) -> None:
        """Remember what each battery was told to do, and what it did, for the plan-versus-actual chart."""
        # batteries Held by raising their backup reserve (no power setting: EcoFlow over the cloud) still charge from their panels
        reserve_held = {a.config.device_id for a in self.adapters if not a.config.caps.power_control}
        caps = {a.config.device_id: a.config.caps for a in self.adapters}
        for did, act in actuals.items():
            want, planned = self._told(did), None        # (not scored against a plan it never got)
            if want is not None and want.mode is not Mode.AUTO:
                pw = want.power_w
                if pw is None and did in caps and want.mode is not Mode.HOLD:      # no power named: as fast as the battery can (#712)
                    pw = (caps[did].max_discharge_w if want.mode is Mode.DISCHARGE
                          else self.rate_learner.rates.get(did) or caps[did].max_charge_w)
                planned = {Mode.CHARGE: 1, Mode.DISCHARGE: -1}.get(want.mode, 0) * float(pw or 0)
                if want.mode is Mode.HOLD and act.online and (act.power_w or 0) > 0 and did in reserve_held:
                    planned = act.power_w        # Held through its reserve, its own panels still charge it: that is what Hold means
            self.plan_log.add(now, did, planned, act.power_w if act.online else None)

    async def _watch_firmware(self, now: datetime, actuals: dict[str, Actual]) -> None:
        """A battery reporting a new firmware version: say so, with what is worth checking again (core/firmware.py)."""
        from .core.firmware import advice

        for a in self.adapters:
            did, act = a.config.device_id, actuals.get(a.config.device_id)
            if act is None or not act.online:
                continue
            change = self.firmware.observe(did, act.firmware, now.strftime("%Y-%m-%d"))
            if change:
                msg = f"{a.config.name} has new firmware: {change[0]} → {change[1]}. {advice(str(a.config.extra.get('driver') or ''))}"
                self._log(did, msg)
                await self._notify(f"firmware:{did}", msg, True)

    def _wear_weights(self, actuals: dict[str, Actual]) -> dict[str, float]:
        """How a shared discharge leans between the batteries (core/wear.py): full cycles from the battery's own lifetime
        counter where it reports one, else HomePower's, and the latest measured round-trip efficiency."""
        from .core.wear import full_cycles, wear_weights

        cycles: dict[str, float | None] = {}
        eff: dict[str, float | None] = {}
        try:
            # one source for all, so they compare: the batteries' own lifetime counters only when every battery has one (a
            # battery's years of its own counting against weeks of HomePower's would look far more worn)
            own = all((x := actuals.get(a.config.device_id)) is not None and x.own_kwh for a in self.adapters)
            for a in self.adapters:
                did, act = a.config.device_id, actuals.get(a.config.device_id)
                out = cast(Any, act).own_kwh[1] if own else self.meter.get(f"bat:{did}_out")
                cycles[did] = full_cycles(out, a.config.caps.capacity_wh)
                eff[did] = self.health.overall(did, RECENT_WEEKS)     # its last few judged weeks: one alone can be off
            from .core.advice import efficient_first_weights
            if self.settings.power_eff_first and len(self.adapters) > 1:
                # Settings: lean towards the battery most efficient at the power each would give now (#287): the house's use
                # shared evenly is the power looked up; until two batteries have a figure there, the usual sharing
                house = self._house_now(actuals)
                if house is not None and house > 0:
                    at = {a.config.device_id: self.power_eff.discharge_at(a.config.device_id, house / len(self.adapters)) for a in self.adapters}
                    if sum(v is not None for v in at.values()) >= 2:
                        return efficient_first_weights(at)
            if self.settings.efficient_first:        # Settings: the most efficient battery first (#256)
                return efficient_first_weights(eff)
            return wear_weights(cycles, eff)
        except Exception:  # noqa: BLE001 - only a nudge to the sharing: never in the way of a decision
            _LOGGER.debug("wear weights failed", exc_info=True)
            return {}

    def _shadow_compute(self, world: Any) -> dict[str, Desired]:
        """What HomePower would tell each monitor-only battery if it could control every battery (the guards included,
        which the normal run leaves out for them). Only worked out while some battery is monitor-only."""
        from dataclasses import replace

        from .core.engine import compute

        watched = {d.config.device_id for d in world.devices if not d.controllable}
        if not watched:
            return {}
        try:
            res = compute(replace(world, devices=[replace(d, controllable=True) for d in world.devices]))
        except Exception:  # noqa: BLE001 - only an estimate: never in the way of control
            _LOGGER.debug("shadow decision failed", exc_info=True)
            return {}
        return {did: w for did, w in res.wants.items() if did in watched}

    def _record_shadow(self, now: datetime, wall: float, actuals: dict[str, Actual], rates: Any, grid: float | None) -> None:
        """Feed the would-be log (core/shadow.py) for each monitor-only battery."""
        price, exp = self._price_now(rates, now), self._export_price_now(rates, now)      # (both in main units)
        day = now.strftime("%Y-%m-%d")
        for a in self.adapters:
            did, caps = a.config.device_id, a.config.caps
            if a.config.extra.get("control_enabled", True) or len(caps.supported_modes) < 2:
                continue
            act, want = actuals.get(did), self.shadow_wants.get(did)
            if act is None or not act.online:
                continue
            w: float | None = None
            if want is not None and want.mode is not Mode.AUTO:
                most = (self.rate_learner.rates.get(did) or caps.max_charge_w) if want.mode is Mode.CHARGE else caps.max_discharge_w
                rate = most if want.power_w is None else want.power_w        # (0 W asked for is 0 W, #1135)
                full = want.mode is Mode.CHARGE and want.target_soc is not None and act.soc is not None and act.soc >= want.target_soc
                w = 0.0 if want.mode is Mode.HOLD or full else float(rate) * (1 if want.mode is Mode.CHARGE else -1)
                if want.mode is Mode.HOLD and not caps.power_control:
                    w = max(0.0, act.power_w or 0.0)      # Hold through the reserve: its own panels still charge it
            self.shadow.add(day, did, wall, w, act.power_w, act.soc, caps.capacity_wh, self._floor_pct(a), price, exp, grid,
                            own_charge_limit(act) or 100.0)

    def _watch_traces(self, wall: float, now: datetime, actuals: dict[str, Actual]) -> None:
        for did, act in actuals.items():
            if act.online:
                rec = self.traces.observe(did, wall, act.soc, act.power_w, act.mode.value if act.mode else None)
                if rec:
                    self._log(did, f"command result: {rec['mode']} {'worked' if rec['ok'] else 'had no effect (' + rec['inconclusive'] + ': not counted)' if rec.get('inconclusive') else 'had no effect'} "
                                   f"(peak {rec['peak_w']} W, {'reacted after ' + str(rec['reaction_s']) + ' s' if rec['ok'] else 'no reaction in 10 min'})")

    def _watch_pv(self, now: datetime, mono: float, actuals: dict[str, Actual]) -> None:
        """X1: feed each solar string's reading to the string health check (core/pv_health.py)."""
        day = now.strftime("%Y-%m-%d")
        for did, act in actuals.items():
            if act.online and act.pv_strings:
                self.pv_health.observe(did, day, act.pv_strings, mono)

    def _forget_plan(self, did: str) -> None:
        self.shadow.forget(did)
        self.trials.pop(did, None)
        self.firmware.forget(did)
        self.plan_log.forget(did)

    def _learn_rates(self, adapters: list[DeviceAdapter]) -> None:
        changed = False
        for a in adapters:
            st = self._snap.devices.get(a.config.device_id)
            if st is None or st.actual is None or a.config.caps.power_control:
                continue
            changed |= self.rate_learner.observe(a.config.device_id, self._grid_charging(st) and self._told(a.config.device_id) is not None,
                                                 st.actual.power_w, st.actual.soc)      # (told, not only planned: #1238)
        if changed:
            self.manager.charge_rates = dict(self.rate_learner.rates)
