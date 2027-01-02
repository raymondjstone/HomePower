"""Optional advice and extras (core/advice.py), each behind its own setting in Settings > Advice and extras (or the backup /
frost settings): battery losses (#256), standard-rate import with charge stored (#257), the overnight charge sized to
the next day (#258), the always-on load (#259), what Home Assistant has that HomePower does not use (#260), backup mode from
a number (#261), appliance runs and their own delay start (#262) and a reserve for a frost heater on cold nights (#263).

The figures are recorded whatever the settings (they cost little and are there the day a setting is switched on); they are
only shown, sent or acted on with the setting on.

Part of HomePowerCoordinator (coordinator.py), kept in its own file so each file has one concern: the methods run on
the coordinator itself and use its state."""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any, cast

import time as _time
from datetime import date, datetime, timedelta

from homeassistant.util import dt as dt_util

from .core import recent
from .core.advice import (FrostLog, HouseNights, LossLog, PeakImport, PowerEff, RunLog, calendar_spans, frost_floor_pct, frost_left, import_cause,
                          max_gust, night_low, night_of, outage_window, peak_text, sized_target, storm_from_number, yearly_cost)
from .core.meter import POWER_W, in_kwh, unit_key
from .core.models import Actual, Mode
from .core.rates import RateTable, to_main_units
from .core.weather import to_celsius
from .coord_base import ASK_AGAIN_S, _LOGGER, _real, answer

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .adapters.base import DeviceAdapter
    from .core.energy import EnergyMeter
    from .core.energy import Ledger
    from .core.insights import LoadProfile
    from .core.settings import AppSettings
    from .manager import HomePowerManager

HINTS_EVERY_S = 300          # the setup hints (each a look through Home Assistant's sensors) are worked out at most this often
LOST_H = 12                   # an entity that said "storm" or "away" and then drops out still counts for this long (#798, #801)
STORM_HOLD_S = 3600          # backup mode from a number stays on this long after the number last said "storm"
WEATHER_EVERY_S = 3600       # the forecast for gusts and the night's low is asked for at most this often
FROST_GUESS_H = 6            # with no cold night recorded yet, a heater's power is assumed to run this long
SOLAR_FORECASTS = ("forecast_solar", "solcast_solar", "open_meteo_solar_forecast")
NOT_PHONES = ("notify", "persistent_notification", "send_message")


