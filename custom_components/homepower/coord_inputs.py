"""Readings from Home Assistant: the grid power from the chosen sources, the Hildebrand Glow meter, smart-meter sensors, the house load, protected loads and whether a battery has panels.

Part of HomePowerCoordinator (coordinator.py), kept in its own file so each file has one concern: the methods run on
the coordinator itself and use its state."""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import TYPE_CHECKING, Any

import asyncio
import time as _time

from homeassistant.util import dt as dt_util

from .core.meters import SOLAR_FLOOR_W, MeterReading, ext_solar
from .core.models import Actual
from .coord_base import _LOGGER, GLOW_DOMAIN, OTHER_SOLAR, _real

METER_HOLD_S = 60          # a smart meter's last reading is kept this long through failed reads

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .core.meter import MeterReader
    from .core.models import DeviceConfig

    from .adapters.base import DeviceAdapter
    from .core.settings import AppSettings
    from .manager import HomePowerManager


class InputsMixin:
    if TYPE_CHECKING:    # used here but defined on the class this is mixed into: declared for the type checker only
        _glow_at: Any
        _glow_cache: dict[str, str]
        _meter: MeterReader
        adapters: list[DeviceAdapter]
        meters: list[tuple[dict[str, Any], Any]]
        meter_readings: dict[str, MeterReading]
        grid_source_key: str
        _meter_good: dict[str, tuple[MeterReading, float]]
        solar_ext_source: str
        _log_failure: Any
        _notify: Any
        hass: HomeAssistant
        manager: HomePowerManager
        settings: AppSettings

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
                if e.platform != GLOW_DOMAIN or e.domain != "sensor" or e.disabled_by:
                    continue
                uid = str(e.unique_id or "")
                dev = dreg.async_get(e.device_id) if e.device_id else None
                elec = dev is not None and "electric" in str(dev.name_by_user or dev.name or "").lower()
                if uid.endswith("-power") and (e.device_class or e.original_device_class) in ("power", None):
                    if elec or "power" not in found:
                        found["power"] = e.entity_id
                elif uid.endswith("-rate") and elec:
                    found["rate"] = e.entity_id
                elif elec and (e.device_class or e.original_device_class) == "energy" and uid and "-" not in uid[-12:]:
                    found["usage"] = e.entity_id   # HandyHat original: only a daily kWh counter, no live power
        except Exception as err:  # noqa: BLE001 - registries unavailable: no auto-detection
            _LOGGER.debug("glow lookup failed: %s", err)
        self._glow_cache, self._glow_at = found, _time.monotonic()
        return found

    def set_meters(self, meters: list[tuple[dict[str, Any], Any]]) -> None:
        """The smart meters to read (manager.build_meters): readings of a removed meter are forgotten."""
        self.meters = meters
        keep = {m["meter_id"] for m, _src in meters}
        self.meter_readings = {k: v for k, v in self.meter_readings.items() if k in keep}
        alerts = getattr(self, "alerts", None)
        if alerts is not None:          # a removed meter's alert goes with it (and its notification is taken down)
            for key in alerts.keys():
                if key.startswith("meteroffline:") and key.split(":", 1)[1] not in keep:
                    for k in alerts.forget(key):
                        self.hass.async_create_task(self._notify(k, "", False))

    async def _read_meters(self) -> None:
        """Read every smart meter, side by side (with the batteries). A meter that fails is a reading that says so."""
        meters = list(self.meters)

        async def one(m: dict[str, Any], src: Any) -> MeterReading:
            try:
                r: MeterReading = await src.read()
                return r
            except Exception as err:  # noqa: BLE001 - one meter can never stop the cycle
                self._log_failure(f"meter {m['meter_id']}", "could not read the meter %s", m["name"])
                return MeterReading(online=False, error=str(err) or type(err).__name__)

        reads = await asyncio.gather(*(one(m, src) for m, src in meters))
        now = _time.monotonic()
        good = self._meter_good
        current = {m["meter_id"] for m, _s in self.meters}
        for (m, _src), r in zip(meters, reads):
            mid = m["meter_id"]
            if mid not in current:
                continue          # removed while it was being read
            if r.online:
                good[mid] = (r, now)
            elif mid in good and now - good[mid][1] <= METER_HOLD_S:
                # one missed read (a busy meter, a dropped connection) is not a meter gone: its last reading stands a little
                # while, so the grid reading does not jump to another source and back
                last, at = good[mid]
                r = MeterReading(online=True, channels=last.channels, grid_w=last.grid_w, solar_w=last.solar_w, missing=last.missing,
                                 info={**last.info, "age_s": (last.info.get("age_s") or 0.0) + now - at}, error=f"last reading kept: {r.error}")
            self.meter_readings[mid] = r
        for mid in set(good) - current:
            good.pop(mid, None)

    def _ext_solar(self, actuals: dict[str, Actual]) -> float | None:
        """Solar from another inverter (not a battery's own panels): what the smart meters measure, else what the Anker
        batteries say their paired meter measures. Kept out of the batteries' own solar: it never charges a battery directly."""
        bat = [a.pv_ext_w for a in actuals.values() if a.online and a.pv_ext_w is not None]
        if not any(v >= SOLAR_FLOOR_W for v in bat) and OTHER_SOLAR not in self.manager.pv_seen:
            bat = []          # every Anker battery reports 0 there when nothing is paired: that is no solar system, not "0 W of solar"
        w, self.solar_ext_source = ext_solar([(m, self.meter_readings.get(m["meter_id"])) for m, _src in self.meters], bat)
        return w

    def _solar_total(self, actuals: dict[str, Actual]) -> float | None:
        """All the house's solar now: the batteries' own panels and solar measured elsewhere (None = no reading of either)."""
        pv = [a.pv_w for a in actuals.values() if a.online and a.pv_w is not None]
        ext = getattr(self, "solar_ext_w", None)
        return None if not pv and ext is None else sum(pv) + (ext or 0.0)

    def _load_blocks(self) -> set[str]:
        blocks: set[str] = set()
        for r in self.settings.load_rules:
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
        reading. Sources: "sensor" = the sensor the user picked; "meter" = a smart meter added in HomePower (Batteries tab >
        Smart meters) with a channel on the grid connection; "battery" = a battery on the local network whose meter
        measures the whole house (many only measure themselves: see _measures_house); "glow" = Hildebrand Glow found
        automatically (smart-meter data, which can run late); "cloud" = a cloud-reported figure (EcoFlow)."""
        s = self.settings
        cfgs = {x.config.device_id: x.config for x in self.adapters}

        def from_battery(local: bool) -> float | None:
            for did, a in self._house_batteries(actuals, local):
                cfg = cfgs[did]
                if a.online and a.grid_w is not None:
                    self.grid_source = f"{cfg.name} ({'its own meter reading' if local else 'cloud reading'})"
                    self.grid_source_key = f"{'bat' if local else 'cloud'}.{did}"
                    self.grid_age_s = None if local else 30.0
                    return a.grid_w
            return None

        def from_sensor(ent: str) -> float | None:
            v = self._meter_w(ent)
            if v is None:
                return None
            self.grid_source, self.grid_age_s = ent or s.grid_export_entity, self._entity_age(ent or s.grid_export_entity)
            self.grid_source_key = "sensor"
            return -v if s.grid_invert else v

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
            g = self._glow()
            ent = g.get("power", "") or g.get("usage", "")
            v = from_sensor(ent) if ent and not (s.grid_entity or s.grid_export_entity) else None
            if v is not None:
                self.grid_source_key = "glow"
            return v

        sources: dict[str, Callable[[], float | None]] = {
            "sensor": lambda: from_sensor(s.grid_entity) if (s.grid_entity or s.grid_export_entity) else None,
            "meter": from_meter, "battery": lambda: from_battery(True), "glow": glow, "cloud": lambda: from_battery(False),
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
        return imp - (exp or 0.0)

    def _house_load(self, actuals: dict[str, Actual], grid: float | None, pv_w: float) -> float | None:
        """Whole-house consumption, the best figure there is:
        1. what a battery that measures the whole house reports (the one you said does first, as for the grid reading);
        2. else worked out from the grid reading and the batteries' and solar flows;
        3. else, with no grid reading at all, the largest load any battery reports (a plug-in battery's is only what it
           gives its own socket, and an X1 on another building's supply reports that building: never preferred to 1 or 2)."""
        for local in (True, False):
            for _did, a in self._house_batteries(actuals, local):
                if a.online and a.load_w is not None and a.load_w >= 0:
                    return a.load_w
        if grid is not None:
            bat = sum(a.power_w or 0.0 for a in actuals.values() if a.online)   # + charging
            return max(0.0, grid - bat + pv_w)
        reported = [a.load_w for a in actuals.values() if a.online and a.load_w is not None and a.load_w >= 0]
        return max(reported) if reported else None

    def _has_solar(self, cfg: DeviceConfig) -> bool | None:
        """Are panels attached to this battery? What the user said, else whether it has ever reported solar power."""
        said: object = cfg.extra.get("solar", "auto")
        if said != "auto":
            return said == "yes"
        return True if cfg.device_id in self.manager.pv_seen else None
