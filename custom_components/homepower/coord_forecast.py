"""Solar forecast, room left for solar, the dull-day reserve and the cold-weather target.

Part of HomePowerCoordinator (coordinator.py), kept in its own file so each file has one concern: the methods
run on the coordinator itself and use its state."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast, overload

import sys
import time as _time
from collections.abc import Callable
from datetime import date, datetime, timedelta

from homeassistant.util import dt as dt_util

from .core.meter import in_kwh
from .core.engine import own_charge_limit
from .core.models import Actual
from .core.rates import RateTable
from .core.solar_forecast import compare_days, compare_hours, hours_by_day, remaining_kwh, spread_day, sun_between
from .core.weather import BASE_C, cold_extra_wh, day_delta_wh, parse_open_meteo, pick_tomorrow, recent_degree_days, to_celsius
from .core.forecast_trust import learn
from .core.solar_room import SolarDay, charge_ceiling_pct, split_by_capacity
from .coord_base import ASK_AGAIN_S, _LOGGER, FORECAST_PLATFORMS, _real, answer

FORECAST_LATE_H = 3         # until this hour a forecast sensor not refreshed since midnight still speaks of the day before (#1345)
SENSOR_TEMP = "forecast sensor"

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .adapters.base import DeviceAdapter
    from .core.insights import DailyStats
    from .core.insights import UsageHistory
    from .core.settings import AppSettings
    from .core.solar_forecast import SolarForecastLog
    from .core.weather import ColdModel
    from .core.weather import TempLog
    from .manager import HomePowerManager


class ForecastMixin:
    if TYPE_CHECKING:    # used here but defined on the class this is mixed into: declared for the type checker only
        _fc_at: Any
        _fc_learnt: tuple[str, dict[str, Any]] | None
        _full_due: Any
        _fc_cache: dict[str, list[str]]
        _solar_busy: Any
        _solar_at: Any
        _solar_pruned: Any
        _weather_busy: Any
        _weather_at: Any
        _away_long: Any
        _event_state: dict[str, Any]
        _has_solar: Any
        _dispatching: Any
        _takes_other_solar: Any
        profile: Any
        adapters: list[DeviceAdapter]
        bad_data: Any
        cold_model: ColdModel
        daily: DailyStats
        hass: HomeAssistant
        manager: HomePowerManager
        settings: AppSettings
        solar_log: SolarForecastLog
        temp_log: TempLog
        usage: UsageHistory

    def _forecast_entities(self) -> dict[str, list[str]]:
        """Forecast.Solar / Solcast sensors for today's and tomorrow's generation: all planes / sites of ONE of them, to be
        added up. With both installed, Forecast.Solar is used: adding the two would count the same panels twice."""
        if _time.monotonic() - self._fc_at < 60:
            return self._fc_cache
        by_platform: dict[str, dict[str, list[str]]] = {}
        try:
            from homeassistant.helpers import entity_registry as er
            for e in er.async_get(self.hass).entities.values():
                ends = FORECAST_PLATFORMS.get(e.platform)
                if not ends or e.domain != "sensor" or e.disabled_by:
                    continue
                uid = str(e.unique_id or "")
                got = by_platform.setdefault(e.platform, {"today": [], "tomorrow": []})
                if uid.endswith(ends[0]):
                    got["today"].append(e.entity_id)
                elif uid.endswith(ends[1]):
                    got["tomorrow"].append(e.entity_id)
        except Exception as err:  # noqa: BLE001 - registry unavailable: nothing found
            _LOGGER.debug("forecast lookup failed: %s", err)
        found: dict[str, list[str]] = {"today": [], "tomorrow": []}
        self.forecast_source = None                             # (a forecast integration removed since is not still named)
        for platform in FORECAST_PLATFORMS:                     # in order of preference
            plat = by_platform.get(platform)
            if plat and (plat["today"] or plat["tomorrow"]):
                found = plat
                self.forecast_source = platform
                break
        self._fc_cache, self._fc_at = found, _time.monotonic()
        return found

    async def _refresh_solar_hours(self) -> None:
        """Every 15 minutes: the expected solar energy for each hour, from the forecast integration's energy platform (what
        Home Assistant's Energy dashboard draws its forecast from). The first integration in FORECAST_PLATFORMS that gives
        an answer is used, all its planes / sites added up: when only some answer, the last whole figures are kept."""
        if self._solar_busy or _time.monotonic() - self._solar_at < 900:
            return
        self._solar_busy, self._solar_at = True, _time.monotonic()
        try:
            from homeassistant.config_entries import ConfigEntryState
            from homeassistant.loader import async_get_integration

            tz = dt_util.now().tzinfo
            starting = False         # a forecast integration being set up or reloaded: what there was stands for now
            for domain in FORECAST_PLATFORMS:
                wanted = [e for e in self.hass.config_entries.async_entries(domain) if not e.disabled_by and e.source != "ignore"]
                entries = [e for e in wanted if e.state is ConfigEntryState.LOADED]
                if not entries:
                    starting = starting or any(e.state in (ConfigEntryState.NOT_LOADED, ConfigEntryState.SETUP_IN_PROGRESS,
                                                           ConfigEntryState.SETUP_RETRY, ConfigEntryState.UNLOAD_IN_PROGRESS)
                                               for e in wanted)
                    continue
                try:
                    platform = await (await async_get_integration(self.hass, domain)).async_get_platform("energy")
                    fetch = platform.async_get_solar_forecast
                except Exception:  # noqa: BLE001 - an integration without an energy platform: its sensors still work
                    _LOGGER.debug("%s has no hourly solar forecast", domain, exc_info=True)
                    continue
                # Forecast.Solar keyed each hour by its END until Home Assistant added energy_by_period_start: on those
                # releases (and so in their own Energy dashboard) the forecast would land an hour late.
                by_end = domain == "forecast_solar" and not hasattr(
                    sys.modules.get("homeassistant.components.forecast_solar.coordinator"), "energy_by_period_start")
                total: dict[str, list[float]] = {}
                whole = len(entries) == len(wanted)
                failed = False
                for e in entries:
                    try:
                        data = await answer(fetch(self.hass, e.entry_id))
                    except Exception:  # noqa: BLE001 - one plane failing must not stop the refresh
                        _LOGGER.debug("solar forecast from %s failed", domain, exc_info=True)
                        data, failed = None, True
                    found = hours_by_day(data.get("wh_hours") if isinstance(data, dict) else None, tz, by_end)
                    whole = whole and bool(found)
                    for day, hours in found.items():
                        acc = total.setdefault(day, [0.0] * 24)
                        for i, v in enumerate(hours):
                            acc[i] += v
                if (total or failed) and not whole:
                    self._solar_at -= 840                 # try again in a minute (a fetch that failed keeps what there was too)
                    return
                if total:
                    self.solar_hours = total
                    return
            if starting:
                self._solar_at -= 840                     # try again in a minute, keeping what there was
                return
            self.solar_hours = {}
        except Exception:  # noqa: BLE001 - a background task: an error must not escape as "Task exception was never retrieved"
            _LOGGER.debug("hourly solar forecast refresh failed", exc_info=True)
        finally:
            self._solar_busy = False

    def _note_solar(self, now: datetime) -> None:
        """Each cycle: today's forecast total (kept as first seen) and the latest hourly profiles, for forecast-vs-actual."""
        today = now.date().isoformat()
        fc = self._forecast_as_given(now)       # kept as given, to be compared with what really came
        total = fc.get(today)
        if total is None and self.solar_hours.get(today):
            total = sum(self.solar_hours[today])
        self.solar_log.note_total(today, total)
        for day, hours in self.solar_hours.items():
            if day >= today:          # today's hours already started stay as last forecast before they began
                self.solar_log.note_hours(day, hours, now.hour + 1 if day == today else 0)      # (this hour has begun, #735)
        if self._solar_pruned != today:
            self.solar_log.prune(today)
            self._solar_pruned = today

    def solar_view(self, now: datetime) -> dict[str, Any] | None:
        """Today's solar forecast for the Overview (None when no forecast is set up). Never raises: it is part of the live
        view, which must always be sent."""
        try:
            return self._solar_view(now)
        except Exception:  # noqa: BLE001
            _LOGGER.debug("solar forecast view failed", exc_info=True)
            return None

    def _solar_view(self, now: datetime) -> dict[str, Any] | None:
        today, tomorrow = now.date().isoformat(), (now.date() + timedelta(days=1)).isoformat()
        fc, hours = self._forecast_by_day(now), self.solar_hours.get(today)
        total = fc.get(today)
        if total is None and hours:
            total = round(self._used_kwh(sum(hours)), 2)
        if total is None and fc.get(tomorrow) is None:
            return None
        measured = bool(self.manager.pv_seen)
        return {"today_kwh": None if total is None else round(total, 2),
                "tomorrow_kwh": None if fc.get(tomorrow) is None else round(fc[tomorrow], 2),
                "remaining_kwh": remaining_kwh([self._used_kwh(h) for h in hours] if hours else None, now),
                "so_far_kwh": round((self.daily.days.get(today) or {}).get("pv", 0.0), 2) if measured else None,
                "source": self.forecast_source, "use_pct": self.forecast_pct(), "learnt": self.forecast_learnt()}

    def solar_comparison(self, days: int = 30, day: str | None = None) -> dict[str, Any]:
        """Forecast against the solar HomePower measured: the last `days` days, and one day hour by hour (today by default)."""
        now = dt_util.now()
        today = now.date().isoformat()
        day = day if day and day <= today else today
        measured = bool(self.manager.pv_seen)
        actual = {d: v.get("pv") for d, v in self.daily.days.items() if isinstance(v, dict)} if measured else {}
        hours = (self.solar_log.days.get(day) or {}).get("hours") or (self.solar_hours.get(day) if day == today else None)
        half = (self.usage.days.get(day) or {}).get("pv") if measured else None
        rows = compare_hours(hours, half)
        if day == today:
            for r in rows[now.hour + 1:]:
                r["actual"] = None              # hours still to come have nothing measured yet (not "0 kWh")
        return {"days": compare_days(self.solar_log, actual, today, days), "day": day,
                "hours": rows, "measured": measured, "source": self.forecast_source, "use_pct": self.forecast_pct()}

    def _kwh(self, entity_id: str) -> float | None:
        st = self.hass.states.get(entity_id)
        if st is None:
            return None
        try:
            v = _real(st.state)
        except (AttributeError, TypeError, ValueError):
            return None
        return in_kwh(v, st.attributes.get("unit_of_measurement"))

    def forecast_learnt(self) -> dict[str, Any] | None:
        """What the panels gave of the forecast lately (core/forecast_trust.py, #1445), worked out once a day; None with the option off."""
        if not getattr(self.settings, "forecast_learn", False):
            return None
        today = dt_util.now().date().isoformat()
        if self._fc_learnt is None or self._fc_learnt[0] != today:
            if not self.manager.pv_seen:                # (no solar seen yet: asked again, not kept for the day, #1448)
                return learn({}, today)
            # (not a day the user marked as bad data for a battery with panels)
            rows = {d: (self.solar_log.forecast_total(d), (v or {}).get("pv")) for d, v in self.daily.days.items()
                    if not any(self.bad_data.day(did, d) for did in self.manager.pv_seen)}
            self._fc_learnt = (today, learn(rows, today))
        return self._fc_learnt[1]

    def forecast_pct(self) -> int:
        """How much of the solar forecast to count on: what was learnt, else (or until there is enough to go by) as typed."""
        got = self.forecast_learnt()
        return self.settings.forecast_use_pct if got is None or got["pct"] is None else int(got["pct"])

    @overload
    def _used_kwh(self, kwh: float) -> float: ...
    @overload
    def _used_kwh(self, kwh: None) -> None: ...

    def _used_kwh(self, kwh: float | None) -> float | None:
        """A forecast figure as HomePower counts on it (Settings > Solar forecast: how much of the forecast to use)."""
        pct = self.forecast_pct()
        return kwh if kwh is None or pct == 100 else round(kwh * pct / 100, 4)

    def _forecast_by_day(self, now: datetime) -> dict[str, float]:
        """The forecast to plan with: {day: kWh} for today and tomorrow, after the user's percentage."""
        return {day: self._used_kwh(v) for day, v in self._forecast_as_given(now).items()}

    def _since_midnight(self, entity: str, now: datetime) -> bool:
        """Has this sensor been refreshed today? Until then "today" and "tomorrow" are still those of the day before (#1345)."""
        st = self.hass.states.get(entity)
        at = getattr(st, "last_reported", None) or getattr(st, "last_updated", None)
        return at is None or at.astimezone(now.tzinfo).date() >= now.date()

    def _forecast_as_given(self, now: datetime) -> dict[str, float]:
        """Solar forecast kWh for today and tomorrow. The sensor picked in Settings is "tomorrow"; what it said yesterday
        is remembered as today's. Otherwise Forecast.Solar / Solcast are found by themselves."""
        today, tomorrow = now.date().isoformat(), (now.date() + timedelta(days=1)).isoformat()
        out: dict[str, float] = {}

        def rolled(e: str) -> bool:         # (Forecast.Solar's are refreshed once an hour: at 00:30 its "today" was yesterday, #1345)
            return now.hour >= FORECAST_LATE_H or self._since_midnight(e, now)
        if (v := self._forecast_kwh()) is not None:
            out[tomorrow if rolled(self.settings.forecast_entity) else today] = v
        found = self._forecast_entities()
        for day, key in ((today, "today"), (tomorrow, "tomorrow")):
            vals = [self._kwh(e) for e in found[key]]
            if not all(rolled(e) for e in found[key]):
                continue            # what was last said of today yesterday stands (below)
            # every plane / site or nothing: some of them added up would pass for the whole day's solar
            if vals and day not in out and None not in vals:
                out[day] = sum(cast("list[float]", vals))     # none of them is None (checked just above)
        mem = self.manager.forecast_days
        for day in (today, tomorrow):
            if out.get(day) is not None and mem.get(day) != out[day]:
                mem[day] = out[day]
                for k in [k for k in mem if k < today]:
                    del mem[k]
        # a plane missing for the moment: the last whole figure stands (today's also when there is no sensor for it at all)
        for day, key in ((today, "today"), (tomorrow, "tomorrow")):
            if day not in out and day in mem and (day == today or found[key] or self.settings.forecast_entity):
                out[day] = mem[day]
        return out

    def _sun(self, day: date) -> tuple[datetime, datetime] | None:
        """Sunrise and sunset at the home location on a date (what the Sun integration shows, worked out the same way). Kept:
        it is asked for some eight times a cycle, and only the date, the home's place or its time zone changes it (#907)."""
        c = self.hass.config
        key = (day, c.latitude, c.longitude, c.elevation, dt_util.DEFAULT_TIME_ZONE)
        kept: dict[Any, tuple[datetime, datetime]] = self.__dict__.setdefault("_suns", {})
        if key in kept:
            return kept[key]
        try:
            from homeassistant.const import SUN_EVENT_SUNRISE, SUN_EVENT_SUNSET
            from homeassistant.helpers.sun import get_astral_event_date
            rise = get_astral_event_date(self.hass, SUN_EVENT_SUNRISE, day)
            sset = get_astral_event_date(self.hass, SUN_EVENT_SUNSET, day)
        except Exception:  # noqa: BLE001 - no location / polar day: no solar day
            return None
        if rise is None or sset is None:
            return None
        if len(kept) >= 12:
            kept.clear()
        kept[key] = dt_util.as_local(rise), dt_util.as_local(sset)
        return kept[key]

    def _learnt_base_load(self, sunrise: datetime, sunset: datetime) -> int | None:
        """The house's average use between sunrise and sunset on that kind of day (weekday / weekend), from what HomePower has
        recorded (core/insights.LoadProfile); None until every half-hour of it has been seen on enough days."""
        hours = (sunset - sunrise).total_seconds() / 3600
        if hours <= 0:
            return None
        wh = self.profile.expected_wh(sunrise, hours)
        return None if wh is None else int(round(wh / hours))

    def _solar_ceilings(self, now: datetime, actuals: dict[str, Actual], rates: RateTable | None) -> dict[str, int]:
        """For batteries with panels, and those that soak up solar from another inverter (_takes_other_solar): the highest
        charge to reach before the cheap rate ends so that the coming day's solar, less the base load, never takes them over
        100% (see core/solar_room.py). Without a forecast solar counts as zero and nothing is capped."""
        s = self.settings
        info: dict[str, Any] = {"enabled": s.solar_room, "base_load_w": s.base_load_w, "base_load_typed_w": s.base_load_w, "batteries": {},
                                "base_load_used": "typed"}
        self.solar_room = info
        try:      # the learnt base load is shown (Settings) whether or not anything below gets as far as using it
            nxt = self._sun(now.date())
            if nxt is not None and now >= nxt[1]:
                nxt = self._sun(now.date() + timedelta(days=1))
            info["base_load_learnt_w"] = self._learnt_base_load(nxt[0], nxt[1]) if nxt is not None else None
        except Exception:  # noqa: BLE001 - only a figure to show
            info["base_load_learnt_w"] = None
        cfgs = {a.config.device_id: a.config for a in self.adapters}
        other = self._takes_other_solar(actuals)
        solar = {did: cfgs[did] for did in cfgs if self._has_solar(cfgs[did]) or did in other}
        info["solar_batteries"] = [cfgs[d].name for d in solar]
        info["other_solar_batteries"] = [cfgs[d].name for d in solar if d in other and not self._has_solar(cfgs[d])]
        if not s.solar_room or not solar:
            return {}
        windows = bool(rates and rates.windows)
        # charging stops when the cheap rate ends: the window under way, or else the next one (the charge still to come). Outside
        # one, "now" made the evening's use count as room and the Diagnostics read "charging ends" at the time of reading; a
        # running Intelligent Octopus dispatch charges now, so it ends about now
        t0 = (cast(RateTable, rates).next_cheap_end(now) if windows and not self._dispatching() else None) or now
        sun = self._sun(t0.date())
        if sun is not None and t0 >= sun[1]:
            sun = self._sun(t0.date() + timedelta(days=1))
        fc = self._forecast_by_day(now)
        if sun is None:
            info["missing"] = "sun"
            return {}
        day = sun[0].date().isoformat()
        forecast = fc.get(day)
        info.update({"day": day, "sunrise": sun[0].strftime("%H:%M"), "sunset": sun[1].strftime("%H:%M"),
                     "charge_ends": t0.strftime("%H:%M"), "forecast_kwh": None if forecast is None else round(forecast, 2)})
        if forecast is None:
            info["missing"] = "forecast"
            return {}
        online = {did: act for did, act in actuals.items() if act.online and did in cfgs}
        solar_share = split_by_capacity(forecast, {d: cfgs[d].caps.capacity_wh for d in solar})
        learnt = self._learnt_base_load(sun[0], sun[1])
        info["base_load_learnt_w"] = learnt
        use_learnt = s.base_load_auto and learnt is not None
        base_w = learnt if use_learnt and learnt is not None else s.base_load_w
        info["base_load_w"], info["base_load_used"] = base_w, "learnt" if use_learnt else "typed"
        base_share = split_by_capacity(base_w / 1000, {d: cfgs[d].caps.capacity_wh for d in online})

        def battery_pays(t: datetime) -> bool:
            return not (windows and cast(RateTable, rates).in_cheap_window(t.time()))

        out: dict[str, int] = {}
        for did, cfg in solar.items():
            cap_kwh = cfg.caps.capacity_wh / 1000
            pct = charge_ceiling_pct(cap_kwh, max(cfg.caps.min_soc, self.manager.kept_back(did)), t0, SolarDay(sun[0], sun[1], solar_share[did]),
                                     base_share.get(did, 0.0), battery_pays, own_charge_limit(actuals[did]) or 100 if did in actuals else 100)
            info["batteries"][did] = {"name": cfg.name, "solar_kwh": round(solar_share[did], 2), "ceiling": pct}
            if pct < 100 and self._full_due(did, now):       # overdue a full charge (#360): no room kept, so it gets there
                info["batteries"][did]["full_due"] = True
            elif pct < 100:
                out[did] = pct
        return out

    def _sun_ahead(self, now: datetime) -> Callable[[datetime, float], float] | None:
        """The solar expected (Wh) in the hours from a time on, as HomePower counts on it: the hourly forecast, else the day's
        total spread between sunrise and sunset. None without a forecast for today or tomorrow."""
        hours = {day: [self._used_kwh(h) * 1000 for h in v] for day, v in self.solar_hours.items()}
        for day, kwh in self._forecast_by_day(now).items():
            if day not in hours and (sun := self._sun(date.fromisoformat(day))) is not None:
                hours[day] = spread_day(kwh, sun[0], sun[1])
        if not any(day >= now.date().isoformat() for day in hours):
            return None
        return lambda start, length: sun_between(hours, start, length)

    @staticmethod
    def _coming_solar_day(now: datetime) -> str:
        """The day whose sun is still to come: today before midday, tomorrow after it (the night and morning ahead)."""
        return (now.date() if now.hour < 12 else now.date() + timedelta(days=1)).isoformat()

    def _sunsets(self, now: datetime) -> dict[str, datetime]:
        """Sunset today and the next two days (goals can be due up to 36 hours ahead)."""
        days = (now.date() + timedelta(days=i) for i in range(3))
        return {d.isoformat(): sun[1] for d in days if (sun := self._sun(d)) is not None}

    def _goal_forecast(self, now: datetime) -> float | None:
        """The coming day's forecast (today until sunset, then tomorrow), noted with each decision: the sensor picked in
        Settings or else Forecast.Solar / Solcast, after the user's percentage."""
        sunset = self._sunsets(now).get(now.date().isoformat())
        day = self._coming_solar_day(now) if sunset is None else (now.date() + timedelta(days=int(now >= sunset))).isoformat()
        return self._forecast_by_day(now).get(day)

    def _forecast_floor(self, now: datetime) -> int:
        """Settings > Backup: on a day forecast to be dull, batteries are not drained below a set charge. Before midday it
        is today's forecast that counts, after it tomorrow's (the night and morning ahead). No forecast, no floor."""
        s = self.settings
        self.forecast_floor = {}
        if not s.forecast_reserve_kwh:
            return 0
        fc = self._forecast_by_day(now)
        day = self._coming_solar_day(now)
        kwh = fc.get(day)
        low = kwh is not None and kwh < s.forecast_reserve_kwh
        self.forecast_floor = {"day": day, "forecast_kwh": None if kwh is None else round(kwh, 1), "below_kwh": s.forecast_reserve_kwh,
                               "pct": s.forecast_reserve_pct, "active": low}
        return s.forecast_reserve_pct if low else 0

    def _forecast_kwh(self) -> float | None:
        st = self.hass.states.get(self.settings.forecast_entity) if self.settings.forecast_entity else None
        if st is None:
            return None
        try:
            v = _real(st.state)
        except (AttributeError, TypeError, ValueError):
            return None
        return in_kwh(v, st.attributes.get("unit_of_measurement"))

    def _state_temp(self, entity: str) -> float | None:
        """A temperature (°C) from a sensor, or from a weather entity's current temperature."""
        st = self.hass.states.get(entity) if entity else None
        if st is None:
            return None
        attrs = getattr(st, "attributes", {}) or {}
        try:
            if str(entity).startswith("weather."):
                return to_celsius(_real(attrs["temperature"]), attrs.get("temperature_unit"))
            return to_celsius(_real(st.state), attrs.get("unit_of_measurement"))
        except (KeyError, TypeError, ValueError):
            return None

    def _observe_temp(self, now: datetime) -> None:
        """Remember today's outdoor temperature (from the sensor, else the weather entity) to learn how cold affects use. Not of
        days away: two weeks of an empty house in the cold, and there was no link left between the cold and the use (#1341)."""
        s = self.settings
        if self._away_long(now):
            self.temp_log.leave_out(str(self._event_state.get("away_since") or now.isoformat())[:10])
            return
        t = self._state_temp(s.temp_sensor_entity) if s.temp_sensor_entity else self._state_temp(s.weather_entity)
        if t is not None and -60 < t < 60:
            self.temp_log.add(now.strftime("%Y-%m-%d"), t)

    async def _fetch_json(self, url: str) -> dict[str, Any] | None:
        from homeassistant.helpers.aiohttp_client import async_get_clientsession

        from aiohttp import ClientTimeout


        async with async_get_clientsession(self.hass).get(url, timeout=ClientTimeout(total=15)) as resp:
            return await resp.json(content_type=None) if resp.status == 200 else None

    async def _tomorrow_temp(self, tomorrow: date) -> tuple[float | None, str]:
        """The coming day's mean temperature (°C) and where it came from: the weather entity, then a sensor, then (only if switched on) Open-Meteo."""
        s, tz = self.settings, dt_util.now().tzinfo
        if s.weather_entity:
            # the forecast comes in the weather entity's own unit, which may be set apart from Home Assistant's
            wst = self.hass.states.get(s.weather_entity)
            unit = (wst.attributes.get("temperature_unit") if wst is not None else None) or getattr(self.hass.config.units, "temperature_unit", "°C")
            for kind in ("daily", "hourly"):
                try:
                    reply = await answer(self.hass.services.async_call("weather", "get_forecasts", {"entity_id": s.weather_entity, "type": kind},
                                                                       blocking=True, return_response=True))
                    resp = cast("dict[str, Any]", reply or {})     # anything else fails below and the next source is tried
                    t = pick_tomorrow(resp.get(s.weather_entity, {}).get("forecast", []), tomorrow, tz, unit)
                    if t is not None:
                        return t, f"weather entity ({kind})"
                except Exception:  # noqa: BLE001 - this entity may not support that forecast type: try the next source
                    _LOGGER.debug("weather forecast (%s) unavailable", kind, exc_info=True)
        if s.forecast_temp_entity:
            if (last := self._temp_last) is not None and last[0][0] == tomorrow == dt_util.now().date() and last[2] == SENSOR_TEMP:
                return last[1], last[2]        # (the sensor is on the next day by now: what it said of this one before midnight stands)
            t = self._state_temp(s.forecast_temp_entity)
            if t is not None:
                return round(t, 1), SENSOR_TEMP
        if s.weather_online:
            try:   # the home's location is rounded to about 10 km before it leaves Home Assistant
                lat, lon = round(self.hass.config.latitude, 1), round(self.hass.config.longitude, 1)
                data = await self._fetch_json("https://api.open-meteo.com/v1/forecast?latitude=%s&longitude=%s&daily=temperature_2m_max,temperature_2m_min"
                                              "&forecast_days=3&timezone=auto" % (lat, lon))
                t = parse_open_meteo(data or {}, tomorrow)
                if t is not None:
                    return t, "Open-Meteo"
            except Exception:  # noqa: BLE001 - optional source
                _LOGGER.debug("Open-Meteo unavailable", exc_info=True)
        return None, ""

    _temp_last: tuple[Any, float, str] | None = None        # (day and sources, °C, where from): tomorrow's temperature last read

    async def _refresh_weather(self) -> None:
        """Hourly: the coming day's temperature (today's until midday: the night charge is for the day it ends in, #1346), how the house responds to cold, and the extra energy that implies."""
        s = self.settings
        if self._weather_busy or _time.monotonic() - self._weather_at < 3600 or not (
                s.weather_boost or s.temp_load or s.weather_entity or s.temp_sensor_entity):
            return
        self._weather_busy, self._weather_at = True, _time.monotonic()
        try:
            now = dt_util.now()
            today = now.strftime("%Y-%m-%d")
            self.cold_model.fit(self.temp_log, self.usage.days, today)
            tomorrow_c, source, today_ = None, "", self._coming_solar_day(now) == today
            if s.weather_boost or s.temp_load:
                day = now.date() if today_ else (now + timedelta(days=1)).date()
                tomorrow_c, source = await self._tomorrow_temp(day)
                key = (day, s.weather_entity, s.forecast_temp_entity, s.weather_online)
                if tomorrow_c is not None:
                    self._temp_last = (key, tomorrow_c, source)
                else:                       # no answer now: what was last said of that day stands, and it is asked again soon (#851)
                    self._weather_at -= 3600 - ASK_AGAIN_S
                    if self._temp_last is not None and self._temp_last[0] == key:
                        _, tomorrow_c, source = self._temp_last
            recent = recent_degree_days(self.temp_log, today)
            extra = cold_extra_wh(self.cold_model.k, tomorrow_c, recent)
            if not s.weather_boost:
                status = "off"
            elif tomorrow_c is None:
                status = "no forecast temperature: pick a weather entity or sensor"
            elif self.cold_model.k is None and self.cold_model.r is not None:
                status = f"no clear link between the cold and your use in {self.cold_model.days} days: nothing is added"
            elif self.cold_model.k is None:
                status = (f"still learning how cold affects your use ({self.cold_model.days} usable day{'' if self.cold_model.days == 1 else 's'}; needs 7 with a spread of "
                          "temperatures and an outdoor temperature sensor or weather entity)")
            elif extra <= 0:
                status = f"{'today' if today_ else 'tomorrow'} is not colder than lately: no change"
            else:
                status = "raising the overnight target"
            lately = None if recent is None else round(BASE_C - recent, 1)
            self.weather = {"tomorrow_c": tomorrow_c, "today": today_, "source": source, "k_wh_per_degree": self.cold_model.k,
                            "days_learned": self.cold_model.days, "link": self.cold_model.r, "lately_c": lately,
                            "extra_wh": extra, "status": status, "day_delta_wh": day_delta_wh(self.cold_model.k, tomorrow_c, recent),
                            "note": f"{tomorrow_c:g} °C forecast vs about {lately:g} °C lately" if tomorrow_c is not None and lately is not None else ""}
        except Exception:  # noqa: BLE001 - weather is an extra: it must never disturb control
            _LOGGER.debug("weather refresh failed", exc_info=True)
        finally:
            self._weather_busy = False
