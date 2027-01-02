"""Control loop: read batteries -> decide (core.engine) -> apply -> verify -> account -> alert."""
from __future__ import annotations
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any, cast

import asyncio
import sys
import time as _time
from collections import Counter, deque
from dataclasses import replace as _replace
from datetime import datetime, timedelta

from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .adapters.base import DeviceAdapter
from .const import DOMAIN, UPDATE_INTERVAL_S
from .core.alerts import AlertTracker
from .core.clock import later
from .core.cold import HeatWatch, ZeroSeen
from .core.energy import EnergyMeter, Ledger
from .core.dayplan import ROUND_TRIP
from .core.engine import A_LITTLE, NO_ROOM, OWN_HOLDS, DevIn, Result, World, compute, own_charge_limit
from .core.goals import Goal
from .core.models import Actual, Desired, Mode, heating_w
from .core.meter import MeterReader, possible
from .core.pv_health import PvHealth
from .core.capacity import CapacityLog
from .core.insights import RECENT_WEEKS, BatteryFigures, DailyStats, Diverter, GridEvents, Health, HealthTrend, LoadProfile, PlanLog, UsageHistory, combine, drop_impossible
from .core.rates import RateTable, to_main_units
from .core.report import charge_efficiency, startup_summary
from .core.steady import POWER_GAP_S, Steady
from .core.traces import CommandTrace
from .core.weather import ColdModel, TempLog
from .core.sanity import ChargeWatch, CommandBudget, HoldWatch, RateLearner, next_unconfirmed
from .core.grid_lag import BEHIND_S, GridLag
from .core.reconcile import Decision, decide, in_words, materially_different, power_change, relieves
from .core.schedule import ScheduleEntry
from .core.settings import AppSettings, build as build_settings, damaged as damaged_settings
from .core.solar_forecast import SolarForecastLog
from .core.zero_import import OWN_ZERO_DRIVERS
from .coord_base import (  # noqa: F401 - shared names, also re-exported from coordinator.py
    _LOGGER, BRIEF_S, READ_TIMEOUT_S, HANDBACK_TIMEOUT_S, APPLY_TIMEOUT_S, POWER_WAIT_S, PERSIST_EVERY_S, TARIFF_REFRESH_S,
    TARIFF_HISTORY_DAYS, FORECAST_PLATFORMS, GLOW_DOMAIN, KEEPALIVE_EVERY_S, OFFLINE_ALERT_AFTER_S, PROTECT_ALERT_AFTER_S,
    UNCONFIRMED_ALERT_AFTER, GRID_SLOW_AFTER_S, GRID_STALE_AFTER_S, ACTION_PAUSE, ACTION_HAND_BACK, FORCING_REASONS,
    REPAIR_KINDS, repair_id, DeviceStatus, x1_limits_take, x1_limits_keep, Snapshot, _PRIVATE_KEY, _real, MONEY_SAVED, MONEY_EXPORT,
    _cancelling, tell_limits_left,
)
from .coord_prices import PricesMixin
from .coord_alerts import AlertsMixin
from .coord_forecast import ForecastMixin
from .coord_reports import ReportsMixin
from .coord_inputs import InputsMixin
from .coord_meters import CoordMetersMixin
from .coord_sockets import CoordSocketsMixin
from .coord_trial import TrialMixin
from .coord_appliance import ApplianceMixin
from .coord_accounting import AccountingMixin
from .coord_advice import AdviceMixin
from .coord_extras import ExtrasMixin
from .coord_more import MoreMixin
from .coord_meteoalarm import WeatherWarningsMixin
from .coord_lightning import LightningMixin
from .coord_outage import OutageMixin
from .coord_powercuts import PowerCutsMixin
from .coord_updates import UpdatesMixin

FIRST_WAIT_S = 10.0       # the longest the first decisions wait for the prices, the forecast and the like (#815)
LET_GO_S = 600.0          # a battery whose memory wears with every order stays as it is for so long, once they come often (#1390)
LITTLE = 0.15             # a raise by less than this part is not worth a write for such a battery until it has been so for a while (#1400)
OFTEN = 6                 # up to so many times an hour a battery may be held, or its power lowered, before it stays so a while (#1390)
OBEYS_IN_S = 30.0         # within this a battery has carried out an order: until then its power may be from before it (#1384)
HEAT_SHOWS_W = 100.0      # a cold battery asked to heat itself is doing something with it: charging or heating at this much (#689)

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

    from .adapters.direct import DirectAdapter
    from .core.models import DeviceConfig
    from .core.reconcile import Diff
    from .manager import HomePowerManager


def _stop(task: asyncio.Task[Actual]) -> None:
    """A read nobody waits for any more; one that has failed meanwhile is not reported as an error nobody looked at."""
    task.cancel()
    if task.done() and not task.cancelled():
        task.exception()


def _reports(act: Actual) -> str:
    return f"the battery reports {act.mode.value}" if act.mode else "the battery does not say its mode"


