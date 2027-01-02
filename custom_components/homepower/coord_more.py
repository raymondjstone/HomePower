"""More optional extras (#410-#420), each behind its own setting in Settings: the bill check (#410), live Octopus prices for
the tariff comparison (#411), the evening preview (#412), heating and hot water as storage (#413), the good-time sensors
(#414), dirty or shaded panels (#415), a charge level that jumps or sticks (#416) and the year in review (#419). (Alarm help,
#417, is in coord_alerts / coord_reports; who gets which messages, #418, in coord_alerts._phone_send; the setup copy, #420,
in manager_backup.)

As with the other extras (coord_extras.py), the figures are recorded whatever the settings and only shown, sent or acted
on with the setting on. Part of HomePowerCoordinator (coordinator.py): the methods run on the coordinator itself."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

import asyncio
from dataclasses import asdict
import time as _time
from datetime import datetime, time, timedelta

from homeassistant.util import dt as dt_util

from .core import heatstore, octopus_live
from .core.tariff_guess import KNOWN
from .core.clock import change_text, change_tomorrow, message_due
from .core.billcheck import BillLog, drift, drift_text, kwh_from, money_from
from .core.evening import plan_cost, preview_text, refill_cost
from .core.gauge import GaugeWatch, message as gauge_message
from .core.goodtime import green_now, next_cheap, surplus
from .core.models import Actual
from .core.rates import RateTable, small_unit, to_main_units
from .core.routes import MORNING_H
from .core.soiling import check as soiling_check, message as soiling_message
from .core.yearly import MonthArchive
from .coord_base import _LOGGER, _real

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .adapters.base import DeviceAdapter
    from .core.energy import Ledger
    from .core.insights import DailyStats
    from .core.settings import AppSettings
    from .manager import HomePowerManager

HEAT_EVERY_S = 60.0            # heating targets looked at at most once a minute
HEAT_TIMEOUT_S = 10.0
HEAT_SETTLE_S = 900.0          # how long a heater (a cloud thermostat is asked every few minutes) may still show its old target
BILL_FROM_START_MIN = 15       # HomePower's day counts as whole when its first step came within this many minutes of midnight
GOOD_CACHE_S = 5.0             # the good-time figures, shared by the entities that update together
PREVIEW_WINDOW_S = 1800        # the evening preview goes out within half an hour of its time (not later in the night)


class MoreMixin:
    if TYPE_CHECKING:    # used here but defined on the class this is mixed into: declared for the type checker only
        hass: HomeAssistant
        manager: HomePowerManager
        settings: AppSettings
        adapters: list[DeviceAdapter]
        ledger: Ledger
        daily: DailyStats
        solar_log: Any
        last_grid: float | None
        grid_age_s: float | None
        _cheap_now: bool | None
        _paid_now: bool
        _grid_down: Any
        paused: Any
        _event_state: dict[str, Any]
        _price_now: Any
        _is_cheap: Any
        _unit: Any
        _carbon_lookup: Any
        _solar_total: Any
        _house_now: Any
        _whole_draw: Any
        _combined: Any
        shown_actuals: Any
        _forecast_by_day: Any
        _fetch_json: Any
        _watched_only: Any
        _rates: Any
        _log: Any
        _notify: Any
        plan_calendar: Any
        preview_view: Any
        profile: Any
        goals: Any
        solar_view: Any
        _floor_pct: Any
        _given: Any
        carbon_month_kg: Any
        _init_curtail: Any
        curtail_dump: Any
        curtail_sent_dump: Any
        curtail_maybe_dump: Any
        _init_prices: Any
        prices_dump: Any

    def _init_more(self, d: dict[str, Any]) -> None:
        self.bill = BillLog(d.get("bill"))
        self.gauge = GaugeWatch(d.get("gauge"))
        self.month_archive = MonthArchive(d.get("months"))
        heat_raw = d.get("heat")
        heat: dict[Any, Any] = heat_raw if isinstance(heat_raw, dict) else {}
        self.heat_held: dict[str, heatstore.Held] = {k: h for k, v in heat.items() if isinstance(k, str) and (h := heatstore.held_from(v))}
        self._heat_skip: dict[str, str] = {}
        self._heat_at = -1e18
        # the target before the last one sent, when (None: before a restart), what was held if it was a put-back (#832)
        # a target whose command failed: it may show all the same, and is HomePower's then (#1149)
        maybe = d.get("heat_maybe")
        self._heat_maybe: dict[str, tuple[heatstore.Held, float | None]] = {
            k: (h, None) for k, v in (maybe.items() if isinstance(maybe, dict) else ()) if isinstance(k, str) and (h := heatstore.held_from(v))}
        sent_raw = d.get("heat_sent")
        self._heat_sent: dict[str, tuple[float, float | None, heatstore.Held | None]] = {
            k: x for k, v in (sent_raw.items() if isinstance(sent_raw, dict) else ()) if isinstance(k, str) and (x := heatstore.sent_from(v))}
        self.octopus_live: dict[str, Any] = octopus_live.clean(d.get("octopus"))
        self._octo_busy = False
        self._octo_checked = -1e18
        self._bill_day: str | None = None
        self._gauge_new: list[dict[str, Any]] = []
        self._archive_day: str | None = None
        self._good_cache: tuple[float, dict[str, Any]] | None = None
        self._init_prices(d)                        # the prices known before a restart (#815, coord_prices)
        self._init_curtail(d)                       # limiting plug-in solar output (#498, coord_meters)

    def more_dump(self) -> dict[str, Any]:
        return {"bill": self.bill.dump(), "gauge": self.gauge.dump(), "months": self.month_archive.dump(),
                "heat": {k: asdict(h) for k, h in self.heat_held.items()},
                "heat_maybe": {k: asdict(h) for k, (h, _at) in self._heat_maybe.items()},
                "heat_sent": {k: {"before": b, "held": asdict(h) if h else None} for k, (b, _at, h) in self._heat_sent.items()},
                "octopus": self.octopus_live, "curtail": self.curtail_dump(), "curtail_sent": self.curtail_sent_dump(),
                "curtail_maybe": self.curtail_maybe_dump(), "prices": self.prices_dump()}

    def _forget_more(self, did: str) -> None:
        self.gauge.forget(did)
        if self._event_state.pop(f"gauge_day:{did}", None) is not None:     # a battery removed: its message goes with it
            self.hass.async_create_task(self._notify(f"gauge:{did}", "", False))

    # ------------------------------------------------------------------ each cycle: recording

    def _watch_more(self, now: datetime, wall: float, actuals: dict[str, Actual], price: float | None, grid_kwh: float) -> None:
        """Record what these extras need: HomePower's import and the supplier's readings (#410), each battery's charge level
        (#416) and, once a day, the month's figures for the year in review (#419)."""
        day = now.strftime("%Y-%m-%d")
        from_start = self._bill_day != day and now.hour == 0 and now.minute < BILL_FROM_START_MIN
        if self._bill_day is None and not from_start and day in self.bill.days:
            self.bill.days[day]["own_whole"] = 0.0     # started again part-way through the day: the hours it was not running are missing
        if self._bill_day != day:
            self._bill_day = day
        self.bill.add_own(day, grid_kwh, price, from_start)
        s = self.settings
        for key, ent in (("kwh", s.bill_kwh_entity), ("cost", s.bill_cost_entity)):
            st = self.hass.states.get(ent) if ent else None
            if st is not None:
                unit = st.attributes.get("unit_of_measurement")
                self.bill.add_supplier(day, key, kwh_from(st.state, unit) if key == "kwh" else money_from(st.state, unit), now.hour,
                                       small_unit(s.currency))
        caps = {a.config.device_id: a.config.caps.capacity_wh for a in self.adapters}
        at = now.strftime("%H:%M")
        for did, a in actuals.items():
            e = self.gauge.observe(did, day, at, wall, a.soc if a.online else None, a.power_w, caps.get(did, 0.0))
            if e is not None:
                self._gauge_new.append(e)
                self._log(did, f"charge reading {'jumped' if e['kind'] == 'jump' else 'stuck'}: {e['from']:g}% -> {e['to']:g}%")
        if self._archive_day != day:
            self._archive_day = day
            self._update_archive(now)

    def _update_archive(self, now: datetime) -> None:
        from .core.monthly import previous_month

        cap = sum(a.config.caps.capacity_wh for a in self.adapters)
        day = now.strftime("%Y-%m-%d")
        self.month_archive.update([previous_month(day), day[:7]], self.ledger.days, self.daily.days, cap, self.carbon_month_kg)

    # ------------------------------------------------------------------ messages

    async def _more_messages(self, now: datetime) -> None:
        """Once a day each, with the setting on: the bill check (#410), dirty panels (#415), a charge reading that jumped
        (#416); the evening preview at its time (#412); the year in review on 1 January (#419)."""
        s, today = self.settings, now.strftime("%Y-%m-%d")
        names = {a.config.device_id: a.config.name for a in self.adapters}
        if now.hour >= MORNING_H and self._event_state.get("more_day") != today:    # (whole days judged: in the morning, not at midnight)
            self._event_state["more_day"] = today
            if s.bill_kwh_entity:
                d = drift(self.bill.rows(today), s.bill_standing)
                text = drift_text(d, s.bill_drift_pct, s.currency) if d else None
                if text and self._event_state.get("billcheck") != text:
                    self._event_state["billcheck"] = text
                    self._log("events", text)
                    await self._notify("billcheck", text, True)
                elif d is not None and not text and self._event_state.pop("billcheck", None) is not None:   # (too few days to judge: as it was, #444)
                    await self._notify("billcheck", "HomePower's grid import and its cost match the supplier's figures again.", False)
            elif self._event_state.pop("billcheck", None) is not None:
                await self._notify("billcheck", "", False)       # switched off: taken down
            v = self.soiling_view(now) if s.soiling_watch else None
            if v is not None and v["flagged"]:
                if not self._event_state.get("soiling"):
                    self._event_state["soiling"] = True
                    msg = soiling_message(v)
                    self._log("events", msg)
                    await self._notify("soiling", msg, True)
            elif (v is None or v["drop_pct"] is not None) and self._event_state.pop("soiling", None):   # (too few good days: as it was, #445)
                await self._notify("soiling", "The panels give their usual share of the solar forecast again." if s.soiling_watch else "", False)
        new, self._gauge_new = self._gauge_new, []
        if s.gauge_watch:
            for e in new:
                did = e["did"]
                if self._event_state.get(f"gauge_day:{did}") == today:
                    continue                  # one message a day per battery
                self._event_state[f"gauge_day:{did}"] = today
                await self._notify(f"gauge:{did}", gauge_message(names.get(did, did), e), True)
        else:
            for k in [k for k in self._event_state if k.startswith("gauge_day:")]:
                del self._event_state[k]
                await self._notify(f"gauge:{k.split(':', 1)[1]}", "", False)    # switched off: taken down (#448)
        if s.preview_time is not None:
            from .core.clock import since

            key = f"preview_{now:%Y%m%d}"
            if 0 <= since(now, s.preview_time) < PREVIEW_WINDOW_S and not self._event_state.get(key):
                for k in [k for k in self._event_state if k.startswith("preview_")]:
                    del self._event_state[k]
                self._event_state[key] = True
                text = self.preview_message(now)
                self._log("events", text)
                await self._notify("event_preview", text, True)
        await self._clock_change_message(now)
        if not s.year_report:
            self._event_state.pop("year_sent", None)
        elif message_due(self._event_state, "year_sent", str(now.year), now.timetuple().tm_yday - 1, now.hour >= MORNING_H, 14):
            self._update_archive(now)
            r = self.month_archive.year(str(now.year - 1), s.currency)
            text = r["text"] if r else f"Nothing was recorded in {now.year - 1}."
            self._log("events", text)
            await self._notify("event_year", text, True)

    async def _clock_change_message(self, now: datetime) -> None:
        """The day before the clocks change, from the daily summary's time on: the cheap rate may move (#904). Taken down the
        day after they have changed."""
        s, today = self.settings, now.strftime("%Y-%m-%d")
        told = self._event_state.get("clocks_sent")
        if told and (not s.clock_change_notify or str(told) < (now.date() - timedelta(days=1)).isoformat()):
            del self._event_state["clocks_sent"]
            await self._notify("event_clocks", "", False)
            told = None
        if not s.clock_change_notify or told or now.time() < (s.daily_summary_time or time(MORNING_H)) or (ch := change_tomorrow(now)) is None:
            return
        self._event_state["clocks_sent"] = today
        rates = self._rates()
        text = change_text(*ch, list(rates.windows) if rates is not None else [])
        self._log("events", text)
        await self._notify("event_clocks", text, True)

    def preview_message(self, now: datetime) -> str:
        """The evening preview's text (#412): the next 24 hours of the plan, of the batteries that are told it (#1241)."""
        watched = self._watched_only()
        plan = [p for p in self.preview_view(24).get("plan") or [] if p["device_id"] not in watched]
        cost = plan_cost(plan)
        tomorrow = (now.date() + timedelta(days=1)).isoformat()
        fc = self._forecast_by_day(now).get(tomorrow)
        comb = self._combined(self.shown_actuals())
        return preview_text([e for e in self.plan_calendar() if e.sent], now, now + timedelta(hours=24), soc=comb.get("soc"), solar_kwh=fc, cost=cost,
                            currency=self.settings.currency,
                            not_reading=max(0, int(comb.get("total") or 0) - int(comb.get("online") or 0)),
                            before=self._refill_cost(now, plan), told=any(a.config.device_id not in watched for a in self.adapters),
                            idle="HomePower is paused" if self.paused else "This is a test run" if self.settings.dry_run else "")

    def _refill_cost(self, now: datetime, plan: list[dict[str, Any]]) -> float | None:
        """What the house takes from the batteries before the planned charging begins, bought back with it (core/evening.py)."""
        acts, goals = self.shown_actuals(), [g for g in self.goals if g.enabled and g.source != "solar"]
        rows: list[tuple[float, float, float]] = []
        cap = 0.0
        for a in self.adapters:
            did, c, act = a.config.device_id, a.config.caps, acts.get(a.config.device_id)
            low = self._floor_pct(a)
            if act is None or not act.online or act.soc is None:
                continue
            cap += c.capacity_wh
            to = [g.target_soc for g in goals if g.covers(did) and did not in self._watched_only()]
            if to:
                rows.append((max(0, act.soc - low) / 100 * c.capacity_wh, max(0, act.soc - max(to)) / 100 * c.capacity_wh, float(c.capacity_wh)))
        sun = 1000 * float((self.solar_view(now) or {}).get("remaining_kwh") or 0.0)          # (still to come today: used first)

        def use(hours: float) -> float | None:
            wh = self.profile.expected_wh(now, hours, guess=True)
            return None if wh is None else max(0.0, wh - sun)
        return refill_cost(plan, now, use, rows, sum(r[2] for r in rows) / cap if cap else 0.0, self._given())

    # ------------------------------------------------------------------ heating and hot water as storage (#413)

    async def _heat_storage(self, now: datetime, wall: float, rates: RateTable | None) -> None:
        """Each chosen water heater or thermostat: its target raised in the cheap half-hours (or while paid to import),
        lowered in the dearest ones, and put back otherwise."""
        s = self.settings
        if not s.heat_entities and not self.heat_held and not self._heat_sent and not self._heat_maybe:
            return
        if wall - self._heat_at < HEAT_EVERY_S:
            return
        self._heat_at = wall
        price = self._price_now(rates, now)
        unit = self._unit(rates)
        ahead = [to_main_units(x.price, unit) for x in rates.slots_between(now, now + timedelta(hours=24))] if rates is not None else []
        # paused (or safe mode) or a test run: nothing new is set, and what HomePower raised or lowered is put back
        # (nor while the grid is down: a heater then runs off the battery, #1446)
        hold_off = bool(self.paused or s.dry_run or self._grid_down())
        dear = rates is not None and rates.dear is not None and rates.in_dear_window(now.astimezone(dt_util.DEFAULT_TIME_ZONE).time())
        ph = None if hold_off else heatstore.phase(price, ahead, self._cheap_now, self._paid_now, dear)
        jobs: list[tuple[str, float, str, heatstore.Held | None]] = []
        prior: dict[str, float] = {}
        for ent in list(dict.fromkeys([*s.heat_entities, *self.heat_held, *self._heat_sent, *self._heat_maybe])):
            mine = ent in s.heat_entities
            st = self.hass.states.get(ent)
            if st is None:
                self._heat_sent.pop(ent, None)
                self._heat_maybe.pop(ent, None)
                continue
            if st.state == "off":        # switched off by the user: not switched on by a new target. What HomePower changed is still
                continue                 # its own to put back once it is on: forgotten, the raised target became the user's (#831)
            try:
                cur = _real(st.attributes.get("temperature"))
            except (TypeError, ValueError):
                cur = None
            inc = _num(st.attributes.get("target_temp_step"))
            if self._heat_settling(ent, cur, inc, wall):
                continue
            lo, hi = _num(st.attributes.get("min_temp")), _num(st.attributes.get("max_temp"))
            # a thermostat only while it heats: raised in a cool (or auto) mode it would cool less while cheap, and lowered
            # more in the dearest hours (#433); a target HomePower changed is put back
            heating = not ent.startswith("climate.") or st.state == "heat"
            self._heat_arrived(ent, cur, inc, wall)
            before = self.heat_held.get(ent)
            want, held, skip = heatstore.step(cur, before, ph if mine and heating else None, self._heat_skip.get(ent),
                                              s.heat_boost_c, s.heat_cut_c, lo, hi, inc)
            if skip is None:
                self._heat_skip.pop(ent, None)
            else:
                self._heat_skip[ent] = skip
            if held is None:
                self.heat_held.pop(ent, None)
            else:
                self.heat_held[ent] = held
            if want is not None:
                prior[ent] = cast("float", cur)            # (a target that does not read gives nothing to set)
                jobs.append((ent, want, {heatstore.BOOST: "raised (cheap)", heatstore.CUT: "lowered (dearest hours)"}.get(held.phase if held else "", "put back"), before))
        # sent together: a heater slow to answer holds the cycle (and the batteries' control) up once, not once per heater
        done = await asyncio.gather(*(self._set_heat(ent, want) for ent, want, _, _ in jobs))
        for (ent, want, what, before), ok in zip(jobs, done):
            if not ok and ent in self.heat_held:
                self._heat_maybe[ent] = (self.heat_held[ent], wall)
            if ok:
                self._heat_maybe.pop(ent, None)          # (a newer one)
                self._heat_sent[ent] = (prior[ent], wall, before if ent not in self.heat_held else None)
                self._log("heat", f"{ent} target {what}: {want:g}")
            elif before is None:          # not set: tried again next time, rather than taken for the user's own change
                self.heat_held.pop(ent, None)
            else:                         # a target that could not be put back stays HomePower's, to be put back next time
                self.heat_held[ent] = before

    def _heat_arrived(self, ent: str, cur: float | None, inc: float | None, wall: float) -> None:
        """A target whose command failed or timed out, and that shows after all: HomePower's own, not the user's (#1149)."""
        if ent not in self._heat_maybe or cur is None:
            return
        h, at = self._heat_maybe[ent]
        if at is None:
            self._heat_maybe[ent] = (h, at := wall)
        if arrived := abs(cur - h.base) > heatstore.EPS and heatstore.is_ours(cur, h, inc):
            self.heat_held[ent] = h
        if arrived or wall - at >= HEAT_SETTLE_S:
            del self._heat_maybe[ent]

    def _heat_settling(self, ent: str, cur: float | None, inc: float | None, wall: float) -> bool:
        """The heater still shows the target it had before the last one sent: its integration reads it only every few minutes.
        Not taken for the user's own change meanwhile (#832). One put back that never shows it is put back again."""
        sent = self._heat_sent.get(ent)
        if sent is None or cur is None:
            return False
        before, at, put_back = sent
        if at is None:
            at = wall
            self._heat_sent[ent] = (before, at, put_back)
        # (put back before the target HomePower had set showed at all: that one shows first, late, and is not the user's, #1321)
        late = put_back is not None and abs(cur - put_back.base) > heatstore.EPS and heatstore.is_ours(cur, put_back, inc)
        if late or abs(cur - before) <= heatstore.EPS:
            if wall - at < HEAT_SETTLE_S:
                return True
            if put_back is not None:
                self.heat_held[ent] = put_back
        del self._heat_sent[ent]
        return False

    async def _set_heat(self, ent: str, temp: float) -> bool:
        try:
            await asyncio.wait_for(self.hass.services.async_call(ent.split(".", 1)[0], "set_temperature",
                                                                 {"entity_id": ent, "temperature": temp}, blocking=True), HEAT_TIMEOUT_S)
            return True
        except Exception:  # noqa: BLE001 - a heater that refuses must never affect battery control
            _LOGGER.debug("could not set %s to %s", ent, temp, exc_info=True)
            return False

    async def _release_heat(self) -> None:
        """Stopping: every target HomePower raised or lowered is put back to the user's own."""
        back: list[tuple[str, float, float]] = []
        for ent, h in list(self.heat_held.items()):
            st = self.hass.states.get(ent)
            if st is not None and st.state in ("unavailable", "unknown", "off"):
                continue                 # not answering now, or off: still held, and saved, so the next start puts it back (#827)
            try:
                cur = _real(st.attributes.get("temperature")) if st is not None else None
            except (TypeError, ValueError):
                cur = None
            inc = _num(st.attributes.get("target_temp_step")) if st is not None else None
            sent = self._heat_sent.get(ent)
            late = cur is not None and sent is not None and abs(cur - sent[0]) <= heatstore.EPS      # (the new target not shown yet, #832)
            if cur is not None and (late or heatstore.is_ours(cur, h, inc) and abs(cur - h.base) > heatstore.EPS):
                back.append((ent, h.base, cur))
            else:
                self.heat_held.pop(ent, None)
        done = await asyncio.gather(*(self._set_heat(ent, base) for ent, base, _cur in back))    # (together: stopping is not held up per heater)
        for (ent, base, was), ok in zip(back, done):
            if ok:
                self._heat_sent[ent] = (was, None, self.heat_held.pop(ent))      # (a start before it shows waits for it)
                self._log("heat", f"{ent} target put back: {base:g} (HomePower stopping)")
            # (not put back: still held, and saved, so the next start puts it back, #443)

    # ------------------------------------------------------------------ live Octopus prices (#411)

    async def _refresh_octopus(self) -> None:
        """With a region set: today's prices of the common Octopus tariffs, a few times a day (no account, no key)."""
        region = self.settings.octopus_region
        if not region or self._octo_busy:
            return
        now = dt_util.now()
        live = self.octopus_live
        fresh = live.get("region") == region and live.get("day") == now.date().isoformat()
        if fresh and _time.monotonic() - self._octo_checked < octopus_live.REFRESH_S:
            return
        if _time.monotonic() - self._octo_checked < 600:      # (a failed fetch is tried again after ten minutes, not every cycle)
            return
        self._octo_busy, self._octo_checked = True, _time.monotonic()
        try:
            products = octopus_live.pick_products(await self._fetch_json(octopus_live.products_url()), now)
            start, end = octopus_live.day_span(now)
            tariffs: dict[str, Any] = {}
            for name, code in products.items():
                try:
                    rates = octopus_live.day_rates(await self._fetch_json(octopus_live.rates_url(code, region, "standard-unit-rates", start, end)),
                                                   start, end, dt_util.DEFAULT_TIME_ZONE)
                    if rates is None and (hours := next((k.windows for k in KNOWN if k.name == name), None)):
                        day = await self._fetch_json(octopus_live.rates_url(code, region, "day-unit-rates", start, end))
                        night = await self._fetch_json(octopus_live.rates_url(code, region, "night-unit-rates", start, end))
                        rates = octopus_live.two_rates(day, night, start, end, hours)
                    if rates is None:
                        continue
                    rates["standing"] = octopus_live.standing(await self._fetch_json(octopus_live.rates_url(code, region, "standing-charges", start, end)))
                    rates["product"] = code
                    rates["windows"] = [list(w) for w in rates["windows"]]
                    tariffs[name] = rates
                except Exception as err:  # noqa: BLE001 - one tariff that cannot be read: the others still come
                    _LOGGER.debug("Octopus prices for %s unavailable: %s", code, err)
            if tariffs:
                self.octopus_live = {"region": region, "day": now.date().isoformat(), "at": now.isoformat(timespec="minutes"), "tariffs": tariffs}
        except Exception as err:  # noqa: BLE001 - an extra: the typical prices are used meanwhile
            _LOGGER.debug("Octopus products unavailable: %s", err)
        finally:
            self._octo_busy = False

    def octopus_lines(self) -> dict[str, dict[str, Any]] | None:
        """The live prices for the comparison lines, for the region set now (None: none, the typical prices are used)."""
        live = self.octopus_live
        if not self.settings.octopus_region or live.get("region") != self.settings.octopus_region:
            return None
        return {k: {**v, "windows": [tuple(w) for w in v.get("windows") or [] if isinstance(w, (list, tuple)) and len(w) == 2]}
                for k, v in (live.get("tariffs") or {}).items() if isinstance(v, dict)}       # (a damaged saved entry: left out)

    # ------------------------------------------------------------------ the good-time sensors (#414)

    def good_time(self, now: datetime | None = None) -> dict[str, Any]:
        """{"cheap", "green", "surplus": bool or None, "next_cheap": datetime or None}. Asked for by four entities at each
        update: worked out once for them all (a few seconds)."""
        if now is None:
            mono = _time.monotonic()
            if self._good_cache is not None and mono - self._good_cache[0] < GOOD_CACHE_S:
                return self._good_cache[1]
            out = self._good_time(dt_util.now())
            self._good_cache = (_time.monotonic(), out)    # (from when it is ready: a slow look-up is still shared, #434)
            return out
        return self._good_time(now)

    def _good_time(self, now: datetime) -> dict[str, Any]:
        rates = self._rates()
        out: dict[str, Any] = {"cheap": None, "green": None, "surplus": None, "next_cheap": None}
        if rates is not None:
            def cheap_at(t: datetime) -> bool | None:
                return cast("bool | None", self._is_cheap(rates, t, self._price_now(rates, t)))
            out["cheap"] = cheap_at(now)
            out["next_cheap"] = next_cheap(now, cheap_at)
        look = self._carbon_lookup()
        if look is not None:
            out["green"] = green_now(look, now)
        acts = self.shown_actuals()
        age = self.grid_age_s
        grid = self.last_grid if age is None or age <= 120 else None
        used = self._whole_draw(acts, self.last_grid, self._house_now(acts))      # (the backup sockets' use too, #1302)
        out["surplus"] = surplus(grid, self._solar_total(acts), used,
                                 sum(max(0.0, -(a.power_w or 0.0)) for a in acts.values() if a.online))   # (their export is not solar's, #610)
        return out

    # ------------------------------------------------------------------ the Insights view

    def soiling_view(self, now: datetime) -> dict[str, Any]:
        rows = {d: (self.solar_log.forecast_total(d), (v or {}).get("pv")) for d, v in self.daily.days.items()} if self.manager.pv_seen else {}
        return soiling_check(rows, now.strftime("%Y-%m-%d"))

    def more_view(self, now: datetime) -> dict[str, Any]:
        s, out = self.settings, cast("dict[str, Any]", {})
        today = now.strftime("%Y-%m-%d")
        names = {a.config.device_id: a.config.name for a in self.adapters}
        if s.bill_kwh_entity:
            rows = self.bill.rows(today)
            out["bill"] = {"rows": rows[-14:], "drift": drift(rows, s.bill_standing), "limit_pct": s.bill_drift_pct,
                           "entity": s.bill_kwh_entity, "cost_entity": s.bill_cost_entity, "standing": s.bill_standing}
        if s.soiling_watch:
            out["soiling"] = self.soiling_view(now)
        if s.gauge_watch:
            out["gauge"] = [{**e, "name": names.get(e["did"], e["did"])} for e in self.gauge.events[-10:] if e["did"] in names]
        if s.year_report:
            self._update_archive(now)          # today counted too, as in the monthly reports beside it
            out["year"] = {y: r for y in (str(now.year), str(now.year - 1)) if (r := self.month_archive.year(y, s.currency))}
        if s.heat_entities:
            out["heat"] = {"entities": list(s.heat_entities), "held": {k: {"base": h.base, "set_to": h.set_to, "phase": h.phase} for k, h in self.heat_held.items()},
                           "boost": s.heat_boost_c, "cut": s.heat_cut_c}
        if s.octopus_region:
            live = self.octopus_live if self.octopus_live.get("region") == s.octopus_region else {}
            out["octopus"] = {"region": s.octopus_region, "region_name": octopus_live.REGION_NAMES.get(s.octopus_region, ""),
                              "at": live.get("at"), "tariffs": sorted((live.get("tariffs") or {}))}
        return out


def _num(v: Any) -> float | None:
    try:
        return _real(v)
    except (TypeError, ValueError):
        return None
