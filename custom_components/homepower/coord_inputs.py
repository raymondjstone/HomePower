"""Readings from Home Assistant: the grid power from the chosen sources, the Hildebrand Glow meter, smart-meter sensors, the house load, protected loads and whether a battery has panels.

Part of HomePowerCoordinator (coordinator.py), kept in its own file so each file has one concern: the methods run on
the coordinator itself and use its state."""
from __future__ import annotations

from collections import deque
from collections.abc import Callable
from datetime import datetime
from typing import TYPE_CHECKING, Any

import time as _time

from homeassistant.util import dt as dt_util

from .core.meter import watts_per
from .core.meters import MeterReading
from .core.models import Actual, battery_ac_w, battery_pv_used
from .const import DOMAIN
from .coord_base import _LOGGER, GLOW_DOMAIN, OTHER_SOLAR, _real


if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .core.meter import MeterReader
    from .core.models import DeviceConfig

    from .adapters.base import DeviceAdapter
    from .core.settings import AppSettings
    from .manager import HomePowerManager


# where each kind of grid source is set up in the panel (the setup check sends you there while it is silent, #539)
LOAD_LEAVE = 0.8          # a busy load is over below this share of its rule's power
METER_REST_S = 300       # the grid sensors not read for this long: their counters' next rise covers time already counted
LOAD_LOST_S = 600        # a busy load whose sensor drops out still counts as busy for this long (#799)
_GRID_TAB = {"sensor": "settings", "meter": "meters", "battery": "inverters", "cloud": "inverters", "glow": "ihd", "ihd": "ihd"}


# inverters whose own meter or clamp sits at the grid connection, where one was installed (#1000)
SUPPLY_METERED = {"huawei", "sungrow", "solax", "sigenergy", "sunsynk", "victron", "tesla_powerwall"}


def _named_meters(order: list[Any]) -> set[str]:
    """The smart meters the grid order names on their own, in use or left out ("meter:<id>", "-meter:<id>", #634)."""
    return {str(x).lstrip("-")[len("meter:"):] for x in order if str(x).lstrip("-").startswith("meter:")}


def _glow_export(e: Any, uid: str) -> bool:
    """A Glow meter's export counter (its unique id is the export resource's, as bare as the usage one's): never the
    grid's import."""
    return any("export" in str(v or "").lower() for v in (getattr(e, "translation_key", None), getattr(e, "original_name", None), uid))


