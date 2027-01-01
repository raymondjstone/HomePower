"""More optional extras (core/extras.py), each behind its own setting in Settings: batteries charging from each other
(#359), the full-charge reminder (#360), a rising drain while idle (#361), payback (#362), CO2 avoided (#364), quiet
hours for phone messages (#365), the grid voltage watch (#366) and a diverter's power following the spare solar (#367).

As with the advice (coord_advice.py), the figures are recorded whatever the settings and only shown, sent or acted on with
the setting on.

Part of HomePowerCoordinator (coordinator.py), kept in its own file so each file has one concern: the methods run on
the coordinator itself and use its state."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

import math
from datetime import datetime, time, timedelta

from homeassistant.util import dt as dt_util

from .core.alerts import Often
from .core.calibrate import CHARGE, EMPTY, EMPTY_MAX_S, GOAL_ID, Calibration
from .core.extras import FULL_PCT, CarbonLog, CrossLog, FullCharge, VoltageLog, cross_w, divert_power, divert_scale, idle_risen, in_quiet, payback, yearly
from .core.engine import REFILL_PCT, own_charge_limit
from .core.goals import Goal, next_deadline
from .core.models import Actual, Mode
from .core.rates import RateTable
from .core.routes import MORNING_H, URGENT_KINDS, for_the_morning
from .coord_base import _LOGGER, MONEY_SAVED, _real

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .adapters.base import DeviceAdapter
    from .core.energy import EnergyMeter, Ledger
    from .core.grid_lag import GridLag
    from .core.settings import AppSettings
    from .manager import HomePowerManager

# phone messages sent at once even in quiet hours (#365) are core/routes.py's URGENT_KINDS, Settings > Alerts' "urgent" group (#418)
# ... and ones only of use within the next half-hour, dropped rather than held: "cheap rate starts at 23:30" is no use at 07:00
TIMELY_KEYS = ("event_cheap", "event_preview")     # (the evening preview, #412: held till morning it is about the past)
# After a restart every standing alert is raised afresh. One whose message reached the phone before is not sent again (#400);
# one not raised again within this long cleared meanwhile, and is sent the next time it comes (the slowest alert, the tariff
# check, waits 6 hours before it is raised).
RESTORED_GRACE = timedelta(hours=7)
DIVERT_SETTLE_S = 35.0         # how long after a change of the diverter's power the grid reading must be from to steer it again
GRID_FRESH_S = 120.0            # the grid reading used for batteries charging from each other: no older than this
FLOWS_W = 40.0                  # this much going in (or out) is a battery that is not stuck
FULL_BY = time(7)               # when a full charge with a goal of its own is due, without cheap hours to go by (#1250)
PAYBACK_RATE_DAYS = 30          # payback's projected date: at the savings rate of the last this many days, until a whole year is recorded


class ExtrasMixin:
    if TYPE_CHECKING:    # used here but defined on the class this is mixed into: declared for the type checker only
        hass: HomeAssistant
        _grid_lag: GridLag
        _grid_taken: Any
        manager: HomePowerManager
        settings: AppSettings
        goals: Any
        schedules: Any
        away: Any
        _away_long: Any
        month_archive: Any
        link: Any
        _effective_config: Any
        _grid_last: Any
        _rates: Any
        _sends: Any
        _told: Any
        adapters: list[DeviceAdapter]
        meter: EnergyMeter
        ledger: Ledger
        losses: Any
        last_grid: float | None
        grid_age_s: float | None
        _event_state: dict[str, Any]
        _step: Any
        _price_now: Any
        _avg_price: Any
        _carbon_lookup: Any
        _solar_total: Any
        _log: Any
        _notify: Any
        _init_more: Any
        more_dump: Any
        _forget_more: Any
        _watch_more: Any
        _more_messages: Any
        more_view: Any
        _phone_send: Any
        _wx_red: set[str]

    def _init_extras(self, d: dict[str, Any]) -> None:
        self.cross = CrossLog(d.get("cross"))
        self.full_charge = FullCharge(d.get("full"))
        self.calibration = Calibration(d.get("calibrate"))
        self.carbon_log = CarbonLog(d.get("carbon"))
        self.voltage_log = VoltageLog(d.get("voltage"))
        # phone messages held in quiet hours: key -> (message, raised); and the keys whose raised message went to the phone
        # (so their "Resolved" is due). Both kept over a restart: one overnight (an update) must not lose what was held.
        q_raw = d.get("quiet")
        q: dict[str, Any] = q_raw if isinstance(q_raw, dict) else {}
        held_raw, sent_raw = q.get("held"), q.get("sent")
        held: dict[Any, Any] = held_raw if isinstance(held_raw, dict) else {}
        sent: list[Any] = sent_raw if isinstance(sent_raw, list) else []
        self._often = Often()
        self._quiet_held: dict[str, tuple[str, bool]] = {str(k): (str(v[0]), bool(v[1])) for k, v in held.items()
                                                         if isinstance(v, (list, tuple)) and len(v) == 2}
        self._quiet_sent: set[str] = {k for k in sent if isinstance(k, str)}
        self._restored_sent: set[str] = set(self._quiet_sent)         # on the phone from before the restart (#400)
        self._restored_until: datetime | None = None
        self._extras_wall: float | None = None
        self._idle_checked: dict[str, str] = {}               # battery -> the day its idle drain was last looked at (#361)
        self._divert_set_at = -1e18
        self._divert_raised = False               # was its last change upwards?
        self._init_more(d)                                   # the extras of coord_more.py (#410-#420)

    def extras_dump(self) -> dict[str, Any]:
        return {"cross": self.cross.dump(), "full": self.full_charge.dump(), "calibrate": self.calibration.dump(), "carbon": self.carbon_log.dump(), "voltage": self.voltage_log.dump(),
                "quiet": {"held": {k: list(v) for k, v in self._quiet_held.items()}, "sent": sorted(self._quiet_sent)}, **self.more_dump()}

    def _forget_extras(self, did: str) -> None:
        self.full_charge.forget(did)
        self.calibration.forget(did)
        self._forget_more(did)
        self._idle_checked.pop(did, None)
        if self._event_state.pop(f"idle_day:{did}", None) is not None:
            self.hass.async_create_task(self._notify(f"idledrain:{did}", "", False))
        self._quiet_sent = {k for k in self._quiet_sent if k.split(":")[1:2] != [did]}     # (no "Resolved" will come for its alerts)
        self._restored_sent &= self._quiet_sent
        for k in [k for k in self._quiet_held if k.split(":")[1:2] == [did]]:              # nor a held message about it in the morning
            del self._quiet_held[k]
        if self._event_state.pop(f"full_day:{did}", None) is not None:      # a battery removed: its reminder goes with it
            self.hass.async_create_task(self._notify(f"fullcharge:{did}", "", False))

    # ------------------------------------------------------------------ each cycle

    def _live_grid(self) -> float | None:
        age = getattr(self, "grid_age_s", None)
        return getattr(self, "last_grid", None) if age is None or age <= GRID_FRESH_S else None

    def _watch_extras(self, now: datetime, wall: float, actuals: dict[str, Actual], price: float | None, grid_kwh: float) -> None:
        """Record what the extras need: energy moved between batteries, full charges, CO2 avoided, the grid voltage."""
        day = now.strftime("%Y-%m-%d")
        step_s = 0.0 if self._extras_wall is None else wall - self._extras_wall
        self._extras_wall = wall
        on = [a for a in actuals.values() if a.online]
        self.cross.add(day, cross_w([(a.power_w, a.pv_w) for a in on], getattr(self, "solar_ext_w", None), self._live_grid()), step_s, price)
        for did, a in actuals.items():
            if a.online:
                self.full_charge.observe(did, a.soc, day, own_charge_limit(a))
        look = self._carbon_lookup() if self.settings.carbon_report else None
        # (with what the backup sockets use, which the house's figure leaves out: the grid import has it in, #1301)
        self.carbon_log.add(day, self._step("load_in") + self._step("ports_in"), grid_kwh, look(now) if look is not None else None)
        s = self.settings
        if s.voltage_entity:
            st = self.hass.states.get(s.voltage_entity)
            try:
                volts = _real(st.state) if st is not None else None
            except (TypeError, ValueError):
                volts = None
            if self.voltage_log.add(day, volts, step_s, s.voltage_high, self._solar_total(actuals), wall) and self.voltage_log.high:
                self._log("grid", f"The solar dropped out while the grid voltage was {self.voltage_log.high[0]:g} V (above {s.voltage_high} V).")
        self._watch_more(now, wall, actuals, price, grid_kwh)          # the bill check, charge readings, the year (coord_more.py)

    # ------------------------------------------------------------------ messages

    async def _extras_messages(self, now: datetime) -> None:
        """Once a day each: batteries charging from each other (#359), a battery overdue a full charge (#360), a rising
        drain while idle (#361); and the phone messages held in quiet hours, once they end (#365)."""
        try:
            try:
                await self._extras_messages_own(now)
            finally:          # one that fails must not stop the others (coord_more.py, #410-#419)
                await self._more_messages(now)
        finally:      # what quiet hours held is sent when they end, whatever happened above
            self._expire_restored(now)
            await self._flush_quiet(now)

    def _expire_restored(self, now: datetime) -> None:
        """An alert sent to the phone before a restart and not raised again since cleared while Home Assistant was down: once
        RESTORED_GRACE has passed it is forgotten, so it is sent the next time it comes (#400)."""
        if not self._restored_sent:
            return
        if self._restored_until is None:
            self._restored_until = now + RESTORED_GRACE
        elif now >= self._restored_until:
            self._quiet_sent -= self._restored_sent
            self._restored_sent = set()

    async def _extras_messages_own(self, now: datetime) -> None:
        s, today = self.settings, now.strftime("%Y-%m-%d")
        names = {a.config.device_id: a.config.name for a in self.adapters}
        kwh = self.cross.view(today)["today_kwh"]
        if s.cross_charge_watch and kwh >= 0.5 and self._event_state.get("cross_day") != today:
            self._event_state["cross_day"] = today
            msg = (f"The batteries have moved about {kwh:g} kWh between each other today: one discharging while another charges "
                   "from it, losing a share of every kWh both ways. Check the batteries' own apps for a fixed output or charging "
                   "schedule that runs while another battery is charging.")
            self._log("events", msg)
            await self._notify("cross_charge", msg, True)
        elif not s.cross_charge_watch and self._event_state.pop("cross_day", None) is not None:
            await self._notify("cross_charge", "", False)        # switched off: taken down (#448)
        for did, name in names.items():
            if s.full_charge_days and self.full_charge.overdue(did, today, s.full_charge_days) and self._event_state.get(f"full_day:{did}") != today:
                self._event_state[f"full_day:{did}"] = today
                n = self.full_charge.days_since(did, today)
                msg = (f"{name} has not been full for {n} day{'' if n == 1 else 's'}. A full charge now and then keeps its charge reading true"
                       + self._full_plan_words(did, today))
                self._log(did, msg)
                await self._notify(f"fullcharge:{did}", msg, True)
            elif not self.full_charge.overdue(did, today, s.full_charge_days) and self._event_state.pop(f"full_day:{did}", None) is not None:
                await self._notify(f"fullcharge:{did}", "", False)       # full again (or the reminder off): the reminder goes
            if (s.idle_drain_notify and s.losses_report and self._event_state.get(f"idle_day:{did}") != today
                    and self._idle_checked.get(did) != today):
                self._idle_checked[did] = today          # whole days only: the answer does not change until tomorrow
                v = self.losses.view(did, today, 10)
                cap = next((a.config.caps.capacity_wh for a in self.adapters if a.config.device_id == did), 0)
                risen = idle_risen(v["days"], cap / 100_000) if v else None
                if risen is not None:
                    self._event_state[f"idle_day:{did}"] = today
                    msg = (f"{name}'s drain while idle has risen to about {risen[0]:g} W (it was about {risen[1]:g} W): "
                           "something new may be drawing from it, or a setting changed.")
                    self._log(did, msg)
                    await self._notify(f"idledrain:{did}", msg, True)
                elif self._event_state.pop(f"idle_day:{did}", None) is not None:
                    await self._notify(f"idledrain:{did}", "", False)       # the drain settled: taken down (#447)
            elif not (s.idle_drain_notify and s.losses_report) and self._event_state.pop(f"idle_day:{did}", None) is not None:
                await self._notify(f"idledrain:{did}", "", False)           # switched off: taken down (#447)

    # ------------------------------------------------------------------ quiet hours (#365)

    def _quiet_now(self, now: datetime | None = None) -> bool:
        s = self.settings
        return in_quiet((now or dt_util.now()).time(), s.quiet_start, s.quiet_end)

    def _held_now(self, key: str, now: datetime | None = None) -> bool:
        """Is this message to wait: quiet hours, or one judged over whole days found in the night (#899)? Quiet hours that
        cover midnight say when the night ends; without them it ends at MORNING_H."""
        if key in self._wx_red:                # a red weather warning: danger to life, now (#1358)
            return False
        now = now or dt_util.now()
        s = self.settings
        return self._quiet_now(now) or (for_the_morning(key) and now.hour < MORNING_H and not in_quiet(time(0), s.quiet_start, s.quiet_end))

    async def _phone(self, key: str, message: str, raised: bool) -> None:
        """A message for the phone: sent now, or held while it is quiet (not an urgent one). A problem raised and resolved
        within the quiet hours is never sent; one resolved after it was sent gets its "Resolved"."""
        if raised and key in self._restored_sent:
            self._restored_sent.discard(key)   # still standing from before a restart: already on the phone (#400)
            self._quiet_held.pop(key, None)    # ... and a "Resolved" held since before it is not true any more (#1320)
            return
        if raised:
            told = self._often.raised(key, message, dt_util.utcnow().timestamp())
            if told is None:
                return                         # it keeps coming and going: sent only if it lasts (#855)
            message = told
        elif not self._often.ended(key):
            return
        await self._phone_now(key, message, raised)

    async def _phone_now(self, key: str, message: str, raised: bool) -> None:
        """... or once the quiet hours are over."""
        held = self._quiet_held.get(key)
        if held is not None and held[1] is not raised and raised is (key in self._quiet_sent):
            del self._quiet_held[key]          # raised and resolved while quiet, or gone and back: nothing to say (#1056)
            return
        if key.split(":", 1)[0] in URGENT_KINDS or not self._held_now(key):
            self._quiet_held.pop(key, None)
            await self._phone_send(key, message, raised)
            self._note_sent(key, raised)
            return
        if key in TIMELY_KEYS:
            return                             # out of date by the time the quiet hours end: not sent at all
        self._quiet_held[key] = (message, raised)

    def _phone_taken_down(self, key: str) -> None:
        """Taken down with nothing to say (a bare take-down, or silenced): a message still held for it in quiet hours is
        dropped, so the phone is not told in the morning about a problem that has already gone; and one that did reach the
        phone is no longer due a "Resolved" (else the next one raised and resolved in quiet hours would be sent as resolved)."""
        self._often.ended(key)
        self._quiet_held.pop(key, None)
        self._quiet_sent.discard(key)
        self._restored_sent.discard(key)

    def _note_sent(self, key: str, raised: bool) -> None:
        (self._quiet_sent.add if raised else self._quiet_sent.discard)(key)
        self._restored_sent.discard(key)

    async def _flush_quiet(self, now: datetime) -> None:
        for key, message in self._often.lasting(now.timestamp()):
            await self._phone_now(key, message, True)
        for key in [k for k in self._quiet_held if not self._held_now(k, now)]:
            message, raised = self._quiet_held.pop(key)
            await self._phone_send(key, message, raised)
            self._note_sent(key, raised)

    # ------------------------------------------------------------------ the full-charge reminder lets off the room for solar (#360)

    def _full_due(self, did: str, now: datetime) -> bool:
        s = self.settings
        return ((s.full_charge_lift or s.full_charge_now and self.calibration.did == did)
                and self.full_charge.overdue(did, now.strftime("%Y-%m-%d"), s.full_charge_days))

    # ------------------------------------------------------------------ ... and is charged to 100 % by itself (#1250)

    def _full_plan_words(self, did: str, today: str) -> str:
        """What happens about an overdue battery, to end the reminder with."""
        s, stopped = self.settings, self.calibration.stopped.get(did)
        if s.full_charge_now and stopped is not None and self.calibration.waiting(did, today):
            return "." + self._stopped_words(*stopped[1:])
        if s.full_charge_now and not self._sends():
            return ". It is not charged for it while HomePower sends nothing (paused, or a test run)." if any(
                a.config.device_id == did and self._can_fill(a) for a in self.adapters) else "."
        if s.full_charge_now and any(a.config.device_id == did and self._can_fill(a) for a in self.adapters):
            return ": HomePower charges it to 100% at its next charge from the grid, one battery at a time."
        return ": the room kept for solar is let off it until it gets there." if s.full_charge_lift else "."

    @staticmethod
    def _stopped_words(level: float, kind: str) -> str:
        if kind == "short":
            return (f" HomePower charged it for 100%, but in three days it got no further than {level:g}%. Its charging hours are too "
                    "few, or its charging power too low, to fill it: give its goal or schedule more time. It is tried again in a week.")
        return (f" HomePower told it to charge to 100%, but it took no more at {level:g}%. Look for a charge limit in the battery's own "
                "app (or a mode or schedule there that stops it): HomePower cannot charge past that. It is tried again in a week.")

    def _can_fill(self, a: DeviceAdapter) -> bool:
        return bool(a.config.extra.get("control_enabled", True)) and Mode.CHARGE in self._effective_config(a.config).caps.supported_modes

    def _calibrate(self, now: datetime, actuals: dict[str, Actual]) -> None:
        """Whose turn it is for a full charge, moved on once a cycle. Nothing moves while nothing is sent (paused, a test run),
        nor while away with the batteries kept at rest."""
        s, cal, today = self.settings, self.calibration, now.strftime("%Y-%m-%d")
        if not self._sends() or self.away and self._away_long(now) and s.engine.away_rest_pct:
            return
        names = {a.config.device_id: a.config.name for a in self.adapters}
        due: list[str] = []
        if s.full_charge_now:
            due = sorted((d for d in names if self.full_charge.overdue(d, today, s.full_charge_days)),
                         key=lambda d: -(self.full_charge.days_since(d, today) or 0))
        turn = cal.did or ""
        act, told = actuals.get(turn), self._told(turn)
        soc = act.soc if act is not None and act.online else None
        if (s.full_charge_now and s.full_charge_days and turn in names and turn not in due and cal.phase == CHARGE and soc is not None
                and FULL_PCT <= soc < 100 and told is not None and told.mode is Mode.CHARGE and own_charge_limit(cast(Actual, act)) is None):
            due.append(turn)                 # it counts as full at 99 %, but is on its way to 100: the top is where its reading is put right
        free = {a.config.device_id for a in self.adapters if self._can_fill(a) and self.link(a.config.device_id) != "offline"}
        can_empty = {a.config.device_id for a in self.adapters if s.full_charge_empty and a.config.caps.power_control
                     and Mode.DISCHARGE in a.config.caps.supported_modes and a.config.caps.max_discharge_w > 0 and self._grid_last is not None}
        if cal.emptied and cal.phase == CHARGE and soc is not None and soc >= max(REFILL_PCT, next(
                (a.config.caps.min_soc for a in self.adapters if a.config.device_id == turn), 0)):
            cal.emptied = False              # taken back up once: given to the house again, it is not bought again and again (#1257)
        order = None if told is None else told.mode.value
        flow = (act.power_w or 0.0) * (-1 if cal.phase == EMPTY else 1) if act is not None else 0.0
        if flow >= FLOWS_W:
            order = None                     # it does as it is told, however slowly: a big battery takes hours for a point
        did_what = cal.step(now.timestamp(), today, due, free, can_empty, soc, order,
                            self.manager.kept_back(turn) if turn in names and cal.phase == EMPTY else 0)
        if did_what is None:
            return
        did, what, level = did_what
        at = "" if level is None else f" at {level:g}%"
        if what == "stopped" and level is not None and level >= FULL_PCT:
            what = "full"
        if what == "full" and not (s.full_charge_now and s.full_charge_days and self.full_charge.last.get(did)):
            return                            # (the option was switched off: no full charge to tell of)
        self._log(did, {
            "emptying": "a full charge is due: emptied into the house first, then charged to 100%",
            "charging": "a full charge is due: charged to 100% at its next charge from the grid",
            "empty": f"emptied{at}: now charged to 100% at its next charge from the grid",
            "not_empty": f"not empty after two days{at and ' (' + at.strip() + ')'}: charged to 100% as it is",
            "full": "full: back to its usual charging",
            "stopped": f"it took no more{at} though told to charge to 100%",
            "short": f"no fuller than {level or 0:g}% in three days though charged for 100%",
        }[what])
        if what in ("stopped", "short") and level is not None:
            self._event_state[f"full_day:{did}"] = today
            self.hass.async_create_task(self._notify(f"fullcharge:{did}", names[did] + ":" + self._stopped_words(level, what), True))

    def emptying_until(self) -> tuple[str, datetime] | None:
        """The battery being emptied now and when that ends at the latest, for the plan; None when none is."""
        did = self._full_world().get("empty")
        if did is None or not any(a.config.device_id == did for a in self.adapters):
            return None
        return did, dt_util.utcnow() + timedelta(seconds=max(0.0, EMPTY_MAX_S - self.calibration.age))

    def _full_world(self) -> dict[str, Any]:
        """The engine's part of it (core/engine.World)."""
        s, cal = self.settings, self.calibration
        if cal.did is None or not (s.full_charge_now and s.full_charge_days):
            return {}
        return {"empty": cal.did} if cal.phase == EMPTY else {"fill": cal.did, "refill": cal.emptied}

    def _full_goal(self, now: datetime) -> Goal | None:
        """A goal of its own for the battery whose turn it is, where none of the user's goals or schedules charges it from the
        grid soon: those are taken to 100 % instead, at the times the user chose."""
        did, rates = self._full_world().get("fill"), self._rates()
        if did is None or rates is None:
            return None
        if any(g.enabled and g.source != "solar" and g.covers(did) and next_deadline(g, now) is not None for g in self.goals):
            return None
        if any(e.desired.mode is Mode.CHARGE and e.source != "solar" and e.present(self.away) and e.runs_soon(now)
               and (not e.device_ids or did in e.device_ids) for e in self.schedules):
            return None
        return Goal(GOAL_ID, frozenset({did}), 100, rates.offpeak_end or FULL_BY)

    # ------------------------------------------------------------------ a diverter's power (#367)

    async def _divert_power(self, wall: float, on: bool, grid: float | None, full: bool = False, just_on: bool = False) -> None:
        """While the surplus load is on, the number set in Settings follows the spare solar; when it goes off, it goes to the
        bottom of its range. `full`: the load runs for the cheap rate or paid import, not for spare solar: the top of its
        range (following the spare solar would hold it at its lowest while importing). `just_on`: switched on this moment. At most once every 10 seconds, and only when it would change by a step or more. One no longer
        chosen (another picked, or none) is put back to its lowest first, so it is not left running at its last power."""
        ent = self.settings.divert_power_entity
        old = getattr(self, "_divert_power_ent", "")
        if old and old != ent:
            await self._divert_set(old, wall, False, None)
        self._divert_power_ent = ent
        if ent and wall - self._divert_set_at >= 10:
            await self._divert_set(ent, wall, on, grid, full, just_on)
        if just_on:
            self._divert_set_at, self._divert_raised = wall, True          # (the load itself is not in the grid reading yet either)

    def _divert_seen(self, wall: float, lowering: bool) -> bool:
        """Is the diverter's last change in the grid reading? With one from before it, the same spare solar was added again each
        time and the diverter swung between its lowest and its highest (#838). A reading can be later than its time says, so it
        has to be from a while after the change; only a rise is taken back sooner, as an old reading would show more export."""
        age, _clock, span = self._grid_taken(wall)
        settle = 0.0 if lowering and self._divert_raised else max(DIVERT_SETTLE_S, self._grid_lag.delay_s)
        return bool(wall - (age or 0.0) - span >= self._divert_set_at + settle)

    async def _divert_set(self, ent: str, wall: float, on: bool, grid: float | None, full: bool = False, just_on: bool = False) -> None:
        st = self.hass.states.get(ent)
        if st is None or st.state == "unavailable":       # not there, or its device offline: nothing to send it (not every 10 s)
            return
        a = st.attributes
        try:
            lo, hi = float(a.get("min", 0)), float(a.get("max", 0))
            step = float(a["step"]) if a.get("step") is not None else None
        except (TypeError, ValueError):
            return
        if not all(math.isfinite(x) for x in (lo, hi, step or 0.0)):
            return                                           # a range of nan or inf: nothing sensible to send it (#653)
        try:
            cur: float | None = _real(st.state)
        except (TypeError, ValueError):
            cur = None
        if not on:
            want = None if cur == lo else lo                 # the load is off: the diverter back to its lowest
        elif full:
            want = None if cur == hi or hi <= lo else hi     # running for the cheap rate or paid import: all it takes
        elif grid is None:
            return
        else:
            k = divert_scale(a.get("unit_of_measurement"))   # (worked out in watts: a kW number scaled, #603)
            if k is None:
                return                                       # not a power: the spare solar in watts cannot steer it
            steps = None if step is None else step * k
            if just_on:                                      # it took nothing until now: its lowest is no power it had already
                w = divert_power(None, -grid - lo * k, lo * k, hi * k, steps)
            else:
                w = divert_power(None if cur is None else cur * k, -grid, lo * k, hi * k, steps)
                if w is not None and not self._divert_seen(wall, grid > 0):
                    return
            want = None if w is None else w / k
        if want is None:
            return
        self._divert_set_at, self._divert_raised = wall, cur is None or want > cur
        try:
            await self.hass.services.async_call(ent.split(".", 1)[0], "set_value", {"entity_id": ent, "value": want})
        except Exception:  # noqa: BLE001 - a missing or refusing entity must not affect battery control
            _LOGGER.debug("could not set %s", ent, exc_info=True)

    # ------------------------------------------------------------------ the Insights view

    def extras_view(self, now: datetime, rates: RateTable | None) -> dict[str, Any]:
        s, out = self.settings, cast("dict[str, Any]", {})
        today = now.strftime("%Y-%m-%d")
        names = {a.config.device_id: a.config.name for a in self.adapters}
        if s.cross_charge_watch:
            out["cross"] = self.cross.view(today)
        if s.full_charge_days:
            out["full_charge"] = {did: {"name": n, "days": self.full_charge.days_since(did, today), "last": self.full_charge.last.get(did),
                                        "overdue": self.full_charge.overdue(did, today, s.full_charge_days)} for did, n in names.items()}
            out["full_charge_days"], out["full_charge_lift"] = s.full_charge_days, s.full_charge_lift
            out["full_charge_now"], out["full_charge_empty"] = s.full_charge_now, s.full_charge_now and s.full_charge_empty
            if s.full_charge_now:
                for did, row in out["full_charge"].items():
                    if self.calibration.did == did and self._sends():
                        row["phase"] = self.calibration.phase
                    elif did in self.calibration.stopped:
                        row["stopped"], row["short"] = self.calibration.stopped[did][1], self.calibration.stopped[did][2] == "short"
        if s.losses_report:
            price = self._avg_price(rates, now)
            out["idle_year"] = {did: yearly(v.get("idle_kwh_day"), price if v.get("charge_price") is None else v["charge_price"])
                                for did in names if (v := self.losses.view(did, today))}      # (priced as its losses are, #1130)
        if s.payback_cost:
            days = sorted(d for d in self.ledger.days if d < today)[-PAYBACK_RATE_DAYS:]
            rate = sum(self.ledger.saved(d) for d in days) / len(days) if len(days) >= 7 else None
            whole = self.month_archive.year_rate(today[:7])
            out["payback"] = payback(s.payback_cost, s.payback_before, self.meter.get(MONEY_SAVED), rate if whole is None else whole, now.date(), whole is not None)
        if s.carbon_report:
            out["carbon"] = {**self.carbon_log.view(today), "source": bool(self._carbon_lookup())}
        if s.voltage_entity:
            out["voltage"] = {"days": self.voltage_log.view(today), "high": s.voltage_high}
        if self._quiet_held:
            out["quiet_held"] = len(self._quiet_held)
        out.update(self.more_view(now))
        return out

    def carbon_month_kg(self, month: str) -> float | None:
        """The month's CO2 avoided, for the monthly report (with the CO2 report on)."""
        return self.carbon_log.month_kg(month) if self.settings.carbon_report else None