class AdviceMixin:
    if TYPE_CHECKING:    # used here but defined on the class this is mixed into: declared for the type checker only
        hass: HomeAssistant
        manager: HomePowerManager
        settings: AppSettings
        adapters: list[DeviceAdapter]
        meter: EnergyMeter
        ledger: Ledger
        profile: LoadProfile
        goals: list[Any]
        sockets: list[dict[str, Any]]
        socket_readings: dict[str, dict[str, Any]]
        _event_state: dict[str, Any]
        _cheap_now: bool | None
        _told: Any
        _socket_gaps: Any
        _price_now: Any
        _unit: Any
        _rates: Any
        _combined: Any
        _house_now: Any
        _floor_pct: Any
        _given: Any
        _usage_wh: Any
        _forecast_by_day: Any
        _state_temp: Any
        _notify: Any
        _log: Any
        shown_actuals: Any
        _init_extras: Any
        extras_dump: Any
        _forget_extras: Any
        _wall: Callable[[], float]
        _watch_extras: Any
        _extras_messages: Any
        _listed_cuts: Any
        extras_view: Any

    def _init_advice(self, data: dict[str, Any] | None) -> None:
        d = data if isinstance(data, dict) else {}
        self.losses = LossLog(d.get("losses"))
        self.peak_import = PeakImport(d.get("peak_import"))
        self.nights = HouseNights(d.get("nights"))
        self.frost = FrostLog(d.get("frost"))
        self.appliance_runs = RunLog(d.get("runs"))
        self.power_eff = PowerEff(d.get("power_eff"))       # efficiency at each power level (#287)
        from .core.warranty import OutLog
        self.out_log = OutLog(d.get("out_log"))             # each battery's lifetime energy out by day, for the warranty (#291)
        self._advice_last: dict[str, float] = {}          # meter totals at the last cycle (each step's energy is the difference)
        self._advice_wall: float | None = None
        self._advice_was: dict[str, float | None] = {}      # each battery's power a cycle ago
        self._paid_per_kwh: dict[str, float] = {}         # what this cycle's charging cost each battery (0 for its share of solar)
        # _advice_weather is from the hourly forecast: gusts, the night's low, Energy's price sensor, planned power cuts
        self._advice_weather: dict[str, Any]
        self._load_seen, self._event_seen, self._storm_until, self._advice_weather, self._dispatch_last = recent.load(
            d.get("recent"), dt_util.utcnow(), _time.monotonic())
        self._advice_weather_at = -1e18
        self._advice_busy = False
        self.frost_view: dict[str, Any] = {}
        self._hints_cache: tuple[Any, list[dict[str, Any]]] | None = None
        self._init_extras(d)                                # more extras (coord_extras.py, #359-#367)

    def advice_dump(self) -> dict[str, Any]:
        return {"losses": self.losses.dump(), "peak_import": self.peak_import.dump(), "nights": self.nights.dump(),
                "frost": self.frost.dump(), "runs": self.appliance_runs.dump(_time.time() - self._wall()), "power_eff": self.power_eff.dump(),
                "out_log": self.out_log.dump(), "recent": recent.dump(dt_util.utcnow(), _time.monotonic(), self._load_seen,
                                                                      self._event_seen, self._storm_until, self._advice_weather,
                                                                      self._dispatch_last),
                **self.extras_dump()}

    def _forget_advice(self, did: str) -> None:
        self.losses.forget(did)
        self.peak_import.forget(did)
        self.power_eff.forget(did)
        self.out_log.forget(did)
        self.out_log.forget(f"{did}|hp")
        self._forget_extras(did)
        for k in (f"bat:{did}_in", f"bat:{did}_out"):
            self._advice_last.pop(k, None)

    # ------------------------------------------------------------------ each cycle

    def _step(self, key: str) -> float:
        """Energy added to a lifetime counter since the last cycle (0 the first time, and after a counter went down)."""
        now_v = self.meter.get(key)
        last = self._advice_last.get(key)
        self._advice_last[key] = now_v
        return 0.0 if last is None or now_v < last else now_v - last

    def _watch_advice(self, now: datetime, wall: float, actuals: dict[str, Actual], rates: RateTable | None) -> None:
        """Record what the advice needs, then the appliances' runs and the frost heater."""
        price = self._price_now(rates, now)
        day = now.strftime("%Y-%m-%d")
        step_s = 0.0 if self._advice_wall is None else wall - self._advice_wall
        self._advice_wall = wall
        usable, causes = 0.0, {}
        for a in self.adapters:
            did, c = a.config.device_id, a.config.caps
            act = actuals.get(did)
            d_in, d_out = self._step(f"bat:{did}_in"), self._step(f"bat:{did}_out")
            if act is None or not act.online:
                continue
            stored = act.soc / 100 * c.capacity_wh / 1000 if act.soc is not None and c.capacity_wh > 0 else None
            self.losses.add(day, did, wall, d_in, d_out, stored, act.power_w, self._paid_per_kwh.get(did))
            self.power_eff.add(day, did, wall, stored, act.power_w, d_in, d_out)
            kwh, own = self._lifetime_out(did, act)
            self.out_log.add(day, did if own else f"{did}|hp", kwh)     # (the two counts kept apart: they are not comparable)
            if act.soc is not None:
                floor = self._floor_pct(a)
                usable += max(0.0, act.soc - floor) / 100 * c.capacity_wh / 1000
                causes[did] = import_cause(act.soc, floor, act.power_w, c.max_discharge_w, self._advice_was.get(did),
                                           (told := self._told(did)) is not None and told.mode in (Mode.HOLD, Mode.CHARGE))
        self._advice_was = {did: act.power_w for did, act in actuals.items() if act.online}
        grid_kwh = self._step("grid_in")
        self.peak_import.add(now, grid_kwh, price, self._cheap_now, usable, causes)
        # (a plug that only sends changes says nothing all night while its load is steady: its reading stands, as its energy does, #1316)
        socks = {s["socket_id"]: (None if (r := self.socket_readings.get(s["socket_id"]) or {}).get("stale")
                                  and not self._socket_gaps.stands(s["socket_id"], wall) else r.get("w"))
                 for s in self._house_sockets()}
        # the day's highest and lowest level only while every battery reads: with one not reading the level is of the others
        # and jumps, a false top or bottom for the overnight charge sizing (#553)
        comb = self._combined(self.shown_actuals())
        level = comb["soc"] if comb.get("online") == comb.get("total") else None
        self.nights.add(now, level, self._house_now(self.shown_actuals()), socks)
        self._watch_runs(now, wall, step_s, price)
        self._watch_frost(now, step_s)
        self._watch_extras(now, wall, actuals, price, grid_kwh)

    def _house_sockets(self) -> list[dict[str, Any]]:
        """The sockets whose use is part of the house figure: not one feeding a battery, nor one on a battery's backup sockets
        (what those supply is taken off the house's figure, so it must not be taken off again)."""
        return [s for s in getattr(self, "sockets", []) if not s.get("feeds_battery") and not s.get("parent")]

    def _watch_runs(self, now: datetime, wall: float, step_s: float, price: float | None) -> None:
        s = self.settings
        if not s.appliance_extras:            # switched off: the runs recorded so far are kept for when it is back on
            return
        ents = s.appliance_energy_entities
        self.appliance_runs.keep_only(set(ents))      # a sensor taken off the list: its runs go
        for ent in ents:
            st = self.hass.states.get(ent)
            unit = unit_key(st.attributes.get("unit_of_measurement") if st is not None else "")
            try:
                v = _real(st.state) if st is not None else None
            except (TypeError, ValueError):
                v = None
            if unit in POWER_W:
                self.appliance_runs.power(ent, now, wall, None if v is None else v * POWER_W[unit], step_s, price)
            else:
                self.appliance_runs.energy(ent, now, wall, None if v is None else in_kwh(v, unit), price)

    def _heater_w(self) -> float | None:
        """What the frost heater draws now: its power sensor, or the power typed for it while its switch is on."""
        s = self.settings
        st = self.hass.states.get(s.frost_entity) if s.frost_entity else None
        if st is None:
            return None
        if s.frost_entity.startswith("sensor."):
            unit = unit_key(st.attributes.get("unit_of_measurement") or "w")
            try:
                return max(0.0, _real(st.state) * POWER_W.get(unit, 1.0))
            except (TypeError, ValueError):
                return None
        return float(s.frost_load_w) if st.state == "on" else 0.0

    def _watch_frost(self, now: datetime, step_s: float) -> None:
        s = self.settings
        if not s.frost_entity:
            return
        w = self._heater_w()
        temp = self._state_temp(s.temp_sensor_entity) if s.temp_sensor_entity else self._state_temp(s.weather_entity)
        kwh = 0.0 if w is None or not 0 < step_s <= 120 else w * step_s / 3_600_000
        self.frost.add(now, kwh, temp)

    # ------------------------------------------------------------------ messages

    async def _advice_messages(self, now: datetime) -> None:
        """Standard-rate import with charge stored (#257) and a risen always-on load (#259): one message each, when switched on."""
        try:
            await self._advice_messages_own(now)
        finally:      # one that fails must not stop the extras' messages, nor what quiet hours held being sent
            await self._extras_messages(now)

    async def _advice_messages_own(self, now: datetime) -> None:
        s, today = self.settings, now.strftime("%Y-%m-%d")
        rows = {r["day"]: r for r in self.peak_import.view(1)}
        r = rows.get(today)
        if s.peak_import_notify and r is not None and r["kwh"] >= 0.5 and self._event_state.get("peakimp_day") != today:
            self._event_state["peakimp_day"] = today
            names = {a.config.device_id: a.config.name for a in self.adapters}
            msg = peak_text(r, names, s.currency)
            self._log("events", msg)
            await self._notify("peak_import", msg, True)
        elif not s.peak_import_notify and self._event_state.pop("peakimp_day", None) is not None:
            await self._notify("peak_import", "", False)        # switched off: taken down (#448)
        risen = self.nights.risen(today, now.hour) if s.base_load_watch else None
        if risen is not None and self._event_state.get("baseload_day") is None:
            self._event_state["baseload_day"] = today
            msg = (f"The house's always-on load has risen to about {risen[0]:.0f} W at night (it was about {risen[1]:.0f} W): "
                   "something new may be staying on.")
            self._log("events", msg)
            await self._notify("base_load", msg, True)
        elif risen is None and self._event_state.pop("baseload_day", None) is not None:
            await self._notify("base_load", "", False)

    # ------------------------------------------------------------------ backup mode from a number (#261)

    def _storm_value(self) -> float | None:
        ent = self.settings.storm_number_entity
        st = self.hass.states.get(ent) if ent else None
        if st is None:
            return None
        if ent.startswith("weather."):
            vals = [v for k in ("wind_gust_speed", "wind_speed") if (v := _num_attr(st.attributes.get(k))) is not None][:1]
            # the forecast's gust only counts for the entity it was read from (another chosen since: not until it is read, #278)
            gust = self._advice_weather.get("gust") if self._advice_weather.get("gust_for") == ent else None
            vals += [gust] if gust is not None else []
            return max(vals) if vals else None
        try:
            return _real(st.state)
        except (TypeError, ValueError):
            return None

    def _storm_entity_on(self) -> bool:
        """The entity that turns backup mode on: only "off" (or anything else it says) ends the storm (#798)."""
        return self._held_on("storm_seen", self.settings.storm_entity, lambda state: state == "on")

    def _held_on(self, key: str, ent: str, is_on: Callable[[str], bool]) -> bool:
        """Is an entity on? One that was on and is then unavailable, unknown or gone is still taken as on for LOST_H, over a
        restart too (`key`: where that is kept in the event state)."""
        now = dt_util.utcnow()
        st = self.hass.states.get(ent) if ent else None
        lost = st is None or st.state in ("unavailable", "unknown")
        if st is not None and not lost and is_on(st.state):
            self._event_state[key] = [ent, now.isoformat()]
            return True
        seen = self._event_state.get(key)
        if seen is None:
            return False
        try:
            if ent and lost and seen[0] == ent and timedelta() <= now - datetime.fromisoformat(seen[1]) < timedelta(hours=LOST_H):
                return True
        except (TypeError, ValueError, IndexError, KeyError):       # a damaged save
            pass
        self._event_state.pop(key, None)
        return False

    def _storm_number_on(self) -> bool:
        s = self.settings
        if not s.storm_number_entity or (s.storm_below is None and s.storm_above is None):
            return False
        mono = _time.monotonic()
        if storm_from_number(self._storm_value(), s.storm_below, s.storm_above):
            self._storm_until = mono + STORM_HOLD_S
        return mono < self._storm_until

    # ------------------------------------------------------------------ planned power cuts (#293)

    def _outage(self) -> dict[str, Any] | None:
        """The planned power cut being prepared for or under way, else the next one (from the calendar or the operator's list last read)."""
        s, w = self.settings, self._advice_weather
        spans = list(w.get("outages") or []) if s.outage_calendar and w.get("outages_for") == s.outage_calendar else []
        return outage_window(spans + self._listed_cuts(), dt_util.now(), s.outage_lead_h)      # (and those the operator lists, #1440)

    def _outage_on(self) -> bool:
        o = self._outage()
        return bool(o and o["active"])

    # ------------------------------------------------------------------ the forecast: gusts, the night's low, Energy's price

    async def _refresh_advice(self) -> None:
        """Hourly, only for what is switched on: the strongest gust ahead (#261), tonight's lowest temperature (#263) and the
        price sensor the Energy dashboard uses (#260)."""
        s = self.settings
        gusts = s.storm_number_entity.startswith("weather.") and s.storm_above is not None
        frost = s.frost_below_c is not None and bool(s.frost_entity) and bool(s.weather_entity)
        if self._advice_busy or _time.monotonic() - self._advice_weather_at < WEATHER_EVERY_S or not (gusts or frost or s.setup_hints
                                                                                                    or s.outage_calendar):
            return
        self._advice_busy, self._advice_weather_at = True, _time.monotonic()
        try:
            now, out, was, again = dt_util.now(), cast("dict[str, Any]", {}), self._advice_weather, False
            if gusts:
                out["gust"] = max_gust(await self._forecast_list(s.storm_number_entity, "hourly"), now)
                out["gust_for"], out["gust_at"] = s.storm_number_entity, now
                # no forecast this hour (the service is down, as in a storm it may be): the last one still counts for a while (#802)
                if out["gust"] is None and was.get("gust") is not None and was.get("gust_for") == s.storm_number_entity \
                        and now - was["gust_at"] < timedelta(hours=LOST_H):
                    out["gust"], out["gust_at"] = was["gust"], was["gust_at"]
            if frost:
                night = date.fromisoformat(night_of(now) or now.date().isoformat())
                low = None
                for kind in ("hourly", "daily"):
                    low = night_low(await self._forecast_list(s.weather_entity, kind), night, now.tzinfo)
                    if low is not None:
                        break
                wst = self.hass.states.get(s.weather_entity)
                unit = (wst.attributes.get("temperature_unit") if wst is not None else None) or "°C"
                out["night"], out["low"] = night.isoformat(), None if low is None else round(to_celsius(low, unit), 1)
                out["low_for"] = s.weather_entity
                if low is None and was.get("night") == out["night"] and was.get("low_for") == s.weather_entity:
                    out["low"] = was.get("low")          # no forecast this hour: what it last said of this night (#802)
            if s.outage_calendar:              # planned power cuts (#293): the next two weeks of the calendar
                try:
                    reply = await answer(self.hass.services.async_call(
                        "calendar", "get_events", {"entity_id": s.outage_calendar, "start_date_time": now.isoformat(),
                                                   "end_date_time": (now + timedelta(days=14)).isoformat()}, blocking=True, return_response=True))
                    if s.outage_calendar not in (reply or {}):        # one that is unavailable, or not loaded yet, is left out of
                        raise LookupError("no answer from it")        # the reply: that is not "no cuts planned" (#851)
                    out["outages"], out["outages_for"] = calendar_spans(reply, s.outage_calendar), s.outage_calendar
                except Exception:  # noqa: BLE001 - a calendar that cannot be read: the last cuts read are kept
                    _LOGGER.debug("planned power cuts unavailable from %s", s.outage_calendar, exc_info=True)
                    out["outages"], out["outages_for"] = self._advice_weather.get("outages"), self._advice_weather.get("outages_for")
                    again = True
            again = again or any(st is None or st.state in ("unavailable", "unknown") for st in (
                self.hass.states.get(e) for e, used in ((s.storm_number_entity, gusts), (s.weather_entity, frost)) if used))
            if again:
                self._advice_weather_at -= WEATHER_EVERY_S - ASK_AGAIN_S
            if s.setup_hints and "energy" in self.hass.config.components:       # (the Energy dashboard is set up)
                out["energy_price"] = await self._energy_price_entity()
            self._advice_weather = out
        except Exception:  # noqa: BLE001 - advice only: it must never disturb control
            _LOGGER.debug("advice refresh failed", exc_info=True)
        finally:
            self._advice_busy = False

    async def _forecast_list(self, entity: str, kind: str) -> list[Any]:
        try:
            reply = await answer(self.hass.services.async_call("weather", "get_forecasts", {"entity_id": entity, "type": kind},
                                                               blocking=True, return_response=True))
            return list((cast("dict[str, Any]", reply or {}).get(entity) or {}).get("forecast") or [])
        except Exception:  # noqa: BLE001 - not every weather entity gives every kind of forecast
            _LOGGER.debug("weather forecast (%s) unavailable for %s", kind, entity, exc_info=True)
            return []

    async def _energy_price_entity(self) -> str | None:
        """The price sensor the Energy dashboard's grid import uses, if any."""
        try:
            from homeassistant.components.energy.data import async_get_manager

            prefs: dict[str, Any] = cast("dict[str, Any]", (await async_get_manager(self.hass)).data or {})
        except Exception:  # noqa: BLE001 - the Energy dashboard may not be set up
            _LOGGER.debug("energy preferences unavailable", exc_info=True)
            return None
        # (from Home Assistant 2027.1 on: "sources", each with its resource, and the grid is the electricity's meter, #1218)
        for src in cast("list[Any]", prefs.get("energy_sources") or prefs.get("sources") or []):
            if not isinstance(src, dict) or (src.get("resource"), src.get("type")) not in ((None, "grid"), ("electricity", "meter")):
                continue
            for f in [src, *(src.get("flow_from") or [])]:
                if isinstance(f, dict) and f.get("entity_energy_price"):
                    return str(f["entity_energy_price"])
        return None

    # ------------------------------------------------------------------ frost reserve (#263)

    def _frost_floor(self, now: datetime) -> int:
        """On a night forecast below the frost setting, from midday until 09:00 the batteries keep what the heater used on
        past nights as cold (or its power for FROST_GUESS_H hours until one is recorded) above their own floor, less what it has
        used this night."""
        s = self.settings
        self.frost_view = {}
        if s.frost_below_c is None or not s.frost_entity:
            return 0
        night = now.date().isoformat() if now.hour >= 12 else (now.date() - timedelta(days=1)).isoformat() if now.hour < 9 else None
        w = self._advice_weather
        low = w.get("low") if w.get("night") == night else None
        kwh, n = self.frost.reserve_kwh(s.frost_below_c, night or now.date().isoformat())
        guess = kwh is None and s.frost_load_w > 0
        if kwh is None and guess:
            kwh = round(s.frost_load_w * FROST_GUESS_H / 1000, 2)
        # the level holds only the batteries HomePower controls, so the energy is kept in theirs (with none, shown as for all)
        ctl = [a for a in self.adapters if a.config.extra.get("control_enabled", True) and len(a.config.caps.supported_modes) > 1]
        cap = sum(a.config.caps.capacity_wh for a in ctl or self.adapters) / 1000
        base = max((self._floor_pct(a) for a in ctl or self.adapters), default=0)       # (its own backup reserve too, #1153)
        cold = night is not None and low is not None and low <= s.frost_below_c
        used = (self.frost.nights.get(night or "") or {}).get("kwh") or 0.0
        pct = frost_floor_pct(frost_left(kwh or 0.0, used), cap, base, self._given(ctl)) if cold else 0
        self.frost_view = {"night": night, "low_c": low, "below_c": s.frost_below_c, "reserve_kwh": kwh, "nights": n,
                           "guess": guess, "active": bool(pct), "pct": pct}
        return pct

    # ------------------------------------------------------------------ what Home Assistant has that is not used (#260)

    def _setup_hints(self, now: datetime) -> list[dict[str, Any]]:
        """Setup-check items, each offering one setting (changed only when accepted): a solar forecast integration whose
        forecast is not found, a phone to send alerts to, the Energy dashboard's price sensor, and presence for away mode."""
        s, out = self.settings, []
        key = (repr(s), round(_time.monotonic() // HINTS_EVERY_S))
        if self._hints_cache is not None and self._hints_cache[0] == key:
            return self._hints_cache[1]

        def hint(key: str, title: str, detail: str, setting: str = "", value: str = "") -> None:
            out.append((key, title, detail, setting, value))

        installed = [d for d in SOLAR_FORECASTS if self.hass.config_entries.async_entries(d)]
        if installed and not s.forecast_entity and not self._forecast_by_day(now):
            cands = sorted(st.entity_id for st in self.hass.states.async_all("sensor")
                           if any(x in st.entity_id for x in ("energy_production_tomorrow", "forecast_tomorrow")))
            hint("hint:forecast", "A solar forecast is installed but not used",
                 f"{installed[0].replace('_', ' ').title()} is set up in Home Assistant, but HomePower finds no forecast from it. "
                 + (f"Use {cands[0]} as the forecast?" if cands else "Pick its 'tomorrow' sensor in Settings > Solar forecast."),
                 "forecast_entity", cands[0] if cands else "")     # (no sensor to offer: Fix opens the setting)
        alerts = (s.weekly_digest or s.monthly_report or s.clock_change_notify or s.notify_full or bool(s.notify_low_pct) or s.notify_cheap_soon
                  or s.daily_summary_time is not None or s.peak_import_notify or s.base_load_watch or s.cross_charge_watch
                  or bool(s.full_charge_days) or s.idle_drain_notify or bool(s.warn_country and s.warn_notify)
                  or s.lightning and s.lightning_notify
                  or bool(s.dno and s.dno_postcode and s.dno_notify) or s.outage_claim)
        if alerts and not s.notify_service and not s.pushover_on and not getattr(s, "notify_routes", None):
            names = sorted(n for n in (self.hass.services.async_services().get("notify") or {}) if n not in NOT_PHONES)
            names = names or sorted(st.entity_id[7:] for st in self.hass.states.async_all("notify") if st.state != "unavailable")     # (#1092)
            pick = next((n for n in names if n.startswith("mobile_app_")), names[0] if names else "")
            if pick:
                hint("hint:notify", "Alerts are not sent to a phone",
                     f"Messages are switched on but only appear in Home Assistant. Send them with notify.{pick} too?",
                     "notify_service", f"notify.{pick}")
        price = self._advice_weather.get("energy_price")
        if price and self._rates() is None and self.hass.states.get(price) is not None:
            hint("hint:rates", "The Energy dashboard's price is not used",
                 f"Home Assistant's Energy dashboard prices grid import with {price}, but HomePower has no prices. Use it?",
                 "rates_entity", price)
        if not s.away_entity and self.hass.states.async_all("person"):
            hint("hint:away", "Away mode could follow who is home",
                 "People are set up in Home Assistant. Use zone.home, so away mode is on while nobody is home?", "away_entity", "zone.home")
        items = [{"key": k, "ok": False, "title": t, "detail": d, "action": "set" if v else "tab", "target": "settings",
                  "setting": k2, "value": v} for k, t, d, k2, v in out]
        self._hints_cache = (key, items)
        return items

    # ------------------------------------------------------------------ the Insights view

    def _avg_price(self, rates: RateTable | None, now: datetime) -> float | None:
        """The day's average import price (main units): over the next 24 hours' half-hours, else the price now."""
        if rates is None:
            return None
        slots = rates.slots_between(now, now + timedelta(hours=24))
        secs = sum((x.end - x.start).total_seconds() for x in slots)
        if secs > 0:
            return to_main_units(sum(x.price * (x.end - x.start).total_seconds() for x in slots) / secs, self._unit(rates))
        return cast("float | None", self._price_now(rates, now))

    def _sized_view(self, now: datetime, rates: RateTable | None) -> dict[str, Any] | None:
        """The overnight charge the next day needs (#258), against the levels the batteries have really reached lately."""
        today = now.strftime("%Y-%m-%d")
        levels = self.nights.levels(today)
        after = rates.after_main_window(now) if rates is not None else None
        if after is None:
            return {"needs": "cheap_hours", "levels": levels}
        end, hours = after
        use = self._usage_wh(end, hours)
        cap = sum(a_.config.caps.capacity_wh for a_ in self.adapters) / 1000
        floor = round(sum(self._floor_pct(a_) * a_.config.caps.capacity_wh for a_ in self.adapters) / (cap * 1000)) if cap else 0
        given = self._given()
        solar = self._forecast_by_day(now).get(end.date().isoformat())
        s = self.settings
        target = sized_target(None if use is None else use / 1000, solar, s.engine.forecast_share, cap, floor, s.sized_margin_pct, given)
        held = round(max(0.0, levels["top_pct"] - target) / 100 * cap, 1) if levels and target is not None else None
        return {"from": end.isoformat(), "hours": round(hours, 1), "use_kwh": None if use is None else round(use / 1000, 1),
                "solar_kwh": None if solar is None else round(solar, 1), "share": s.engine.forecast_share, "margin_pct": s.sized_margin_pct,
                "given_pct": round(100 * given),
                "floor_pct": floor, "target_pct": target, "levels": levels, "held_kwh": held,
                "goal_follows": any(g.enabled and g.auto_target for g in self.goals),
                "controlled": any(a_.config.extra.get("control_enabled", True) and len(a_.config.caps.supported_modes) > 1 for a_ in self.adapters)}

    def _base_load_view(self, now: datetime, rates: RateTable | None) -> dict[str, Any] | None:
        names = {s["socket_id"]: s.get("name") or s["socket_id"] for s in self._house_sockets()}
        b = self.nights.base_load(now.strftime("%Y-%m-%d"), now.hour, list(names))
        if b is None:
            return None
        price = self._avg_price(rates, now)
        rows = [{"name": names[k], "w": w, "year": yearly_cost(w, price)} for k, w in sorted(b["sockets"].items(), key=lambda x: -x[1])]
        risen = self.nights.risen(now.strftime("%Y-%m-%d"), now.hour)
        return {**b, "sockets": rows, "unmetered_year": yearly_cost(b["unmetered_w"], price), "house_year": yearly_cost(b["house_w"], price),
                "price": price, "risen": None if risen is None else {"now_w": risen[0], "before_w": risen[1]}}

    def unmetered_w(self) -> int | None:
        """The always-on load no socket measures (the unmetered sensor), with Settings > always-on load on."""
        if not self.settings.base_load_watch:
            return None
        now = dt_util.now()
        names = [s["socket_id"] for s in self._house_sockets()]
        b = self.nights.base_load(now.strftime("%Y-%m-%d"), now.hour, names)
        return None if b is None else int(b["unmetered_w"])

    def _lifetime_out(self, did: str, act: Actual | None) -> tuple[float | None, bool]:
        """The battery's lifetime energy out (kWh) and whether it is its own counter (else HomePower's count)."""
        if act is not None and act.own_kwh:
            return float(act.own_kwh[1]), True
        return self.meter.get(f"bat:{did}_out"), False

    def _warranty_view(self, now: datetime) -> dict[str, Any]:
        """Each battery with warranty terms (#291): its limits, how much is used and when each would be reached."""
        from .core.warranty import status

        from .core.baddata import who_is

        names = {a.config.device_id: a.config.name for a in self.adapters}
        today, out, unmatched = now.date(), {}, []
        for t in self.settings.warranty:
            did = who_is(t.who, names)
            if did is None:
                unmatched.append(t.who)
                continue
            a = next(x for x in self.adapters if x.config.device_id == did)
            kwh, own = self._lifetime_out(did, self.shown_actuals().get(did))
            rate = self.out_log.rate(did if own else f"{did}|hp", today.isoformat())
            out[did] = {"limits": status(t, today, kwh, a.config.caps.capacity_wh, rate), "own_counter": own,
                        "out_kwh": None if kwh is None else round(kwh, 1), "rate_kwh_day": None if rate is None else round(rate, 2)}
        return {"batteries": out, "unmatched": unmatched}

    def advice_view(self, now: datetime, rates: RateTable | None) -> dict[str, Any]:
        """What the Insights tab shows of the advice: only the parts switched on."""
        s, out = self.settings, cast("dict[str, Any]", {})
        today = now.strftime("%Y-%m-%d")
        try:
            if s.losses_report:
                out["losses"] = {a.config.device_id: v for a in self.adapters if (v := self.losses.view(a.config.device_id, today))}
                out["efficient_first"] = s.efficient_first
            if s.warranty:
                out["warranty"] = self._warranty_view(now)
            if s.power_eff_report:
                out["power_eff"] = {a.config.device_id: v for a in self.adapters if (v := self.power_eff.view(a.config.device_id))}
                out["power_eff_first"] = s.power_eff_first
            if s.peak_import_watch:
                out["peak_import"] = self.peak_import.view()
            if s.sized_charge:
                out["sized"] = self._sized_view(now, rates)
            if s.base_load_watch:
                out["base_load"] = self._base_load_view(now, rates)
            if s.appliance_extras and s.appliance_energy_entities:
                out["runs"] = {e: {"name": (st.attributes.get("friendly_name") if (st := self.hass.states.get(e)) is not None else None) or e,
                                   **self.appliance_runs.view(e)} for e in s.appliance_energy_entities}
            if self.frost_view:
                out["frost"] = self.frost_view
            if s.outage_calendar or s.dno_prepare:
                out["outage"] = self._outage()
            if s.storm_number_entity:
                out["storm"] = {"entity": s.storm_number_entity, "value": self._storm_value(), "on": self._storm_number_on(),
                                "below": s.storm_below, "above": s.storm_above}
            out.update(self.extras_view(now, rates))
        except Exception:  # noqa: BLE001 - part of the live view, which must always be sent
            _LOGGER.debug("advice view failed", exc_info=True)
        return out


def _num_attr(v: Any) -> float | None:
    try:
        return _real(v)
    except (TypeError, ValueError):
        return None
