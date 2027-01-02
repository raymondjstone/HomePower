"""Persistent batteries, schedules and goals; runtime flags; and the bridge to the coordinator."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from datetime import date, datetime, timedelta
import logging
from functools import partial

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store

from .adapters.direct import DirectAdapter
from .adapters.ha_entities import HaEntityAdapter
from .const import DOMAIN, STORAGE_KEY, STORAGE_VERSION
from .coordinator import HomePowerCoordinator
from .core.alerts import silenceable
from .core.baddata import same_name
from .core.found import another_battery, commanded_at, same_battery
from .core.insights import DEFAULT_SCENES, SceneError, clean_scene
from .core.meters import meter_from_dict, solar_only
from .core.sockets import socket_from_dict
from .core.models import Desired, Mode
from .core.profiles import PROFILE_BY_ID, right_charge_w
from .core.serde import (check_new_device, check_watts,
    ValidationError,
    device_from_dict,
    sound_lists,
    current_abilities,
    device_to_dict,
    fill_from_probe,
    with_safe_floor,
    goal_from_dict,
    goal_to_dict,
    schedule_from_dict,
    schedule_to_dict,
)
from .drivers import discovery
from .drivers.anker import AnkerModbusDriver
from .drivers.ecoflow import EcoFlowApi, EcoFlowError, EcoFlowStreamDriver
from .drivers.ecoflow_modbus import EcoFlowModbusDriver
from .drivers.ecoflow_live import EcoFlowLive
from .drivers.apsystems import EzhiDriver
from .drivers.modbus_generic import GenericModbusDriver
from .drivers.alphaess import AlphaEssDriver
from .drivers.foxess import FoxEssDriver
from .drivers.homewizard_battery import HomeWizardBatteryDriver
from .drivers.hoymiles import HoymilesDriver
from .drivers.huawei import HuaweiDriver
from .drivers.indevolt import IndevoltDriver
from .drivers.marstek import MarstekDriver
from .drivers.powerwall import PowerwallDriver
from .drivers.sessy import SessyDriver
from .drivers.sigenergy import SigenergyDriver
from .drivers.solaredge import SolarEdgeDriver
from .drivers.solax import SolaxDriver
from .drivers.solis import SolisDriver
from .drivers.sungrow import SungrowDriver
from .drivers.sunsynk import SunsynkDriver
from .drivers.victron import VictronDriver
from .drivers.zendure import ZendureDriver
from .drivers.zendure_ha import ZendureHaDriver
from .manager_anker import AnkerMixin
from .manager_ecoflow_app import EcoFlowAppMixin
from .manager_details import DetailsMixin
from .manager_reserve import ReserveMixin
from .manager_backup import BackupMixin
from .manager_meters import MetersMixin
from .manager_sockets import SocketsMixin
from .manager_renames import RenamesMixin
from .manager_ihd import IhdMixin

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

    from .adapters.base import DeviceAdapter
    from .core.goals import Goal
    from .core.models import DeviceConfig
    from .core.schedule import ScheduleEntry


_LOGGER = logging.getLogger(__name__)

# driver -> (class, what it is built with): modbus (orig), http (session + orig), homewizard (session + tokens),
# hass (Home Assistant), hass+orig
VENDOR_DRIVERS: dict[str, tuple[Any, str]] = {
    "alphaess": (AlphaEssDriver, "modbus"), "huawei": (HuaweiDriver, "modbus"), "marstek": (MarstekDriver, "modbus"),
    "solis": (SolisDriver, "modbus"), "sungrow": (SungrowDriver, "modbus"), "solax": (SolaxDriver, "modbus"),
    "foxess": (FoxEssDriver, "modbus"), "victron": (VictronDriver, "modbus"), "sunsynk": (SunsynkDriver, "modbus"),
    "solaredge": (SolarEdgeDriver, "modbus"), "sigenergy": (SigenergyDriver, "modbus"), "zendure": (ZendureDriver, "http"),
    "sessy": (SessyDriver, "http"), "indevolt": (IndevoltDriver, "http"),
    "homewizard_battery": (HomeWizardBatteryDriver, "homewizard"), "hoymiles": (HoymilesDriver, "hass"),
    "tesla_powerwall": (PowerwallDriver, "hass+orig"), "zendure_ha": (ZendureHaDriver, "hass+orig"),
}


BATTERY_SENSOR_SUFFIXES = ("soc", "power", "solar", "target", "efficiency", "cycles", "pv_total", "soh", "measured_capacity",
                           "temperature", "status", "available_charge", "available_discharge", "heating", "backup_port") + tuple(
    f"own_total_{k}" for k in ("charge", "discharge", "load", "grid_in", "grid_out")) + tuple(   # sensor.py's per-battery unique ids
    f"pv{i}_{kind}" for i in range(1, 9) for kind in ("voltage", "current", "power"))                  # (the PV ones: Anker X1 only)


class HomePowerManager(MetersMixin, SocketsMixin, RenamesMixin, AnkerMixin, EcoFlowAppMixin, IhdMixin, DetailsMixin, ReserveMixin, BackupMixin):
    """Source of truth for user-defined batteries, schedules and goals (JSON dicts, validated)."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self._closed = False
        self.devices: dict[str, dict[str, Any]] = {}
        self.schedules: dict[str, dict[str, Any]] = {}
        self.goals: dict[str, dict[str, Any]] = {}
        self.meters: dict[str, dict[str, Any]] = {}         # smart meters (core/meters.py), not batteries: read, never controlled
        self._meter_srcs: dict[str, tuple[dict[str, Any], Any]] = {}     # their readers, kept while their settings are unchanged
        self.sockets: dict[str, dict[str, Any]] = {}        # sockets (core/sockets.py): in-house power sensors, read, never controlled
        self.socket_gaps_data: dict[str, Any] = {}         # ... and what is held back until a quiet one reads again (#1309)
        self.socket_log_data: dict[str, Any] = {}          # each socket's energy per half hour of each day
        self.found_meters: dict[str, dict[str, Any]] = {}   # Anker smart meters the network scan found, by address (not saved)
        self.coordinator: HomePowerCoordinator | None = None
        self.ihd_conf: dict[str, Any] = {}                  # the IHD tab's logins (manager_ihd.py)
        self.glow: Any = None
        self.homewizard: Any = None
        self.octopus: Any = None
        self.n3rgy: Any = None
        self.tibber: Any = None
        self.geo: Any = None
        self.anker: Any = None                              # the Anker app's schedules (manager_anker.py, #554)
        self.ecoflow_app: Any = None                        # the EcoFlow app's schedules (manager_ecoflow_app.py, #558)
        self.ihd_gen = 0                                    # bumped when the Glow sensors are removed
        self.paused = False
        self.backup = False       # manual "backup mode" (keep a reserve)
        self.away = False         # manual "away / holiday" mode
        self.safe = False         # safe mode: everything handed back, nothing sent until it is switched off
        self.unusable: dict[str, tuple[str, str]] = {}   # stored batteries whose settings could not be used: id -> (name, why)
        self.energy: dict[str, float] = {}       # lifetime kWh counters
        self.ledger_days: dict[str, dict[str, Any]] = {}   # savings ledger
        self.ledger_stores: dict[str, Any] | None = None   # cost of the energy stored in each battery (None = saved by an older version)
        self.profile_data: dict[str, Any] = {}             # learned usual household load
        self.usage_data: dict[str, Any] = {}               # grid import/export per half-hour per day (tariff comparison)
        self.daily_data: dict[str, Any] = {}               # daily self-consumption / cheap-rate figures
        self.health_data: dict[str, Any] = {}              # weekly battery efficiency
        self.grid_events: list[Any] = []              # times a battery reported the grid down
        self.trend_data: dict[str, Any] = {}               # daily temperature / pack-voltage spread per battery
        self.capacity_data: dict[str, Any] = {}            # usable capacity measured from long charge / discharge runs
        self.pv_health_data: dict[str, Any] = {}           # X1: which solar strings are used and their energy per day
        self.own_check_data: dict[str, Any] = {}           # each battery's own kWh counters against HomePower's, per day
        self.availability_data: dict[str, Any] = {}        # how much of each day each battery could be read
        self.solar_forecast_data: dict[str, Any] = {}      # the solar forecast per day (first total, latest hours), for forecast vs actual
        self.register_notes: dict[str, dict[str, str]] = {}   # the user's own names for registers they have identified
        self.scenes: dict[str, dict[str, Any]] = {}        # saved combinations of modes and limits
        self.event_state: dict[str, Any] = {}    # heads-up messages currently showing (and each battery's last firmware)
        self.tests: dict[str, dict[str, Any]] = {}         # last control-test result per battery
        self.hw_asked: set[str] = set()                    # battery types already asked about for a hardware report
        self.hw_never = False                              # "don't ask again" for hardware reports
        self.suppressed: dict[str, dict[str, Any]] = {}    # alert key -> {"label", "at"}: alerts the user silenced (one battery's)
        self.pv_seen: set[str] = set()           # batteries that have reported solar power (so they have panels)
        self.forecast_days: dict[str, float] = {}   # solar forecast kWh by date, kept so 'tomorrow' is still known after midnight
        self.divert_on: str = ""                 # the solar-surplus load we switched on (to switch it off after a restart)
        self._adapters: dict[str, tuple[dict[str, Any], DeviceAdapter]] = {}  # reuse live connections between rebuilds
        self.forced: set[str] = set()  # batteries HomePower has put into forced control
        self.weather_data: dict[str, Any] = {}                 # outdoor temperature by day and what it did to the house's use
        self.trace_data: dict[str, Any] = {}                   # what happened after each command to EcoFlow batteries
        self.confirmed: set[str] = set()             # batteries whose first command the user has allowed
        self.setup_dismissed: set[str] = set()       # setup-check items the user does not want on Overview again (#243)
        self.plan_log_data: dict[str, Any] = {}                # planned against actual power per half hour
        self.shadow_data: dict[str, Any] = {}                  # what control of monitor-only batteries would have done
        self.trials_data: dict[str, Any] = {}                  # guided first control: each battery's trial
        self.firmware_data: dict[str, Any] = {}                # each battery's firmware version, and its changes
        self.appliances_data: dict[str, Any] = {}              # appliances to run at the cheapest time
        self.budget_data: dict[str, Any] = {}                  # today's commands to each cloud battery
        self.advice_data: dict[str, Any] = {}                  # optional advice: losses, standard-rate import, nights, frost, runs
        self.charge_rates: dict[str, int] = {}       # measured charge power of batteries that pick their own rate
        self.hw_tokens: dict[str, dict[str, Any]] = {}        # HomeWizard battery API v2 tokens by address ({"token": ...})
        self.ecoflow_orig: dict[str, dict[str, Any]] = {}     # EcoFlow settings as they were before HomePower held/charged (kept across restarts)
        self._live_on = False                       # opt-in setting: EcoFlow live (MQTT) updates
        self.lost = False
        self._hubs: dict[tuple[Any, ...], EcoFlowLive] = {}   # live-update connections, one per EcoFlow account

    # ------------------------------------------------------------------ persistence
    async def async_load(self) -> None:
        stored = await self._store.async_load()
        data = stored or {}
        # nothing saved although HomePower was set up before (its copies say so): the file was damaged or lost (#1090)
        self.lost = stored is None or bool(data.get("lost"))
        kept = data.get("kept_settings")                       # left by a removal; not saved again
        self.kept_settings: dict[str, Any] = dict(kept) if isinstance(kept, dict) else {}
        def plain(key: str) -> dict[str, Any]:
            v = data.get(key)
            return v if isinstance(v, dict) else {}

        def seq(key: str) -> list[Any]:
            v = data.get(key)
            return v if isinstance(v, list) else []

        def rows(key: str, id_key: str) -> dict[str, Any]:     # a damaged row must never stop HomePower starting
            return {r[id_key]: r for r in seq(key) if isinstance(r, dict) and isinstance(r.get(id_key), str)}
        self.devices, self.schedules, self.goals = rows("devices", "device_id"), rows("schedules", "id"), rows("goals", "id")
        # (a damaged connection: that battery is to be set up again, the others go on, #1398)
        self.devices = {k: right_charge_w(d if isinstance(d.get("connection", {}), dict) else {**d, "connection": {}}) for k, d in self.devices.items()}
        for what, table in (("schedule", self.schedules), ("goal", self.goals)):
            for rid, row in list(table.items()):
                try:                                            # (never guessed as "all batteries": it would move ones it was not for, #1229)
                    table[rid] = sound_lists(row)
                except ValidationError as err:
                    del table[rid]
                    _LOGGER.warning("a stored %s (%s) is damaged and was left out: %s", what, rid, err)
        self.meters = {}
        for mid, raw in rows("meters", "meter_id").items():   # checked once here: everything after can rely on their shape
            try:
                self.meters[mid] = meter_from_dict(raw)
            except ValidationError as err:
                _LOGGER.warning("a stored smart meter (%s) is damaged and was left out: %s", mid, err)
        self.sockets = {}
        for sid, raw in rows("sockets", "socket_id").items():
            try:
                self.sockets[sid] = socket_from_dict(raw)
            except ValidationError as err:
                _LOGGER.warning("a stored socket (%s) is damaged and was left out: %s", sid, err)
        self.socket_log_data = dict(plain("socket_log"))
        self.socket_gaps_data = dict(plain("socket_gaps"))
        self.ihd_conf = {k: dict(v) if isinstance(v, dict) else [dict(x) for x in v if isinstance(x, dict)]   # the IHD tab's logins
                         for k, v in plain("ihd").items() if isinstance(v, (dict, list))}                    # (and its P1 meters)
        self.paused = bool(data.get("paused", False))
        self.backup = bool(data.get("backup", False))
        self.away = bool(data.get("away", False))
        self.safe = bool(data.get("safe", False)) and self.paused
        self.forced = {x for x in seq("forced") if isinstance(x, str)}
        self.energy = dict(plain("energy"))
        self.ledger_days = dict(plain("ledger"))
        self.ledger_stores = dict(plain("ledger_stores")) if "ledger_stores" in data else (None if self.ledger_days else {})
        self.profile_data, self.daily_data = dict(plain("profile")), dict(plain("daily"))
        self.usage_data = dict(plain("usage"))
        self.health_data = dict(plain("health"))
        self.grid_events, self.trend_data = list(seq("grid_events")), dict(plain("trend"))
        self.capacity_data = dict(plain("capacity"))
        self.register_notes = {k: dict(v) for k, v in plain("register_notes").items() if isinstance(v, dict)}
        self.event_state = dict(plain("event_state"))
        self.tests = {k: v for k, v in plain("tests").items() if isinstance(v, dict)}       # (a damaged one: no test result, #651)
        self.divert_on = str(data.get("divert_on") or "")
        self.pv_seen = {x for x in seq("pv_seen") if isinstance(x, str)}
        hw: Any = data.get("hw_report") if isinstance(data.get("hw_report"), dict) else {}
        asked = hw.get("asked")
        self.hw_asked = {x for x in asked if isinstance(x, str)} if isinstance(asked, list) else set()       # (#1398)
        self.hw_never = bool(hw.get("never"))
        sup: Any = data.get("suppressed") if isinstance(data.get("suppressed"), dict) else {}
        self.suppressed = {str(k): {"label": str(v.get("label") or k)[:200], "at": str(v.get("at") or ""), "until": str(v.get("until") or "")[:40]}
                           for k, v in sup.items() if isinstance(v, dict) and silenceable(k)}
        self.forecast_days = {k: v for k, v in plain("forecast_days").items() if isinstance(v, (int, float)) and v == v and abs(v) != float("inf")}
        self.plan_log_data, self.trace_data, self.weather_data = dict(plain("plan_log")), dict(plain("traces")), dict(plain("weather"))
        self.pv_health_data = dict(plain("pv_health"))
        self.shadow_data = dict(plain("shadow"))
        self.trials_data = dict(plain("trials"))
        self.firmware_data = dict(plain("firmware"))
        self.appliances_data = dict(plain("appliances"))
        self.advice_data, self.budget_data = dict(plain("advice")), dict(plain("budget"))
        self.own_check_data, self.availability_data = dict(plain("own_check")), dict(plain("availability"))
        self.solar_forecast_data = dict(plain("solar_forecast"))
        self.overrides_data = {k: v for k, v in plain("overrides").items() if isinstance(v, dict)}
        # batteries a sample warranty line was written for: each gets one once, so a sample the user deleted stays deleted
        self.warranty_seeded = {x for x in seq("warranty_seeded") if isinstance(x, str)}
        conf = data.get("confirmed")
        self.confirmed = {c for c in conf if isinstance(c, str)} if isinstance(conf, list) else set()
        dis = data.get("setup_dismissed")
        self.setup_dismissed = {k[:200] for k in dis if isinstance(k, str) and k} if isinstance(dis, list) else set()
        self.charge_rates = {k: int(v) for k, v in plain("charge_rates").items() if isinstance(v, (int, float)) and v == v and abs(v) != float("inf")}
        self.ecoflow_orig = {k: dict(v) for k, v in plain("ecoflow_orig").items() if isinstance(v, dict)}
        self.hw_tokens = {k: dict(v) for k, v in plain("hw_tokens").items() if isinstance(v, dict)}
        scenes: Any = data.get("scenes") if isinstance(data.get("scenes"), list) else DEFAULT_SCENES
        self.scenes = {s["name"]: s for s in scenes if isinstance(s, dict) and isinstance(s.get("name"), str)}

    async def _save(self) -> None:
        if self._closed:        # an action that ends after a removal or a reload: an erased file stays erased, a newer one is not undone
            return
        if self.lost and self.devices:                   # restored, or set up again: no longer said (#1090)
            from homeassistant.components import persistent_notification

            self.lost = False
            persistent_notification.async_dismiss(self.hass, "homepower_lost")
        c = self.coordinator
        await self._store.async_save({
            "lost": self.lost,
            "devices": list(self.devices.values()), "schedules": list(self.schedules.values()), "meters": list(self.meters.values()),
            "sockets": list(self.sockets.values()), "socket_log": c.socket_log.dump() if c else self.socket_log_data,
            "socket_gaps": c._socket_gaps.dump() if c else self.socket_gaps_data,
            "goals": list(self.goals.values()), "paused": self.paused, "backup": self.backup, "away": self.away, "safe": self.safe,
            "forced": sorted(self.forced),
            "energy": c.meter.totals if c else self.energy, "ledger": c.ledger.dump() if c else self.ledger_days,
            "ledger_stores": c.ledger.stores if c else (self.ledger_stores or {}),
            "profile": c.profile.dump() if c else self.profile_data, "daily": c.daily.dump() if c else self.daily_data, "usage": c.usage.dump() if c else self.usage_data,
            "grid_events": c.grid_events.dump() if c else self.grid_events, "trend": c.trend.dump() if c else self.trend_data, "capacity": c.capacity.dump() if c else self.capacity_data, "register_notes": self.register_notes,
            "health": c.health.dump() if c else self.health_data, "scenes": list(self.scenes.values()),
            "event_state": {k: v for k, v in (c._event_state if c else self.event_state).items() if v}, "tests": self.tests, "divert_on": self.divert_on, "pv_seen": sorted(self.pv_seen), "forecast_days": self.forecast_days,
            "hw_report": {"asked": sorted(self.hw_asked), "never": self.hw_never}, "suppressed": self.suppressed,
            "ecoflow_orig": self.ecoflow_orig, "hw_tokens": self.hw_tokens, "charge_rates": c.rate_learner.rates if c else self.charge_rates,
            "plan_log": c.plan_log.dump() if c else self.plan_log_data, "shadow": c.shadow.dump() if c else self.shadow_data,
            "trials": {k: t.dump() for k, t in c.trials.items()} if c else self.trials_data,
            "firmware": c.firmware.dump() if c else self.firmware_data,
            "appliances": {k: r.dump() for k, r in c.appliances.items()} if c else self.appliances_data,
            "advice": c.advice_dump() if c else self.advice_data, "pv_health": c.pv_health.dump() if c else self.pv_health_data,
            "own_check": c.own_counters.dump() if c else self.own_check_data, "budget": c.budget.dump() if c else self.budget_data,
            "availability": c.availability.dump() if c else self.availability_data,
            "solar_forecast": c.solar_log.dump() if c else self.solar_forecast_data,
            "overrides": c.dump_overrides() if c else getattr(self, "overrides_data", {}),
            "traces": c.traces.dump() if c else self.trace_data,
            "ihd": self.ihd_conf, "warranty_seeded": sorted(getattr(self, "warranty_seeded", ())),
            "weather": ({"temps": c.temp_log.dump(), "model": c.cold_model.dump()} if c else self.weather_data), "confirmed": sorted(self.confirmed), "setup_dismissed": sorted(self.setup_dismissed),
        })

    async def save_runtime(self) -> None:
        await self._save()

    def on_forced_change(self, ids: set[str]) -> None:
        self.forced = ids
        self.hass.async_create_task(self._save())

    # ------------------------------------------------------------------ building the live objects
    def make_adapter(self, cfg: DeviceConfig) -> DeviceAdapter:
        driver = cfg.extra.get("driver", "entities")
        if driver == "anker_modbus":
            did = cfg.device_id
            return DirectAdapter(cfg, AnkerModbusDriver(cfg, orig=self.ecoflow_orig.get(did), on_orig=partial(self._keep_orig, did)))
        if driver == "ecoflow_stream":
            did = cfg.device_id
            return DirectAdapter(cfg, EcoFlowStreamDriver(cfg, async_get_clientsession(self.hass), self._live_hub(cfg),
                                                          orig=self.ecoflow_orig.get(did), on_orig=partial(self._keep_orig, did)))
        if driver == "ecoflow_modbus":
            did = cfg.device_id
            return DirectAdapter(cfg, EcoFlowModbusDriver(cfg, orig=self.ecoflow_orig.get(did), on_orig=partial(self._keep_orig, did)))
        if driver == "modbus_generic":
            return DirectAdapter(cfg, GenericModbusDriver(cfg))
        if driver == "apsystems_ezhi":
            return DirectAdapter(cfg, EzhiDriver(cfg, async_get_clientsession(self.hass)))
        if driver in VENDOR_DRIVERS:
            return DirectAdapter(cfg, self._vendor_driver(driver, cfg))
        return HaEntityAdapter(self.hass, cfg)

    def _vendor_driver(self, driver: str, cfg: DeviceConfig) -> Any:
        """The drivers of #450-#468."""
        cls, needs = VENDOR_DRIVERS[driver]
        did = cfg.device_id
        kept = {"orig": self.ecoflow_orig.get(did), "on_orig": partial(self._keep_orig, did)}
        if needs == "modbus":
            return cls(cfg, **kept)
        if needs == "http":
            return cls(cfg, async_get_clientsession(self.hass), **kept)
        if needs == "homewizard":
            return cls(cfg, async_get_clientsession(self.hass), tokens=self._hw_token, on_token=self._keep_hw_token, **kept)
        if needs == "hass":
            return cls(cfg, self.hass)
        return cls(cfg, self.hass, **kept)                       # "hass+orig"

    def _hw_token(self, host: str) -> str | None:
        """A HomeWizard device's API v2 token: the one HomePower paired for a battery, else a P1 meter's from the IHD tab."""
        kept = self.hw_tokens.get(host)
        if isinstance(kept, dict) and kept.get("token"):
            return str(kept["token"])
        got = self.ihd_conf.get("homewizard") if isinstance(getattr(self, "ihd_conf", None), dict) else None
        for c in got if isinstance(got, list) else []:
            if isinstance(c, dict) and c.get("host") == host and c.get("token"):
                return str(c["token"])
        return None

    def _keep_hw_token(self, host: str, token: str) -> None:
        """A token paired for a HomeWizard device; "" when the device refused the one kept (forgotten)."""
        if token:
            self.hw_tokens[host] = {"token": token}
        elif self.hw_tokens.pop(host, None) is None:
            return
        self.hass.async_create_task(self._save())

    def _forget_hw_tokens(self, gone: dict[str, Any]) -> None:
        """A deleted HomeWizard battery's paired tokens (#486), unless another battery still uses that address."""
        conn = gone.get("connection") or {}
        used = {(d.get("connection") or {}).get(k) for d in self.devices.values() for k in ("host", "battery_host")}
        for host in {conn.get("host"), conn.get("battery_host")} - used - {None, ""}:
            self.hw_tokens.pop(str(host), None)

    def _keep_orig(self, device_id: str, value: dict[str, Any] | None) -> None:
        """An EcoFlow battery's own settings were remembered (or handed back): keep them across a restart."""
        if value:
            self.ecoflow_orig[device_id] = dict(value)
        else:
            self.ecoflow_orig.pop(device_id, None)
        self.hass.async_create_task(self._save())

    def _live_hub(self, cfg: DeviceConfig) -> EcoFlowLive | None:
        """One shared live-update connection per EcoFlow account."""
        c = cfg.extra.get("connection", {})
        key = (c.get("access_key"), c.get("secret_key"), c.get("region"))      # a corrected secret must not reuse the hub built with the old one
        hub = self._hubs.get(key)
        if hub is None:
            try:
                hub = self._hubs[key] = EcoFlowLive(EcoFlowApi(async_get_clientsession(self.hass), c.get("region", "global"),
                                                              c["access_key"], c["secret_key"]), self.hass.loop)
            except Exception:  # noqa: BLE001 - live updates are optional
                return None
            hub.enabled = self._live_on
        return hub

    def live_status(self) -> dict[str, Any] | None:
        """The EcoFlow live feed, for Settings and Diagnostics: on or off, connected, how many updates came, and why it is
        not working when it is not (aiomqtt missing, refused...). None when no EcoFlow battery uses it."""
        hubs = list(self._hubs.values())
        if not hubs:
            return None
        return {"on": bool(self._live_on), "connected": any(bool(h.connected) for h in hubs),
                "messages": sum(int(getattr(h, "messages", 0) or 0) for h in hubs),
                "problem": next((h.error for h in hubs if getattr(h, "error", None)), None)}

    def set_live(self, on: bool) -> None:
        self._live_on = on
        for hub in self._hubs.values():
            hub.enabled = on
            if not on:
                hub.stop()

    def build(self) -> tuple[list[DeviceAdapter], list[ScheduleEntry], list[Goal]]:
        """Validate everything stored and build adapters/schedules/goals; bad rows are skipped.

        Unchanged batteries keep their adapter (and open connection / remembered state)."""
        adapters: list[DeviceAdapter] = []
        schedules: list[ScheduleEntry] = []
        goals: list[Goal] = []
        keep: dict[str, tuple[dict[str, Any], DeviceAdapter]] = {}
        unusable: dict[str, tuple[str, str]] = {}
        for d in self.devices.values():
            try:
                cached = self._adapters.get(d["device_id"])
                if cached and cached[0] == d:
                    adapter = cached[1]
                else:
                    adapter = self.make_adapter(device_from_dict(d))
                keep[d["device_id"]] = (d, adapter)
                adapters.append(adapter)
            except (ValidationError, KeyError) as err:
                # its saved settings no longer pass (damaged, or a check added since): not read or controlled, and said so
                did = str(d.get("device_id") or "?")
                unusable[did] = (str(d.get("name") or did), str(err))
                if did not in self.unusable:
                    _LOGGER.warning("battery %s could not be set up from its saved settings: %s", did, err)
                continue
        self.unusable = unusable
        for did, (_, old) in self._adapters.items():
            if keep.get(did, (None, None))[1] is not old:
                self.hass.async_create_task(old.close())
        self._adapters = keep
        for s in self.schedules.values():
            try:
                schedules.append(schedule_from_dict(s))
            except ValidationError:
                continue
        for g in self.goals.values():
            try:
                goals.append(goal_from_dict(g))
            except ValidationError:
                continue
        return adapters, schedules, goals

    async def async_close(self) -> None:
        self._closed = True
        self.stop_ihd()
        for hub in self._hubs.values():
            hub.stop()
        for _, adapter in self._adapters.values():
            await adapter.close()
        for _, src in self._meter_srcs.values():
            await src.close()

    async def _apply(self) -> None:
        await self._save()
        if self.coordinator:
            self.coordinator.set_config(*self.build())
            self.coordinator.set_meters(self.build_meters())
            self.coordinator.set_sockets(self.build_sockets())
            await self.coordinator.async_request_refresh()

    # ------------------------------------------------------------------ setup helpers (panel + Configure flow)
    async def probe(self, raw: dict[str, Any]) -> dict[str, Any]:
        """Connect with the given settings and return live readings; never changes anything on the device."""
        raw = self._with_saved_secret(raw)
        # Placeholder limits only so the config validates; probing never uses or saves them.
        probe_raw = {"capacity_wh": 1000, "max_charge_w": 1000, "max_discharge_w": 1000,
                     **{k: v for k, v in raw.items() if v not in (None, "")},
                     "device_id": raw.get("device_id") or "probe", "name": raw.get("name") or "probe"}
        try:
            cfg = device_from_dict(probe_raw)
        except ValidationError as err:
            raise ValidationError(str(err)) from err
        live = self._live_adapter_for(raw, cfg)
        adapter = live or self.make_adapter(cfg)
        try:
            if not hasattr(adapter, "driver"):
                return {}
            info: dict[str, Any] = await cast(Any, adapter).driver.probe()
            return info
        except Exception as err:  # noqa: BLE001 - shown to the user as "could not connect"
            from .drivers.modbus import describe_failure      # (a Modbus failure in plain words, #548)
            raise ValidationError(f"could not read the battery: {describe_failure(err)}") from err
        finally:
            if live is None:   # never close the connection the control loop is using
                await adapter.close()

    def _live_adapter_for(self, raw: dict[str, Any], cfg: DeviceConfig) -> DeviceAdapter | None:
        """Testing a battery that is already connected reuses its connection: devices that accept a single
        client would otherwise refuse (or disturb) the second one."""
        cached = self._adapters.get(raw.get("device_id") or "")
        if cached is None:
            return None
        old_conn = cached[0].get("connection", {})
        new_conn = cfg.extra.get("connection", {})
        keys = ("host", "port", "unit_id", "sn", "region", "access_key", "secret_key", "username", "password", "model",
                "vebus_unit", "phases", "device_id", "battery_host")
        return cached[1] if all(old_conn.get(k) == new_conn.get(k) for k in keys) else None

    async def discover_anker(self, skip: set[str] | frozenset[str] = frozenset()) -> list[dict[str, Any]]:
        """Anker batteries on the local network. Addresses in `skip` are not contacted at all. Anker smart meters the scan
        finds are kept in found_meters (offered on the panel), and one HomePower reads that has moved gets its new address."""
        found = await self._scan_anker(set(skip) | self.meter_hosts())
        meters = [f for f in found if f.get("meter")]
        # what this scan found (a meter gone is no longer offered), and the ones that announced themselves, which a scan of
        # this subnet may not reach (a meter on another network): those stay until they are added
        self.found_meters = {**{h: f for h, f in self.found_meters.items() if f.get("announced")}, **{f["host"]: f for f in meters}}
        if meters:
            await self._move_meters(meters)
        return [f for f in found if not f.get("meter")]

    async def suppress_alert(self, key: str, on: bool, hours: float | None = None) -> None:
        """Silence one alert (one battery's or meter's: its key names it), for good or for `hours` (a snooze), or bring it back."""
        key = str(key).strip()
        if not silenceable(key):
            raise ValidationError("unknown alert")
        c = self.coordinator
        if on:
            from homeassistant.util import dt as dt_util

            from .core.clock import later

            until = later(dt_util.now(), timedelta(hours=hours)).isoformat(timespec="minutes") if hours else ""
            self.suppressed[key] = {"label": c.alert_label(key) if c else key, "at": dt_util.now().isoformat(timespec="minutes"), "until": until}
        elif self.suppressed.pop(key, None) is None:
            return
        await self._save()
        if c is not None:
            await c.alert_suppressed(key, on)

    async def dismiss_setup(self, key: str, dismissed: bool = True) -> None:
        """Hide one setup-check item from Overview for good (dismissed), or show it again; Diagnostics still lists it (#243)."""
        key = str(key).strip()
        if not key or len(key) > 200:
            raise ValidationError("unknown setup item")
        if dismissed:
            self.setup_dismissed.add(key)
        elif key in self.setup_dismissed:
            self.setup_dismissed.discard(key)
        else:
            return
        await self._save()
        if self.coordinator is not None:
            await self.coordinator.async_request_refresh()

    def _forget_suppressed(self, target: str) -> None:
        """A battery or meter removed: its silenced alerts go with it (a new one with the same name starts with none)."""
        def mine(key: str) -> bool:
            kind, _, rest = key.partition(":")
            if kind == "griddisagree":               # names its readings: "bat.<id>", "meter.<id>", joined with "|"
                return any(r in (f"bat.{target}", f"cloud.{target}", f"meter.{target}") for r in rest.split("|"))
            return rest.partition(":")[0] == target
        for key in [k for k in self.suppressed if mine(k)]:
            self.suppressed.pop(key)
        for key in [k for k in getattr(self, "setup_dismissed", set()) if k.partition(":")[2] == target]:
            self.setup_dismissed.discard(key)          # (its dismissed setup items: "tested:<id>" and the like)

    async def hw_report_answered(self, kinds: list[str], never: bool) -> None:
        """The user answered the hardware-report prompt: those types are not asked about again (nor any, with never)."""
        from .core.profiles import PROFILE_BY_ID

        known = set(PROFILE_BY_ID) | {str(d.get("kind")) for d in self.devices.values() if d.get("kind")}
        self.hw_asked |= {k for k in kinds if isinstance(k, str) and k in known}     # battery types only: nothing else is kept
        self.hw_never = self.hw_never or bool(never)
        await self._save()

    async def _scan_anker(self, skip: set[str]) -> list[dict[str, Any]]:
        hosts: list[str] = []
        try:
            from homeassistant.components import network

            for ad in await network.async_get_adapters(self.hass):
                if not ad.get("enabled"):
                    continue
                for v4 in ad.get("ipv4", []):
                    hosts += [h for h in discovery.subnet_hosts(v4["address"], int(v4["network_prefix"])) if h not in hosts and h not in skip]
        except Exception:  # noqa: BLE001
            return []
        return await discovery.scan(hosts)

    async def discover_ecoflow(self, region: str, access_key: str, secret_key: str) -> list[dict[str, Any]]:
        try:
            items = await EcoFlowApi(async_get_clientsession(self.hass), region, access_key, secret_key).devices()
        except EcoFlowError as err:
            raise ValidationError(str(err)) from err
        return [{"sn": i.get("sn"), "name": i.get("deviceName") or i.get("productName") or i.get("sn"),
                 "online": bool(i.get("online")), "product": i.get("productName")} for i in items if i.get("sn")]

    @staticmethod
    def _check_shape(raw: dict[str, Any]) -> None:
        """A battery as sent (a script's, a backup's) whose fields are of the wrong sort: said in words, not a bare error."""
        if not all(isinstance(raw.get(k, ""), (str, type(None))) for k in ("device_id", "kind")) or not isinstance(raw.get("connection") or {}, dict):
            raise ValidationError("a battery needs a text id and type, and its connection as a set of fields")

    def _with_saved_secret(self, raw: dict[str, Any]) -> dict[str, Any]:
        """When editing, a blank secret key means 'keep the one already stored'."""
        self._check_shape(raw)
        conn = dict(raw.get("connection") or {})
        old = self.devices.get(raw.get("device_id") or "", {}).get("connection", {})
        for secret in ("secret_key", "password"):
            if not conn.get(secret) and old.get(secret):
                conn[secret] = old[secret]
        if not conn.get("access_key") and old.get("access_key"):
            conn["access_key"] = old["access_key"]          # a backup file has both keys blanked: the stored ones come back
        return {**raw, "connection": conn}

    # ------------------------------------------------------------------ flags
    async def set_paused(self, paused: bool) -> None:
        self.paused = paused
        if not paused:
            self.safe = False
        await self._save()
        if self.coordinator:
            self.coordinator.async_update_listeners()

    async def set_safe(self, on: bool) -> None:
        """Safe mode: hand every battery back to its own control, then send nothing until it is switched off."""
        if on:
            # paused first, so no cycle forces a battery again between the hand-back and the pause
            self.paused = self.safe = True
            if self.coordinator:
                await self.coordinator.release_all(force=True)     # even if already paused: safe mode means handed back
                if not self.safe:
                    return                                 # switched off again meanwhile: the last thing asked counts (#1081)
            await self.set_paused(True)
            self.safe = True                               # set_paused(True) leaves it alone, but be explicit
            await self._save()
        else:
            await self.set_paused(False)

    async def set_backup(self, on: bool) -> None:
        self.backup = on
        await self._save()
        if self.coordinator:
            self.coordinator.async_update_listeners()        # its switch at once: a refresh soon after another waits (#1096)
            await self.coordinator.async_request_refresh()

    async def set_away(self, on: bool) -> None:
        self.away = on
        await self._save()
        if self.coordinator:
            self.coordinator.async_update_listeners()        # its switch at once: a refresh soon after another waits (#1096)
            await self.coordinator.async_request_refresh()

    # ------------------------------------------------------------------ mutations (raise ValidationError on bad input)
    async def _autofill(self, raw: dict[str, Any]) -> dict[str, Any]:
        """Capacity, power limits and minimum SOC come from the battery itself, not from the user."""
        profile = PROFILE_BY_ID.get(raw.get("kind"), PROFILE_BY_ID["custom"])
        driver = profile["driver"]
        if driver == "entities":
            return with_safe_floor(raw)
        need = ("capacity_wh", "max_charge_w", "max_discharge_w", "min_soc")
        if all(raw.get(k) not in (None, "") for k in need):
            return raw
        try:
            raw = fill_from_probe(raw, await self.probe(raw))
        except ValidationError:
            pass  # offline right now: fall through to the normal validation message
        if driver == "ecoflow_stream" or (driver == "modbus_generic" and not self._map_controls(raw)):
            # No power setpoint exists, so these only size the plan: a per-model estimate (editable), nothing for discharge.
            raw.setdefault("max_charge_w", int(profile.get("default_charge_w", 0)))
            raw.setdefault("max_discharge_w", 0)
        return with_safe_floor(raw)

    @staticmethod
    def _map_controls(raw: dict[str, Any]) -> bool:
        from .core.modbus_map import MapError, has_control, parse_map

        conn = raw.get("connection") or {}
        mp = conn.get("map") or PROFILE_BY_ID.get(raw.get("kind"), {}).get("preset_map")
        try:
            return has_control(parse_map(mp))
        except MapError:
            return False

    # ------------------------------------------------------------------ the daily safety copies

    async def _hand_back(self, device_id: str) -> bool:
        """Give a battery we are forcing back to its own control before we stop managing it. True when it is handed back (or was
        never forced); False when the command failed: the flag stays set and the control loop keeps retrying."""
        cached = self._adapters.get(device_id)
        c = self.coordinator
        if cached is None or (device_id not in self.forced and c is None):
            return True
        # commands going out now finish first, and none to this battery goes out after (the caller puts it in c.leaving): else
        # one already decided could land after the hand-back and leave it forced with nothing managing it (#742)
        got = c is not None and await c.hold_sending()
        try:
            if device_id not in self.forced:
                return True
            await asyncio.wait_for(cached[1].apply(Desired(Mode.AUTO)), 60)   # a hung battery must not hang the panel request
        except Exception:  # noqa: BLE001
            _LOGGER.warning("could not hand %s back before stopping control", device_id, exc_info=True)
            return False
        finally:
            if got and c is not None:
                c._send_lock().release()
        self.forced.discard(device_id)
        if c and device_id in c._snap.devices:
            c._snap.devices[device_id].last_applied = None
            c._set_release(device_id, c._snap.devices[device_id], False)      # also clears the coordinator's own saved copy
        return True

    @contextmanager
    def _leaving(self, device_id: str) -> Iterator[None]:
        """While a battery's control is being given up (deleted, control switched off): no cycle sends it anything."""
        c = self.coordinator
        if c is None:
            yield
            return
        c.leaving[device_id] += 1              # (counted: two at once, and the first one done does not end the other's)
        try:
            yield
        finally:
            c.leaving[device_id] -= 1
            if c.leaving[device_id] <= 0:
                del c.leaving[device_id]

    def being_let_go(self, device_id: str) -> bool:
        """Its control is being given up right now: nothing but the user changes its settings meanwhile (#1082)."""
        return self.coordinator is not None and device_id in self.coordinator.leaving

    def _check_new_device(self, raw: dict[str, Any]) -> None:
        check_new_device(raw, self.devices)

    def _check_not_twice(self, d: dict[str, Any]) -> None:
        """A battery being added is not one HomePower already has under another name (#1007). One already saved may be edited
        as it is: two that swapped addresses are put right one after the other."""
        if d["device_id"] not in self.devices and (name := same_battery(d, self.devices)) is not None:
            raise ValidationError(f"this is the battery HomePower already has as {name}: added twice, it would be counted twice "
                                  f"(if {name} has a new address, change that first)")

    def _with_saved_serial(self, raw: dict[str, Any]) -> dict[str, Any]:
        """The panel's form has no serial field, so an edit would drop the one discovery saved. It is kept while the battery stays
        at the same address; pointed at another address, it may be another battery, so the old serial is not carried over."""
        old = self.devices.get(str(raw.get("device_id") or ""))
        conn, was = raw.get("connection"), (old or {}).get("connection") or {}
        if not isinstance(conn, dict) or conn.get("serial") or not was.get("serial"):
            return raw
        try:
            same = (str(conn.get("host") or "").strip(), int(conn.get("port") or 502)) == (was.get("host"), int(was.get("port") or 502))
        except (TypeError, ValueError):
            return raw          # a port that is not a number: validation says so
        if not same:
            return raw
        return {**raw, "connection": {**conn, "serial": was["serial"]}}

    async def save_device(self, raw: dict[str, Any], new: bool = False) -> dict[str, Any]:
        if new and str(raw.get("device_id") or "").strip() in self.devices:
            # adding, not editing: never replace a battery that has the same id (one added meanwhile in another tab, say)
            raise ValidationError("A battery with that name already exists. Give this one a different name.")
        self._check_shape(raw)
        self._check_new_device(raw)
        check_watts(raw, self.devices.get(str(raw.get("device_id") or "")))
        raw = self._with_saved_serial(raw)
        d = device_to_dict(device_from_dict(await self._autofill(self._with_saved_secret(raw))))
        had = set(((self.devices.get(d["device_id"]) or {}).get("entities") or {}).values())     # only a newly picked one
        self.check_not_a_socket([e for e in (d.get("entities") or {}).values() if e not in had], "a battery's sensor")
        self._check_not_twice(d)
        old = self.devices.get(d["device_id"])
        with self._leaving(d["device_id"]) if self._letting_go(old, d) else nullcontext():
            await self._let_go(old, d)
            if self.devices.get(d["device_id"]) is not old:
                return d            # saved again, or deleted, while it was handed back: the last thing asked counts (#1082)
            await self._store_device(d, old)
        if new:                                    # (one added another way gets its sample when HomePower next starts)
            await self.seed_warranty()
        return d

    @staticmethod
    def _letting_go(old: dict[str, Any] | None, d: dict[str, Any]) -> bool:
        """These new settings end HomePower's control of the battery as it was: switched off, or its commands go elsewhere now."""
        return bool(old and old.get("control_enabled", True) and (not d["control_enabled"] or commanded_at(old) != commanded_at(d)))

    async def _let_go(self, old: dict[str, Any] | None, d: dict[str, Any]) -> None:
        """Before a battery's settings are replaced: never leave the one held until now forced (#1012)."""
        did = d["device_id"]
        if old is None or not self._letting_go(old, d):
            return
        st = self.coordinator._snap.devices.get(did) if self.coordinator else None
        away = st is not None and st.actual is not None and not st.actual.online
        if not d["control_enabled"] or not away:       # (away: it has a new address, say, and is handed back there)
            await self._hand_back(did)
        if another_battery(old, d):
            self.ecoflow_orig.pop(did, None)
            self.confirmed.discard(did)

    async def _store_device(self, d: dict[str, Any], old: dict[str, Any] | None) -> None:
        self.devices[d["device_id"]] = d
        if not old or str(old.get("name") or "") != d["name"]:
            self._keep_lines(d["device_id"], old)
        if old and str(old.get("name") or "") not in ("", d["name"]):   # its warranty line (or sample) follows the new name
            from .core.baddata import who_is
            from .core.warranty import renamed
            did, was = d["device_id"], {k: str(x.get("name") or "") for k, x in self.devices.items()} | {d["device_id"]: str(old["name"])}
            part = lambda who: who.lower() != did.lower() and who_is(who, was) == did      # (a line by part of its old name, #566)
            for key in ("warranty", "bad_data"):             # its bad-data periods too: else they would no longer be left out
                self._set_warranty(renamed(self._warranty_text(key), self._warranty_who(str(old["name"]), did),
                                           self._warranty_who(d["name"], did), part), key)
        await self._apply()

    def _keep_lines(self, did: str, old: dict[str, Any] | None) -> None:
        """A battery was added or got another name. A line that meant another battery until now, and with that name would mean this
        one or neither, is written so that it still does (two of the same name: by its id, #1326)."""
        from .core.baddata import who_is
        from .core.warranty import renamed
        now = {k: str(x.get("name") or "") for k, x in self.devices.items()}
        was = {k: v for k, v in now.items() if k != did} | ({did: str(old.get("name") or "")} if old else {})
        for other in now:
            lost = lambda who, k=other: who_is(who, was) == k != who_is(who, now)
            for key in ("warranty", "bad_data") if other != did else ():
                self._set_warranty(renamed(self._warranty_text(key), "", self._warranty_who(now[other], other), lost), key)

    # ------------------------------------------------------------------ warranty samples (Settings > Warranty)
    def _warranty_text(self, key: str = "warranty") -> str:
        c = self.coordinator
        return str(cast("ConfigEntry[Any]", c.config_entry).options.get(key) or "") if c is not None else ""

    def _warranty_who(self, name: str, device_id: str) -> str:
        """How a warranty line names a battery: by name, or by its id when the name cannot start a line (a colon ends the
        name there; a leading # makes the line a note) or is another battery's too (#1326)."""
        shared = any(k != device_id and same_name(x.get("name"), name) for k, x in self.devices.items())
        return name if ":" not in name and not name.lstrip().startswith("#") and not shared else device_id

    def _set_warranty(self, text: str, key: str = "warranty") -> None:
        """Write the warranty box (or another box of lines by battery: bad data) as HomePower changed it."""
        c = self.coordinator
        if c is None or text == self._warranty_text(key):
            return
        entry = cast("ConfigEntry[Any]", c.config_entry)
        self.hass.config_entries.async_update_entry(entry, options={**entry.options, key: text})

    def _added_on(self, device_id: str) -> date:
        """The day a battery was added: when Home Assistant first had its device, else today."""
        from homeassistant.helpers import device_registry as dr

        from .entity import battery_identifier, find_device

        from homeassistant.util import dt as dt_util

        today = dt_util.now().date()
        c = self.coordinator
        try:
            eid = cast("ConfigEntry[Any]", c.config_entry).entry_id if c is not None else ""
            dev = find_device(dr.async_get(self.hass), battery_identifier(eid, device_id), eid)
            at = getattr(dev, "created_at", None)
            day = dt_util.as_local(at).date() if isinstance(at, datetime) else None
        except Exception:  # noqa: BLE001 - only the sample's date: today will do
            day = None
        return day if day is not None and 2000 <= day.year and day <= today else today

    async def seed_warranty(self) -> None:
        """A sample warranty line for each battery that never had one (added now, or before samples were written): a note
        (`# ...`, so nothing is tracked) with the day it was added and common terms, for the user to put right and switch on."""
        from .core.warranty import day_first, has_line, sample_line

        if self.coordinator is None:
            return
        for key in ("warranty", "bad_data"):       # saved year first before dates were typed day first: shown as typed now
            self._set_warranty(day_first(self._warranty_text(key)), key)
        text, add, new = self._warranty_text(), [], [did for did in self.devices if did not in self.warranty_seeded]
        for did in new:
            d = self.devices[did]
            self.warranty_seeded.add(did)
            name = str(d.get("name") or did)
            who = self._warranty_who(name, did)
            if not has_line(text, {who.lower(), did.lower()}):
                add.append(sample_line(who, self._added_on(did)))
        if add:
            self._set_warranty("\n".join([x for x in [text.rstrip("\n")] if x] + add))
        if new:
            await self._save()

    async def confirm_first_command(self, device_id: str) -> None:
        """The user allowed the first real command to a battery whose control has not been proven yet."""
        if device_id not in self.devices:
            raise ValidationError("unknown battery")
        self.confirmed.add(device_id)
        await self._save()
        if self.coordinator:
            await self.coordinator.async_request_refresh()

    async def reorder_devices(self, device_ids: list[str]) -> None:
        """Put the batteries in the given order (ids not listed keep their place at the end)."""
        order = [i for i in dict.fromkeys(device_ids) if i in self.devices]
        order += [i for i in self.devices if i not in order]
        self.devices = {i: self.devices[i] for i in order}
        await self._apply()

    async def delete_device(self, device_id: str) -> None:
        with self._leaving(device_id):
            await self._delete_device(device_id)

    async def _delete_device(self, device_id: str) -> None:
        if self.coordinator is not None:
            await self.coordinator.release_x1_limits(device_id)     # its own X1 limits first, back to what was there before
        if not await self._hand_back(device_id):
            st = self.coordinator._snap.devices.get(device_id) if self.coordinator else None
            if st is not None and st.actual is not None and st.actual.online:
                # reachable but refused: deleting now would abandon it in a forced mode with nothing left to retry
                raise ValidationError("this battery is being held by HomePower and could not be handed back to its own control just now. "
                                      "Try again in a minute (or use Safe mode first); it was not deleted.")
            from .coord_base import tell_still_held

            tell_still_held(self.hass, [str((self.devices.get(device_id) or {}).get("name") or device_id)])
        self.register_notes.pop(device_id, None)
        gone = self.devices.pop(device_id, None) or {}
        from .core.warranty import without_samples
        self._set_warranty(without_samples(self._warranty_text(), {device_id.lower(), str(gone.get("name") or device_id).lower()}))
        self.warranty_seeded.discard(device_id)
        self._forget_hw_tokens(gone)
        self.forced.discard(device_id)
        self.tests.pop(device_id, None)
        self.ecoflow_orig.pop(device_id, None)
        self.confirmed.discard(device_id)
        self.pv_seen.discard(device_id)
        self.pv_seen.discard(f"~ext:{device_id}")
        self._forget_suppressed(device_id)
        self._remove_entities(device_id)
        for mid in [k for k, m in self.meters.items() if m.get("kind") == "anker_x1_meter" and (m.get("connection") or {}).get("battery") == device_id]:
            await self.delete_meter(mid)          # an X1's meter is read through that X1: it goes with it (its sensors, energy, circuits)
        for sk in self.sockets.values():          # a socket on its backup port: the house's now (else its draw is in no figure)
            if sk.get("parent") == device_id:
                sk["parent"] = ""
        for coll in (self.schedules, self.goals):  # drop references; an empty list would mean "all batteries"
            for item in coll.values():
                if device_id in item.get("device_ids", []):
                    item["device_ids"] = [x for x in item["device_ids"] if x != device_id]
                    if not item["device_ids"]:
                        item["enabled"] = False
        await self._apply()

    def _remove_entities(self, device_id: str) -> None:
        """Drop the sensors and the device of a deleted battery so they don't linger as 'unavailable'."""
        from homeassistant.helpers import device_registry as dr
        from homeassistant.helpers import entity_registry as er

        from .entity import battery_identifier, battery_unique_id, find_device

        c = self.coordinator
        if c is None:
            return
        try:  # cosmetic clean-up: it must never stop a battery being deleted
            reg, eid = er.async_get(self.hass), cast("ConfigEntry[Any]", c.config_entry).entry_id
            # its own sensors exactly (see sensor.py): a prefix would also catch another battery's ("garage" and "garage_2")
            mine = {battery_unique_id(eid, device_id, s) for s in BATTERY_SENSOR_SUFFIXES} | {f"{eid}_energy_bat_{device_id}_{d}" for d in ("in", "out")}
            for ent in list(er.async_entries_for_config_entry(reg, eid)):
                if ent.unique_id in mine:
                    reg.async_remove(ent.entity_id)
            devices = dr.async_get(self.hass)
            if device := find_device(devices, battery_identifier(eid, device_id), eid):
                devices.async_remove_device(device.id)
        except Exception:  # noqa: BLE001
            _LOGGER.debug("could not remove entities for %s", device_id, exc_info=True)

    @staticmethod
    def _put(store: dict[str, dict[str, Any]], key: str, row: dict[str, Any], was: str = "") -> None:
        """Keep a row under its name. Renamed (`was`: its name before), it takes the old one's place in the list: of two
        schedules with the same priority the first one runs, so its place must not change with its name (#938)."""
        if was and was != key and was in store:
            rows = [(key, row) if k == was else (k, v) for k, v in store.items() if k != key]
            store.clear()
            store.update(rows)
        else:
            store[key] = row

    async def save_schedule(self, raw: dict[str, Any], was: str = "") -> dict[str, Any]:
        s = schedule_to_dict(schedule_from_dict(raw))
        check_watts(raw, self.schedules.get(was or s["id"]))
        self._put(self.schedules, s["id"], s, was)
        await self._apply()
        return s

    async def delete_schedule(self, schedule_id: str) -> None:
        self.schedules.pop(schedule_id, None)
        await self._apply()

    async def save_goal(self, raw: dict[str, Any], was: str = "") -> dict[str, Any]:
        g = goal_to_dict(goal_from_dict(raw))
        check_watts(raw, self.goals.get(was or g["id"]))
        self._put(self.goals, g["id"], g, was)
        await self._apply()
        return g

    async def delete_goal(self, goal_id: str) -> None:
        self.goals.pop(goal_id, None)
        await self._apply()

    # ------------------------------------------------------------------ scenes
    async def save_scene(self, raw: dict[str, Any], was: str = "") -> dict[str, Any]:
        try:
            s = clean_scene(raw)
        except SceneError as err:
            raise ValidationError(str(err)) from err
        limits = raw.get("settings")
        check_watts(limits if isinstance(limits, dict) else {}, (self.scenes.get(was or s["name"]) or {}).get("settings"))
        self._put(self.scenes, s["name"], s, was)
        await self._save()
        return s

    async def delete_scene(self, name: str) -> None:
        self.scenes.pop(name, None)
        await self._save()

    async def apply_scene(self, name: str) -> None:
        """Switch to a saved scene: its flags, and any limits it sets (others stay as they are)."""
        s = self.scenes.get(name)
        if s is None:
            raise ValidationError(f"no scene called {name}")
        try:
            s = clean_scene(s)                               # a damaged or hand-edited saved scene: checked the same way as when saved
        except SceneError as err:
            raise ValidationError(f"scene {name} cannot be used: {err}. Edit and save it again") from err
        self.backup, self.away = bool(s["backup"]), bool(s["away"])
        self.paused = bool(s["paused"]) or self.safe          # safe mode means nothing is sent: a scene cannot quietly end it
        c = self.coordinator
        if s["settings"] and c is not None:
            entry = cast("ConfigEntry[Any]", c.config_entry)
            self.hass.config_entries.async_update_entry(entry, options={**entry.options, **s["settings"]})
        await self._save()
        if c is not None:
            c.async_update_listeners()
            await c.async_request_refresh()

    # ------------------------------------------------------------------ backup / restore

    # ------------------------------------------------------------------ views
    def warnings_for(self, kind: str, row: dict[str, Any]) -> list[str]:
        """Plain-language heads-ups about a schedule or goal that has just been saved (it is saved either way)."""
        from homeassistant.util import dt as dt_util

        from .core.report import goal_warnings, schedule_warnings

        devs = [{**d, "kept_pct": self.kept_back(d["device_id"])} for d in self.public_devices()]
        return schedule_warnings(row, devs, dt_util.now()) if kind == "schedule" else goal_warnings(row, devs)

    def public_devices(self) -> list[dict[str, Any]]:
        """Devices for the UI: secrets are never sent to the browser."""
        return [self.public_device(saved) for saved in self.devices.values()]

    @staticmethod
    def public_device(saved: dict[str, Any]) -> dict[str, Any]:
        """One battery for the UI, without its secret key or password."""
        d = dict(saved)
        conn = dict(d.get("connection", {}))
        for secret in ("secret_key", "password"):
            if secret in conn:
                conn[secret] = ""
                conn["secret_saved"] = True
        d["connection"] = conn
        d.update(current_abilities(saved))
        return d

    def entity_ids(self) -> dict[str, Any]:
        """HA entity ids of HomePower's own sensors (the panel uses them for long-term history)."""
        from homeassistant.helpers import entity_registry as er

        c = self.coordinator
        if c is None:
            return {}
        try:  # only used for the history charts: never let it break the panel's main payload
            reg = er.async_get(self.hass)
            eid = cast("ConfigEntry[Any]", c.config_entry).entry_id

            def find(uid: str) -> str | None:
                return reg.async_get_entity_id("sensor", DOMAIN, f"{eid}_{uid}")

            return {"battery_power": find("battery_power"), "grid_power": find("grid_power"),
                    "stored_energy": find("stored_energy"), "home_battery": find("home_battery"),
                    "savings_today": find("savings_today"), "price_now": find("price_now"),
                    "external_solar_power": find("external_solar_power"),
                    "devices": {d: {"soc": find(f"{d}_soc"), "power": find(f"{d}_power"), "solar": find(f"{d}_solar")}
                                for d in self.devices},
                    # the energy (kWh) sensors, for the Energy dashboard guide
                    "energy": {"grid_in": find("energy_grid_in"), "grid_out": find("energy_grid_out"), "solar": find("energy_pv_in"), "solar_used": find("energy_pv_used_in"),
                               "house": find("energy_load_in"),
                               "batteries": {d: {"in": find(f"energy_bat_{d}_in"), "out": find(f"energy_bat_{d}_out")} for d in self.devices},
                               # (a solar-only inverter's under its own name, #499: entity.meter_unique_id)
                               "meters": {m: {k: find(f"{'inverter' if solar_only(mm) else 'meter'}:{m}_{k}") for k in ("grid_in", "grid_out", "solar_in")}
                                          for m, mm in self.meters.items()}}}
        except Exception:  # noqa: BLE001
            _LOGGER.debug("entity id lookup failed", exc_info=True)
            return {}