class InputsMixin:
    if TYPE_CHECKING:    # used here but defined on the class this is mixed into: declared for the type checker only
        _glow_at: Any
        _load_seen: dict[tuple[str, Any], float]
        _glow_cache: dict[str, str]
        _meter: MeterReader
        _grid_window: tuple[float, float] | None
        adapters: list[DeviceAdapter]
        meters: list[tuple[dict[str, Any], Any]]
        meter_readings: dict[str, MeterReading]
        grid_source_key: str
        grid_silent_tab: str
        glow_local: Any
        _meter_good: dict[str, tuple[MeterReading, float]]
        solar_ext_source: str
        _log_failure: Any
        _notify: Any
        hass: HomeAssistant
        manager: HomePowerManager
        settings: AppSettings
        _big_loads: Any
        _ports_total_w: Any

    def _glow(self) -> dict[str, str]:
        """Entities of the Hildebrand Glow (DCC) integration, if it is set up: its live electricity power sensor
        and its electricity unit-rate sensor. Used when the user has not picked a sensor themselves."""
        if _time.monotonic() - self._glow_at < 60:
            return self._glow_cache
        found: dict[str, str] = {}
        try:
            from homeassistant.helpers import device_registry as dr, entity_registry as er
            ereg, dreg = er.async_get(self.hass), dr.async_get(self.hass)
            for e in ereg.entities.values():
                own = e.platform == DOMAIN and str(e.unique_id or "").startswith("glow_")     # the IHD tab's Glow account
                if (e.platform != GLOW_DOMAIN and not own) or e.domain != "sensor" or e.disabled_by:
                    continue
                uid = str(e.unique_id or "").removeprefix("glow_") if own else str(e.unique_id or "")
                dev = dreg.async_get(e.device_id) if e.device_id else None
                elec = dev is not None and "electric" in str(dev.name_by_user or dev.name or "").lower()
                if uid.endswith("-power") and (e.device_class or e.original_device_class) in ("power", None):
                    if elec or "power" not in found:
                        found["power"] = e.entity_id
                elif uid.endswith("-rate") and elec:
                    found["rate"] = e.entity_id
                elif (elec and (e.device_class or e.original_device_class) == "energy" and uid and "-" not in uid[-12:]
                      and not _glow_export(e, uid)):
                    found["usage"] = e.entity_id   # HandyHat original: only a daily kWh counter, no live power
        except Exception as err:  # noqa: BLE001 - registries unavailable: no auto-detection
            _LOGGER.debug("glow lookup failed: %s", err)
        self._glow_cache, self._glow_at = found, _time.monotonic()
        return found

    def _solar_total(self, actuals: dict[str, Actual]) -> float | None:
        """All the house's solar now: the batteries' own panels and solar measured elsewhere (None = no reading of either)."""
        pv = [a.pv_w for a in actuals.values() if a.online and a.pv_w is not None]
        ext = getattr(self, "solar_ext_w", None)
        return None if not pv and ext is None else sum(pv) + (ext or 0.0)

    def _solar_used_total(self, actuals: dict[str, Actual]) -> float | None:
        """All the house's solar that is actually used now: the part of each battery's own solar its inverter passes on (weak
        solar it cannot start on left out) and solar measured elsewhere. _solar_total is what the panels give."""
        pv = [u for a in actuals.values() if a.online and (u := battery_pv_used(a)) is not None]
        ext = getattr(self, "solar_ext_w", None)
        return None if not pv and ext is None else sum(pv) + (ext or 0.0)

    _grid_counter = 0            # is the grid read from sensors picked in Settings now: 1, or -1 when Reversed (0: no)
    _meter_used = -1e18
    _meter_ents = ("", "")

    def _load_blocks(self) -> set[str]:
        """What the load rules block now. With 'keep the batteries out of EV chargers and heat pumps' on, each such power
        sensor found automatically (and in no rule of its own) acts as a rule: no discharging while it draws over 1 kW.
        A load last known to be busy still is for LOAD_LOST_S when its sensor gives no reading: a charger's integration that
        reconnects must not let the batteries into the car meanwhile (#799)."""
        blocks: set[str] = set()
        was, seen, mono = self._load_seen, {}, _time.monotonic()
        rules = list(self.settings.load_rules)
        if getattr(self.settings, "ev_protect", False):
            found = self._big_loads()
            # (one that was busy and has gone with its integration is not found among the sensors now, #852)
            found += [e for e, w in was if w == 1000 and e not in found and e not in {r["entity"] for r in rules}
                      and ((st := self.hass.states.get(e)) is None or st.state == "unavailable")]
            rules += [{"entity": e, "above_w": 1000, "block": "discharge"} for e in found]
        for r in rules:
            st, key = self.hass.states.get(r["entity"]), (r["entity"], r.get("above_w"))
            active: bool | None = None                 # None: no reading
            if st is None or st.state in ("unavailable", "unknown"):
                pass
            elif r.get("above_w") is not None:
                # the threshold is in watts: a charger reporting 7.2 kW must count as 7200 W, or the rule never fires
                scale = watts_per(st.attributes.get("unit_of_measurement"))
                try:
                    # (busy until it is clearly below: one that draws about that much would switch the batteries each cycle, #843)
                    active = _real(st.state) * scale > r["above_w"] * (LOAD_LEAVE if key in was else 1.0)
                except (TypeError, ValueError):
                    pass
            else:
                active = st.state == "on"
            if active:
                seen[key] = mono
            elif active is None and mono - was.get(key, -1e18) < LOAD_LOST_S:
                seen[key], active = was[key], True
            if active:
                blocks |= {"charge", "discharge"} if r["block"] == "both" else {r["block"]}
        self._load_seen = seen
        return blocks

    def _grid_w(self, actuals: dict[str, Actual]) -> float | None:
        """House grid power (+ importing), from the first source in the user's order (Settings > Grid meter) that has a
        reading. Sources: "sensor" = the sensor the user picked; "meter" = a smart meter added in HomePower (the panel's
        Meters tab) with a channel on the grid connection; "battery" = a battery on the local network whose meter
        measures the whole house (many only measure themselves: see _measures_house); "glow" = Hildebrand Glow found
        automatically (smart-meter data, which can run late); "ihd" = a reader added on the IHD tab (a HomeWizard P1
        meter, a Tibber Pulse, a geo display, an Octopus Home Mini);
        "cloud" = a cloud-reported figure (EcoFlow)."""
        s = self.settings
        self._grid_window, self._grid_counter = None, 0
        cfgs = {x.config.device_id: x.config for x in self.adapters}

        def from_battery(local: bool) -> float | None:
            for did, a in self._house_batteries(actuals, local):
                cfg = cfgs[did]
                if a.online and a.grid_w is not None:
                    self.grid_source = f"{cfg.name} ({'its own meter reading' if local else 'cloud reading'})"
                    self.grid_source_key = f"{'bat' if local else 'cloud'}.{did}"
                    # a cloud reading's real age: one kept while EcoFlow is being given a rest can be minutes old (#308)
                    at = getattr(next((getattr(x, "driver", None) for x in self.adapters if x.config.device_id == did), None), "data_at", None)
                    old = max(0.0, _time.monotonic() - at) if isinstance(at, float) and at > 0 else None
                    self.grid_age_s = None if local else max(30.0, old or 0.0)
                    if not local:       # (what it is steered by is compared with the powers of the same moment: its real age, #741)
                        self._grid_window = (old or 0.0, 0.0)
                    return a.grid_w
            return None

        def from_sensor(ent: str, invert: bool) -> float | None:
            v = self._meter_w(ent)
            if v is None:
                return None
            self.grid_source, self.grid_age_s = ent or s.grid_export_entity, self._entity_age(ent or s.grid_export_entity)
            self.grid_source_key = "sensor"
            self._grid_window = self._counter_window()
            self._grid_counter = -1 if invert else 1
            return -v if invert else v

        named = _named_meters(s.grid_order)

        def from_meter(only: str | None = None) -> float | None:
            # (only: that meter, named in its own place in the order; else any meter the order does not name, #634)
            off = self._meters_not_whole_house()
            for m, _src in self.meters:
                if (m["meter_id"] != only) if only is not None else (m["meter_id"] in named):
                    continue
                r = self.meter_readings.get(m["meter_id"])
                if r is not None and r.online and r.grid_w is not None and m["meter_id"] not in off:
                    self.grid_source = f"{m['name']} (smart meter)"
                    self.grid_source_key = f"meter.{m['meter_id']}"
                    self.grid_age_s = r.info.get("age_s")
                    return r.grid_w
            return None

        def glow() -> float | None:
            # the display's own feed over local MQTT first (every ~10 s), the Hildebrand cloud sensor (minutes late) after
            live: tuple[float, float] | None = self.glow_local.reading() if getattr(self, "glow_local", None) is not None else None
            if live is not None:
                self.grid_source, self.grid_age_s, self.grid_source_key = "Glow display (local MQTT)", live[1], "glow"
                return live[0]
            acc = getattr(self.manager, "glow", None)        # the IHD tab's Glow account: its display's power, if it has one
            own: tuple[float, float] | None = acc.power_w() if acc is not None else None
            if own is not None:
                self.grid_source, self.grid_age_s, self.grid_source_key = "Glow display (IHD tab)", own[1], "glow"
                return own[0]
            g = self._glow()
            ent = g.get("power", "") or g.get("usage", "")
            # (never turned round: "positive when exporting" is said of the sensor you picked, and the Glow is used only without one)
            v = from_sensor(ent, False) if ent and not (s.grid_entity or s.grid_export_entity) else None
            if v is not None:
                self.grid_source_key = "glow"
            return v

        def from_ihd() -> float | None:
            # a meter reader added on the IHD tab (a HomeWizard P1 meter, else a Tibber Pulse, a geo display, an Octopus Home Mini), while its reading is fresh
            hws, octo = getattr(self.manager, "homewizard", None), getattr(self.manager, "octopus", None)
            pulse = getattr(self.manager, "tibber", None)
            got: tuple[float, float, str] | None = hws.power_w() if hws is not None else None
            if got is None and pulse is not None:
                got = pulse.power_w()
            geo = getattr(self.manager, "geo", None)
            if got is None and geo is not None:
                got = geo.power_w()
            if got is None and octo is not None:
                got = octo.power_w()
            if got is None:
                return None
            self.grid_source, self.grid_age_s, self.grid_source_key = f"{got[2]} (IHD tab)", got[1], "ihd"
            return got[0]

        sources: dict[str, Callable[[], float | None]] = {
            "sensor": lambda: from_sensor(s.grid_entity, s.grid_invert) if (s.grid_entity or s.grid_export_entity) else None,
            "meter": from_meter, "battery": lambda: from_battery(True), "glow": glow, "ihd": from_ihd, "cloud": lambda: from_battery(False),
        }
        self.grid_silent = []
        for name in s.grid_order:
            if name.startswith("-"):
                continue                       # (a meter left out by name: kept only so that "meter" passes it by)
            v = from_meter(name[len("meter:"):]) if name.startswith("meter:") else sources[name]()
            if v is not None:
                return v
        self.grid_source, self.grid_age_s, self.grid_source_key = "", None, ""
        # set up but silent just now (a sensor unavailable, a meter or battery not answering): said so, not "pick one" (#536)
        # (only the sources in the user's order: one left out is not set up for the grid)
        self.grid_silent = self._grid_silent(actuals, cfgs)
        return None

    def _meters_not_whole_house(self) -> set[str]:
        """The smart meters whose grid part the comparison of grid readings found not to be the house's grid (it disagrees with
        the readings that agree, or reads the wrong way round): such a meter must not stand for the grid, or what it measures
        is added in twice. A clamp on the house's circuits reads the house's use, and the house figure (the grid plus what the
        batteries give) would count that use once more (#630).
        Judged over the last hour, and only when it can tell: with a Glow display (the supplier's own meter) among the
        readings, or three readings or more (two alone could each be the wrong one). What the Glow found holds after it goes
        quiet, until it is heard again (#633): a Glow stopped for over the hour does not let the meter back. What three
        readings found by agreeing holds only while they do (one of them set not to measure the house: not any more)."""
        from .core.sanity import judge_grid_sources

        samples = [smp for _t, smp in self.__dict__.get("_grid_samples", [])]
        keys = {k for smp in samples for k in smp}
        held: set[str] = self.__dict__.setdefault("_grid_meters_off", set())
        if "glow" not in keys and len(keys) < 3:
            return set(held)
        view = judge_grid_sources(samples, getattr(self, "_grid_names", {}))
        off = {x["key"][len("meter."):] for x in view["sources"] if x["key"].startswith("meter.") and not x["ok"] and x["agree_pct"] is not None}
        if "glow" in keys:
            held.clear()
            held |= off
        return off

    def _grid_silent(self, actuals: dict[str, Actual], cfgs: dict[str, Any]) -> list[str]:
        """The grid sources in the user's order that are set up but gave nothing this cycle, by name, in that order (#536,
        #539: every kind, a Glow display, an IHD-tab meter reader and an EcoFlow cloud figure too)."""
        s, m = self.settings, self.manager
        out: list[str] = []
        tabs: list[str] = []          # the panel tab each kind is set up on, in the same order (the setup check's link)
        named = _named_meters(s.grid_order)
        for name in s.grid_order:
            n = len(out)
            if name == "sensor" and (s.grid_entity or s.grid_export_entity):
                out.append(s.grid_entity or s.grid_export_entity)
            elif name == "meter" or name.startswith("meter:"):
                out += [x["name"] for x, _src in self.meters if any(c.get("role") == "grid" for c in x.get("channels") or [])
                        and (x["meter_id"] == name[len("meter:"):] if name != "meter" else x["meter_id"] not in named)]
            elif name in ("battery", "cloud"):
                out += [cfgs[did].name for did, _a in self._house_batteries(actuals, name == "battery")]
            elif name == "glow":
                gl = getattr(self, "glow_local", None)
                g = self._glow()
                # (its local feed has sent before, the IHD tab has a Glow account, or the Glow integration's power sensor is
                # used in place of a picked sensor)
                if (gl is not None and gl.at is not None) or getattr(m, "glow", None) is not None or (
                        (g.get("power") or g.get("usage")) and not (s.grid_entity or s.grid_export_entity)):
                    out.append("Glow display")
            elif name == "ihd":
                from .ihd_geo import NAME as GEO
                from .ihd_tibber import NAME as TIBBER
                for attr in ("homewizard", "octopus"):
                    out += [str(x.name) for x in (getattr(getattr(m, attr, None), "meters", None) or [])]
                out += [x for attr, x in (("tibber", TIBBER), ("geo", GEO)) if getattr(m, attr, None) is not None]
            if len(out) > n:
                tabs.append(_GRID_TAB[name.split(":")[0]])
        self.grid_silent_tab = tabs[0] if tabs else ""
        return list(dict.fromkeys(out))

    @property
    def _grid_alive(self) -> set[str]:
        """The batteries whose grid figure has been anything but 0 since the start."""
        alive: set[str] = self.__dict__.setdefault("_grid_seen", set())
        return alive

    def _house_batteries(self, actuals: dict[str, Actual], local: bool) -> list[tuple[str, Actual]]:
        """The batteries whose grid reading may stand for the whole house, those you said measure it first (then the ones
        that usually do, in the order of the battery list). A hybrid inverter's counts once it has read something. An X1 whose own grid meter is not answering is left out unless
        you said so: without its meter its grid figure is no meter reading."""
        cfgs = {x.config.device_id: x.config for x in getattr(self, "adapters", [])}
        out = []
        for did, a in actuals.items():
            cfg = cfgs.get(did)
            if cfg is None or (cfg.extra.get("driver") != "ecoflow_stream") != local or not self._measures_house(cfg):
                continue
            said = cfg.extra.get("grid_meter", "auto")
            if said == "auto" and a.grid_metered is False:
                continue
            if a.grid_w:
                self._grid_alive.add(did)
            if said == "auto" and cfg.extra.get("driver") in SUPPLY_METERED and did not in self._grid_alive:
                continue                     # installed without a meter: its grid figure is 0 for ever
            out.append((said != "yes", did, a))
        out.sort(key=lambda x: x[0])         # stable: the battery order stands within each group
        return [(did, a) for _rank, did, a in out]

    @staticmethod
    def _measures_house(cfg: DeviceConfig) -> bool:
        """Does this battery's grid figure cover the whole house? What the user said; else what is usual for the model
        (an X1 and most hybrid inverters sit at the grid connection; plug-in batteries only see their own socket; EcoFlow's cloud figure is kept
        as a last resort)."""
        said: object = cfg.extra.get("grid_meter", "auto")
        if said != "auto":
            return said == "yes"
        return bool(cfg.extra.get("house_meter")) or cfg.extra.get("driver") in {"ecoflow_stream", "ecoflow_modbus"} | SUPPLY_METERED

    def _entity_age(self, entity_id: str) -> float | None:
        st = self.hass.states.get(entity_id) if entity_id else None
        if st is None:
            return None
        seen: datetime = getattr(st, "last_reported", None) or st.last_updated
        return max(0.0, (dt_util.utcnow() - seen).total_seconds())

    def _power_ages(self, adapters: Any, clock: float) -> dict[str, float]:
        """How old each battery's own power reading is (s), where that is known: EcoFlow's cloud says when its reading was
        taken, and for a battery read through entities it is when its power entity last reported."""
        out: dict[str, float] = {}
        for a in adapters:
            at = getattr(getattr(a, "driver", None), "data_at", None)
            age = clock - at if isinstance(at, float) and at > 0 else self._entity_age(str((a.config.extra.get("entities") or {}).get("power") or ""))
            if age is not None and age > 0:
                out[a.config.device_id] = age
        return out

    def _grid_taken(self, clock: float) -> tuple[float | None, float, float]:
        """The grid reading's age, the clock now, and how long it is an average over: as GridLag.now_w takes them."""
        if self._grid_window is not None:
            return self._grid_window[0], clock, self._grid_window[1]
        return self.grid_age_s, clock, 0.0

    def _counter_window(self) -> tuple[float, float] | None:
        """When the grid sensors are energy counters: (how long ago it ended, how long it was), the stretch the reading is an
        average of (the longer, with one for import and one for export)."""
        now = _time.monotonic()
        got = [w for k in ("imp", "exp") if (w := self._meter.window(k, now)) is not None]
        return max(got, key=lambda w: w[1]) if got else None

    def _meter_w(self, imp_ent: str) -> float | None:
        """Smart-meter reading in W (+ importing): an import sensor, less an optional export sensor. Each may be
        a power sensor (W/kW) or a cumulative energy counter (Wh/kWh)."""
        s, now = self.settings, _time.monotonic()
        ents = (imp_ent, s.grid_export_entity)
        # another source was used meanwhile and counted that time, or other sensors are picked now: the counters start afresh
        if now - self._meter_used > METER_REST_S or ents != self._meter_ents:
            self._meter.forget("imp", "exp")
        self._meter_used, self._meter_ents = now, ents
        out: list[float | None] = []
        for key, ent in (("imp", imp_ent), ("exp", s.grid_export_entity)):
            st = self.hass.states.get(ent) if ent else None
            out.append(None if st is None else self._meter.read(key, st.state, st.attributes.get("unit_of_measurement"), now))
        imp, exp = out
        if imp is None:
            return None if exp is None or imp_ent else -exp
        if exp is None and s.grid_export_entity:
            # the export half has no reading (unavailable, or a counter not read twice yet): import alone is not the grid (while
            # exporting, the import sensor reads 0, which would look like a balanced house): no reading, the next source is used
            return None
        return imp - (exp or 0.0)

    def _house_load(self, actuals: dict[str, Actual], grid: float | None, pv_w: float, counted: bool = False) -> float | None:
        # (counted: for adding up energy: the sum as it is, below zero too, #1354)
        # (pv_w: all solar now, the batteries' own and other inverters', as _solar_total gives it)
        """Whole-house consumption, the best figure there is:
        1. with a grid reading, what flows into the house: the grid, every battery (+ discharging) and solar, less what a
           battery's backup port gives its own sockets. It is what the Flow chart's lines add up to, and it follows every
           battery: a battery's own "load" figure is only what that battery sees (an X1 in another building sees that
           building; a Solarbank or a STREAM reports what it gives its own output, often a fixed setting), so it must not
           stand for the house while other batteries power it;
        2. else, with no grid reading, what the smart meters that measure the house's use read (added up: one per building or
           supply);
        3. else what a battery that measures the whole house reports (the one you said does first);
        4. else the largest load any battery reports.
        A battery's 0 is no reading of the house in 3 and 4: no house uses nothing, a battery giving its output nothing says it (#1029)."""
        if grid is not None:
            on = [a for a in actuals.values() if a.online]
            # each battery's AC side (its own solar and its battery together): what it says, else its solar less its charging.
            # Its solar is in that already, so only solar from other inverters is added on its own (pv_w less the batteries').
            out = sum(battery_ac_w(a) for a in on)
            other_solar = max(0.0, (pv_w or 0.0) - sum(a.pv_w or 0.0 for a in on))
            # a battery's output includes what its backup port supplies: the sockets on it are not the house's use
            port = self._backup_port_w(actuals) if hasattr(self, "_backup_port_w") else 0.0
            total: float = grid + out + other_solar - port
            return total if counted else self._plausible_house(total)
        readings = getattr(self, "meter_readings", {})
        house: list[float] = [r.house_w for m, _src in getattr(self, "meters", []) if (r := readings.get(m["meter_id"])) is not None
                 and r.online and r.house_w is not None]
        if house:
            return sum(house)
        for local in (True, False):
            for _did, a in self._house_batteries(actuals, local):
                if a.online and a.load_w is not None and a.load_w > 0:
                    return a.load_w
        reported = [a.load_w for a in actuals.values() if a.online and a.load_w is not None and a.load_w > 0]
        return max(reported) if reported else None

    def _plausible_house(self, w: float) -> float:
        """The sum of the grid, the batteries and solar as the house's use. At or below zero its parts are of two moments: a load
        went off, and the meter was read while the battery still gave for it, the battery when it no longer did. A moment before
        or after it is as much too high, so the average of the last minute stands in, and no less than
        the lowest use seen in it (#1353)."""
        now, seen = _time.monotonic(), self.__dict__.setdefault("_house_sums", deque())
        # (asked for several times in a cycle: counted once)
        seen.append((seen.pop()[0] if seen and now - seen[-1][0] < 5.0 else now, w))
        while now - seen[0][0] > 60.0:
            seen.popleft()
        return w if w > 0 else max(min((x for _, x in seen if x > 0), default=0.0), sum(x for _, x in seen) / len(seen))

    def _whole_draw(self, actuals: dict[str, Actual], grid: float | None, house_w: float | None) -> float | None:
        """Everything the batteries may have to feed: the house's use (`house_w`, from _house_load) and the sockets on their
        backup ports, which that figure leaves out (#784). For how long they last and the usual use that is learned."""
        if house_w is None or grid is None:        # (with no grid reading the figure is a meter's or a battery's own, as it is)
            return house_w
        return house_w + float(self._ports_total_w(actuals))

    def _takes_other_solar(self, actuals: dict[str, Actual]) -> set[str]:
        """Batteries that soak up solar from another inverter by themselves (its surplus shows at the house's grid, which
        they follow): once such solar is measured, a battery that measures the house, or one whose paired meter sees that
        solar (an Anker battery's 3rd party PV). A plug-in battery that sees only its own socket cannot see the surplus."""
        if OTHER_SOLAR not in self.manager.pv_seen:
            return set()
        out = {did for local in (True, False) for did, _a in self._house_batteries(actuals, local)}
        out |= {did for did in actuals if f"~ext:{did}" in self.manager.pv_seen}    # seen by day, remembered for the night
        return out

    def _has_solar(self, cfg: DeviceConfig) -> bool | None:
        """Are panels attached to this battery? What the user said, else whether it has ever reported solar power."""
        said: object = cfg.extra.get("solar", "auto")
        if said != "auto":
            return said == "yes"
        return True if cfg.device_id in self.manager.pv_seen else None
