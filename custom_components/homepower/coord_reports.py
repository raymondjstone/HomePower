"""What the panel, Diagnostics and shared reports show: the live view, setup check, readiness, debug file and hardware report.

Part of HomePowerCoordinator (coordinator.py), kept in its own file so each file has one concern: the methods
run on the coordinator itself and use its state."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, TypeVar, cast

import re
import time as _time
from datetime import datetime, timedelta

from homeassistant.util import dt as dt_util

from .core.alarm_help import explain
from .core.clock import later
from .core.octopus_live import REGION_NAMES as OCTOPUS_REGIONS
from .core.meteoalarm import COUNTRY_NAMES
from .core.powercuts import DNO_NAMES, PART_NAMES
from .core.device_details import pack_fields
from .core.insights import RECENT_WEEKS
from .core.models import Actual, Mode, battery_pv_used

# said with the cover figure while a battery counted is not marked as powering the house in a power cut (#609)
ASSUMES_HOUSE = "assuming the batteries can power the house in a power cut (a plug-in battery powers only its backup sockets)"
from .core.preview import carries_out, find_conflicts, preview as build_preview
from .core.rates import in_pounds, to_main_units
from .core.reserve import limits_shown
from .core.report import charge_efficiency, ecoflow_report, hw_report_due
from .core.sanity import explain_idle
from .coord_base import _LOGGER, GRID_SLOW_AFTER_S, DeviceStatus, _PRIVATE_KEY, notify_exists

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .adapters.base import DeviceAdapter
    from .coord_base import Snapshot
    from .core.alerts import AlertTracker
    from .core.capacity import CapacityLog
    from .core.energy import EnergyMeter
    from .core.energy import Ledger
    from .core.insights import DailyStats
    from .core.insights import Diverter
    from .core.insights import GridEvents
    from .core.insights import Health
    from .core.insights import HealthTrend
    from .core.insights import LoadProfile
    from .core.insights import PlanLog
    from .core.insights import UsageHistory

    from .core.pv_health import PvHealth
    from .core.sanity import RateLearner
    from .core.settings import AppSettings

    from .core.traces import CommandTrace
    from .manager import HomePowerManager


_T = TypeVar("_T")


LEAST_HOUSE_W = 200          # a house hardly ever uses less
_TAB_NAMES = {"settings": "Settings", "meters": "Meters", "inverters": "Inverters", "ihd": "IHD"}     # (the panel's tab names)


class ReportsMixin:
    if TYPE_CHECKING:    # used here but defined on the class this is mixed into: declared for the type checker only
        own_counters: Any
        read_failure: Any
        availability: Any
        grid_compare: Any
        _setup_hints: Any
        advice_view: Any
        pushover_service: Any
        bad_data: Any
        update_view: Any
        powercuts_view: Any
        warnings_view: Any
        lightning_view: Any
        reading_log: Any
        alert_label: Any
        _meters_for_report: Any
        meters_view: Any
        curtail_view: Any
        sockets_view: Any
        sockets: list[dict[str, Any]]
        socket_readings: dict[str, dict[str, Any]]
        socket_flow: Any
        _combined: Any
        _condition_ok: Any
        _cycling: Any
        _day_ahead: Any
        _event_windows: Any
        _free_windows: Any
        _free_view: Any
        _wear: Any
        _export_better: Any
        _forecast_saves: Any
        _dispatch_found: Any
        _dispatching: Any
        _carbon_view: Any
        _export_view: Any
        _forecast_by_day: Any
        _has_solar: Any
        _effective_config: Any
        _usage_wh: Any
        _house_load: Any
        _whole_draw: Any
        _solar_total: Any
        meters: list[tuple[dict[str, Any], Any]]
        meter_readings: dict[str, Any]
        solar_ext_w: float | None
        solar_ext_source: str
        _log_failure: Any
        _price_now: Any
        _price_slots: Any
        _cheap_spans: Any
        cheap_ahead: Any
        emptying_until: Any
        _rates: Any
        _typed_main: Any
        _export_price_now: Any
        octopus_lines: Any
        _unit: Any
        _rates_entity: Any
        band_prices: Any
        _snap: Snapshot
        _tariff: Any
        tariff_bands: dict[str, Any] | None
        adapters: list[DeviceAdapter]
        alerts: AlertTracker
        _alert_msgs: dict[str, str]
        away: Any
        backup_active: Any
        backup_by: Any
        daily: DailyStats
        day_plan: Any
        diverter: Diverter
        forecast_floor: Any
        grid_age_s: Any
        grid_event: Any
        grid_events: GridEvents
        grid_source: Any
        grid_silent: list[str]
        hass: HomeAssistant
        health: Health
        last_grid: float | None
        last_result: Any
        ledger: Ledger
        link: Any
        manager: HomePowerManager
        meter: EnergyMeter
        overrides: Any
        paused: Any
        plan_log: PlanLog
        shadow: Any
        trials_view: Any
        profile: LoadProfile
        pv_health: PvHealth
        rate_learner: RateLearner
        schedules: Any
        goals: Any
        monthly_reports: Any
        appliances_view: Any
        settings: AppSettings
        shown_actual: Any
        shown_actuals: Any
        solar_room: Any
        solar_view: Any
        startup_note: Any
        traces: CommandTrace
        trend: HealthTrend
        capacity: CapacityLog
        usage: UsageHistory
        weather: Any
        _one_way: Any
        _floor_pct: Any
        _offline_hint: Any

    def readiness(self) -> dict[str, Any] | None:
        """How long the batteries could run the house if the grid went down now: the usable energy (above each battery's
        minimum) against the usual household load for the coming hours, or the current load if that is not learned yet.
        Ignores solar, so it is the cautious figure. What each battery loses on the way out counts in the hours (#877)."""
        now, wh, out, n, plug, kept = dt_util.now(), 0.0, 0.0, 0, False, 0.0
        for a in self.adapters:
            act = self.shown_actual(a.config.device_id)       # a battery read a moment ago still counts
            if act and act.online and act.soc is not None:
                mine = max(0.0, min(100.0, act.soc) - a.config.caps.min_soc) / 100 * a.config.caps.capacity_wh     # (as the total does)
                wh, out = wh + mine, out + mine * self._one_way(a.config.device_id)
                # (what its own backup reserve keeps from everyday use, which Overview's usable figure leaves out, #1128)
                kept += mine - max(0.0, min(100.0, act.soc) - self._floor_pct(a)) / 100 * a.config.caps.capacity_wh
                n += 1
                # in a power cut a plug-in battery powers only its own backup sockets unless they power the house (#609)
                plug = plug or not a.config.extra.get("backup_powers_house")
        if not n:
            return None
        hours: float | None
        left, t, hours, basis = out, now, 0.0, "usual use at this time of day"
        while hours < 72:
            e = self.profile.expected_wh(t, 0.5)
            if e is None:
                hours = None
                break
            if e >= left:
                hours += 0.5 * left / max(e, 1e-9)
                left = 0.0
                break
            left -= e
            t = later(t, timedelta(minutes=30))          # (real time: the hour the clocks repeat counted, the skipped one not)
            hours += 0.5
        if hours is None:
            # what the house uses now (the same figure as everywhere: _house_load), and the sockets on the batteries' backup ports
            acts = self.shown_actuals()
            now_w = self._whole_draw(acts, self.last_grid, self._house_load(acts, self.last_grid, self._solar_total(acts) or 0.0))
            basis = "the load right now"
            hours = out / now_w if now_w and now_w > 0 else None
        # (rounded as Overview's total usable is shown, to 0.01 then 0.1, so the two figures side by side agree when nothing is kept back)
        return {"usable_kwh": round(round(wh / 1000, 2), 1), "reserve_kwh": round(kept / 1000, 1), "hours": None if hours is None else round(min(hours, 72.0), 1),
                "capped": bool(hours is not None and hours >= 72), "basis": basis, "assumes_house": plug}

    def _cover_text(self) -> str:
        r = self.readiness()
        if not r or r["hours"] is None:
            return ""
        return (f" About {'more than ' if r['capped'] else ''}{r['hours']:g} h of cover left at {r['basis']}, ignoring solar"
                + (f", {ASSUMES_HOUSE}." if r.get("assumes_house") else "."))

    def _replayed(self, days: int, least: int) -> tuple[dict[str, Any], dict[str, Any], float, float, float]:
        """(the recorded days, the tariff the user is on, and the batteries as one: kWh, kW, one-way efficiency) for a replay of them."""
        from .core.tariffs import parse_tariffs
        from .core.whatif import ONE_WAY
        ts = parse_tariffs(self.settings.compare_tariffs, True)   # (checked for the currency when saved)
        if not ts:                                                 # none listed: the prices HomePower goes by (#1454)
            rates, s = self._rates(), self.settings
            mine = self._tariff_lines(rates).split("\n", 1)[0]
            pays = self._typed_main(s.export_price, rates) if s.export_price is not None else self._export_price_now(rates, dt_util.now())
            ts = parse_tariffs(f"{mine}; export={pays or 0:g}", True) if mine.startswith("My tariff;") else []
        if not ts:
            raise ValueError("HomePower does not know your prices yet: give them in Settings > Prices (typed, or a price sensor such as your IHD's), or list "
                             "your tariff first in Settings > Compare tariffs (prices that change every half-hour cannot be worked with here)")
        usable = {k: v for k, v in self.usage.days.items() if "load" in v}
        keys = sorted(usable)[-days:]
        if len(keys) < least:
            raise ValueError(f"needs at least {least} days of recorded house load and solar; HomePower has {len(keys)} so far (it records them from this version on)")
        cap = sum(a.config.caps.capacity_wh for a in self.adapters) / 1000
        kw = sum(a.config.caps.max_charge_w for a in self.adapters) / 1000
        if cap <= 0 or kw <= 0:
            raise ValueError("the batteries' capacity and charge power are not known")
        kept = sum(charge_efficiency(self.health.overall(a.config.device_id, RECENT_WEEKS), ONE_WAY) * a.config.caps.capacity_wh for a in self.adapters) / cap / 1000
        return {k: usable[k] for k in keys}, ts[0], cap, kw, kept

    def whatif(self, days: int, base: dict[str, Any], alt: dict[str, Any]) -> dict[str, Any]:
        """Replay the recorded house load and solar with two different sets of battery settings (core/whatif.py)."""
        from .core.whatif import simulate
        data, t, cap, kw, kept = self._replayed(days, 3)
        return {"days": len(data), "capacity_kwh": round(cap, 1), "max_kw": round(kw, 1), "tariff": t["name"],
                "one_way_pct": round(100 * kept), "base": simulate(data, t, cap, kw, **base, one_way=kept),
                "alt": simulate(data, t, cap, kw, **alt, one_way=kept)}

    async def savings(self) -> dict[str, Any]:
        """What each money setting would save, or saves already, by the days recorded (core/savings.py, #1441)."""
        from .core import savings as sv
        if not self.settings.savings_check:
            raise ValueError("switch on 'Which settings would save me money' in Settings first")
        data, t, cap, kw, kept = self._replayed(60, sv.MIN_DAYS)
        s, cells = self.settings, {a.config.device_id: a.config.caps.capacity_wh for a in self.adapters}
        whole = sum(cells.values())

        def bought(did: str) -> int:             # how full the user's goals and schedules buy it
            asked = [g.target_soc for g in self.goals if g.enabled and g.source != "solar" and g.covers(did)]
            asked += [e.desired.target_soc or 100 for e in self.schedules if e.enabled and e.desired.mode is Mode.CHARGE and e.source != "solar"
                      and (not e.device_ids or did in e.device_ids)]
            asked += [100 if slot.get("soc") is None else int(slot["soc"]) for app in apps if (own := app.get(did)) and own["custom"]      # (or its own app's schedule, #1460)
                      for day in own["week"] for slot in day["slots"] if slot["mode"] == "charge"]
            return max(asked, default=0)
        apps = [(v or {}).get("batteries") or {} for v in (self.manager.anker_view(), self.manager.ecoflow_app_view())]
        now = sv.Plan(round(sum(bought(d) * c for d, c in cells.items()) / whole), s.engine.save_for_peak, s.engine.hold_for_dearer, s.engine.export_discharge)
        limit = s.engine.export_limit_w
        battery = sv.Cells(cap, kw, sum(self._floor_pct(a) * cells[a.config.device_id] for a in self.adapters) / whole, kept, self._wear(self._rates()),
                           limit / 1000 if limit else None)
        now = await self.hass.async_add_executor_job(sv.charged_by_itself, data, t, battery, now)
        got = await self.hass.async_add_executor_job(sv.advise, data, t, battery, now)
        return {**got, "days": len(data), "tariff": t["name"], "cheap_pct": now.cheap_pct}

    def setup_check(self) -> list[dict[str, Any]]:
        """Is everything set up? A plain checklist for the panel (ok / what is missing / where to fix it)."""
        s, items = self.settings, []
        dismissed: set[str] = getattr(self.manager, "setup_dismissed", set())     # hidden from Overview by the user (#243)

        def add(key: str, ok: bool, title: str, detail: str = "", action: str = "", target: str = "", setting: str = "") -> None:
            # setting: for a fix in Settings, the setting it is about, so the panel opens the sub-tab holding it
            items.append({"key": key, "ok": bool(ok), "title": title, "detail": detail, "action": action, "target": target,
                          "setting": setting if target == "settings" else "", "dismissed": key in dismissed})

        add("batteries", bool(self.adapters), "At least one battery added", "" if self.adapters else "Add your first battery.", "tab", "inverters")
        for a in self.adapters:
            did, name, st = a.config.device_id, a.config.name, self._snap.devices.get(a.config.device_id)
            act = self.shown_actual(did) or (st.actual if st else None)     # readings only stale: still reporting
            reading = bool(act and act.online and act.soc is not None)
            add(f"reading:{did}", reading, f"{name} is reporting", "" if reading else
                ("It is offline or unreachable." if not (act and act.online) else "It is online but sends no charge level."), "tab", "diagnostics")
            modes = a.config.caps.supported_modes
            if len(modes) > 1:
                allowed = bool(a.config.extra.get("control_enabled", True))
                add(f"control:{did}", allowed, f"{name}: control allowed", "" if allowed else
                    "Monitor-only: HomePower reads it but sends no commands. Allow control on the Inverters tab when you are ready.", "tab", "inverters")
                if allowed:
                    t = self.manager.tests.get(did)
                    add(f"tested:{did}", bool(t and t.get("ok")), f"{name}: control tested",
                        "" if t and t.get("ok") else ("The last test failed." if t else "Run Test control once to check the battery follows commands."),
                        "test", did)
            # saved limits far above what the battery says it can do: plans would count on power it does not have (#772)
            caps = a.config.caps
            over = [f"{word} {typed} W, but it reports {most} W at most"
                    for word, typed, most in zip(("charging", "discharging"), (caps.max_charge_w, caps.max_discharge_w),
                                                 getattr(getattr(a, "driver", None), "rated_w", None) or ())
                    if most and typed > most * 1.1]
            if over:
                add(f"limits:{did}", False, f"{name}: power limits match the battery", f"Its settings say {'; '.join(over)}. Plans and paid "
                    "export would count on power it does not have: correct it on the Inverters tab (Edit > Limits).", "tab", "inverters")
            elif act is not None and act.online and str(a.config.extra.get("driver") or "") == "anker_modbus" and not a.config.extra.get("house_meter"):
                # a Solarbank says what it takes just now, less when cold or nearly full: added then, that odd figure (1039 W) was
                # filled in as its most. A round one may be the user's own choice, and is left alone (#1064)
                less = [f"{word} {typed} W, and it offers {can:.0f} W now"
                        for word, typed, can in zip(("charging", "discharging"), (caps.max_charge_w, caps.max_discharge_w),
                                                    (act.avail_charge_w, act.avail_discharge_w))
                        if can and typed % 50 and can > typed * 1.1]
                if less:
                    add(f"limits:{did}", False, f"{name}: power limits match the battery", f"Its settings say {'; '.join(less)}. The limit "
                        "was probably filled in while the battery was cold or nearly full and took less: correct it on the Inverters "
                        "tab (Edit > Limits).", "tab", "inverters")
        for a in self.adapters:
            if not a.config.caps.power_control and a.config.extra.get("control_enabled", True):
                did, t = a.config.device_id, self.manager.tests.get(a.config.device_id)
                ok = did in self.manager.confirmed or bool(t and t.get("ok"))
                add(f"first:{did}", ok, f"{a.config.name}: first command allowed", "" if ok else
                    "Press 'Allow first command' on its card (or pass Test control). This battery's control has not been proven yet.", "tab", "overview")
                # it charges at a power of its own or not at all: under a limit that never has room for all of it, it is held for ever (#1397)
                e, mine = s.engine, self._effective_config(a.config).caps
                small = [(key, f"{word} ({top} W)") for key, word, top, use in (
                    ("import_limit_w", "import limit", e.import_limit_w, LEAST_HOUSE_W), ("total_charge_limit_w", "total charge limit", e.charge_cap_w, 0))
                         if top and mine.max_charge_w + use > top and Mode.CHARGE in mine.supported_modes]
                if small:
                    add(f"room:{did}", False, f"{a.config.name}: the power limits leave room to charge it",
                        f"It charges at a power of its own, about {mine.max_charge_w} W, or not at all. The {' and the '.join(w for _, w in small)} "
                        f"{'never leaves' if len(small) == 1 else 'never leave'} room for all of that from the grid, so HomePower does not charge it there. Lower its "
                        "charging power in its own app, if it has that setting, or raise the limit if your supply allows it.", "tab", "settings", small[0][0])
        rates = self._rates()
        # known ahead, not only now: a "price now" sensor (a Glow's rate) with no rates typed prices the half-hour now alone, and
        # goals and the plan then have nothing to choose from (#584)
        now = dt_util.now()
        ahead = rates is not None and len(rates.slots_between(now, now + timedelta(hours=24))) > 1
        add("prices", ahead, "Electricity prices known", "" if ahead else
            "Pick a rates sensor or type your standard and cheap rate." if rates is None else
            "Only the price right now is known, so HomePower cannot plan ahead: type your standard and cheap rate, or tick "
            "'Work out the night/cheap period from the tariff's price history' to have them filled in from this sensor's history. "
            "Left blank, they are also filled in by themselves once a day or so of this sensor's prices is recorded (the IHD tab's "
            "Tariff card).", "tab", "settings", "rates_entity")
        slots = bool(rates and rates.slots and len(rates.slots) > 2)
        exact = bool(s.offpeak_start and s.offpeak_end) or bool(s.offpeak_extra)
        add("tariff", exact or slots, "Cheap-rate hours confirmed", "" if exact or slots else
            ("They are only estimated from price history." if self._tariff else "Enter when your cheap rate starts and ends."), "tab", "settings", "offpeak_start")
        if any(self._has_solar(a.config) for a in self.adapters):
            fc = self._forecast_by_day(dt_util.now())
            ok = bool(fc)
            add("solar_forecast", ok, "Solar forecast available", "" if ok else
                "Some batteries have solar panels. Add the Forecast.Solar, Solcast or Open-Meteo Solar Forecast integration (Settings > Devices & services > "
                "Add integration), or pick a forecast sensor in HomePower's Settings, so overnight charging leaves room for "
                "the next day's solar. Until then solar is counted as zero.", "tab", "settings", "forecast_entity")
        big = self._big_loads()
        if big and not self.settings.ev_protect:
            add("big_loads", False, "Big loads covered by a load rule",
                f"{', '.join(big)} looks like an EV charger or heat pump that no load rule covers, so a battery could be emptied into it. "
                "In Settings > Protect loads, add a rule for it (for example: busy above 1000 W, block discharge), or tick 'Keep the "
                "batteries out of EV chargers and heat pumps found automatically'.", "tab", "settings", "ev_protect")
        silent = list(self.grid_silent)
        tab = getattr(self, "grid_silent_tab", "") or "settings"
        add("grid", self.last_grid is not None, "Grid meter reading available", "" if self.last_grid is not None else
            (f"Set up, but nothing from {', '.join(silent)} just now: the grid reading comes back when it answers again (see the "
             f"{_TAB_NAMES.get(tab, 'Settings')} tab)." if silent else
             "Needed for peak shaving, the export limit, solar-only charging and savings. Pick a grid sensor in Settings, add a smart "
             "meter on the grid connection (Meters tab), or say which battery measures the whole house (Inverters > a battery > Edit > Limits)."),
            "tab", tab if silent else "settings", "grid_import_entity")
        if self.last_grid is not None:
            age = self.grid_age_s
            fresh = age is None or age <= GRID_SLOW_AFTER_S
            add("grid_fresh", fresh, "Grid reading is live", "" if fresh else
                f"The {f'reading from {self.grid_source}' if self.grid_source else 'grid reading'} is {age / 60:.0f} min old. Solar-only charging, zero-import, peak shaving and "
                "the export limit need a live reading (over 5 minutes old, they wait): pick a faster grid sensor in Settings, or add a smart meter on the grid connection (Meters tab) and put it first in "
                "Settings > Grid meter.", "tab", "settings", "grid_order")
        for x in self._idle_settings():
            tab = "plan" if x.key.startswith("idle_goal") else "schedules" if x.key.startswith(("idle_schedule", "idle_condition")) else "settings"
            add(x.key, False, x.title, x.detail, "tab", tab, x.setting)
        if s.setup_hints:       # what Home Assistant has that HomePower does not use, each offered as one setting (#260)
            try:
                items += [{**h, "dismissed": h["key"] in dismissed} for h in self._setup_hints(dt_util.now())]
            except Exception:  # noqa: BLE001 - only suggestions
                _LOGGER.debug("setup hints failed", exc_info=True)
        return items

    def _idle_settings(self) -> list[Any]:
        """Settings switched on that have nothing to work with (core/idle.py). Entities are only judged missing once Home
        Assistant has finished starting: before then, other integrations' entities are still being added."""
        from homeassistant.core import CoreState

        from .core.idle import idle_settings
        from .core.zero_import import OWN_ZERO_DRIVERS

        running = self.hass.state is CoreState.running
        ids = {a.config.device_id for a in self.adapters}
        ctl = {a.config.device_id for a in self.adapters
               if len(a.config.caps.supported_modes) > 1 and a.config.extra.get("control_enabled", True)}
        read_only = {a.config.device_id for a in self.adapters if len(a.config.caps.supported_modes) < 2}
        s = self.settings

        def service_exists(svc: str) -> bool:
            return not running or notify_exists(self.hass, svc)

        def dead(e: str) -> bool:
            """Unavailable for a day, or for an hour with no integration behind it: Home Assistant only knows it from before (#1040)."""
            st = self.hass.states.get(e) if running else None
            return st is not None and st.state == "unavailable" and (
                dt_util.utcnow() - st.last_changed).total_seconds() > (3600 if st.attributes.get("restored") else 86400)

        return idle_settings(s, all_ids=ids, controllable=ctl, read_only=read_only, goals=list(self.manager.goals.values()),
                             schedules=list(self.manager.schedules.values()),
                             exists=lambda e: not running or self.hass.states.get(e) is not None, service_exists=service_exists, dead=dead,
                             own_zero={a.config.device_id for a in self.adapters if a.config.extra.get("driver") in OWN_ZERO_DRIVERS},
                             no_power={a.config.device_id for a in self.adapters if not a.config.caps.power_control},
                             has_export_price=any(getattr(s, k, None) is not None for k in ("export_price", "export_price_dear", "export_price_cheap"))
                             or bool(s.export_rates_entity))

    def _big_loads(self) -> list[str]:
        """EV-charger / heat-pump power sensors no load rule covers (looked for at most every 5 minutes, and every 30 s in the
        first quarter of an hour, while other integrations are still loading, #852)."""
        now = _time.monotonic()
        cache = getattr(self, "_big_cache", None)
        if cache is not None and now - cache[0] < (300 if now - cache[3] > 900 else 30) and cache[1] == repr(self.settings.load_rules):
            return list(cache[2])
        from .core.loads import big_load_sensors

        try:
            ents = [(st.entity_id, st.attributes.get("device_class"), st.attributes.get("unit_of_measurement"))
                    for st in self.hass.states.async_all("sensor")]
            found = big_load_sensors(ents, self.settings.load_rules)
        except Exception:  # noqa: BLE001 - only a suggestion
            _LOGGER.debug("big-load search failed", exc_info=True)
            found = []
        self._big_cache = (now, repr(self.settings.load_rules), found, now if cache is None else cache[3])
        return list(found)

    def pv_view(self, did: str) -> dict[str, Any] | None:
        """One X1's solar strings for the panel: live volts, amps and watts with each string's health."""
        st = self._snap.devices.get(did)
        act = self.shown_actual(did) or (st.actual if st else None)     # the last reading while only stale, like the card
        if did not in self.pv_health.used and not (act and act.pv_strings):
            return None
        now = dt_util.now()
        rows = self.pv_health.status(did, now.strftime("%Y-%m-%d"), _time.monotonic())
        live = list(act.pv_strings) if act and act.online and act.pv_strings else []
        for r in rows:
            i = r["string"] - 1
            if i < len(live):
                v, a = live[i]
                r.update({"volts": round(v, 1), "amps": round(a, 2), "watts": round(v * a)})
        return {"strings": rows, "total_w": None if not (act and act.online and act.pv_total_w is not None) else round(act.pv_total_w)}

    def _watched_only(self) -> frozenset[str]:
        """The monitor-only batteries: planned for, to show, but sent nothing."""
        return frozenset(a.config.device_id for a in self.adapters if not a.config.extra.get("control_enabled", True))

    def plan_calendar(self) -> list[Any]:
        """The plan calendar's events (#290): the next 48 hours of the Plan tab's look-ahead, worked out at most once a minute."""
        from .core.plan_calendar import carried, plan_events

        mono = _time.monotonic()
        cached = getattr(self, "_cal_cache", None)
        if cached is not None and mono - cached[0] < 60:
            return cast("list[Any]", cached[1])
        try:
            events = carried(plan_events(self.preview_view(48), {a.config.device_id: a.config.name for a in self.adapters}, self._watched_only()),
                             cached[1] if cached is not None else [], dt_util.now())
        except Exception:  # noqa: BLE001 - only a view of the plan: never in the way of anything
            _LOGGER.debug("plan calendar failed", exc_info=True)
            events = []
        self._cal_cache = (mono, events)
        return events

    def preview_view(self, hours: int = 24) -> dict[str, Any]:
        now = dt_util.now()
        ids = [a.config.device_id for a in self.adapters]
        cfgs = {a.config.device_id: self._effective_config(a.config) for a in self.adapters}
        kw = dict(condition_ok=self._condition_ok, away=self.away,
                  does=lambda did, e: carries_out(cfgs[did].caps, self._has_solar(cfgs[did]), e))
        prices = self._price_slots(now, hours)
        paid = [(datetime.fromisoformat(x["start"]), datetime.fromisoformat(x["end"])) for x in prices
                if x["price"] < 0] if self.settings.engine.paid_import else []
        segs = build_preview(self.schedules, ids, now, hours, allocs=self.last_result.allocs, overrides=self.overrides, events=self._event_windows(),
                             event_w={did: c.caps.max_discharge_w for did, c in cfgs.items() if Mode.DISCHARGE in c.caps.supported_modes
                                      and c.caps.power_control and c.caps.max_discharge_w > 0},
                             free=self._free_windows(), paid=paid, paid_w={did: c.caps.max_charge_w for did, c in cfgs.items()
                                                if Mode.CHARGE in c.caps.supported_modes and c.caps.max_charge_w > 0},
                             empty=(empty := self.emptying_until()), cheap=self.cheap_ahead(now, hours) if empty else None, **kw)
        unit = self._unit(self._rates())
        return {
            "segments": {d: [{"start": s.start.isoformat(), "end": s.end.isoformat(), "mode": s.mode,
                              "power_w": s.power_w, "source": s.source, "shared_w": s.shared_w, "via": s.via} for s in lst] for d, lst in segs.items()},
            "conflicts": [{**c, "start": c["start"].isoformat(), "end": c["end"].isoformat()}
                          for c in find_conflicts(self.schedules, ids, now, hours * 2, **kw)],
            "plan": [{"device_id": p.device_id, "start": p.start.isoformat(), "end": p.end.isoformat(),
                      "power_w": p.power_w, "price": round(to_main_units(p.price, unit), 5)} for p in self.last_result.allocs],
            "notes": self.last_result.notes,
            "prices": prices,
            "cheap": self._cheap_spans(now, hours),       # the cheap window's half-hours, priced or not (the plan calendar's)
            # 'holds': whether 'keep stored energy for dearer hours' is on, i.e. whether the half-hours left out are really kept
            "day_plan": ({**self.day_plan.as_dict(), "holds": bool(self.settings.engine.hold_for_dearer)}
                         if getattr(self, "day_plan", None) else None),
            "events": [{"start": s.isoformat(), "end": e.isoformat()} for s, e in self._event_windows()
                       if e > now and s < now + timedelta(hours=hours)],
        }

    _IPV4 = re.compile(r"(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(?![\w])")
    # the Octopus integration names its entities after the meter's serial and supply number, the account or the device (#1451)
    _OCTOPUS = re.compile(r"(octopus_energy_)((?:electricity|gas)_)?(?:[0-9a-z]+_\d{6,13}(?!\d)|a_[0-9a-f]{8}(?![0-9a-f])|[0-9a-f]{8}(?:_[0-9a-f]{4}){3}_[0-9a-f]{12})", re.IGNORECASE)

    def _known_versions(self) -> set[str]:
        """The firmware versions the batteries and meters report, now and before: one of four numbers (an X1's 1.0.19.16) looks
        like an address, and must stay in what is shared (#770)."""
        found: set[Any] = {st.actual.firmware for st in self._snap.devices.values() if st.actual}
        if (log := getattr(self, "firmware", None)) is not None:
            found |= set(log.seen.values()) | {v for rows in log.history.values() for r in rows for v in r[1:]}
        found |= {r.info.get("firmware") for r in getattr(self, "meter_readings", {}).values()}
        return {str(v).strip() for v in found if v}

    def scrub(self, obj: _T, strict: bool = False) -> _T:
        """Remove what must never be shared from any text: the keys and passwords always, and (strict, for anything the
        user may paste or attach) also each battery's address and serial number and any IPv4 address (a firmware version a
        battery or meter reports is not one: _known_versions). Error messages are
        where these end up, so this works on every string, however deep."""
        secrets: set[str] = set()
        conns = [a.config.extra.get("connection", {}) for a in self.adapters]
        conns += [d.get("connection", {}) for d in self.manager.devices.values() if isinstance(d, dict)]   # also ones that failed to build
        conns += [m.get("connection") or {} for m in getattr(self.manager, "meters", {}).values() if isinstance(m, dict)]   # smart meters
        if strict:      # a meter's serial as it reports it (one saved before its serial was learnt has none in its settings)
            # (each on its own: an OpenDTU gives its inverters' serials joined, and lists an unnamed inverter by its serial, #657)
            conns += [{"serial": one.strip()} for r in getattr(self, "meter_readings", {}).values() if r.info.get("serial")
                      for one in str(r.info["serial"]).split(",")]
        # (a connection's device_id: a Hoymiles' id from its MQTT topics, its serial; not HomePower's own battery ids, #655)
        # the logins of the IHD tab and of the vendors' apps (#1052)
        for conf in (getattr(self.manager, "ihd_conf", None) or {}).values():
            mine = [x for x in (conf if isinstance(conf, list) else [conf]) if isinstance(x, dict)]
            conns += mine + [{"token": v} for x in mine if isinstance(x.get("auth"), dict) for v in x["auth"].values() if isinstance(v, str) and len(v) >= 12]
        conns += list((getattr(self.manager, "hw_tokens", None) or {}).values())
        keys = ("access_key", "secret_key", "password", "token", "key") + (("host", "battery_host", "sn", "serial", "mac", "device_id", "username", "account", "system_id")
                                                                           if strict else ())
        for conn in conns:
            if isinstance(conn, dict):
                secrets |= {str(conn[k]) for k in keys if isinstance(conn.get(k), (str, int)) and len(str(conn[k])) >= 4 and conn[k] != "admin"}      # (a user name that is nobody's, and a word our own texts use)
        # any case: a serial is kept in capitals (norm_serial) but a battery may give it in small letters in its readings or errors
        hide = re.compile("|".join(re.escape(s) for s in sorted(secrets, key=len, reverse=True)), re.IGNORECASE) if secrets else None
        versions = self._known_versions() if strict else set()

        def clean(text: str) -> str:
            if hide is not None:
                text = hide.sub("<hidden>", text)
            if strict:
                text = self._OCTOPUS.sub(lambda m: f"{m[1]}{m[2] or ''}<hidden>", text)
            return self._IPV4.sub(lambda m: m[0] if m[0] in versions else "<ip>", text) if strict else text

        def walk(x: Any) -> Any:
            if isinstance(x, str):
                return clean(x)
            if isinstance(x, dict):
                return {k: walk(v) for k, v in x.items()}
            if isinstance(x, (list, tuple)):
                return [walk(v) for v in x]
            return x
        return cast(_T, walk(obj))        # (a tuple comes back as a list: the same once sent as JSON)

    def debug_bundle(self) -> dict[str, Any]:
        """One file for a bug report: everything below is already free of keys; serial numbers and addresses are removed too."""
        now = dt_util.now()
        diag = self.diagnostics()
        for d in diag.values():
            d["connection"] = {k: v for k, v in (d.get("connection") or {}).items() if k in ("region", "port", "unit_id")}
        from dataclasses import fields

        plain = {f.name: getattr(self.settings, f.name) for f in fields(self.settings)
                 if isinstance(getattr(self.settings, f.name), (int, float, str, bool, type(None))) and not re.search(r"notify|entit|pushover|calendar|postcode|warn_place", f.name)}     # (entit: "entities" too, #406)
        return self.scrub({"made_at": now.isoformat(), "startup": self.startup_note, "settings": plain,
                "batteries": diag, "command_traces": self.traces.dump(), "charge_rates": dict(self.rate_learner.rates),
                "plan_against_actual": {a.config.device_id: self.plan_log.view(a.config.device_id, now) for a in self.adapters},
                "events": [list(e) for e in list(self._snap.events)[-150:]], "alerts": sorted(self.alerts.active()),
                "smart_meters": self._meters_for_report(), "other_solar_w": self.solar_ext_w,
                "sockets": [{"socket": f"socket {n}", "reverse": bool(sk.get("invert")), "grouped": bool(sk.get("group")),
                             "feeds_battery": bool(sk.get("feeds_battery")), "on_battery": bool(sk.get("parent")), **{k: v for k, v in (self.socket_readings.get(sk["socket_id"]) or {}).items()
                                                                                 if k in ("w", "online", "stale", "age_s", "error")}}
                            for n, sk in enumerate(getattr(self, "sockets", []), 1)],
                # what a replay needs (tools/replay.py): the saved options (the settings above are only part of them), each
                # battery's limits, and the last day of readings. Nothing naming an entity or a notify target goes in.
                "options": {k: v for k, v in dict(getattr(getattr(self, "config_entry", None), "options", None) or {}).items()
                            if not re.search(r"notify|entit|rules|service|pushover|calendar|postcode|warn_place", k)
                            and not (isinstance(v, str) and re.fullmatch(r"[a-z_]+\.[a-z0-9_]+(\s*[,;]\s*[a-z_]+\.[a-z0-9_]+)*", v.strip()))},
                "battery_setup": {a.config.device_id: {"kind": a.config.kind, "capacity_wh": a.config.caps.capacity_wh,
                                                       "max_charge_w": a.config.caps.max_charge_w, "max_discharge_w": a.config.caps.max_discharge_w,
                                                       "min_soc": a.config.caps.min_soc, "grid_meter": a.config.extra.get("grid_meter", "auto"),
                                                       "solar": a.config.extra.get("solar", "auto"),
                                                       "control_enabled": bool(a.config.extra.get("control_enabled", True))} for a in self.adapters},
                "meter_delay_s": getattr(getattr(self, "_grid_lag", None), "delay_s", None),     # found out (#823)
                "readings_log": self.reading_log.dump() if getattr(self, "reading_log", None) is not None else None,
                # (their entity conditions left out, as entity ids are in the settings: a replay treats them as met)
                "schedules": [{k: v for k, v in x.items() if "entity" not in k} for x in getattr(self.manager, "schedules", {}).values()],
                "goals": [{k: v for k, v in x.items() if "entity" not in k} for x in getattr(self.manager, "goals", {}).values()]},
                strict=True)

    def _suppressed_view(self) -> list[dict[str, Any]]:
        """The alerts the user silenced, named as they are now (a battery renamed since shows its new name)."""
        active, out = self.alerts.active(), []
        for k, v in getattr(self.manager, "suppressed", {}).items():
            try:
                label = self.alert_label(k)
            except Exception:  # noqa: BLE001 - the name it was saved with will do
                label = v["label"]
            out.append({"key": k, "label": label, "at": v["at"], "until": v.get("until") or "", "active": k in active})
        return sorted(out, key=lambda x: x["label"].lower())

    def _hw_report_ask(self, now: datetime) -> list[str]:
        """Battery types to ask the user to share a hardware report for (core/report.hw_report_due)."""
        bats = []
        for a in self.adapters:
            did = a.config.device_id
            test = self.manager.tests.get(did) or {}
            if not test.get("ok"):
                continue
            bats.append({"kind": a.config.kind, "test_ok": True, "test_at": test.get("at"),
                         "plan_pct": self.plan_log.view(did, now).get("match_pct")})
        return hw_report_due(bats, getattr(self.manager, "hw_asked", set()), bool(getattr(self.manager, "hw_never", False)), now)

    def hardware_report(self) -> dict[str, Any]:
        """What each battery really did under HomePower's control, to share so a model can be marked as proven on real hardware.
        Only model, firmware, limits and results: no names, keys, serial numbers or addresses (scrubbed again to be sure)."""
        now = dt_util.now()
        bats = []
        # an error may name a battery as its owner does, or the entities it is driven through (often a person's name)
        own = {a.config.name: f"battery {n}" for n, a in enumerate(self.adapters, 1) if len(a.config.name) >= 3}
        own |= {str(e): "<entity>" for a in self.adapters for e in (a.config.extra.get("entities") or {}).values() if e}
        names = re.compile("|".join(rf"(?<!\w){re.escape(x)}(?!\w)" for x in sorted(own, key=len, reverse=True))) if own else None

        def unnamed(text: Any) -> Any:
            return names.sub(lambda m: own[m[0]], text) if names is not None and isinstance(text, str) else text
        for n, a in enumerate(self.adapters, 1):
            did, c = a.config.device_id, a.config.caps
            st = self._snap.devices.get(did) or DeviceStatus()
            act = self.shown_actual(did) or st.actual          # what it reports (the last good read while only stale)
            test = self.manager.tests.get(did) or {}
            results = self.traces.results.get(did, [])
            plan = self.plan_log.view(did, now)
            drv = getattr(a, "driver", None)
            conn = a.config.extra.get("connection") or {}
            bats.append({
                "battery": f"battery {n}", "kind": a.config.kind, "driver": a.config.extra.get("driver"),
                "model": conn.get("model") or a.config.extra.get("model") or getattr(drv, "model", None), "firmware": act.firmware if act else None,
                "limits": {"capacity_wh": c.capacity_wh, "max_charge_w": c.max_charge_w, "max_discharge_w": c.max_discharge_w,
                           "min_soc": c.min_soc, "modes": sorted(m.value for m in c.supported_modes), "sets_watts": c.power_control},
                "reading": {"online_now": bool(st.actual and st.actual.online), "reports_mode": bool(act and act.mode is not None),
                            # (on Auto a battery has no set power to report: what Test control read back counts too, #771)
                            "reports_set_power": bool(act and act.set_power_w is not None) or any(
                                re.search(r"(?:setpoint=|, set to )\d", str(s.get("detail") or "")) for s in test.get("steps", [])),
                            "reports_solar": did in self.manager.pv_seen,
                            "recent_outages": len(getattr(drv, "outages", None) or [])},
                "control_allowed": bool(a.config.extra.get("control_enabled", True)),
                "control_test": {"passed": test.get("ok"), "at": test.get("at"),
                                 "steps": [{k: unnamed(s.get(k)) for k in ("name", "ok", "detail", "info")} for s in test.get("steps", [])]} if test else None,
                # (only watched on a battery that picks its own rate: None for one told its watts, not "0 worked", #771)
                "commands_watched": None if c.power_control else len(results),
                "commands_worked": None if c.power_control else sum(1 for r in results if r.get("ok")),
                "charge_verdict": self.traces.verdict(did) if not c.power_control else None,
                "measured_charge_w": self.rate_learner.rates.get(did),
                "followed_plan_pct": plan.get("match_pct"),
                "not_confirmed_in_a_row": st.unconfirmed, "last_error": unnamed(st.last_error),
                "proven": bool(test.get("ok")) and (plan.get("match_pct") or 0) >= 80,
            })
        try:
            from . import VERSION      # read from manifest.json when the integration loads
        except ImportError:
            VERSION = None
        return self.scrub({"kind": "homepower hardware report", "made_at": now.isoformat(timespec="minutes"), "homepower": VERSION,
                           "batteries": bats,
                           "how_to_read": "proven = Test control passed and the battery followed at least 80% of HomePower's plan over the last day"},
                          strict=True)

    def diagnostics(self) -> dict[str, Any]:
        out = {}
        for a in self.adapters:
            did, st = a.config.device_id, self._snap.devices.get(a.config.device_id)
            conn = dict(a.config.extra.get("connection", {}))
            for secret in ("secret_key", "access_key", "password"):
                if secret in conn:
                    conn[secret] = "***"
            out[did] = {
                "name": a.config.name, "kind": a.config.kind, "driver": a.config.extra.get("driver"), "connection": conn,
                "control_enabled": bool(a.config.extra.get("control_enabled", True)),
                "last_read_ok": datetime.fromtimestamp(st.last_read_ok, dt_util.UTC).isoformat() if st and st.last_read_ok else None,
                "online": bool(st and st.actual and st.actual.online),
                "link": self.link(did),
                "actual_mode": (st.actual.mode.value if st.actual.mode else " / ".join(m.value for m in st.actual.maybe) or None) if st and st.actual else None,
                "desired": ({"mode": st.desired.mode.value, "power_w": st.desired.power_w} if st and st.desired else None),
                "reason": st.reason if st else "", "decision": st.decision.value if st and st.decision else None,
                "last_command": st.last_command if st else None, "last_error": st.last_error if st else None,
                "unconfirmed": st.unconfirmed if st else 0, "release_pending": bool(st and st.release_pending),
                "word_order": getattr(getattr(a, "driver", None), "_order", None),
                "driver_error": self.read_failure(a),
                "recent_outages": getattr(getattr(a, "driver", None), "outages", None) or None,
                "live_feed": (lambda h: {"on": bool(getattr(h, "enabled", False)), "connected": bool(h.connected),
                                         "messages": int(getattr(h, "messages", 0) or 0), "problem": getattr(h, "error", None)}
                              if h is not None else None)(getattr(getattr(a, "driver", None), "hub", None)),
                "pv_readings_ignored": getattr(getattr(a, "driver", None), "pv_ignored", None) or None,
                "command_traces": self.traces.recent(did, 10) or None,
                "recent_setting_changes": list(getattr(getattr(a, "driver", None), "changes", None) or []) or None,
                "raw_readings": {k: v for k, v in (getattr(getattr(a, "driver", None), "last_quota", None) or {}).items()
                                 if not _PRIVATE_KEY.search(k)} or None,
            }
        return out

    def devices_view(self, now: datetime | None = None, only: str | None = None) -> dict[str, Any]:
        """Per-battery part of the live view (also what the sensors' attributes are built from; `only`: of this battery)."""
        now = now or dt_util.now()
        out = {}
        for a in self.adapters:
            if only is not None and a.config.device_id != only:
                continue
            try:
                did = a.config.device_id
                st = self._snap.devices.get(did) or DeviceStatus()
                # while reads have only failed for a short time (another Modbus client may hold the battery) the last reading is shown
                act, want, link = self.shown_actual(did) or st.actual, st.desired, self.link(did)
                stale = link == "stale" and act is not None and act.online
                cfg = self._effective_config(a.config)
                skips = [s.id for s in self.schedules if not carries_out(cfg.caps, self._has_solar(cfg), s)]      # (it is told nothing by these, #953)
                active = [s.id for s in self.schedules if s.applies(did, now) and s.present(self.away)
                          and (not s.condition_entity or self._condition_ok(s.condition_entity)) and s.id not in skips]
                ov = self.overrides.get(did)
                out[did] = {
                    "online": bool(act and act.online),
                    "stale": stale,                 # shown as online with the last reading, but this cycle's read failed
                    "link": link,
                    "stale_reason": self.read_failure(a) if stale else None,
                    "soc": act.soc if act else None,
                    "power_w": act.power_w if act else None,
                    "pv_w": act.pv_w if act and act.online else None, "has_solar": self._has_solar(a.config),
                    "ac_w": act.ac_w if act and act.online else None,
                    "ac_port_apart": bool(act and act.ac_port_apart),     # (its ac_w leaves its backup port out: #318)
                    "pv_used_w": battery_pv_used(act) if act and act.online else None,
                    "mode": act.mode.value if act and act.mode else None,
                    "protected": bool(act and act.protected), "off_grid": bool(act and act.off_grid),
                    "sockets_on": list(act.sockets_on) if act and act.online and act.sockets_on else [],    # (#312)
                    "backup_w": act.eps_w if act and act.online else None,       # a Solarbank's backup port, giving now (#316)
                    "limits": limits_shown(act.limits if act else None),
                    "temp_c": act.temp_c if act else None, "firmware": act.firmware if act else None,
                    **pack_fields(act),          # its battery packs (an X1's modules) and rated capacity: the Inverters tab
                    "alarms": list(act.alarms) if act else [],
                    # each alarm in plain words with what to do, with Settings > alarm help on (#417)
                    "alarm_help": {x: h for x in act.alarms if (h := explain(x))} if act and getattr(self.settings, "alarm_help", False) else {},
                    "desired_mode": want.mode.value if want else None,
                    "desired_power_w": want.power_w if want else None,
                    "reason": st.reason,
                    "decision": st.decision.value if st.decision else None,
                    "managed": want is not None,
                    "control_enabled": bool(a.config.extra.get("control_enabled", True)),
                    "active_schedules": active, "skips": skips,
                    "override": ({"mode": ov[0].mode.value, "power_w": ov[0].power_w, "until": ov[1].isoformat()} if ov else None),
                    "guard_held": st.guard_held,
                    "last_error": st.last_error,
                    "awaiting_confirm": st.awaiting_confirm,
                    "charge_verdict": self.traces.verdict(did) if not a.config.caps.power_control else None,
                    "traces": self.traces.recent(did) if not a.config.caps.power_control else [],
                    "report": (ecoflow_report(self.traces.results.get(did, []), self.plan_log.view(did, now)["match_pct"],
                                              self.rate_learner.rates.get(did), self.traces.verdict(did),
                                              bool(a.config.extra.get("control_enabled", True)))
                               if not a.config.caps.power_control and len(a.config.caps.supported_modes) > 1 else None),
                    "measured_charge_w": self.rate_learner.rates.get(did) if not a.config.caps.power_control else None,
                    "last_read_ok": datetime.fromtimestamp(st.last_read_ok, dt_util.UTC).isoformat() if st.last_read_ok else None,
                    "offline_hint": self._offline_hint(a) if not (act and act.online) else None,
                    "offline_reason": (self.read_failure(a) if not (act and act.online) else None),
                    "why": explain_idle(read_only=len(a.config.caps.supported_modes) < 2, control_enabled=bool(a.config.extra.get("control_enabled", True)), paused=self.paused, hint=self._offline_hint(a) if not (act and act.online) else None,
                                        dry_run=self.settings.dry_run, online=bool(act and act.online), off_grid=bool(act and act.off_grid),
                                        protected=bool(act and act.protected), last_error=st.last_error, guard_held=st.guard_held,
                                        unconfirmed=st.unconfirmed, awaiting_confirm=st.awaiting_confirm),
                    "setting_changes": list(getattr(getattr(a, "driver", None), "changes", None) or [])[-8:],
                    "pv": self.pv_view(did),          # None for a battery that does not report its solar inputs one by one
                }
            except Exception:  # noqa: BLE001 - one battery that cannot be shown must not blank the panel for all of them
                did = a.config.device_id
                self._log_failure(f"view {did}", "could not build the live view of battery %s", did)
                out[did] = {"online": False, "stale": False, "link": "offline", "soc": None, "power_w": None,
                            "view_error": True, "alarms": [], "active_schedules": [], "traces": [], "setting_changes": []}
        return out

    def _house_now(self, actuals: dict[str, Any]) -> int | None:
        """What the house is using now (the Flow tab's house figure): the same figure the energy accounting records."""
        try:
            w = self._house_load(actuals, self.last_grid, self._solar_total(actuals) or 0.0)
            return None if w is None else round(w)
        except Exception:  # noqa: BLE001 - part of the live view, which must always be sent
            _LOGGER.debug("house load for the live view failed", exc_info=True)
            return None

    def _safe_update_view(self) -> dict[str, Any] | None:
        try:
            return cast("dict[str, Any] | None", self.update_view())
        except Exception:  # noqa: BLE001 - only an offer: never in the way of the live view
            _LOGGER.debug("update view failed", exc_info=True)
            return None

    def _safe_powercuts_view(self) -> dict[str, Any] | None:
        try:
            return cast("dict[str, Any] | None", self.powercuts_view())
        except Exception:  # noqa: BLE001 - only shown: never in the way of the live view
            _LOGGER.debug("power cuts view failed", exc_info=True)
            return None

    def _safe_warnings_view(self) -> dict[str, Any] | None:
        try:
            return cast("dict[str, Any] | None", self.warnings_view())
        except Exception:  # noqa: BLE001 - only shown: never in the way of the live view
            _LOGGER.debug("weather warnings view failed", exc_info=True)
            return None

    def _safe_lightning_view(self) -> dict[str, Any] | None:
        try:
            return cast("dict[str, Any] | None", self.lightning_view())
        except Exception:  # noqa: BLE001 - only shown: never in the way of the live view
            _LOGGER.debug("lightning view failed", exc_info=True)
            return None

    def view(self) -> dict[str, Any]:
        """JSON-safe live view for the panel."""
        now = dt_util.now()
        day_key = now.strftime("%Y-%m-%d")
        out = self.devices_view(now)
        actuals = self.shown_actuals()
        day, month = now.strftime("%Y-%m-%d"), now.strftime("%Y-%m")
        rates = self._rates()
        house_w = self._house_now(actuals)
        ahead = self._day_ahead(rates, now)
        return {
            "devices": out,
            "meters": self.meters_view(), "curtail": self.curtail_view(),
            "sockets": self.sockets_view(now), "socket_flow": self.socket_flow(house_w),
            "solar_ext_w": None if self.solar_ext_w is None else round(self.solar_ext_w), "solar_ext_source": self.solar_ext_source,
            "events": [list(e) for e in list(self._snap.events)[-60:]],
            "house_w": house_w,
            "grid_w": self.last_grid, "grid_source": self.grid_source, "grid_silent": list(self.grid_silent), "grid_age_s": None if self.grid_age_s is None else round(self.grid_age_s),
            "now": now.isoformat(),
            "paused": self.paused, "safe": bool(getattr(self.manager, "safe", False)), "backup": self.backup_active, "backup_by": self.backup_by(), "away": self.away,
            "alerts": sorted(self.alerts.active() - set(getattr(self.manager, "suppressed", {}))), "notes": self.last_result.notes,
            "suppressed": self._suppressed_view(),
            "alert_text": {k: v for k in self.alerts.active() if (v := self._alert_msgs.get(k))},   # each alert in full (the Copy button)
            "price_now": self._price_now(rates, now),
            "dear": rates.dear_view(now.astimezone(dt_util.DEFAULT_TIME_ZONE)) if rates is not None else None,     # the peak hours (#421)
            "meter_entity": self.grid_source, "rates_entity": self._rates_entity(),
            "hw_report_ask": self._hw_report_ask(now), "grid_mirror": sorted(getattr(self, "grid_mirror", ())),
            "combined": self._combined(actuals), "solar_forecast": self.solar_view(now), "ecoflow_live": self.manager.live_status(), "anker_app": self.manager.anker_view(), "ecoflow_app": self.manager.ecoflow_app_view(), "setup": self.setup_check(), "solar_room": self.solar_room, "export_better": self._export_better(rates, now), "paid_now": bool(getattr(self, "_paid_now", False)), "dispatch_found": self._dispatch_found(), "dispatching": self._dispatching(), "carbon": self._carbon_view(now),
            "export": self._export_view(rates, now), "grid_event": self.grid_event, "free": self._free_view(), "forecast_saves": self._forecast_saves(rates, now),
            "divert": {"entity": self.settings.divert_entity, "on": self.diverter.on} if self.settings.divert_entity else None,
            "daily": {"self_consumption": self.daily.self_consumption(day_key), "cheap_share": self.daily.cheap_share(day_key)},
            "plan_actual": {a.config.device_id: self.plan_log.view(a.config.device_id, now) for a in self.adapters},
            "shadow": {a.config.device_id: v for a in self.adapters       # (monitor-only ones: a controlled battery's is history)
                       if not a.config.extra.get("control_enabled", True) and (v := self.shadow.view(a.config.device_id, now))},
            "trials": self.trials_view(now), "big_loads": self._big_loads(), "goal_ranges": self._goal_ranges(now, actuals),
            "monthly": self.monthly_reports(now), "appliances": self.appliances_view(), "advice": self.advice_view(now, rates), "update": self._safe_update_view(), "powercuts": self._safe_powercuts_view(), "dnos": DNO_NAMES, "dno_parts": PART_NAMES, "warnings": self._safe_warnings_view(), "lightning": self._safe_lightning_view(), "warn_countries": COUNTRY_NAMES, "pushover_service": self.pushover_service(), "voice_note": getattr(self, "voice_note", None), "pushover_sounds": _pushover_sounds(),
            "bad_data": self.bad_data.view({a.config.device_id: a.config.name for a in self.adapters}) if self.settings.bad_periods else None,
            "health": {a.config.device_id: {"efficiency": self.health.efficiency(a.config.device_id)[-8:],
                                             "left_out_weeks": self.health.left_out(a.config.device_id),
                                             "warning": self.health.degraded(a.config.device_id),
                                             "less_used": self.health.less_used(a.config.device_id),
                                             "cycling": self._cycling(a.config.device_id, rates, now, ahead),
                                             "capacity_wh": self.capacity.measured(a.config.device_id),
                                             "capacity_runs": len(self.capacity.est.get(a.config.device_id, [])),
                                             "set_wh": a.config.caps.capacity_wh,
                                             "soh": (self.shown_actual(a.config.device_id) or Actual(online=False)).soh} for a in self.adapters},
            "grid_events": self.grid_events.view(), "grid_compare": self.grid_compare(),
            "own_check": {a.config.device_id: {"days": self.own_counters.rows(a.config.device_id),
                                                "round_trip": self.own_counters.round_trip(a.config.device_id)}
                          for a in self.adapters if self.own_counters.rows(a.config.device_id)},
            "availability": {a.config.device_id: self.availability.view(a.config.device_id, _time.monotonic()) for a in self.adapters},
            "trend": {a.config.device_id: {"days": self.trend.series(a.config.device_id, 60), "warning": self.trend.warning(a.config.device_id, dt_util.now().strftime("%Y-%m-%d"))} for a in self.adapters},
            "forecast_reserve": self.forecast_floor, "readiness": self.readiness(), "startup": self.startup_note, "weather": self.weather,
            "learning": {"known_slots": sum(1 for n in self.profile.n["wd"] if n >= self.profile.MIN_VISITS)},
            "tariff_inferred": ({"start": self._tariff.start.strftime("%H:%M"), "end": self._tariff.end.strftime("%H:%M"),
                                 "offpeak": self._tariff.offpeak, "peak": self._tariff.peak, "days": round(self._tariff.days, 1)}
                                if self._tariff else None), "currency": self.settings.currency,
            "tariff_guess": self._tariff_guess(), "uk_tariffs": in_pounds(self.settings.currency), "tariff_lines": self._tariff_lines(rates), "tariff_bands": self.tariff_bands,
            "band_prices": self.band_prices(rates),     # blank prices filled from the meter's price history (#612)
            "octopus_regions": OCTOPUS_REGIONS,       # Settings > Compare tariffs: the regions for today's Octopus prices (#411)
            "savings": {"today": round(self.ledger.saved(day), 2) + 0.0, "month": round(self.ledger.saved(month), 2) + 0.0},
            "energy": {**{k: round(max(0.0, v - self.meter.totals.get("pv_wrong", 0.0)) if k == "pv_in" else v, 3)
                          for k, v in self.meter.totals.items() if not k.startswith("mcount:")},     # (a meter's last raw counts)
                       "pv_since_used": self._pv_since_used()},
        }

    def _goal_ranges(self, now: datetime, actuals: dict[str, Actual]) -> dict[str, Any]:
        """Each enabled goal with a deadline ahead: where its batteries are likely to finish (core/confidence.py), or None
        while too little charging has been recorded to say. Only those it is sent to: nothing of a goal for monitor-only ones (#1243)."""
        from .core.confidence import charge_ratios, goal_range
        from .core.dayplan import DEFAULT_LOAD_W
        from .core.goals import next_deadline

        out: dict[str, Any] = {}
        for g in self.goals:
            deadline = next_deadline(g, now) if g.enabled else None
            if deadline is None:
                continue
            ids = {a.config.device_id for a in self.adapters if g.covers(a.config.device_id)} - self._watched_only()
            if not ids:
                continue
            caps = {a.config.device_id: a.config.caps.capacity_wh for a in self.adapters if a.config.device_id in ids}
            online = {d: act for d in ids if (act := actuals.get(d)) is not None and act.online and act.soc is not None}
            cap = sum(caps[d] for d in online)
            soc = sum(caps[d] * cast(float, online[d].soc) for d in online) / cap if cap else 0.0
            kept = {d: charge_efficiency(self.health.overall(d, RECENT_WEEKS)) for d in online}      # (as the planner counts it, #877)
            # (what is missing is made up for in the time left, by the limits in Settings less the house's usual use, #1333)
            hours = (deadline.timestamp() - now.timestamp()) / 3600          # (real hours, over a clock change too)
            most = {d: self._effective_config(a.config).caps.max_charge_w for a in self.adapters if (d := a.config.device_id) in online}
            tops = [x for x in (g.max_power_w, self.settings.engine.charge_cap_w) if x]
            if limit := self.settings.engine.import_limit_w:
                use = self._usage_wh(now, hours)
                tops.append(max(0, int(limit - (DEFAULT_LOAD_W if use is None else use / hours))))
            share = min(1.0, min(tops) / sum(most.values())) if tops and sum(most.values()) else 1.0
            planned = dict.fromkeys(online, 0.0)
            for x in self.last_result.allocs:
                if x.device_id in online and x.goal == g.id and x.start < deadline and x.end > now:      # (its own, still to come: #313)
                    planned[x.device_id] += x.power_w * kept[x.device_id] * (min(x.end, deadline) - max(x.start, now)).total_seconds() / 3600
            parts = [(planned[d], most[d] * share * hours * kept[d]) for d in online]
            out[g.id] = goal_range(soc, cap, parts, g.target_soc, charge_ratios(self.plan_log.days, set(online)))
        return out

    def _tariff_guess(self) -> dict[str, Any] | None:
        """The tariff the recorded import points to (core/tariff_guess.py), worked out at most once an hour."""
        from .core.tariff_guess import guess

        now, uk = _time.monotonic(), in_pounds(self.settings.currency)
        cache = getattr(self, "_guess_cache", None)
        if cache is None or now - cache[0] > 3600 or cache[2] != uk:
            cache = self._guess_cache = (now, guess(self.usage.days, dt_util.now().strftime("%Y-%m-%d"), uk), uk)
        return cast("dict[str, Any] | None", cache[1])

    def _tariff_lines(self, rates: Any) -> str:
        """Ready-made lines for the tariff comparison: yours (from your prices, in main units) first, then common ones."""
        from .core.tariff_guess import comparison_lines

        s, unit = self.settings, self._unit(rates)
        # (the table has the prices typed in Settings, in its own unit)
        peak = rates.peak if rates is not None else s.price_peak
        cheap = rates.offpeak if rates is not None else s.price_offpeak
        wins = [(a.strftime("%H:%M"), b.strftime("%H:%M")) for a, b in (rates.windows if rates is not None else [])]

        def main(p: float | None) -> float | None:
            return None if p is None else round(to_main_units(p, unit), 4)

        dear_p = rates.dear if rates is not None else getattr(s, "price_dear", None)      # the peak rate in its hours (#421)
        dear_w = [(a.strftime("%H:%M"), b.strftime("%H:%M")) for a, b in (rates.dear_windows if rates is not None else [])]
        if peak is None and rates is not None and len(rates.slots) <= 1:   # a plain "price now" sensor (a Glow's rate)
            # (with a table of half-hourly prices, Agile say, one half-hour's price is no flat tariff: no line of your own)
            # its recorded levels (#339, #421) are in the rate table already, as its prices (#612): here none are known yet
            peak = rates.price_at(dt_util.now())                         # one level seen (or not yet known): a flat tariff

        return comparison_lines(main(peak), main(cheap), wins, live=self.octopus_lines(), current_standing=getattr(self.settings, "bill_standing", None),
                                current_dear=main(dear_p), current_dear_windows=dear_w, uk=in_pounds(s.currency))    # (today's Octopus prices, #411)

    def _pv_since_used(self) -> float:
        """What the panels gave since solar energy used started being counted, the figure that is compared with it."""
        t = self.meter.totals
        since = t.get("pv_in", 0.0) - t.get("pv_used_from", 0.0)
        return round(max(since, t.get("pv_used_in", 0.0)), 3)


def _pushover_sounds() -> list[str]:
    from .core.pushover import SOUNDS
    return [x for x in SOUNDS if x]