class HomePowerCoordinator(ApplianceMixin, TrialMixin, CoordMetersMixin, CoordSocketsMixin, InputsMixin, AccountingMixin, PricesMixin, AlertsMixin, ForecastMixin, ReportsMixin, AdviceMixin, ExtrasMixin, MoreMixin, UpdatesMixin, PowerCutsMixin, WeatherWarningsMixin, LightningMixin, OutageMixin, DataUpdateCoordinator[Snapshot]):
    def __init__(self, hass: HomeAssistant, config_entry: ConfigEntry[Any], manager: HomePowerManager, adapters: list[DeviceAdapter],
                 schedules: list[ScheduleEntry], goals: list[Goal]) -> None:
        super().__init__(hass, _LOGGER, config_entry=config_entry, name=DOMAIN,
                         update_interval=timedelta(seconds=UPDATE_INTERVAL_S))
        self.manager = manager
        self.adapters, self.schedules, self.goals = adapters, schedules, goals
        self.settings: AppSettings = build_settings({**config_entry.data, **config_entry.options})
        self._say_damaged({**config_entry.data, **config_entry.options})
        manager.set_live(self.settings.ecoflow_live)
        self.overrides: dict[str, tuple[Desired, datetime]] = self._load_overrides(getattr(manager, "overrides_data", None))   # manual "charge now" etc.: kept over a restart
        self.testing: set[str] = set()                              # batteries under a control test
        self.meter = EnergyMeter(manager.energy)
        # Solar energy used was added later than solar energy: what the panels gave before it was counted is remembered, so
        # the two are compared over the same time (else the whole history before it reads as solar that was not used).
        t = self.meter.totals
        t.setdefault("pv_used_from", max(0.0, t.get("pv_in", 0.0) - t.get("pv_used_in", 0.0)))
        self._meter = MeterReader()   # smart-meter sensors -> watts
        self._init_sockets(getattr(manager, "socket_log_data", None), getattr(manager, "socket_gaps_data", None))   # sockets: in-house power sensors (coord_sockets)
        self.meters: list[tuple[dict[str, Any], Any]] = []        # the smart meters (stored settings, reader): see set_meters
        self.meter_readings: dict[str, Any] = {}                    # each meter's last reading (core/meters.MeterReading)
        self._meter_good: dict[str, Any] = {}                       # each meter's last good reading and when (see _read_meters)
        self.solar_ext_w: float | None = None                       # solar measured outside the batteries (meters, Anker 10004)
        self.solar_ext_source = ""
        self.grid_source_key = ""                                   # which source the grid reading came from (see _grid_w)
        self.grid_silent: list[str] = []                            # grid sources set up but with no reading just now (#536)
        self.grid_silent_tab = ""                                   # the panel tab the first of them is set up on (#539)
        from .glow_local import GlowLocal
        self.glow_local = GlowLocal()                               # a Glow display's live readings over local MQTT
        self._grid_names: dict[str, str] = {}                      # names of the whole-house grid readings compared (coord_alerts)
        self._alert_msgs: dict[str, str] = {}                      # each alert's last message (shown again when unsilenced)
        self.grid_mirror: set[str] = set()                          # grid-disagreement pairs that are mirror images (coord_alerts)
        self._tariff = None           # cheap window learnt from the rates sensor's history
        self._tariff_key: tuple[str, Any] | None = None
        self._tariff_checked, self._tariff_busy = 0.0, False
        # the tariff's levels and times as the price history shows them (the IHD tab, #280)
        self.tariff_bands: dict[str, Any] | None = None
        self._bands_for, self._bands_at, self._bands_busy = "", 0.0, False
        self._glow_cache: dict[str, str] = {}
        self._glow_at = -1e9
        self._fc_cache: dict[str, list[str]] = {}
        self._fc_at = -1e9
        self.solar_room: dict[str, Any] = {}       # the room-for-solar working, shown in the panel
        self.ledger = Ledger(manager.ledger_days, manager.ledger_stores)
        if manager.ledger_stores is None:
            # Saved by a version that booked charging cost when charging: today's figure would count last night's
            # charging twice (once then, once as it is used), so today starts again under the new method.
            self.ledger.days.pop(dt_util.now().strftime("%Y-%m-%d"), None)
        self.profile = LoadProfile(manager.profile_data)   # the household's usual load by time of day
        self.usage = UsageHistory(manager.usage_data)          # grid import/export per half-hour, for the tariff comparison
        self.daily = DailyStats(manager.daily_data)         # self-consumption / cheap-rate share per day
        if wrong := drop_impossible(self.usage, self.daily):
            # The lifetime counter is not lowered (Home Assistant would read that as a reset and count it all again): what
            # was wrong is remembered, and left out of what the panel shows.
            self.meter.totals["pv_wrong"] = self.meter.totals.get("pv_wrong", 0.0) + wrong
            _LOGGER.warning("removed %.1f kWh of impossible solar readings from HomePower's own records", wrong)
        self._unsub_action: Callable[[], None] | None = hass.bus.async_listen("mobile_app_notification_action", self._on_action)
        self.startup_note: str | None = None
        self.temp_log = TempLog((manager.weather_data or {}).get("temps"))       # outdoor temperature per day
        self.cold_model = ColdModel((manager.weather_data or {}).get("model"))   # extra use per degree of cold
        self.weather: dict[str, Any] = {}                                                  # tomorrow's temperature and what it means, for the panel
        self._weather_at, self._weather_busy = -1e9, False
        self._carbon_checked, self._carbon_busy = -1e9, False
        self._carbon_online: list[Any] = []                 # National Grid ESO's carbon forecast, when switched on
        self._logged_failures: dict[str, tuple[str, float]] = {}   # see _log_failure
        # Sending commands and handing back never overlap: a hand-back waits for the commands already going out, so none of
        # them can land after it. Once closing (unload, reload, shutdown) no cycle sends anything again.
        self._send_lock_obj: asyncio.Lock | None = None
        self._closing = False
        self.leaving: Counter[str] = Counter()      # batteries being deleted, or whose control is being switched off: sent nothing (#742)
        self.solar_log = SolarForecastLog(getattr(manager, "solar_forecast_data", None))   # forecast per day, for forecast vs actual
        self.solar_hours: dict[str, list[float]] = {}    # latest hourly solar forecast (kWh per local hour) by day
        self.forecast_source: str | None = None          # which forecast integration is used
        self._solar_at, self._solar_busy, self._solar_pruned = -1e9, False, ""
        self._started = False
        self._began = _time.monotonic()   # a battery not read since start-up counts its failed reads from here
        self._epoch = _time.time() - self._began       # see _wall
        self._read_fails: dict[str, str] = {}   # why a battery's read last ended in an error or ran out of time (_read)
        self._slow_fail: set[str] = set()         # batteries whose last read failed and took longer than BRIEF_S (#1020)
        self._reading: dict[str, tuple[DeviceAdapter, asyncio.Task[Actual], float]] = {}     # their reads still under way
        self._read_said: dict[tuple[str, str], float] = {}       # (battery, kind of error) -> when it was last logged as a warning
        self._start_slow: set[str] = set()        # batteries whose first read after the start ran out of time: said at info (#646)
        self.rate_learner = RateLearner(manager.charge_rates)   # real charge rate of batteries that pick their own
        self.budget = CommandBudget(data=getattr(manager, "budget_data", None))                       # daily cap on commands to cloud batteries
        self._steady = Steady()                             # the readings decided with: no flicker, no short gaps (#1184, #1185)
        self._grid_last: tuple[float, tuple[float | None, float, float]] | None = None     # the last grid reading and its _grid_taken (#1185)
        self.zero_seen = ZeroSeen()                         # a temperature of 0 °C that is a real one (#994)
        self.heat_watch = HeatWatch()                        # cold batteries asked to heat themselves (#689)
        self.charge_watch = ChargeWatch()                    # told to charge but nothing happens
        self.hold_watch = HoldWatch()                        # told to hold but goes on discharging (#1196)
        self.traces = CommandTrace(manager.trace_data)       # what happened after each command to EcoFlow batteries
        self.plan_log = PlanLog(manager.plan_log_data)       # planned against actual power per half hour
        from .core.shadow import ShadowLog
        self.shadow = ShadowLog(getattr(manager, "shadow_data", None))   # what control of a monitor-only battery would have done
        self.shadow_wants: dict[str, Desired] = {}
        from .core.firmware import FirmwareLog
        self.firmware = FirmwareLog(getattr(manager, "firmware_data", None))   # each battery's firmware version, and changes
        from .core.appliance import load as load_runs
        self.appliances = load_runs(getattr(manager, "appliances_data", None))   # appliances to run at the cheapest time
        self._init_advice(getattr(manager, "advice_data", None))    # optional advice and extras (coord_advice, #256-#263)
        self._init_powercuts()                                       # power cuts the network operator lists (coord_powercuts, #886)
        self._init_lightning()                                       # recent lightning (coord_lightning, #1429)
        self.free_now = False                                        # a free electricity session is running (#1442) ...
        self.free_next: tuple[datetime, datetime] | None = None      # ... or comes next
        self._init_outage()                                          # ready for a power cut, and through one (coord_outage, #1440, #1443, #1444)
        self._fc_learnt: tuple[str, dict[str, Any]] | None = None    # how much of the solar forecast to count on, and the day it was worked out (#1445)
        self._init_warnings()                                        # official weather warnings (coord_meteoalarm, #1358)
        self._init_updates()                                         # HomePower's own updates in the panel (coord_updates, #281)
        from .core.trial import load as load_trials
        self.trials = load_trials(getattr(manager, "trials_data", None))   # guided first control, with a trial period
        self.health = Health(manager.health_data)           # weekly round-trip efficiency per battery
        self.grid_events = GridEvents(manager.grid_events)  # each time a battery reported the grid down
        self.trend = HealthTrend(manager.trend_data)        # daily temperature and pack-voltage spread per battery
        self.capacity = CapacityLog(getattr(manager, "capacity_data", None))   # usable capacity measured from long runs
        self.capacity.round_trip = lambda did: self.health.overall(did, RECENT_WEEKS)
        self.pv_health = PvHealth(getattr(manager, "pv_health_data", None))   # X1: each solar string against the others
        from .core.tracking import Availability, OwnCounters
        self.own_counters = OwnCounters(getattr(manager, "own_check_data", None))       # its own kWh counters against HomePower's
        self.availability = Availability(getattr(manager, "availability_data", None))   # how much of each day it could be read
        # the counters as last kept stand until the battery reports them again: without them its cycles fell to HomePower's own
        # count for a minute or two at every restart (#695)
        self._own_last = {did: (own, self._began) for did, own in self.own_counters.latest(
            (dt_util.now() - timedelta(days=1)).strftime("%Y-%m-%d"), self.availability.days).items()}
        from .core.tracking import ReadingLog
        self.reading_log = ReadingLog()                             # the last day of readings, for the debug file (tools/replay.py)
        self._price_ask: dict[str, float] = {}             # when to ask for each price list again (#811)
        self._prices_busy = False
        self._exp_table: RateTable | None = None            # export prices (Settings > export rates sensor), read each cycle
        self.grid_event = False                             # a saving session (or similar) is running
        self.day_plan = None                                # where stored energy is worth most (core/dayplan.py), for the Plan tab
        self._clear_stale_repairs()
        self.forecast_floor: dict[str, Any] = {}                      # the forecast-based reserve working, shown in the panel
        self.why: deque[dict[str, Any]] = deque(maxlen=80)                  # what each battery was told to do and the inputs behind it
        self._why_sig: dict[str, tuple[Any, ...]] = {}
        self._event_seen: dict[str, float]                                 # grid events' entities that are on, and when last seen so
        self._load_seen: dict[tuple[str, Any], float]                      # busy loads of the load rules, and when last seen so
                                                                           # (both kept over a restart: _init_advice, #852)
        self._event_state: dict[str, Any] = {k: v for k, v in manager.event_state.items()     # which heads-up messages are showing
                                             if not k.startswith("fw:")}     # (survives restarts; "fw:" was the second firmware notice, #449)
        self.diverter = Diverter()                           # solar-surplus load
        self._divert_entity = manager.divert_on or ""        # the entity we switched on, to switch the same one off
        self._divert_told_off: dict[str, float] = {}         # told to switch off and not seen off yet, and when last told (#826)
        self._divert_restored = bool(manager.divert_on)      # as saved: checked against its switch at the first cycle
        self.diverter.on = bool(manager.divert_on)           # still on from before a restart: we must be able to switch it off
        self.alerts = AlertTracker()
        self.last_result = Result()
        self.last_grid: float | None = None
        self._last_limit_sync = -1e9
        self._cheap_now: bool | None = None    # is it a cheap-rate period right now (None = unknown / flat tariff)
        self._paid_now = False                 # paid to import right now (a below-zero price, with Settings > paid_import on)
        self.grid_source = ""                  # where the grid reading comes from (shown in Settings / setup check)
        self._grid_lag = GridLag()
        self._grid_window: tuple[float, float] | None = None      # (a counter's: how long ago it ended, how long it was)
        self.grid_shift = 0.0         # W: how far the batteries have moved the grid since its reading was taken (#739)
        self.grid_age_s: float | None = None   # how old that reading is; None = read directly just now
        # persisted: devices we put into forced control. One deleted before it could be handed back stays in it: added again, it is
        self._forced_ids = set(manager.forced)
        self._held_at_start = len(self._forced_ids & set(manager.devices))       # for the start-up note (#1108)
        self._own_held: dict[str, str] = {}                        # the batteries held by HomePower's own choice or for the limits, and why
        self._own_hold_starts: dict[str, list[float]] = {}         # when such holds began, in the last two hours
        self._lowered_at: dict[str, list[float]] = {}              # when each battery was sent a lower power, in the last hour
        self._let_go_at: dict[str, float] = {}                     # when a battery that takes no order to discharge was last needed for the import limit
        self._retry_handback: set[str] = set()                     # a hand-back that failed (safe mode, the phone button): the loop keeps trying even while paused
        self._last_persist = _time.monotonic()
        self._snap = Snapshot(devices={a.config.device_id: self._new_status(a.config.device_id) for a in adapters})
        self._apply_bad_data()
        self.voice_note: str | None = None     # why the voice commands could not be set up (Settings > Voice, #292)

    # ------------------------------------------------------------------ flags owned by the manager
    @property
    def paused(self) -> bool:
        return self.manager.paused

    @property
    def backup_active(self) -> bool:
        return self.manager.backup or bool(self.backup_by())

    def _free_room(self, now: datetime, actuals: dict[str, Actual], rates: RateTable | None, floor: int) -> dict[str, int]:
        try:
            return self._free_ceilings(now, actuals, rates, floor)
        except Exception:  # noqa: BLE001 - without it the batteries are only charged as they would have been
            self._log_failure("free session", "could not work out the room for the free electricity session")
            return {}

    def backup_by(self) -> str | None:
        """What other than the user's own switch has backup mode on: "storm" (a storm entity or number), "outage" (a
        planned power cut, #293) or "warning" (an official weather warning, #1440); None when nothing does. The panel says so, as switching it off there would not end it."""
        if self._storm_entity_on() or self._storm_number_on():
            return "storm"
        return "outage" if self._outage_on() else "warning" if self._warning_on() else None

    @property
    def away(self) -> bool:
        """HomePower's own switch, or the away entity (one that drops out while away does not bring you home, #801)."""
        ent = self.settings.away_entity
        if ent.split(".", 1)[0] in ("person", "device_tracker"):      # at work, at school: a zone's name is not home either
            by_entity = self._held_on("away_seen", ent, lambda state: state not in ("home", ""))
        elif ent.startswith("zone."):        # a zone's state is how many people are in it: away while nobody is home (#260)
            by_entity = self._held_on("away_seen", ent, lambda state: state == "0")
        else:
            by_entity = self._held_on("away_seen", ent, lambda state: state in ("on", "away", "not_home"))
        return self.manager.away or by_entity

    def _away_long(self, now: datetime) -> bool:
        """Away long enough to rest the batteries (#608): when away began is kept with the event state (over a restart)."""
        from .core.wear import away_long

        away = self.away
        if not away:
            self._event_state.pop("away_since", None)
            return False
        try:
            since: datetime | None = datetime.fromisoformat(str(self._event_state["away_since"]))
        except (KeyError, ValueError):
            since = None
        if since is None or since.tzinfo is None:
            since = now
            self._event_state["away_since"] = now.isoformat()
        return away_long(away, bool(self.manager.away), since, now)

    def _entity_on(self, entity_id: str, states: tuple[Any, ...] = ("on",)) -> bool:
        st = self.hass.states.get(entity_id) if entity_id else None
        return bool(st and st.state in states)

    # ------------------------------------------------------------------ configuration
    def _new_status(self, did: str) -> DeviceStatus:
        return DeviceStatus(release_pending=did in self._forced_ids)

    def maybe_forced(self, did: str) -> None:
        """A battery about to be added that HomePower may have left in a forced mode: given back unless something applies to it."""
        self._forced_ids.add(did)

    def _set_release(self, did: str, st: DeviceStatus, value: bool) -> None:
        if st.release_pending == value:
            return
        st.release_pending = value
        (self._forced_ids.add if value else self._forced_ids.discard)(did)
        if not value:
            self._retry_handback.discard(did)
        self.manager.on_forced_change(set(self._forced_ids))

    @staticmethod
    def _say_damaged(cfg: dict[str, Any]) -> None:
        """A stored setting that cannot be used: left at its default, and said (#647)."""
        if bad := damaged_settings(cfg):
            _LOGGER.warning("these saved settings cannot be used and are left at their defaults until saved again: %s", ", ".join(bad))

    def apply_settings(self, cfg: dict[str, Any]) -> None:
        """Apply changed global settings in place (no integration reload)."""
        old = self.settings
        was, region = old.voice, old.octopus_region
        self.settings = build_settings(cfg)
        self._say_damaged(cfg)

        def changed(*names: str) -> bool:
            return any(getattr(self.settings, n) != getattr(old, n) for n in names)
        # read at the next cycle, not in up to an hour: another calendar of power cuts, a storm, frost or cold weather setting (#1328)
        if changed("outage_calendar", "storm_number_entity", "storm_above", "frost_below_c", "frost_entity", "weather_entity", "setup_hints"):
            self._advice_weather_at = -1e18
        if changed("weather_boost", "temp_load", "weather_entity", "temp_sensor_entity", "forecast_temp_entity", "weather_online"):
            self._weather_at = -1e18
        if self.settings.octopus_region != region:
            self._octo_checked = -1e18               # another region's Octopus prices: read at the next cycle (#411)
        self.manager.set_live(self.settings.ecoflow_live)
        self._apply_bad_data()
        if self.settings.voice != was:
            self.hass.async_create_task(self._apply_voice(), "homepower voice")

    async def _apply_voice(self) -> None:
        """Voice commands (Settings > Voice, #292) set up or removed to match the setting."""
        from .voice import async_apply, one_at_a_time
        async with one_at_a_time(self.hass):              # (as it is set when its turn comes, not when it was asked for)
            self.voice_note = await async_apply(self.hass, self, self.settings.voice)

    def _usage_wh(self, start: datetime, hours: float) -> float | None:
        """The usual use over the hours from `start` (what a goal following usual use charges for); with Settings > load
        follows the temperature (#288), moved by how much colder or warmer tomorrow is forecast than the recent days."""
        base = self.profile.expected_wh(start, hours)
        if not self.settings.temp_load:
            return base
        from .core.weather import temp_adjusted
        return temp_adjusted(base, (self.weather or {}).get("day_delta_wh"), hours)

    def _apply_bad_data(self) -> None:
        """The periods marked as bad data (Settings > Bad data, #285), matched to the batteries by name or id, for the figures
        that leave them out: round-trip efficiency, measured capacity and the daily losses."""
        from .core.baddata import BadData
        self.bad_data = BadData(self.settings.bad_periods, {a.config.device_id: a.config.name for a in self.adapters})
        self.health.bad = self.capacity.bad = self.losses.bad = self.power_eff.bad = self.bad_data
        self._fc_learnt = None           # (worked out again without them, #1448)

    def set_config(self, adapters: list[DeviceAdapter], schedules: list[ScheduleEntry], goals: list[Goal]) -> None:
        self._drop_reads(adapters)
        for gone in {a.config.device_id for a in self.adapters} - {a.config.device_id for a in adapters}:
            dismissed: list[str] = []
            for kind in ("offline", "error", "grid", "unconfirmed", "stuck", "nothold", "gridsign", "protect", "health", "trend", "capacity",
                         "handback"):
                dismissed += self.alerts.forget(f"{kind}:{gone}")
            dismissed += self.alerts.forget(f"alarm:{gone}:")
            dismissed += self.alerts.forget(f"pv:{gone}:")
            self.pv_health.forget(gone)
            for key in dismissed:                      # a notification about a battery that no longer exists must not stay on screen
                self.hass.async_create_task(self._notify(key, "", False))
            self.charge_watch.forget(gone)
            self.hold_watch.forget(gone)
            self.rate_learner.forget(gone)
            self.traces.forget(gone)
            self._forget_plan(gone)
            self.health.forget(gone)
            self.own_counters.forget(gone)
            for kept in ("_own_last", "_own_wait"):     # its own lifetime counters: never a new battery's with the same name
                (self.__dict__.get(kept) or {}).pop(gone, None)
            self.availability.forget(gone)
            for k in self.alerts.forget(f"countgap:{gone}"):
                self.hass.async_create_task(self._notify(k, "", False))
            self.meter.forget(f"bat:{gone}")      # its lifetime energy: a new battery with the same name starts from zero
            for k in [k for k in self._event_state if k.startswith(f"x1lim:{gone}:")]:
                del self._event_state[k]
            self.grid_events.forget(gone, dt_util.now())
            self.trend.days.pop(gone, None)
            self.capacity.forget(gone)
            self._forget_advice(gone)
            self._why_sig.pop(gone, None)
            self.zero_seen.forget(gone)
            self._steady.forget(gone)
        kinds = {a.config.device_id: a.config.kind for a in self.adapters}
        for a in adapters:
            if kinds.get(a.config.device_id, a.config.kind) != a.config.kind:        # another make under the same name: its 0 °C may be no reading (#1027)
                self.zero_seen.forget(a.config.device_id)
        was = {a.config.device_id: a.config.caps.capacity_wh for a in self.adapters}
        self.adapters, self.schedules, self.goals = adapters, schedules, goals
        for a in adapters:
            if was.get(a.config.device_id, a.config.caps.capacity_wh) != a.config.caps.capacity_wh:
                self.capacity.resized(a.config.device_id, a.config.caps.capacity_wh)
        old = self._snap.devices
        self._snap.devices = {a.config.device_id: old.get(a.config.device_id) or self._new_status(a.config.device_id) for a in adapters}
        self.overrides = {k: v for k, v in self.overrides.items() if k in self._snap.devices}
        self._apply_bad_data()        # a battery added or renamed: its periods follow

    # ------------------------------------------------------------------ manual overrides
    def set_override(self, device_ids: list[str] | None, desired: Desired, minutes: int) -> None:
        known = {a.config.device_id for a in self.adapters}
        if device_ids and (unknown := sorted(set(device_ids) - known)):
            # a mistyped id in an automation would otherwise do nothing at all, silently
            raise ValueError(f"no battery called {', '.join(unknown)} (known: {', '.join(sorted(known)) or 'none'})")
        if getattr(self.manager, "safe", False):     # it would never be sent: safe mode sends nothing until switched off
            raise ValueError("Safe mode is on: HomePower sends no commands until you switch it off, so an override would do nothing")
        watched = sorted(a.config.name for a in self.adapters
                         if device_ids and a.config.device_id in device_ids and not a.config.extra.get("control_enabled", True))
        if watched:      # it would never be sent: say so rather than accept an override that does nothing
            raise ValueError(f"{', '.join(watched)} {'is' if len(watched) == 1 else 'are'} monitor-only (control is off in its "
                             "battery settings), so HomePower sends it no commands")
        unable = sorted(a.config.name for a in self.adapters
                        if device_ids and a.config.device_id in device_ids and desired.mode not in a.config.caps.supported_modes)
        if unable:       # it would be left to its own control instead: say so
            raise ValueError(f"{', '.join(unable)} cannot be told to {desired.mode.value}")
        if not device_ids and not any(a.config.extra.get("control_enabled", True) and desired.mode in a.config.caps.supported_modes
                                      for a in self.adapters):
            # "all batteries" skips the ones that cannot act; when that is every one, the override would do nothing at all
            raise ValueError(f"no battery can be told to {desired.mode.value} (each is monitor-only or cannot take that mode)")
        until = later(dt_util.now(), timedelta(minutes=minutes))           # real minutes, whatever the clocks do
        for a in self.adapters:
            if device_ids:
                if a.config.device_id not in device_ids:
                    continue
            elif not (a.config.extra.get("control_enabled", True) and desired.mode in a.config.caps.supported_modes):
                continue        # "all batteries": not one that is monitor-only or cannot take the mode (it would show as forced)
            self.overrides[a.config.device_id] = (desired, until)
            self._log(a.config.device_id, f"manual override {desired.mode.value} for {minutes} min")

    def dump_overrides(self) -> dict[str, Any]:
        return {did: {"mode": d.mode.value, "power_w": d.power_w, "target_soc": d.target_soc, "until": until.isoformat()}
                for did, (d, until) in self.overrides.items()}

    @staticmethod
    def _load_overrides(raw: Any) -> dict[str, tuple[Desired, datetime]]:
        """Overrides saved before a restart; one that has run out, or is damaged, is dropped (the next cycle drops expired ones)."""
        out: dict[str, tuple[Desired, datetime]] = {}

        def num(v: Any, top: int) -> int | None:
            # (a damaged save: a power below 0 or beyond any battery, a target outside 0-100%, is dropped rather than sent)
            if v is None:
                return None
            if isinstance(v, bool) or not 0 <= int(v) <= top:
                raise ValueError("out of range")
            return int(v)
        for did, o in (raw or {}).items() if isinstance(raw, dict) else ():
            try:
                until = datetime.fromisoformat(str(o["until"]))
                if until is None or until.tzinfo is None:
                    continue
                out[str(did)] = (Desired(Mode(o["mode"]), num(o.get("power_w"), 1_000_000), num(o.get("target_soc"), 100)), until)
            except (KeyError, TypeError, ValueError, OverflowError):
                continue
        return out

    def clear_override(self, device_ids: list[str] | None = None) -> None:
        for did in list(self.overrides):
            if not device_ids or did in device_ids:
                self.overrides.pop(did)
                self._log(did, "manual override cleared")

    def _active_overrides(self, now: datetime) -> dict[str, Desired]:
        for did, (_, until) in list(self.overrides.items()):
            if now.timestamp() >= until.timestamp():     # (two times of one zone compare by the clock: in the hour it repeats, too soon)
                self.overrides.pop(did)
                self._log(did, "manual override expired")
        return {k: v[0] for k, v in self.overrides.items()}

    # ------------------------------------------------------------------ inputs from HA
    def _condition_ok(self, entity_id: str) -> bool:
        return self._entity_on(entity_id)

    def _may_hand_back(self, a: DeviceAdapter, st: DeviceStatus) -> bool:
        """Giving a battery back to its own control: sent although it is monitor-only, paused or in safe mode?"""
        return (st.desired is not None and st.desired.mode is Mode.AUTO and st.release_pending
                and (not a.config.extra.get("control_enabled", True) or a.config.device_id in self._retry_handback or self.manager.safe))

    def _unproven(self, a: DeviceAdapter) -> bool:
        """A battery whose control is unproven: its first command waits for the user."""
        did = a.config.device_id
        return not a.config.caps.power_control and did not in self.manager.confirmed and not (self.manager.tests.get(did) or {}).get("ok")

    def _why_unsent(self, a: DeviceAdapter, st: DeviceStatus, act: Actual) -> str:
        """Why the order is only planned and not sent to the battery now (#1246); "" when it is sent."""
        if st.desired is None:
            return ""
        back = self._may_hand_back(a, st)
        if not back and not a.config.extra.get("control_enabled", True):
            return "monitor_only"
        if not back and self.paused:
            return "paused"
        auto = st.desired.mode is Mode.AUTO
        if not act.online:                         # nothing goes out to one that cannot be reached (#1274)
            return "" if auto and not st.release_pending else "offline"
        if back:
            return ""
        if act.protected:
            return "protected"
        if auto:
            return ""
        if self.settings.dry_run:
            return "test_run"
        if self._unproven(a):
            return "waiting"
        spent = not a.config.caps.power_control and self.budget.spent(a.config.device_id, dt_util.now().strftime("%Y-%m-%d"))
        return "limit" if spent and materially_different(st.last_applied, st.desired) else ""

    def _note_decision(self, a: DeviceAdapter, st: DeviceStatus, act: Actual, world: World, res: Result, grid: float | None, now: datetime) -> None:
        """Remember what a battery was told to do, why, and the readings behind it (Diagnostics > Why it did that). Only
        a change is recorded, and power is rounded so a zero-import battery adjusting by a few watts is not a change."""
        did, name, d = a.config.device_id, a.config.name, st.desired
        unsent = self._why_unsent(a, st, act)
        sig = (d.mode.value if d else None, round((d.power_w or 0) / 500) if d else 0, st.reason, unsent)
        was = self._why_sig.get(did)
        if was == sig or (unsent == "offline" and was is not None and was[:3] == sig[:3] and not was[3]):
            return                                 # (an order it was given before it went offline is still the one it has)
        self._why_sig[did] = sig
        self.why.append({
            "t": now.isoformat(timespec="seconds"), "did": did, "name": name,
            "mode": d.mode.value if d else "auto", "power_w": d.power_w if d else None, "reason": st.reason or "nothing manages it: the battery runs itself", "unsent": unsent,
            "inputs": {"charge_pct": act.soc, "grid_w": None if grid is None else round(grid), "price_now": self._price_now(world.rates, now),
                       "cheap_rate": world.cheap_now, "backup_mode": world.backup_active, "away": world.away, "paused": self.paused,
                       "forecast_kwh": world.forecast_kwh, "reserve_floor_pct": world.reserve_floor_pct or None,
                       "solar_ceiling_pct": world.solar_ceiling.get(did), "notes": list(res.notes)[:3]}})

    # ------------------------------------------------------------------ logging / notifications
    def _log(self, device_id: str, msg: str) -> None:
        self._snap.events.append((dt_util.now().isoformat(), device_id, msg))
        _LOGGER.info("%s: %s", device_id, msg)

    def _floor_pct(self, a: DeviceAdapter) -> int:
        """Where a battery stops discharging in everyday use: its minimum in HomePower, or its own backup reserve where that is
        higher (#790). Not for a power cut: that is what the reserve is for (readiness)."""
        return max(a.config.caps.min_soc, self.manager.kept_back(a.config.device_id))

    def _one_way(self, did: str) -> float:
        """The part of a battery's energy kept going in, and again coming out: the square root of its measured round trip, all
        of it until that is known. Eight of ten kWh stored is what real ones give the house (#877)."""
        return charge_efficiency(self.health.overall(did, RECENT_WEEKS), 1.0)

    def _given(self, some: list[DeviceAdapter] | None = None) -> float:
        """The same for all the batteries together (or `some` of them), by their size."""
        of = some or self.adapters
        cap = sum(a.config.caps.capacity_wh for a in of)
        return sum(self._one_way(a.config.device_id) * a.config.caps.capacity_wh for a in of) / cap if cap > 0 else 1.0

    def _round_trip(self) -> float:
        """What comes back out of all the batteries together for each kWh put in, by their size: measured, else the usual (#880)."""
        cap = sum(a.config.caps.capacity_wh for a in self.adapters)
        return sum((charge_efficiency(self.health.overall(a.config.device_id, RECENT_WEEKS), 0.0) ** 2 or ROUND_TRIP) * a.config.caps.capacity_wh
                   for a in self.adapters) / cap if cap > 0 else ROUND_TRIP

    def _combined(self, actuals: dict[str, Actual]) -> dict[str, Any]:
        items = []
        for a in self.adapters:
            act = actuals.get(a.config.device_id)
            if act is None:
                continue
            c = a.config.caps
            items.append(BatteryFigures(c.capacity_wh, act.soc, act.online, act.power_w, self._floor_pct(a), act.load_w, c.max_charge_w,
                                        self._one_way(a.config.device_id), own_charge_limit(act) or 100))
        # the house's use, worked out as everywhere else (_house_load): not just the largest load any battery reports
        load = self._house_load(actuals, self.last_grid, self._solar_total(actuals) or 0.0)
        return combine(items, load, self._whole_draw(actuals, self.last_grid, load))

    # ------------------------------------------------------------------ the loop
    _asked_for_keys = False

    async def _ask(self, a: DeviceAdapter, cycle: bool) -> Actual | None:
        """One battery's own read, within READ_TIMEOUT_S. None: one that failed slowly last time has not answered within BRIEF_S
        now. Its read goes on, and a later cycle takes the answer; any other reader (after a command) starts one of its own."""
        did = a.config.device_id
        under_way = self._reading.pop(did, None)
        if under_way is not None and (not cycle or under_way[0] is not a):
            _stop(under_way[1])
            under_way = None
        task, since = under_way[1:] if under_way else (asyncio.ensure_future(a.read()), _time.monotonic())
        left = max(0.0, READ_TIMEOUT_S - (_time.monotonic() - since))
        brief = cycle and did in self._slow_fail
        try:
            await asyncio.wait({task}, timeout=min(BRIEF_S, left) if brief else left)
        except asyncio.CancelledError:
            task.cancel()
            raise
        if not task.done() and brief and _time.monotonic() - since < READ_TIMEOUT_S:
            self._reading[did] = (a, task, since)
            return None
        try:
            if not task.done():
                task.cancel()
                await asyncio.wait({task}, timeout=1.0)        # (it lets go of its connection)
                raise asyncio.TimeoutError
            got = task.result()
        except (Exception, asyncio.CancelledError):
            self._mark_slow(did, False, since)
            raise
        self._mark_slow(did, got.online, since)
        return got

    def _mark_slow(self, did: str, online: bool, since: float) -> None:
        if online:
            self._slow_fail.discard(did)
        elif _time.monotonic() - since > BRIEF_S:
            self._slow_fail.add(did)

    def _drop_reads(self, keep: list[DeviceAdapter]) -> None:
        """Reads under way of batteries that are gone, or set up anew, are stopped."""
        for did, (a, task, _since) in list(self._reading.items()):
            if a not in keep:
                _stop(task)
                self._reading.pop(did)

    async def _read(self, a: DeviceAdapter, cycle: bool = False) -> Actual:
        st = self._snap.devices.get(a.config.device_id)
        if st is not None and a.config.device_id in self.testing and st.actual is not None:
            return st.actual
        did = a.config.device_id
        try:
            answer = await self._ask(a, cycle)
            if answer is None:
                return Actual(online=False)
            got = self._finite(answer)
        except (Exception, asyncio.CancelledError) as err:  # noqa: BLE001 - one device must not stop the others
            if isinstance(err, asyncio.CancelledError) and _cancelling():
                raise                   # this update itself is being stopped (an unload): not the battery's failure
            # A CancelledError of a driver's own (not this task's) is a failed read too: let through, it ended every update of
            # every battery, and Home Assistant shows them all unavailable without a word in the log (#682).
            # Said in the log (once for each reason) and on the battery's Details, not only at debug level: a read that never
            # ends, or ends in an error of HomePower's own, otherwise leaves a battery shown offline with no reason anywhere.
            why = (f"reading it took longer than {READ_TIMEOUT_S} s, so it was stopped" if isinstance(err, asyncio.TimeoutError)
                   else f"HomePower could not read it ({type(err).__name__}: {str(err)[:200]})")
            if self._read_fails.get(did) != why or did in self._start_slow:
                if not self._started and isinstance(err, asyncio.TimeoutError):
                    # the first read after a start, while Home Assistant is still starting everything else: often slow for every
                    # battery at once (seen live), and the start's own note says which have answered since. Still failing on
                    # the next read: a warning then (#646)
                    self._start_slow.add(did)
                    _LOGGER.info("%s: %s (the first read after a start)", did, why)
                else:
                    self._start_slow.discard(did)
                    # (one that fails on and off says each kind once an hour, not with its traceback each time, #1329)
                    kind, now = (did, type(err).__name__), _time.monotonic()
                    fresh = kind not in self._read_said or now - self._read_said[kind] >= 3600
                    if fresh:
                        self._read_said[kind] = now
                    (_LOGGER.warning if fresh else _LOGGER.debug)("%s: %s", did, why, exc_info=not isinstance(err, asyncio.TimeoutError))
            self._read_fails[did] = why
            return Actual(online=False)
        if self.zero_seen.real(did, got.temp_c):
            got = _replace(got, temp_zero=True)
        self._start_slow.discard(did)
        if self._read_fails.pop(did, None) is not None:
            _LOGGER.info("%s: can be read again", did)
        return got

    def read_failure(self, a: DeviceAdapter) -> str | None:
        """Why the battery's last read failed: its driver's own words, else the read's own failure (above)."""
        return getattr(getattr(a, "driver", None), "last_error", None) or self._read_fails.get(a.config.device_id)

    def _log_link(self, a: DeviceAdapter, was: str, now: str) -> None:
        if getattr(getattr(a, "driver", None), "logs_link", False) or (was == "offline") == (now == "offline"):
            return
        _LOGGER.info("%s: %s", a.config.device_id, "cannot be read: shown offline" if now == "offline" else "can be read again")

    def _check_keys(self, adapters: list[Any]) -> None:
        """EcoFlow refused the account keys: ask for new ones through Home Assistant's re-authentication (once while it lasts)."""
        failed = any(getattr(getattr(a, "driver", None), "auth_failed", False) for a in adapters)
        if failed and not self._asked_for_keys and (ask := getattr(self.config_entry, "async_start_reauth", None)):
            ask(self.hass)
        self._asked_for_keys = failed

    def _note_link(self, st: DeviceStatus, act: Actual, mono: float) -> None:
        """Online, stale or offline. A failed read is often only another Modbus client holding the battery for a moment, so it
        is shown offline only once reads have failed for the offline-after time, or when the failure shows it is off the network.
        (Control is unchanged: nothing is commanded and nothing is counted from a battery that was not read this cycle.)"""
        # The monotonic clock: a Raspberry Pi without a clock chip can jump the wall clock by years once it syncs.
        if act.online:
            st.last_read_ok, st.ok_mono, st.last_good, st.link = _time.time(), mono, act, "online"
            return
        since = st.ok_mono if st.ok_mono is not None else self._began
        # Once offline it stays offline until a read works: a battery off the network can fail with "unreachable" one cycle
        # and a time-out the next, and must not flip back to "stale".
        st.link = ("offline" if st.link == "offline" or act.gone or mono - since >= 60 * self.settings.offline_after_min
                   else "stale")

    def link(self, did: str) -> str:
        st = self._snap.devices.get(did)
        if st is None:
            return "offline"
        return "stale" if st.actual is None else st.link      # not read yet (just added): waiting, not offline

    def shown_actual(self, did: str) -> Actual | None:
        """The reading to show for a battery: this cycle's, or while the readings are only stale, the last one that worked."""
        st = self._snap.devices.get(did)
        if st is None or st.actual is None:
            return None
        if st.actual.online:
            return st.actual
        return st.last_good if st.link == "stale" else None

    def shown_actuals(self) -> dict[str, Actual]:
        """Every battery's reading as shown (see shown_actual), for the panel's and the sensors' totals."""
        return {did: self.shown_actual(did) or st.actual for did, st in self._snap.devices.items() if st.actual}

    def _log_failure(self, key: str, msg: str, *args: Any) -> None:
        """For the safety nets of the control loop (it runs every 10 s): the first time a failure happens, or when it
        changes, or an hour after it was last logged, log it with its traceback; otherwise only at debug level, so a lasting
        problem does not fill the log with the same traceback thousands of times a day."""
        err = sys.exc_info()[1]
        sig, now = f"{type(err).__name__}: {err}", _time.monotonic()
        last = self._logged_failures.get(key)
        if last is None or last[0] != sig or now - last[1] >= 3600:
            self._logged_failures[key] = (sig, now)
            _LOGGER.exception(msg + (" (logged once an hour while it lasts)" if last and last[0] == sig else ""), *args)
        else:
            _LOGGER.debug(msg + ": %s", *args, sig)

    def _commanded(self, did: str) -> Mode | None:
        """What HomePower last told this battery to do, if it was sent (a paused, monitor-only or tested battery was told nothing)."""
        st = self._snap.devices.get(did)
        if st is None or st.desired is None or st.decision is None:
            return None
        return st.desired.mode

    def _note_own_holds(self, res: Result, mono: float) -> None:
        """Remember which batteries are held by HomePower's own choice or for the power limits, and when that began."""
        own = {did: why for did, x in res.wants.items() if x.mode is Mode.HOLD and ((why := res.reasons[did]).startswith((*OWN_HOLDS, "zero-import")) or why.endswith(NO_ROOM))}
        for did in own.keys() - self._own_held.keys():
            self._own_hold_starts[did] = [t for t in self._own_hold_starts.get(did, ()) if mono - t < 2 * 3600] + [mono]
        self._own_held = own

    def budget_dump(self) -> dict[str, Any]:
        return self.budget.dump(dt_util.now().strftime("%Y-%m-%d"))

    def _flaps(self, a: DeviceAdapter, mono: float) -> bool:
        """Is it held and let go in turn, and that oftener than its commands last for (#1387), or than is good for it (#1390)?"""
        did = a.config.device_id
        starts = self._own_hold_starts.get(did, [])
        if len(starts) < 2:
            return False
        wait = (self.budget.wait_s(did, dt_util.now().strftime("%Y-%m-%d")) if not a.config.caps.power_control
                else self._wears_s(starts, mono) if a.config.extra.get("driver") in OWN_ZERO_DRIVERS else 0.0)
        return starts[-1] - starts[-2] <= wait + LET_GO_S and mono - starts[-1] < wait

    @staticmethod
    def _wears_s(times: list[float], mono: float) -> float:
        """How long to wait after the last of these orders, where each wears the battery: not while there were few of them in the last hour."""
        return LET_GO_S if sum(mono - t < 3600 for t in times) > OFTEN else 0.0

    def _sparing(self, did: str, st: DeviceStatus, want: Desired, world: World, mono: float) -> Desired:
        """The order for a battery whose settings memory wears with every power it is sent: lowered at once (a limit asks for it), and raised
        again only ten minutes after that once it happens often, and a little only ten minutes after its last order (#1400). At once by
        hand, in a grid event and for peak shaving (#1390)."""
        change, s, lowered = power_change(st.last_applied, want), world.settings, self._lowered_at.get(did, [])
        last = st.last_applied.power_w if st.last_applied is not None else None
        little = change > 0 and last is not None and want.power_w is not None and want.power_w < last * (1 + LITTLE) and st.last_apply is not None and mono - st.last_apply < LET_GO_S
        often = bool(lowered) and mono - lowered[-1] < self._wears_s(lowered, mono)
        if (change <= 0 or not little and not often or world.grid_event or st.reason.startswith(("manual override", "peak shaving"))
                or s.peak_shaving and s.import_limit_w and (world.grid_w or 0.0) > s.import_limit_w):
            return want
        return _replace(want, power_w=cast(Desired, st.last_applied).power_w)

    @staticmethod
    def _over_limits(world: World) -> tuple[bool, bool, bool, bool]:
        """Is the house over its import or export limit now, or are all batteries together over theirs for charging or discharging?"""
        s, grid = world.settings, world.grid_w if world.grid_w is not None and world.grid_fresh else 0.0
        powers = [d.actual.power_w or 0.0 for d in world.devices if d.actual.online]
        none = float("inf")
        return (grid > (s.import_limit_w or none), -grid > (s.export_limit_w or none),
                sum(p for p in powers if p > 0) > (s.charge_cap_w or none), -sum(p for p in powers if p < 0) > (s.discharge_cap_w or none))

    def _told_since(self, did: str, read_at: float) -> int | None:
        """Its last order (W, + discharging), where its own reading is from before it (#1352)."""
        st = self._snap.devices.get(did)
        if st is None or st.last_apply is None or st.last_applied is None or not read_at <= st.last_apply <= read_at + BEHIND_S:
            return None
        mode, w = st.last_applied.mode, st.last_applied.power_w
        return 0 if mode is Mode.HOLD else None if w is None or mode is Mode.AUTO else w if mode is Mode.DISCHARGE else -w

    def _sends(self) -> bool:
        """Does it send any battery anything now: not paused, no test run, and one of them under control (#1244)?"""
        return not self.paused and not self.settings.dry_run and any(a.config.extra.get("control_enabled", True) for a in self.adapters)

    def _told(self, did: str) -> Desired | None:
        """The order it really has been given, by which it can be judged: none in a test run, before the user allows its first command,
        or while its own protection is active (all sent nothing: #1232, #1237), nor where _commanded has none."""
        st = self._snap.devices.get(did)
        if st is None or st.decision in (None, Decision.SKIP_PROTECTED) or st.awaiting_confirm or self.settings.dry_run:
            return None
        return st.desired

    @staticmethod
    def _finite(act: Actual) -> Actual:
        """NaN and infinity from a device or its cloud are no reading: they would stop the decision engine and poison the saved
        totals. Nor is a power no home could have (a misread register, a sensor's glitch: #744)."""
        bad: dict[str, Any] = {f: None for f in ("soc", "temp_c")
               if isinstance(getattr(act, f), float) and (getattr(act, f) != getattr(act, f) or abs(getattr(act, f)) == float("inf"))}
        bad.update({f: None for f in ("power_w", "grid_w", "pv_w", "pv_ext_w", "load_w", "pv_total_w", "ac_w")
                    if getattr(act, f) is not None and possible(getattr(act, f)) is None})
        # a register with no value behind an offset or a scale: -100 °C would hold the battery as too cold to charge (#762)
        for f, low, high in (("temp_c", -50.0, 100.0), ("inner_temp_c", -50.0, 150.0), ("soh", 0.0, 100.0)):
            if (v := getattr(act, f)) is not None and not low <= v <= high:
                bad[f] = None
        # (both 0: counters it does not keep, or a battery not used yet, which HomePower's own count says as well, #985)
        if act.own_kwh is not None and not (all(0 <= v < 1e7 for v in act.own_kwh) and any(act.own_kwh)):
            bad["own_kwh"] = None
        if act.soc is not None and "soc" not in bad and not 0 <= act.soc <= 100:
            bad["soc"] = None        # no charge level (a register's 65535, a wrong scale): read as full it would pass the floor
        return _replace(act, **bad) if bad else act

    def _wall(self, mono: float | None = None) -> float:
        """The time in seconds that waits and energy are counted by: the clock at the start and the time gone by since. Not the
        clock itself: put right by an hour (no network time at the start), all that waits by it stood still for that hour (#1226)."""
        return float(self._epoch + (_time.monotonic() if mono is None else mono))

    async def _async_update_data(self) -> Snapshot:
        now, mono = dt_util.now(), _time.monotonic()
        wall = self._wall(mono)
        adapters = list(self.adapters)   # a snapshot: the panel can add/remove batteries while we await I/O
        await self.glow_local.async_ensure(self.hass)     # a Glow display's MQTT feed, once there is a broker
        reads, _ = await asyncio.gather(asyncio.gather(*(self._read(a, cycle=True) for a in adapters)), self._read_meters())
        try:
            self._read_sockets()
        except Exception:  # noqa: BLE001 - a socket is only shown: it must never stop control
            _LOGGER.debug("could not read the sockets", exc_info=True)
        actuals = {a.config.device_id: act for a, act in zip(adapters, reads)}
        # tied to the config entry, so an unload or reload cancels a fetch still running (saves stay on hass: they must finish)
        asked = {}
        for name, job in (("tariff", self._refresh_tariff), ("weather", self._refresh_weather), ("solar forecast", self._refresh_solar_hours),
                          ("carbon", self._refresh_carbon), ("advice", self._refresh_advice), ("tariff bands", self._refresh_bands),
                          ("updates", self._refresh_updates), ("octopus prices", self._refresh_octopus),
                          ("price lists", self._refresh_price_lists), ("power cuts", self._refresh_powercuts),
                          ("weather warnings", self._refresh_warnings), ("lightning", self._refresh_lightning), ("grid down", self._refresh_outage)):
            asked[name] = cast("ConfigEntry[Any]", self.config_entry).async_create_background_task(self.hass, job(), f"homepower {name} refresh")
        if not self._started:
            # the first decisions wait a little for what they are planned with: decided without the prices or the forecast, a
            # goal would charge at any price until the next cycle (#815). What takes longer goes on in the background
            await asyncio.wait([t for name, t in asked.items() if name not in ("updates", "octopus prices", "power cuts", "weather warnings", "lightning")], timeout=FIRST_WAIT_S)
        # A battery removed while we were reading is dropped; one added meanwhile waits for the next cycle.
        adapters = [a for a in adapters if a.config.device_id in self._snap.devices]
        actuals = {k: v for k, v in actuals.items() if k in self._snap.devices}
        for a in adapters:
            did = a.config.device_id
            if did in actuals:
                was = self._snap.devices[did].link
                self._note_link(self._snap.devices[did], actuals[did], mono)
                self._log_link(a, was, self._snap.devices[did].link)
        self._check_keys(adapters)

        self._observe_temp(now)
        grid = self._grid_w(actuals)
        clock = _time.monotonic()
        ages = self._power_ages(adapters, clock)
        self._grid_lag.note(clock, actuals, ages, own={did for did in self._snap.devices if self._commanded(did) in (None, Mode.AUTO)})
        told = {did: st.last_apply for did, st in self._snap.devices.items() if st.last_apply is not None}
        # what the batteries (and the solar limits) are steered by: the reading, brought up to date (#739)
        taken: tuple[float | None, float, float] = self._grid_taken(clock)
        self._grid_lag.learn(self.grid_source or "", grid, *taken)
        steer = self._grid_lag.now_w(grid, *taken)
        self.grid_shift = 0.0 if grid is None or steer is None else steer - grid
        steer = self._grid_lag.now_w(grid, *taken, told=told)        # (from the moment of the batteries' own readings, #1352)
        if grid is not None:
            self._grid_last = (grid, taken)
        elif self._grid_last is not None:                    # missing for a reading or two: the last one stands in, that much older (#1185)
            last, (age, seen, span) = self._grid_last
            if clock - seen <= POWER_GAP_S and (age or 0.0) + clock - seen <= GRID_STALE_AFTER_S:
                steer = self._grid_lag.now_w(last, (age or 0.0) + clock - seen, clock, span, told=told)
        self.solar_ext_w = self._ext_solar(actuals)
        rates = self._rates()
        self.profile.away = self._away_long(now)           # the use of an empty house is no usual use (#1336)
        self._exp_table = self._export_table()
        event = self._grid_event_on()
        if event != self.grid_event:
            self.grid_event = event
            self._log("events", "grid event ended" if not event else "grid event started: "
                      + ("batteries discharge and nothing charges from the grid" if self._sends() else "nothing is sent to the batteries"))
        free = self._free_on()
        if free != self.free_now:
            self.free_now = free
            self._log("events", "free electricity session ended" if not free else "free electricity session started: "
                      + ("the batteries charge from the grid" if self._sends() else "nothing is sent to the batteries"))
        # (what is shown, recorded and warned about stays the reading itself)
        level = {did: self._steady.reading(did, act, mono) for did, act in actuals.items()}
        reserve_floor, backup = max(self._forecast_floor(now), self._frost_floor(now)), self.backup_active
        try:
            self.day_plan = self._day_plan(rates, now, level, max(reserve_floor, self.settings.engine.backup_pct if backup else 0))
        except Exception:  # noqa: BLE001 - without a plan the simpler rules apply
            self._log_failure("day plan", "day plan failed; using the simpler rules this cycle")
            self.day_plan = None
        self._calibrate(now, actuals)
        before_event, full_goal = self._event_goal(now), self._full_goal(now)
        for a in adapters:
            did, held = a.config.device_id, self._snap.devices.get(a.config.device_id)
            if held is not None and not held.release_pending and did not in self.testing and actuals[did].online and a.clung():
                self._log(did, "handed back, but under control again by itself: told again")
                self._set_release(did, held, True)
                self._retry_handback.add(did)           # (while paused too)
        world = World(
            now=now, settings=_replace(self.settings.engine, wear_cost=self._wear(rates), zero_import_device=self._zero_device()), schedules=self.schedules,
            goals=self.goals + [g for g in (before_event, full_goal) if g is not None], day_plan=self.day_plan,
            export_price_now=self._export_price_now(rates, now), buyback_price=self._buyback_price(rates, now),
            # with a day plan the house's own use is in the plan, so only the level the user set is kept back from paid export
            export_keep_pct=(0 if not self.settings.engine.export_discharge else int(self.settings.export_keep_pct or 0) if self.day_plan
                             else self._export_keep_pct(rates, now)), grid_event=event,
            overrides=self._active_overrides(now), grid_w=steer, condition_ok=self._condition_ok, usage_wh=self._usage_wh,
            backup_active=backup, away=self.away, away_long=self._away_long(now), load_blocks=self._load_blocks(), reserve_floor_pct=reserve_floor,
            grid_fresh=self.grid_age_s is None or self.grid_age_s <= GRID_STALE_AFTER_S,
            rates=rates, forecast_kwh=self._goal_forecast(now), forecast_by_day=self._forecast_by_day(now), sunsets=self._sunsets(now), cheap_now=self._is_cheap(rates, now, self._price_now(rates, now)),
            devices=[DevIn(self._effective_config(a.config), level[a.config.device_id],
                           self._snap.devices[a.config.device_id].release_pending,
                           self._snap.devices[a.config.device_id].guard_held,
                           bool(a.config.extra.get("control_enabled", True)), self._has_solar(a.config),
                           heats=bool(a.config.extra.get("self_heats")) and self.heat_watch.allowed(a.config.device_id, mono),
                           kept_pct=self.manager.kept_back(a.config.device_id), commanded=self._commanded(a.config.device_id), told_w=self._told_since(a.config.device_id, clock - ages.get(a.config.device_id, 0.0)),
                           due_w=self._told_since(a.config.device_id, clock - ages.get(a.config.device_id, 0.0) - OBEYS_IN_S),
                           lately_let_go=mono - self._let_go_at.get(a.config.device_id, -LET_GO_S) < self.budget.wait_s(a.config.device_id, now.strftime("%Y-%m-%d")),
                           flaps=self._flaps(a, mono), held_why=self._own_held.get(a.config.device_id, ""),
                           out=bool(a.config.extra.get("control_enabled", True)) and (actuals[a.config.device_id].protected or self.link(a.config.device_id) == "offline")) for a in adapters],
            export_better=self._export_better(rates, now),
            dispatching=self._dispatching(), carbon_at=self._carbon_lookup(),
            solar_ceiling=self._solar_ceilings(now, actuals, rates),
            free_ceiling=self._free_room(now, actuals, rates, reserve_floor), free_now=free,
            efficiency={a.config.device_id: charge_efficiency(self.health.overall(a.config.device_id, RECENT_WEEKS)) for a in adapters},
            given={a.config.device_id: self._one_way(a.config.device_id) for a in adapters},
            round_trip=self._round_trip(),
            wear=self._wear_weights(actuals),
            price_now=self._price_now(rates, now), price_later_max=self._price_later_max(rates, now),
            price_scale=to_main_units(1000.0, self._unit(rates)) / 1000,
            cold_extra_wh=self.weather.get("extra_wh", 0.0) if self.settings.weather_boost else 0.0,
            cold_note=self.weather.get("note", ""),
            **self._full_world(),
        )
        try:
            res = compute(world)
        except Exception:  # noqa: BLE001 - a decision bug must never take the integration down or send odd commands
            self._log_failure("engine", "decision engine failed; leaving the batteries alone this cycle")
            res = Result(notes=["internal error in the decision engine: no commands were sent this cycle (see the Home Assistant log)"])
        self.last_result = res
        self._let_go_at.update(dict.fromkeys(res.let_go, mono))
        self._note_own_holds(res, mono)
        self.shadow_wants = self._shadow_compute(world)

        to_send: list[Any] = []                 # (adapter, command) to send once every battery has been decided
        over = self._over_limits(world)
        for a in adapters:
            did = a.config.device_id
            st = self._snap.devices.get(did)
            if st is None:        # removed while this cycle was reading
                continue
            if next((x for x in self.adapters if x.config.device_id == did), None) is not a:
                continue          # replaced while this cycle was reading (settings saved, control switched off): its next cycle decides with the new settings
            st.actual = actuals[did]
            want = res.wants.get(did)
            st.desired = None if want is None else a.fit(want)
            st.reason = res.reasons.get(did, "")
            if st.desired is not None and a.config.extra.get("driver") in OWN_ZERO_DRIVERS:
                st.desired = self._sparing(did, st, st.desired, world, mono)
            st.guard_held = res.guard_held.get(did, False)
            if st.release_pending and (self.manager.safe or self.paused and did in self._retry_handback):
                # still to be handed back (it did not answer when safe mode was switched on): whatever the plan wants of it (#824)
                st.desired, st.reason, st.guard_held = Desired(Mode.AUTO), "handing back to the battery", False
            try:
                self._note_decision(a, st, actuals[did], world, res, grid, now)
            except Exception:  # noqa: BLE001 - the decision log is for people: a bug there must not stop control of this or the next battery
                self._log_failure(f"decision log {did}", "could not record the decision for %s", did)
            if st.desired is None:  # nothing manages it: device runs its own logic
                st.decision = None
                st.unconfirmed = 0
                st.last_error = None   # nothing is being asked of it, so an old failure no longer applies
                st.awaiting_confirm = False      # nor is there a command waiting to be allowed
                continue
            if st.desired.mode is Mode.AUTO and st.actual.online and st.actual.could_be(Mode.AUTO) and did not in self.testing:
                self._set_release(did, st, False)  # handed back and confirmed
            control_on = bool(a.config.extra.get("control_enabled", True))
            if did in self.testing or ((self.paused or not control_on) and not self._may_hand_back(a, st)):
                st.decision = None  # monitor-only / paused / being tested: read and report, never write
                if did not in self.testing:     # nothing is being sent, so "not following" / "failed" no longer apply
                    st.unconfirmed, st.last_error = 0, None
                continue
            fresh = materially_different(st.last_applied, st.desired) or relieves(st.last_applied, st.desired, *over)   # new instruction: no cooldown
            st.decision, diffs = decide(st.desired, st.actual, now=mono, last_apply=None if fresh else st.last_apply,
                                        cooldown_s=self.settings.cooldown_s)
            again = None
            if (st.decision is Decision.OK and st.desired.mode is not Mode.AUTO and not st.actual.protected
                    and (st.last_apply is None or mono - st.last_apply >= self.settings.cooldown_s) and (again := a.behind(st.desired, st.actual.soc))):
                st.decision = Decision.APPLY
            if st.decision is Decision.SKIP_PROTECTED:
                self._log_unsent(did, st, "protected", st.desired, f"the battery's own protection is active: {st.desired.mode.value}"
                                 f"{f' {st.desired.power_w} W' if st.desired.power_w else ''} not sent")
            elif st.decision is Decision.APPLY:
                to_send.append((a, self._apply_and_verify(a, st, st.desired, diffs, again)))
            elif st.decision is Decision.OK:
                st.unconfirmed = 0
                if st.last_error is not None:        # it took the command after all (only its answer was lost): not failed (#1198)
                    st.last_error = None
                    self._log(did, "confirmed: the battery is doing it, although the command seemed to fail")
                if st.last_command and str(st.last_command["result"]).startswith(("failed", "not yet", "waiting")):
                    st.last_command["result"] = "confirmed"          # (the Diagnostics tab said "not yet confirmed" until the next one)
        # Every decision is made above; the commands go out together, so a battery that is slow to answer (EcoFlow's cloud
        # can take several 15 s requests) does not hold up the commands to the others.
        async with self._send_lock():
            # Decided before a pause, safe mode or unload that happened while this cycle was deciding: drop what would now
            # be refused, so nothing lands after the hand-back. Handing back is always still sent (except when closing).
            keep = []
            for a, job in to_send:
                st = self._snap.devices.get(a.config.device_id)
                auto = st is not None and st.desired is not None and st.desired.mode is Mode.AUTO
                current = next((x for x in self.adapters if x.config.device_id == a.config.device_id), None) is a
                if getattr(self, "_closing", False) or (self.paused and not auto) or not current or a.config.device_id in self.leaving:
                    job.close()
                    if st is not None:
                        st.decision = None
                else:
                    keep.append((a, job))
            to_send = keep
            results = await asyncio.gather(*(job for _a, job in to_send), return_exceptions=True)
            if not getattr(self, "_closing", False):
                await self._renew(adapters)
        for (a, _job), outcome in zip(to_send, results):
            if isinstance(outcome, BaseException) and not isinstance(outcome, asyncio.CancelledError):
                try:
                    raise outcome
                except Exception:  # noqa: BLE001 - logged once per problem; the other batteries' commands went out
                    self._log_failure(f"apply {a.config.device_id}", "sending a command to %s failed", a.config.device_id)

        for a in adapters:
            did = a.config.device_id
            if (st := self._snap.devices.get(did)) is not None and a.config.extra.get("self_heats"):
                self._watch_heating(did, st, did in res.heating and self._told(did) is not None, mono)

        if not self._started:
            self._started = True
            try:
                self._startup_check(actuals)
            except Exception:  # noqa: BLE001 - a report must never stop control
                _LOGGER.debug("startup check failed", exc_info=True)
        else:
            self._startup_follow(actuals)
        if not self.paused:
            await self._keepalive(mono, adapters)
        self.last_grid = grid
        # a reading too old to steer by (a sensor stuck on its last value) is no reading for what follows it too (#308): added up
        # it is energy that never flowed, the diverted load would run from the grid for as long as it stayed stuck on export, and
        # a monitor-only battery's would-be cost would be priced at the export rate while it read as exporting
        live = grid if self.grid_age_s is None or self.grid_age_s <= GRID_STALE_AFTER_S else None
        steps: tuple[Callable[[], Any], ...] = (lambda: self._account(now, wall, actuals, live, rates), lambda: self._check_alerts(mono, adapters), lambda: self._learn_rates(adapters), lambda: self._watch_advice(now, wall, actuals, rates), lambda: self._advice_messages(now), lambda: self._record_plan(now, actuals), lambda: self._record_shadow(now, wall, actuals, rates, live), lambda: self._watch_trials(now, actuals), lambda: self._watch_firmware(now, actuals), lambda: self._outside(self._run_appliances, now), lambda: self._watch_traces(wall, now, actuals), lambda: self._check_tariff_drift(wall),
                     lambda: self._check_events(now, wall, actuals, rates), lambda: self._watch_pv(now, mono, actuals),
                     lambda: self._outside(self._divert, mono, actuals, live), lambda: self._outside(self._sync_x1_limits, mono, adapters),
                     lambda: self._note_solar(now), lambda: self._outside(self._heat_storage, now, wall, rates),
                     lambda: self._outside(self._curtail_solar, now, wall, rates))
        for i, step in enumerate(steps):
            try:   # accounting / alerts are secondary: a bug there must not stop control
                r = step()
                if asyncio.iscoroutine(r):
                    await r
            except Exception:  # noqa: BLE001
                self._log_failure(f"secondary step {i}", "secondary step failed (accounting/alerts); control continues")
        if mono - self._last_persist >= PERSIST_EVERY_S:
            self._last_persist = mono
            try:
                await self.manager.save_runtime()
            except Exception:  # noqa: BLE001
                self._log_failure("save", "could not save HomePower state")
        return self._snap

    async def _outside(self, step: Callable[..., Awaitable[None]], *args: Any) -> None:
        """A cycle's step that sets something besides the batteries' mode (a load, a heater, a limit): not once HomePower is
        stopping, which waits for one going on now before it puts everything back (#1063)."""
        async with self._outside_lock():
            if not getattr(self, "_closing", False):
                await step(*args)

    async def _renew(self, adapters: list[DeviceAdapter]) -> None:
        """A command that runs out on the battery's side (a dispatch, a remote-control timeout) sent again before it does, only
        while HomePower may write to the battery (#492): never while paused, with its control off, or under Test control (the
        test sends its own commands, outside the send lock)."""
        due = [a for a in adapters if not (self.paused or a.config.device_id in self.testing
                                           or not a.config.extra.get("control_enabled", True))]

        async def one(a: DeviceAdapter) -> None:
            try:
                await asyncio.wait_for(a.renew(), APPLY_TIMEOUT_S)
            except Exception:  # noqa: BLE001 - tried again next cycle; the battery's own timeout is the safe side
                _LOGGER.debug("renewing the command failed for %s", a.config.device_id, exc_info=True)
        await asyncio.gather(*(one(a) for a in due))

    async def _keepalive(self, mono: float, adapters: list[DeviceAdapter]) -> None:
        """Feed device-side comms watchdogs while we hold a battery in forced control."""
        for a in adapters:
            st = self._snap.devices.get(a.config.device_id)
            if st is not None and (st.release_pending and a.config.extra.get("watchdog") and a.config.extra.get("control_enabled", True)
                    and mono - st.last_keepalive >= KEEPALIVE_EVERY_S):
                st.last_keepalive = mono
                try:
                    await a.keepalive()
                except Exception:  # noqa: BLE001
                    _LOGGER.debug("keepalive failed for %s", a.config.device_id, exc_info=True)

    async def _sync_x1_limits(self, mono: float, adapters: list[DeviceAdapter]) -> None:
        """Optional: keep an Anker X1's own import/export limits in line with HomePower's (every few minutes). With the option
        off, the battery monitor-only, or an X1 that does not measure the house (you said No, or its own grid meter is not
        answering: an X1 on another building's supply, say, where the house's limits are not its limits), the limits HomePower
        wrote are taken back off, putting back what was there before."""
        s = self.settings
        if self.paused or mono - self._last_limit_sync < 300:
            return                                     # paused: batteries are left exactly as they are
        self._last_limit_sync = mono
        for a in adapters:
            drv = getattr(a, "driver", None)
            if not (a.config.extra.get("house_meter") and hasattr(drv, "set_grid_limits")):
                continue
            did = a.config.device_id
            st = self._snap.devices.get(did)
            house = self._measures_house(a.config) and not (a.config.extra.get("grid_meter", "auto") == "auto"
                                                            and st is not None and st.actual is not None and st.actual.grid_metered is False)
            mirror = s.x1_grid_limits and a.config.extra.get("control_enabled", True) and house
            if mirror and s.dry_run:
                continue                               # test run: nothing new is written (handing back still is, below)
            if not mirror and not any(k.startswith(f"x1lim:{did}:") for k in self._event_state):
                continue                               # nothing of HomePower's in the inverter
            if st is None or not (st.actual and st.actual.online) or (st.actual and st.actual.off_grid):
                continue
            try:          # each X1 on its own: one not answering must not stop the others' limits being kept in line (#317)
                await self._x1_limits(a, s.engine.import_limit_w if mirror else None, s.engine.export_limit_w if mirror else None)
            except Exception:  # noqa: BLE001 - tried again at the next sync
                self._log_failure(f"x1lim:{did}", "could not keep %s's own grid limits in line", did)

    async def _x1_limits(self, a: DeviceAdapter, import_w: int | None, export_w: int | None) -> None:
        did = a.config.device_id
        mine, orig = x1_limits_take(self._event_state, did)
        try:
            changed = await cast("DirectAdapter", a).driver.set_grid_limits(import_w, export_w, mine, orig)   # only X1 batteries get here
        finally:
            x1_limits_keep(self._event_state, did, mine, orig)
        if changed:
            self._log(did, "set the inverter's own " + " and ".join(changed))

    async def release_x1_limits(self, device_id: str) -> None:
        """A battery is being deleted: take HomePower's own X1 limits off it first, putting back what was there before."""
        a = next((x for x in self.adapters if x.config.device_id == device_id), None)
        if a is None or not hasattr(getattr(a, "driver", None), "set_grid_limits") or \
                not any(k.startswith(f"x1lim:{device_id}:") for k in self._event_state):
            return
        try:
            await asyncio.wait_for(self._x1_limits(a, None, None), HANDBACK_TIMEOUT_S)
        except Exception as err:  # noqa: BLE001 - best effort: deleting must still work with the battery unreachable
            from .drivers.modbus import ModbusError
            expected = isinstance(err, (OSError, asyncio.TimeoutError, ModbusError))
            _LOGGER.warning("could not take HomePower's limits off %s (%s); check them in the Anker app", device_id,
                            err or type(err).__name__, exc_info=not expected)
            tell_limits_left(self.hass, device_id, a.config.name)       # it is being deleted: nothing will retry
        for k in [k for k in self._event_state if k.startswith((f"x1lim:{device_id}:", f"x1orig:{device_id}:"))]:
            del self._event_state[k]

    def _schedule_refresh(self) -> None:
        """The next cycle, also with Home Assistant's "Enable polling for updates" off for HomePower: this steers batteries, and
        without it one told to charge or hold stayed that way for good, unsaid (#1106)."""
        entry = self.config_entry
        if entry is None or not entry.pref_disable_polling:
            super()._schedule_refresh()
            return
        self.config_entry = None                      # (what the timer asks about the switch; back before anything else runs)
        try:
            super()._schedule_refresh()
        finally:
            self.config_entry = entry

    # ------------------------------------------------------------------ weather (cold-day target)

    def _startup_check(self, actuals: dict[str, Actual]) -> None:
        """Once after each start: what was picked up again, and which batteries cannot be reached."""
        m = self.manager
        found = (("saved hand-back setting", "saved hand-back settings", len(m.ecoflow_orig)),
                 ("learned charge rate", "learned charge rates", len(self.rate_learner.rates)),
                 ("command result", "command results", sum(len(v) for v in self.traces.results.values())),
                 ("day of plan history", "days of plan history", len(self.plan_log.days)),
                 ("battery held from before", "batteries held from before", getattr(self, "_held_at_start", 0)))
        restored = {one if n == 1 else many: n for one, many, n in found}
        self._startup_restored = restored
        self._startup_down = [a.config.device_id for a in self.adapters if not (actuals.get(a.config.device_id) and actuals[a.config.device_id].online)]
        self._startup_later: list[str] = []
        self.startup_note = self._startup_text()
        self._log("events", self.startup_note)

    def _startup_text(self) -> str:
        names = {a.config.device_id: a.config.name for a in self.adapters}
        return startup_summary(self._startup_restored, [names.get(d, d) for d in self._startup_down], [names.get(d, d) for d in self._startup_later])

    def _startup_follow(self, actuals: dict[str, Actual]) -> None:
        """A battery the start could not reach that answers now: the note says so (it is shown on Diagnostics until the next
        start; the activity log keeps the line as it was)."""
        back = [d for d in getattr(self, "_startup_down", []) if (act := actuals.get(d)) is not None and act.online]
        if back:
            self._startup_down = [d for d in self._startup_down if d not in back]
            self._startup_later += back
            self.startup_note = self._startup_text()

    def _watch_heating(self, did: str, st: DeviceStatus, asked: bool, now: float) -> None:
        """A cold battery asked for its full power so that it heats itself (#689): is it doing anything with it?"""
        act = st.actual
        working = act is not None and ((act.power_w or 0.0) >= HEAT_SHOWS_W or (heating_w(act) or 0.0) >= HEAT_SHOWS_W)
        if self.heat_watch.watch(did, asked and act is not None and act.online, bool(st.last_error) or st.unconfirmed >= 2, working, now):
            self._log(did, "asking for full power in the cold did not heat it: charging as it offers again for an hour")

    def _effective_config(self, cfg: DeviceConfig) -> DeviceConfig:
        """The battery's config with the charge rate it has really shown (batteries that pick their own rate)."""
        if cfg.caps.power_control:
            return cfg
        caps, rate = cfg.caps, self.rate_learner.rates.get(cfg.device_id)
        if rate and rate != caps.max_charge_w:
            caps = _replace(caps, max_charge_w=rate)
        if Mode.CHARGE in caps.supported_modes and self.traces.verdict(cfg.device_id) == "unreliable":
            caps = _replace(caps, supported_modes=frozenset(caps.supported_modes - {Mode.CHARGE}))   # it has not worked: stop relying on it
        return cfg if caps is cfg.caps else _replace(cfg, caps=caps)

    @staticmethod
    def _grid_charging(st: DeviceStatus) -> bool:
        """Is this battery being told to charge from the grid at a fixed power (schedule, goal, override, backup)? Not where it is charged a
        little only because it cannot be held (#1424)."""
        return (st.desired is not None and st.desired.mode is Mode.CHARGE and st.reason.startswith(FORCING_REASONS)
                and "(solar only)" not in st.reason and "(grid + solar)" not in st.reason and A_LITTLE not in st.reason)

    def _log_unsent(self, did: str, st: DeviceStatus, kind: str, want: Desired, msg: str) -> None:
        """An instruction that is not sent (a test run, waiting to be allowed, the battery's own protection) comes round every
        cycle: said when it is new or really different, else once per cooldown, not every 10 s (#708)."""
        now, last = _time.monotonic(), st.last_said
        if (last is not None and last[0] == kind and not materially_different(last[1], want)
                and now - last[2] < self.settings.cooldown_s):
            return
        st.last_said = (kind, want, now)
        self._log(did, msg)

    async def _apply_and_verify(self, a: DeviceAdapter, st: DeviceStatus, want: Desired, diffs: list[Diff],
                                again: str | None = None) -> None:
        did = a.config.device_id
        st.last_apply = _time.monotonic()
        if self.settings.dry_run and want.mode is not Mode.AUTO:   # test run: show what would be sent, send nothing (re-logged once per cooldown); handing back is still sent
            what = want.mode.value + (f" {want.power_w} W" if want.power_w else "")
            st.last_command = {"at": dt_util.now().isoformat(), "mode": want.mode.value, "power_w": want.power_w, "result": "dry run: not sent"}
            self._log_unsent(did, st, "dry run", want, f"{st.reason or 'plan'}: DRY RUN: would send {what}")
            return
        if want.mode is not Mode.AUTO and self._unproven(a):
            st.awaiting_confirm = True        # a battery whose control is unproven: the first command waits for the user
            self._log_unsent(did, st, "confirm", want, f"waiting for you to allow the first {want.mode.value} command (button on the battery's card), or pass Test control")
            return
        if not a.config.caps.power_control and not self.budget.allow(did, dt_util.now().strftime("%Y-%m-%d"), want.mode is Mode.AUTO):
            full = (f"Daily limit of {self.budget.limit} commands reached for {a.config.name}: HomePower will not send more "
                    "until tomorrow (it can still hand the battery back).")
            st.last_error = full
            self._log_unsent(did, st, "budget", want, full)
            if want.mode is Mode.HOLD and st.release_pending and st.last_applied is not None and st.last_applied.mode is not Mode.HOLD:
                # it is charging, and should stop (the import limit, say): that much handing it back does too (#1389)
                await self._apply_and_verify(a, st, Desired(Mode.AUTO), diffs, "instead, so that it stops charging")
                st.last_error = st.last_error or full
            return
        self._log(did, f"{st.reason or 'plan'}: sending {in_words(diffs) if again is None else f'{want.mode.value} {again}'}")
        st.awaiting_confirm = False
        if power_change(st.last_applied, want) < 0:             # (counted when it is sent: wanted, it was at every cycle until then, #1421)
            self._lowered_at[did] = [t for t in self._lowered_at.get(did, ()) if st.last_apply - t < 3600] + [st.last_apply]
        st.last_applied = want
        if want.mode is not Mode.AUTO:
            self._set_release(did, st, True)
        st.last_command = {"at": dt_util.now().isoformat(), "mode": want.mode.value, "power_w": want.power_w, "result": "sent",
                           "why": st.reason, "soc": st.actual.soc if st.actual else None, "target_soc": want.target_soc,
                           "price": self._price_now(self._rates(), dt_util.now()), "grid_w": self.last_grid}
        try:
            try:
                await asyncio.wait_for(a.apply(want), APPLY_TIMEOUT_S)
            except asyncio.TimeoutError as err:
                raise RuntimeError(f"the battery did not answer the command within {APPLY_TIMEOUT_S} s") from err
            st.actual = await self._read(a)
            self._note_link(st, st.actual, _time.monotonic())     # a failed re-read is stale readings too, not offline at once
            st.last_error = None
            if not a.config.caps.power_control and want.mode in (Mode.CHARGE, Mode.HOLD):
                room = want.mode is Mode.HOLD or (st.actual.soc is None or st.actual.soc < (want.target_soc or 95) - 3) and not st.actual.not_charging
                if room:
                    self.traces.start(did, want.mode.value, self._wall(), dt_util.now().isoformat(), st.actual.soc, st.actual.power_w,
                                      a.config.caps.max_charge_w)
                else:
                    self.traces.cancel(did)
            # Vendor state can lag; a remaining mismatch is retried after the cooldown.
            # No reading after the command is not a confirmation (an offline battery shows no differences at all).
            left = decide(want, st.actual, now=st.last_apply, last_apply=None)[1]
            remaining = in_words(left, sending=False) if st.actual.online else "no reading after the command"
            st.unconfirmed, st.waited = next_unconfirmed(st.unconfirmed, st.waited, bool(remaining), not a.config.caps.power_control,
                                                         self.traces.grace(did, self.settings.cooldown_s))
            st.last_command["result"] = "confirmed" if not remaining else ("waiting for the cloud to show it" if st.waited and not st.unconfirmed else "not yet confirmed")
            if want.mode is Mode.AUTO:
                self.traces.cancel(did)            # handed back: whatever it was doing before is no longer being judged
            if want.mode is Mode.AUTO and not remaining:
                self._set_release(did, st, False)  # handed back and confirmed
            self._log(did, "confirmed" if not remaining else f"not yet confirmed: {remaining}")
        except Exception as err:  # noqa: BLE001 - one device must not stop the others
            from .drivers.modbus import describe_failure
            # plain words for the alert, the phone and the panel (a Modbus failure, not "<ip>:502 unreachable: TimeoutError()",
            # #549); the log keeps the whole text
            st.last_error = describe_failure(err)
            st.last_command["result"] = f"failed: {st.last_error}"
            self._log(did, f"apply failed: {err}")

    # ------------------------------------------------------------------ control test
    @staticmethod
    def _test_watts(a: DeviceAdapter) -> int:
        """Test power: 100 W, but 300 W for the local EcoFlow driver, whose power sign is unconfirmed (the direction check needs a step
        clearly above the house's own ups and downs; 300 W for a few seconds either way is harmless)."""
        return 300 if a.config.extra.get("driver") == "ecoflow_modbus" else 100

    def repair_done(self, device_id: str, tested_ok: bool = False) -> None:
        """A Repairs fix for this battery finished, and Home Assistant removed the issue. Its alerts are forgotten so they are
        raised again (with a new issue) if the problem carries on; after a passed test the old count of missed commands goes."""
        for kind in ("unconfirmed", "stuck", "nothold"):
            self.alerts.forget(f"{kind}:{device_id}")
        if tested_ok:
            st = self._snap.devices.get(device_id)
            if st is not None:
                st.unconfirmed = 0
            self.charge_watch.forget(device_id)
            self.hold_watch.forget(device_id)

    async def test_control(self, device_id: str) -> dict[str, Any]:
        """Send a tiny safe command, check the battery follows it, then hand it back. Pauses normal control of it."""
        a = next((x for x in self.adapters if x.config.device_id == device_id), None)
        if a is None:
            return {"ok": False, "steps": [{"name": "find battery", "ok": False, "detail": "unknown battery"}]}
        steps: list[dict[str, Any]] = []
        drv: Any = getattr(a, "driver", None)
        if device_id in self.testing:
            return {"ok": False, "steps": [{"name": "already testing", "ok": False, "detail": "a test of this battery is already running: wait for it to finish"}]}
        if self.manager.safe:
            return {"ok": False, "steps": [{"name": "safe mode", "ok": False, "detail": "safe mode is on, so HomePower sends nothing: leave safe mode first"}]}

        async def within(coro: Awaitable[Any], limit: float = APPLY_TIMEOUT_S) -> Any:
            """A battery that stops answering mid-test must not hang the test (and keep the battery out of control) for ever."""
            try:
                return await asyncio.wait_for(coro, limit)
            except asyncio.TimeoutError as err:
                raise RuntimeError(f"the battery did not answer within {limit:g} s") from err

        async def fresh() -> Actual:
            """What the battery says now: asked again, not its last answer repeated."""
            if hasattr(drv, "_cache"):
                drv._cache = None
            return cast(Actual, await within(a.read()))

        def step(name: str, ok: bool, detail: str = "") -> bool:
            steps.append({"name": name, "ok": ok, "detail": detail})
            return ok

        caps = a.config.caps
        allowed = bool(a.config.extra.get("control_enabled", True))
        if len(caps.supported_modes) < 2:
            step("control allowed", False, "this battery is read only: there is nothing for HomePower to tell it")
            return {"ok": False, "steps": steps}
        if not step("control allowed", allowed, "" if allowed else "turn on 'Let HomePower send commands' for this battery first"):
            return {"ok": False, "steps": steps}
        self.testing.add(device_id)
        try:
            before = await within(a.read())
            if not step("battery readable", before.online, "" if before.online else "could not read the battery"):
                return {"ok": False, "steps": steps}
            free = not before.protected          # its own protection, or the grid down and it running the house: never fought
            if not step("battery free to be told", free, "" if free else ("the grid is down and it is running the house" if before.off_grid
                        else "it reports its own protection (calibrating, or a fault)") + ": test again once that has ended"):
                return {"ok": False, "steps": steps}
            soc = before.soc if before.soc is not None else 50
            if Mode.CHARGE in caps.supported_modes and soc < min(95, own_charge_limit(before) or 100):     # (at its own limit it takes nothing, #1047)
                want = Desired(Mode.CHARGE, min(self._test_watts(a), caps.max_charge_w or 100))
            elif Mode.DISCHARGE in caps.supported_modes and soc > max(caps.min_soc, 15) + 5:
                want = Desired(Mode.DISCHARGE, min(self._test_watts(a), caps.max_discharge_w or 100))
            elif Mode.HOLD in caps.supported_modes:
                want = Desired(Mode.HOLD)
            else:                               # (set up from entities with no Hold, #565)
                step("something to try", False, f"at {soc:.0f}% it is not charged or discharged in a test, and it has no Hold: "
                     "test again when its charge is between 20% and 95%")
                return {"ok": False, "steps": steps}
            want = a.fit(want)                      # (the least its number entity takes may be more than the test's power, #738)
            self._set_release(device_id, self._snap.devices[device_id], True)
            slow = not caps.power_control          # cloud batteries (EcoFlow) take a while to show a change
            if slow and want.mode is Mode.CHARGE and Mode.HOLD in caps.supported_modes:
                # Guided check: first prove the simpler command (Hold) takes effect, then Charge.
                await within(a.apply(Desired(Mode.HOLD)))
                held, waited_h = None, 0
                while held is None or (held.mode is not Mode.HOLD and waited_h < 45):
                    await asyncio.sleep(10)
                    waited_h += 10
                    held = await fresh()
                step("sent hold", held.mode is Mode.HOLD,
                     f"after {waited_h} s {_reports(held)} (Hold raises its backup reserve to the current charge level)")
            await within(a.apply(want))
            after, waited = None, 0
            # through another integration's entities: some show a new value only at their next refresh (Solis: up to 30 s, #562)
            by_entities = bool(a.config.extra.get("entities"))

            def follows(x: Actual) -> tuple[bool, bool]:
                return (x.mode is want.mode or want.mode in x.maybe,
                        want.power_w is None or x.set_power_w is None or abs(x.set_power_w - min(want.power_w, want.power_w if x.set_power_top_w is None else x.set_power_top_w)) <= max(10.0, (x.set_power_step_w or 0.0) / 2 + 1))
            while after is None or (waited < (45 if slow or by_entities else 0)
                                    and not (all(follows(after)) if by_entities else after.mode is want.mode)):
                await asyncio.sleep(10 if slow else 6)
                waited += 10 if slow else 6
                after = await fresh()
            ok_mode, ok_pw = follows(after)
            step(f"sent {want.mode.value}" + (f" {want.power_w} W" if want.power_w and caps.power_control else ""), ok_mode and ok_pw,
                 _reports(after) + (", no set power" if after.set_power_w is None else f", set to {round(after.set_power_w)} W"))
            if slow and want.mode is Mode.CHARGE:
                later = await fresh()
                moved = (later.power_w or 0) >= 50 or (later.soc or 0) > soc + 0.5
                if moved:
                    self.traces.reset(device_id)       # proven by hand: Charge is offered again
                steps.append({"name": "battery actually charged", "ok": moved, "info": True, "detail": (
                    f"after {waited} s: power {'?' if later.power_w is None else round(later.power_w)} W, charge {'?' if later.soc is None else round(later.soc)} %. "
                    + ("Raising the reserve does start charging on this battery." if moved else
                       "The reserve was raised but it did not start charging yet: it may ignore the reserve in its current operating mode, "
                       "or it was already full. Check its app, and try again with the charge level lower."))})
            if a.config.extra.get("driver") == "ecoflow_modbus" and want.mode in (Mode.CHARGE, Mode.DISCHARGE) and ok_mode:
                # The set point reads back from the same register that was written, so it cannot show a reversed sign: check the
                # battery's own power reading moves the way the command says (only for the local EcoFlow driver, whose sign is unconfirmed; an info line).
                await asyncio.sleep(6)
                later = await within(a.read())
                sign = 1 if want.mode is Mode.CHARGE else -1
                p, p0 = later.power_w, before.power_w
                moved = None if p is None or p0 is None else (p - p0) * sign       # how far the power moved the way the command asks
                half = (want.power_w or 100) * 0.4
                if moved is None:
                    detail, good = "the battery did not report its power", True
                elif moved < -half:
                    detail = (f"asked to {want.mode.value} {want.power_w} W but the battery's power went from {p0:.0f} W to {p:.0f} W, the opposite way."
                              + (" Its charge/discharge sign looks reversed: tick 'Reverse the charge/discharge sign' in this battery's connection settings and test again."
                                 if a.config.extra.get("driver") == "ecoflow_modbus" else " Check its app for a mode or schedule overriding HomePower."))
                    good = False
                elif moved > half:
                    detail, good = f"asked to {want.mode.value} {want.power_w} W; the battery's power went from {p0:.0f} W to {p:.0f} W.", True
                else:
                    detail, good = f"asked to {want.mode.value} {want.power_w} W; the battery's power is {p:.0f} W (it had not clearly moved yet, so the direction could not be checked).", True
                steps.append({"name": "power moves the right way", "ok": good, "info": True, "detail": detail})
            elif caps.power_control and want.mode in (Mode.CHARGE, Mode.DISCHARGE) and ok_mode and after.power_w is not None:
                # the setting reads back; does the battery do it (#1197)? Some take half a minute
                sign, w, waited, p, now = (1 if want.mode is Mode.CHARGE else -1), want.power_w or 100, 0, after.power_w, after
                while p * sign < w * 0.4 and waited < POWER_WAIT_S:
                    await asyncio.sleep(5)
                    waited += 5
                    now = await fresh()
                    if now.power_w is not None:
                        p = now.power_w
                did = p * sign >= w * 0.4
                was = did and before.power_w is not None and before.power_w * sign >= w * 0.4
                verb = "charging" if want.mode is Mode.CHARGE else "discharging"
                steps.append({"name": "battery's power followed", "ok": did, "info": True, "detail":
                              f"asked to {want.mode.value} {w} W; " + (f"it was {verb} already ({p:.0f} W now), so this does not show whether it follows." if was
                              else f"its power is {p:.0f} W." if did else f"after {waited} s its power is still {p:.0f} W: it took the setting but has not acted on it. "
                              + (now.not_charging or "It may be slow; if a schedule does nothing either, check its own app for a mode or schedule overriding HomePower."))})
            await within(a.apply(Desired(Mode.AUTO)))
            final, waited = None, 0
            while final is None or (by_entities and waited < 45 and not final.could_be(Mode.AUTO)):
                await asyncio.sleep(3)
                waited += 3
                final = await fresh()
            ok_back = final.could_be(Mode.AUTO)
            step("handed back", ok_back, _reports(final))
            if ok_back:
                self._set_release(device_id, self._snap.devices[device_id], False)
        except Exception as err:  # noqa: BLE001 - report, then still try to hand back
            from .drivers.modbus import describe_failure
            step("error", False, describe_failure(err))          # (plain words, #549)
            try:
                await within(a.apply(Desired(Mode.AUTO)), HANDBACK_TIMEOUT_S)
            except Exception:  # noqa: BLE001
                pass
        finally:
            self.testing.discard(device_id)
            if (left := self._snap.devices.get(device_id)) is not None and left.release_pending:
                self._retry_handback.add(device_id)     # not handed back: tried again by the loop, while paused too (#696)
        result = {"ok": all(s["ok"] for s in steps if not s.get("info")), "steps": steps}
        # shown in the setup check; the steps also go into the hardware report
        self.manager.tests[device_id] = {"ok": result["ok"], "at": dt_util.now().isoformat(),
                                         "steps": [{k: s.get(k) for k in ("name", "ok", "detail", "info")} for s in steps][:12]}
        self.hass.async_create_task(self.manager.save_runtime())
        return result

    # ------------------------------------------------------------------ views for the UI

    def stop_listening(self) -> None:
        """Stop reacting to phone notification buttons. Safe to call more than once; needed on unload or reload, or the
        old coordinator would keep answering taps through a manager that no longer owns the saved state."""
        unsub, self._unsub_action = getattr(self, "_unsub_action", None), None
        if unsub:
            unsub()

    async def async_close(self) -> None:
        self.stop_listening()
        self._drop_reads([])
        await self.manager.save_runtime()
        for a in self.adapters:
            await a.close()

    async def release_all(self, force: bool = False, closing: bool = False) -> None:
        """Best effort on shutdown: hand every battery we forced back to its own control. While paused nothing is touched,
        unless `force` (safe mode, and the notification's hand-back button, mean it even when paused). `closing` (unload,
        reload, Home Assistant stopping): no cycle sends a command after this. Either way it waits for commands already
        going out, so none of them lands after the hand-back."""
        if closing:
            self._closing = True               # at once: no cycle starts sending from here on
        got = await self.hold_sending(HANDBACK_TIMEOUT_S if closing else None)     # (Home Assistant waits for this at shutdown)
        set_out = closing and await self._hold(self._outside_lock(), HANDBACK_TIMEOUT_S, "a load, heater or limit was still being set")
        try:
            if closing:
                await self._release_diverter()
                try:
                    await asyncio.wait_for(self._release_heat(), HANDBACK_TIMEOUT_S)    # heating targets put back (#413)
                except Exception:  # noqa: BLE001 - stopping must still finish
                    _LOGGER.warning("could not put the heating targets back while stopping", exc_info=True)
                try:
                    await asyncio.wait_for(self.release_curtail(), HANDBACK_TIMEOUT_S)    # solar output limits put back (#498)
                except Exception:  # noqa: BLE001 - stopping must still finish
                    _LOGGER.warning("could not put the solar output limits back while stopping", exc_info=True)
            await self._release_all(force)
        finally:
            if set_out:
                self._outside_lock().release()
            if got:
                self._send_lock().release()

    async def hold_sending(self, limit: float | None = None) -> bool:
        """Wait for the commands going out now and keep new ones from starting, for at most so long. True: the caller has the
        send lock, and lets it go."""
        return await self._hold(self._send_lock(), APPLY_TIMEOUT_S + READ_TIMEOUT_S if limit is None else limit, "a command was still going out")

    async def _hold(self, lock: asyncio.Lock, limit: float, still: str) -> bool:
        try:
            await asyncio.wait_for(lock.acquire(), limit)
            return True
        except TimeoutError:
            _LOGGER.warning("%s after %s s; handing the batteries back anyway", still, limit)
            return False

    async def _release_diverter(self) -> None:
        """Unloaded, disabled or removed: a load switched on for spare solar is switched off, or nothing would ever switch it
        off again and it would run on the grid (an immersion heater all night). A restart or reload decides it afresh."""
        ent = getattr(self, "_divert_entity", "") or getattr(self.manager, "divert_on", "")
        if not (ent and getattr(self, "diverter", None) is not None and (self.diverter.on or ent in self._divert_told_off)):
            return
        if self.run_has(ent):                       # its appliance run goes on after a restart, and switches it off (#840)
            self.diverter.on, self.manager.divert_on = False, ""
            return
        try:
            await asyncio.wait_for(self.hass.services.async_call("homeassistant", "turn_off", {"entity_id": ent}, blocking=True),
                                   HANDBACK_TIMEOUT_S)
            st = self.hass.states.get(ent)
            if st is not None and st.state in ("on", "unavailable", "unknown"):
                # its switch did not answer (no error is given for that): remembered, so the next start switches it off (#826)
                self._log("divert", f"{ent} did not switch off while HomePower is stopping: tried again when it starts")
            else:
                self.diverter.on, self.manager.divert_on = False, ""
                self._log("divert", f"{ent} switched off (HomePower stopping)")
            if power := self.settings.divert_power_entity:      # its diverter's power to its lowest, as when the load goes off (#367)
                await self._divert_set(power, 0.0, False, None)
        except Exception:  # noqa: BLE001 - stopping must still finish; remembered, so the next start switches it off
            _LOGGER.warning("could not switch %s off while stopping", ent, exc_info=True)

    def _outside_lock(self) -> asyncio.Lock:
        lock: asyncio.Lock | None = getattr(self, "_outside_lock_obj", None)
        if lock is None:
            lock = self._outside_lock_obj = asyncio.Lock()
        return lock

    def _send_lock(self) -> asyncio.Lock:
        lock = getattr(self, "_send_lock_obj", None)
        if lock is None:
            lock = self._send_lock_obj = asyncio.Lock()
        return lock

    async def _release_all(self, force: bool) -> None:
        if self.paused and not force:
            await self.manager.save_runtime()      # nothing to hand back, but the running totals must still be kept
            return
        async def one(a: DeviceAdapter, st: DeviceStatus) -> None:
            try:
                self.traces.cancel(a.config.device_id)
                await asyncio.wait_for(a.apply(Desired(Mode.AUTO)), HANDBACK_TIMEOUT_S)   # one hung battery must not hold up the rest
                st.last_applied = None        # what is asked of it next is a new command: no cooldown (#742)
                self._set_release(a.config.device_id, st, False)     # handed back: not "held from before" at the next start
                self._log(a.config.device_id, "handed back to its own control" + (" (HomePower stopping)" if getattr(self, "_closing", False) else ""))
            except Exception as err:  # noqa: BLE001 - flag stays set; the control loop keeps retrying, and so does the next start
                self._retry_handback.add(a.config.device_id)
                _LOGGER.warning("release failed for %s: %s", a.config.device_id, err)

        # all at once: Home Assistant waits for this at shutdown, so unreachable batteries cost one timeout, not one each
        held = [(a, st) for a in self.adapters if (st := self._snap.devices.get(a.config.device_id)) and st.release_pending]
        await asyncio.gather(*(one(a, st) for a, st in held))
        await self.manager.save_runtime()
