"""Readings from Home Assistant: the grid power from the chosen sources, the Hildebrand Glow meter, smart-meter sensors, the house load, protected loads and whether a battery has panels.

Part of HomePowerCoordinator (coordinator.py), kept in its own file so each file has one concern: the methods run on
the coordinator itself and use its state."""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import TYPE_CHECKING, Any

import time as _time

from homeassistant.util import dt as dt_util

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


def _glow_export(e: Any, uid: str) -> bool:
    """A Glow meter's export counter (its unique id is the export resource's, as bare as the usage one's): never the
    grid's import."""
    return any("export" in str(v or "").lower() for v in (getattr(e, "translation_key", None), getattr(e, "original_name", None), uid))


class InputsMixin:
    if TYPE_CHECKING:    # used here but defined on the class this is mixed into: declared for the type checker only
        _glow_at: Any
        _glow_cache: dict[str, str]
        _meter: MeterReader
        adapters: list[DeviceAdapter]
        meters: list[tuple[dict[str, Any], Any]]
        meter_readings: dict[str, MeterReading]
        grid_source_key: str
        glow_local: Any
        _meter_good: dict[str, tuple[MeterReading, float]]
        solar_ext_source: str
        _log_failure: Any
        _notify: Any
        hass: HomeAssistant
        manager: HomePowerManager
        settings: AppSettings
        _big_loads: Any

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

    def _load_blocks(self) -> set[str]:
        """What the load rules block now. With 'keep the batteries out of EV chargers and heat pumps' on, each such power
        sensor found automatically (and in no rule of its own) acts as a rule: no discharging while it draws over 1 kW."""
        blocks: set[str] = set()
        rules = list(self.settings.load_rules)
        if getattr(self.settings, "ev_protect", False):
            rules += [{"entity": e, "above_w": 1000, "block": "discharge"} for e in self._big_loads()]
        for r in rules:
            st = self.hass.states.get(r["entity"])
            if st is None:
                continue
            if r.get("above_w") is not None:
                # the threshold is in watts: a charger reporting 7.2 kW must count as 7200 W, or the rule never fires
                scale = {"kw": 1000.0, "mw": 1e6}.get(str(st.attributes.get("unit_of_measurement") or "").strip().lower(), 1.0)
                try:
                    active = _real(st.state) * scale > r["above_w"]
                except (TypeError, ValueError):
                    active = False
            else:
                active = st.state == "on"
            if active:
                blocks |= {"charge", "discharge"} if r["block"] == "both" else {r["block"]}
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
        cfgs = {x.config.device_id: x.config for x in self.adapters}

        def from_battery(local: bool) -> float | None:
            for did, a in self._house_batteries(actuals, local):
                cfg = cfgs[did]
                if a.online and a.grid_w is not None:
                    self.grid_source = f"{cfg.name} ({'its own meter reading' if local else 'cloud reading'})"
                    self.grid_source_key = f"{'bat' if local else 'cloud'}.{did}"
                    # a cloud reading's real age: one kept while EcoFlow is being given a rest can be minutes old (#308)
                    at = getattr(next((getattr(x, "driver", None) for x in self.adapters if x.config.device_id == did), None), "data_at", None)
                    self.grid_age_s = None if local else (max(30.0, _time.monotonic() - at) if isinstance(at, float) and at > 0 else 30.0)
                    return a.grid_w
            return None

        def from_sensor(ent: str, invert: bool) -> float | None:
            v = self._meter_w(ent)
            if v is None:
                return None
            self.grid_source, self.grid_age_s = ent or s.grid_export_entity, self._entity_age(ent or s.grid_export_entity)
            self.grid_source_key = "sensor"
            return -v if invert else v

        def from_meter() -> float | None:
            for m, _src in self.meters:
                r = self.meter_readings.get(m["meter_id"])
                if r is not None and r.online and r.grid_w is not None:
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
        for name in s.grid_order:
            v = sources[name]()
            if v is not None:
                return v
        self.grid_source, self.grid_age_s, self.grid_source_key = "", None, ""
        return None

    def _house_batteries(self, actuals: dict[str, Actual], local: bool) -> list[tuple[str, Actual]]:
        """The batteries whose grid reading may stand for the whole house, those you said measure it first (then the ones
        that usually do, in the order of the battery list). An X1 whose own grid meter is not answering is left out unless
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
            out.append((said != "yes", did, a))
        out.sort(key=lambda x: x[0])         # stable: the battery order stands within each group
        return [(did, a) for _rank, did, a in out]

    @staticmethod
    def _measures_house(cfg: DeviceConfig) -> bool:
        """Does this battery's grid figure cover the whole house? What the user said; else what is usual for the model
        (an X1 sits at the grid connection; plug-in batteries only see their own socket; EcoFlow's cloud figure is kept
        as a last resort)."""
        said: object = cfg.extra.get("grid_meter", "auto")
        if said != "auto":
            return said == "yes"
        return bool(cfg.extra.get("house_meter")) or cfg.extra.get("driver") in ("ecoflow_stream", "ecoflow_modbus")

    def _entity_age(self, entity_id: str) -> float | None:
        st = self.hass.states.get(entity_id) if entity_id else None
        if st is None:
            return None
        seen: datetime = getattr(st, "last_reported", None) or st.last_updated
        return max(0.0, (dt_util.utcnow() - seen).total_seconds())

    def _meter_w(self, imp_ent: str) -> float | None:
        """Smart-meter reading in W (+ importing): an import sensor, less an optional export sensor. Each may be
        a power sensor (W/kW) or a cumulative energy counter (Wh/kWh)."""
        s, now = self.settings, _time.monotonic()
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

    def _house_load(self, actuals: dict[str, Actual], grid: float | None, pv_w: float) -> float | None:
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
        4. else the largest load any battery reports."""
        if grid is not None:
            on = [a for a in actuals.values() if a.online]
            # each battery's AC side (its own solar and its battery together): what it says, else its solar less its charging.
            # Its solar is in that already, so only solar from other inverters is added on its own (pv_w less the batteries').
            out = sum(battery_ac_w(a) for a in on)
            other_solar = max(0.0, (pv_w or 0.0) - sum(a.pv_w or 0.0 for a in on))
            # a battery's output includes what its backup port supplies: the sockets on it are not the house's use
            port = self._backup_port_w(actuals) if hasattr(self, "_backup_port_w") else 0.0
            return max(0.0, grid + out + other_solar - port)
        readings = getattr(self, "meter_readings", {})
        house: list[float] = [r.house_w for m, _src in getattr(self, "meters", []) if (r := readings.get(m["meter_id"])) is not None
                 and r.online and r.house_w is not None]
        if house:
            return sum(house)
        for local in (True, False):
            for _did, a in self._house_batteries(actuals, local):
                if a.online and a.load_w is not None and a.load_w >= 0:
                    return a.load_w
        reported = [a.load_w for a in actuals.values() if a.online and a.load_w is not None and a.load_w >= 0]
        return max(reported) if reported else None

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
