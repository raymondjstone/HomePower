"""Prices and tariffs: the rate table, the cheap window learnt from history, export prices, paid export and battery wear.

Part of HomePowerCoordinator (coordinator.py), kept in its own file so each file has one concern: the methods
run on the coordinator itself and use its state."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

import time as _time
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone

from homeassistant.util import dt as dt_util

from .core.clock import later
from .core.engine import own_charge_limit
from .core.rates import (SLOT, RateTable, Slot, cut_at, dump_inferred, dump_slots, infer_offpeak, load_inferred, load_slots, parse_rates,
                         per_kwh_scale, scaled, small_unit, to_main_units, unit_kind)
from .core.report import window_drift
from .core.insights import RECENT_WEEKS
from .core.sanity import cycling_margin
from .core.tariff_bands import kept
from .core.zero_import import OWN_ZERO_DRIVERS
from .coord_base import _LOGGER, TARIFF_REFRESH_S, TARIFF_HISTORY_DAYS, _real, answer

BANDS_EVERY_S = 3600          # the tariff's levels from the price history (#280) are worked out again this often
PRICES_EVERY_S = 3600          # a price list asked for by an action (#811): again after this long
PRICES_RETRY_S = 300           # and after this long when there was none
FREE_HOUSE_W = 400             # what the house is taken to use where that is not learnt yet, or beside charging at an import limit (#1442)
EVENT_LOST_S = 600             # a running grid event whose entity drops out still runs for this long (#803)
WHOLE_DAY_S = 20 * 3600        # prices covering this long tell their unit by themselves
LARGE_UNITS = ("£", "gbp", "€", "eur", "$", "usd", "chf", "fr", "fr.", "a$", "aud", "nz$", "nzd", "c$", "cad")   # a kWh never costs 5 of these
PARSED_FOR_S = 60              # a price sensor's list is read again after this long though it says it has not changed

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .core.dayplan import DayPlan
    from .core.goals import Goal

    from .adapters.base import DeviceAdapter
    from .core.alerts import AlertTracker
    from .core.insights import Health
    from .core.insights import LoadProfile
    from .core.insights import UsageHistory
    from .core.settings import AppSettings


def _small_unit(coord: Any) -> bool:
    """Is the currency one in which 5 or more a kWh is an ordinary price?"""
    return small_unit(getattr(coord.settings, "currency", ""))


def _lost(st: Any) -> bool:
    return st is None or st.state in ("unavailable", "unknown")


def own_kind(coord: Any, ent: str) -> str | None:
    """The unit a price sensor itself says its figures are in ("pence" / "main"), None when it does not. While it gives nothing
    and its last prices are used, the unit those were in (#800)."""
    st = coord.hass.states.get(ent) if ent else None
    if _lost(st) and ent in (seen := getattr(coord, "_prices_seen", {})):
        return cast("str | None", seen[ent][1])
    return unit_kind(st.attributes.get("unit_of_measurement")) if st is not None else None


def sensor_kind(coord: Any, slots: list[Slot]) -> str | None:
    """The unit the price sensors' own figures are in, where they tell; None when they do not."""
    if kind := own_kind(coord, coord._rates_entity()):          # the sensor's own unit, where it says
        return kind
    if _small_unit(coord):
        return "main"
    top = max((abs(x.price) for x in slots), default=0.0)
    if top < 1 and _whole_day(slots):
        return "main"               # a day of prices all under 1, whatever is typed beside them: no tariff is in pence (#1224)
    if kind := own_kind(coord, coord.settings.export_rates_entity):
        # the import sensor says none: the export sensor's, unless a whole table of import prices is under 1, which no
        # tariff is in pence (#709)
        return "main" if len(slots) >= 12 and top < 1 else kind
    return "pence" if top >= 5 else None


def _typed(s: Any) -> list[float]:
    """The prices typed in Settings, all in one unit (the hint there says so); nothing and 0 left out."""
    keys = ("price_peak", "price_offpeak", "price_dear", "export_price", "export_price_dear", "export_price_cheap")
    return [abs(v) for k in keys if (v := getattr(s, k, None))]


def typed_scale(coord: Any, slots: list[Slot]) -> float:
    """What turns the prices typed in Settings into the price sensor's unit: 28 typed beside a sensor in GBP/kWh is pence, 0.28
    beside one in p/kWh is pounds (#1224). Taken as it is, 28 was 28 pounds: every half-hour looked cheap, exporting priceless."""
    if typed := _typed(coord.settings):
        return _scale(coord, slots, max(typed))
    # the wear alone: a few pence in any home, so 2 is no £2 a kWh (nothing would ever be worth selling), and 0.02 no fiftieth of a penny
    wear = getattr(coord.settings, "wear_cost", None) or 0.0
    return _scale(coord, slots, 5.0 if wear >= 1 else 0.5 if 0 < wear < 0.1 else 0.0)


def _whole_day(slots: list[Slot]) -> bool:
    return sum((x.end - x.start).total_seconds() for x in slots) >= WHOLE_DAY_S


def _export_scale(coord: Any, slots: list[Slot]) -> float:
    """As typed_scale, for the prices of an export sensor that names no unit."""
    exp = getattr(coord, "_exp_table", None)
    if exp is None or own_kind(coord, coord.settings.export_rates_entity):
        return 1.0
    top = max(abs(x.price) for x in exp.slots)
    return _scale(coord, slots, top) if top >= 5 or _whole_day(exp.slots) else 1.0       # (one low price alone can be either)


def _scale(coord: Any, slots: list[Slot], top: float) -> float:
    """What turns prices of which `top` is the dearest into the price sensors' unit, where they plainly are in the other."""
    kind = sensor_kind(coord, slots) if top else None
    if kind == "pence" and top < 1:
        return 100.0
    if kind == "main" and top >= 5 and not _small_unit(coord):
        ent = next((e for e in (coord._rates_entity(), coord.settings.export_rates_entity) if own_kind(coord, e)), None)
        st = coord.hass.states.get(ent) if ent else None
        unit = str(st.attributes.get("unit_of_measurement") or "") if st is not None else ""
        cur = unit.rsplit("/", 1)[0] if "/" in unit else str(getattr(coord.settings, "currency", "") or "")
        return 0.01 if ent is None or cur.strip().lower() in LARGE_UNITS else 1.0          # (28 forints a kWh is a price)
    return 1.0


def _units(coord: Any, rates: RateTable) -> tuple[str, float, float]:
    """(unit_of, typed_scale, _export_scale) for a table. Asked for some 25 times a cycle about the same one: worked out once for it."""
    about = (rates, coord.settings, getattr(coord, "_exp_table", None), *(coord.hass.states.get(e) if e else None
             for e in (coord._rates_entity(), coord.settings.export_rates_entity)))
    last = coord.__dict__.get("_unit_was")
    if last is None or any(a is not b for a, b in zip(last[0], about)):
        last = coord.__dict__["_unit_was"] = (about, (unit_of(coord, rates), typed_scale(coord, rates.slots), _export_scale(coord, rates.slots)))
    return cast("tuple[str, float, float]", last[1])


def unit_of(coord: Any, rates: RateTable | None) -> str:
    """HomePowerCoordinator._unit with "auto", worked out."""
    if kind := sensor_kind(coord, rates.slots if rates is not None else []):
        return kind
    vals = [x.price for x in rates.slots] if rates is not None else []
    if rates is not None:
        vals += [v for v in (rates.peak, rates.offpeak, rates.dear) if v is not None]
    vals += [v for v in (coord.settings.export_price, getattr(coord.settings, "export_price_dear", None),
                         getattr(coord.settings, "export_price_cheap", None)) if v]
    exp = getattr(coord, "_exp_table", None)
    if exp is not None:
        vals += [x.price for x in exp.slots]
    return "pence" if any(abs(v) >= 5 for v in vals) else "main"


class PricesMixin:
    if TYPE_CHECKING:    # used here but defined on the class this is mixed into: declared for the type checker only
        _floor_pct: Any
        _given: Any
        _one_way: Any
        _round_trip: Any
        away: Any
        _tariff_checked: Any
        manager: Any
        _tariff_key: tuple[str, Any] | None
        _tariff_busy: bool
        tariff_bands: dict[str, Any] | None
        _tariff: Any
        _bands_for: str
        _bands_at: float
        _bands_busy: bool
        _carbon_busy: bool
        _carbon_checked: float
        _fetch_json: Any
        _event_seen: dict[str, float]
        _dispatch_last: tuple[str, list[Any]]
        _exp_table: Any
        _prices_seen: dict[str, tuple[list[Slot], str | None]]   # each price sensor's last prices, and their unit (#800)
        _price_lists: dict[str, list[Slot]]                      # the lists of price sensors that have none themselves (#811)
        _price_ask: dict[str, float]
        _prices_busy: bool
        _forecast_by_day: Any
        _sun_ahead: Any
        _has_solar: Any
        _takes_other_solar: Any
        solar_room: dict[str, Any]
        _glow: Any
        _log: Any
        _measures_house: Any
        _notify: Any
        _snap: Any
        adapters: list[DeviceAdapter]
        alerts: AlertTracker
        day_plan: Any
        ledger: Any
        hass: HomeAssistant
        health: Health
        profile: LoadProfile
        free_next: tuple[datetime, datetime] | None
        free_now: bool
        _full_goal: Any
        settings: AppSettings
        usage: UsageHistory

    def _rates_entity(self) -> str:
        return self.settings.rates_entity or self._glow().get("rate", "")

    def history_window(self) -> tuple[Any, ...] | None:
        """The cheap period found in the price history, as (start, end) to plan with; None until one has been found.
        The window is read from when the sensor's value changed, and such sensors (smart-meter/DCC data in particular) lag
        the real switch by up to an hour. A late *start* only wastes cheap time, but a late *end* would plan charging into
        peak-rate time, so the end is pulled back one half-hour."""
        inf = self._tariff
        if inf is None:
            return None
        end = (datetime.combine(dt_util.now().date(), inf.end) - SLOT).time()
        return inf.start, inf.end if end == inf.start else end    # a one-slot window: pulling back would leave it empty (= all day)

    def _rates(self) -> RateTable | None:
        """The rate table, with any Intelligent Octopus dispatches priced at the cheap rate (core/dispatch.py)."""
        from .core.dispatch import overlay

        table = self._base_rates()
        wins = self._dispatches()
        if table is None or not wins:
            return table
        cheap = table.offpeak
        if cheap is None:
            now = dt_util.utcnow()
            ahead = [x.price for x in table.slots if now - timedelta(hours=1) < x.end and x.start < now + timedelta(hours=24)]
            cheap = min(ahead) if len(ahead) >= 2 else None     # a plain price-now sensor is no table to take it from
        if cheap is None:
            return table                  # nothing says what the cheap rate is
        table.slots = overlay(table.slots, wins, cheap)
        return table

    def _dispatches(self) -> list[Any]:
        """The coming Intelligent Octopus dispatches from the chosen entity (Settings > Tariff), as (start, end) instants. While
        it gives no reading, those it last listed (#853)."""
        from .core.dispatch import dispatch_windows

        ent = getattr(self.settings, "dispatch_entity", "")
        st = self.hass.states.get(ent) if ent else None
        found = dispatch_windows(dict(st.attributes), dt_util.DEFAULT_TIME_ZONE) if st is not None else []
        if ent and not found and _lost(st):
            return list(self._dispatch_last[1]) if self._dispatch_last[0] == ent else []
        self._dispatch_last = (ent, found)
        return found

    def _dispatching(self) -> bool:
        """Is an Intelligent Octopus dispatch running now (the entity is on, or now is inside one it lists)? One that drops out
        while on still counts for EVENT_LOST_S: the batteries must not be let into the car meanwhile (#853)."""
        from .core.dispatch import running

        ent = getattr(self.settings, "dispatch_entity", "")
        st = self.hass.states.get(ent) if ent else None
        if not ent:
            return False
        mono = _time.monotonic()
        if st is not None and st.state == "on":
            self._event_seen[ent] = mono
        elif not _lost(st):
            self._event_seen.pop(ent, None)
        return mono - self._event_seen.get(ent, -1e18) < EVENT_LOST_S or running(self._dispatches(), dt_util.utcnow())

    def _dispatch_found(self) -> str:
        """The Octopus Energy integration's dispatching sensor, when there is one and none is chosen yet (shown in Settings)."""
        from .core.dispatch import find_entity

        if getattr(self.settings, "dispatch_entity", ""):
            return ""
        return find_entity(self.hass.states.async_entity_ids("binary_sensor"))

    def _carbon_slots(self) -> list[Slot]:
        """The grid's carbon intensity forecast (core/carbon.py): from the chosen entity, else National Grid ESO's API (when on)."""
        from .core.carbon import parse_carbon

        ent = getattr(self.settings, "carbon_entity", "")
        st = self.hass.states.get(ent) if ent else None
        if st is not None:
            slots = parse_carbon(dict(st.attributes), dt_util.DEFAULT_TIME_ZONE)
            if slots:
                return slots
            try:          # a plain sensor: its state is the intensity now
                g = _real(st.state)
                now = dt_util.utcnow()
                lo = now.replace(minute=(now.minute // 30) * 30, second=0, microsecond=0)
                return [Slot(lo, lo + SLOT, g)] if 0 <= g <= 2000 else []
            except (TypeError, ValueError):
                return []
        return list(getattr(self, "_carbon_online", []) or []) if getattr(self.settings, "carbon_online", False) else []

    def _carbon_lookup(self) -> Any:
        """A function giving the intensity at a moment, or None when there is no forecast."""
        from .core.carbon import carbon_at

        slots = self._carbon_slots()
        return carbon_at(slots) if slots else None

    async def _refresh_carbon(self) -> None:
        """Every 30 minutes, when switched on: National Grid ESO's 48-hour national carbon forecast (no key, nothing personal sent)."""
        from .core.carbon import api_url, parse_carbon

        if not getattr(self.settings, "carbon_online", False) or self._carbon_busy or _time.monotonic() - self._carbon_checked < 1800:
            return
        self._carbon_busy, self._carbon_checked = True, _time.monotonic()
        try:
            data = await self._fetch_json(api_url(dt_util.utcnow()))
            slots = parse_carbon(data if isinstance(data, dict) else {})
            if slots:
                self._carbon_online = slots
        except Exception as err:  # noqa: BLE001 - an extra: keep what we had
            _LOGGER.debug("carbon intensity forecast unavailable: %s", err)
        finally:
            self._carbon_busy = False

    def _carbon_view(self, now: datetime) -> dict[str, Any] | None:
        """For the panel: the intensity now and the greenest half-hour in the next 24 hours."""
        from .core.carbon import carbon_at, greenest_window

        slots = self._carbon_slots()
        if not slots:
            return None
        best = greenest_window(slots, now)
        return {"now": carbon_at(slots)(now), "greenest": {"start": best.start.isoformat(), "end": best.end.isoformat(), "g": best.price} if best else None}

    def _listed(self, ent: str, st: Any) -> list[Slot]:
        """The list asked for a sensor that has only the price now (#811), while it covers this moment."""
        got = [] if _lost(st) else self._price_lists.get(ent, [])
        now = dt_util.utcnow()
        return list(got) if any(x.start <= now < x.end for x in got) else []

    async def _refresh_price_lists(self) -> None:
        """Hourly: today's and tomorrow's prices of a chosen Nord Pool, Tibber, EnergyZero or easyEnergy sensor. Home Assistant's
        own integrations give those only through an action (core/price_actions.py)."""
        from homeassistant.helpers import entity_registry as er

        from .core import price_actions as pa

        if self._prices_busy:
            return
        chosen = {e for e in (self._rates_entity(), self.settings.export_rates_entity) if e}
        for old in set(self._price_lists) - chosen:
            del self._price_lists[old]
        self._prices_busy = True
        try:
            for ent in chosen:
                reg, st = er.async_get(self.hass).async_get(ent), self.hass.states.get(ent)
                if reg is None or reg.config_entry_id is None or st is None or _time.monotonic() < self._price_ask.get(ent, 0.0) \
                        or not pa.is_price_now(reg.platform, reg.unique_id, st.attributes.get("unit_of_measurement")) \
                        or not self.hass.services.async_services_for_domain(reg.platform):      # (not started yet)
                    continue
                self._price_ask[ent] = _time.monotonic() + PRICES_RETRY_S
                got = await self._ask_prices(reg, st)
                if got:
                    since = dt_util.start_of_local_day()
                    self._price_lists[ent] = pa.merge(self._price_lists.get(ent, []), got, since)
                    self._price_ask[ent] = _time.monotonic() + PRICES_EVERY_S
        except Exception:  # noqa: BLE001 - an extra: the sensor's own price now is used
            _LOGGER.debug("price list refresh failed", exc_info=True)
        finally:
            self._prices_busy = False

    async def _ask_prices(self, reg: Any, st: Any) -> list[Slot]:
        """A price sensor's prices for today and, from midday, tomorrow; for yesterday too while none covers this moment (a
        market's day starts an hour into the local one east of it)."""
        from .core import price_actions as pa

        entry = self.hass.config_entries.async_get_entry(reg.config_entry_id)
        options = dict(entry.options) if entry is not None else {}
        names = (st.attributes.get("app_nickname"), reg.name, entry.title if entry is not None else None)
        now = dt_util.now()

        async def day(add: int) -> list[Slot]:
            for service, data in pa.requests(reg.platform, reg.unique_id, reg.config_entry_id, options, now.date() + timedelta(days=add)):
                try:
                    reply = await answer(self.hass.services.async_call(reg.platform, service, data, blocking=True, return_response=True))
                    return pa.slots(reg.platform, reg.unique_id, names, reply, dt_util.DEFAULT_TIME_ZONE)
                except Exception as err:  # noqa: BLE001 - not published yet, its service down, or another version's fields
                    _LOGGER.debug("no price list from %s.%s: %s", reg.platform, service, err)
            return []

        got = await day(0)
        if got and not any(x.start <= now < x.end for x in got):
            got = pa.merge(await day(-1), got, dt_util.start_of_local_day())
        return got + await day(1) if got and now.hour >= 12 else got

    def _init_prices(self, d: dict[str, Any]) -> None:
        """The prices known before a restart: until a price sensor (or its list) is there again they are what is planned with,
        else a goal charges at any price for the first minutes (#815)."""
        p_raw = d.get("prices")
        p: dict[str, Any] = p_raw if isinstance(p_raw, dict) else {}
        lists, seen = (v if isinstance(v := p.get(k), dict) else {} for k in ("lists", "seen"))
        self._price_lists = {str(e): got for e, rows in lists.items() if (got := load_slots(rows))}
        self._prices_seen = {str(e): (load_slots(x.get("slots")), x.get("unit") if x.get("unit") in ("pence", "main") else None)
                             for e, x in seen.items() if isinstance(x, dict)}
        # and the tariff a sensor's history shows, for one that gives only the price now
        self.tariff_bands = kept(p.get("bands"))
        learned = p.get("learned")
        if isinstance(learned, dict) and isinstance(learned.get("entity"), str) and (found := load_inferred(learned.get("tariff"))):
            self._tariff, self._tariff_key, self._tariff_checked = found, (learned["entity"], True), -1e18

    def prices_dump(self) -> dict[str, Any]:
        """The chosen price sensors' prices still to come, and the tariff learned from their history."""
        chosen, now = {self._rates_entity(), self.settings.export_rates_entity}, dt_util.utcnow()
        key = self._tariff_key
        return {"lists": {e: dump_slots(x, now) for e, x in self._price_lists.items() if e in chosen},
                "seen": {e: {"slots": dump_slots(x, now), "unit": unit} for e, (x, unit) in self._prices_seen.items() if e in chosen},
                "bands": self.tariff_bands,
                "learned": {"entity": key[0], "tariff": dump_inferred(self._tariff)} if self._tariff is not None and key else None}

    def _parsed(self, ent: str, st: Any) -> list[Slot]:
        """The prices in a sensor's attributes. Read again only when it has a new state, or after a minute (a list its
        integration changes in place is no new state): every cycle and live view asks for the same half-hours."""
        kept: dict[str, tuple[Any, Any, float, list[Slot]]] = self.__dict__.setdefault("_parsed_was", {})
        last, tz, mono = kept.get(ent), dt_util.DEFAULT_TIME_ZONE, _time.monotonic()
        if last is None or last[0] is not st or last[1] is not tz or not 0 <= mono - last[2] < PARSED_FOR_S:
            last = kept[ent] = (st, tz, mono, parse_rates(dict(st.attributes), tz))
        return list(last[3])

    def _published(self, ent: str, st: Any, slots: list[Slot]) -> list[Slot]:
        """A price sensor's prices; while it gives none because it has dropped out (its supplier's service down, say), those it
        last gave for the time still ahead: a published price holds, and a cheap charge must not end with its sensor (#800)."""
        if slots:
            self._prices_seen[ent] = (list(slots), unit_kind(st.attributes.get("unit_of_measurement")))
            return slots
        if not _lost(st) or ent not in self._prices_seen:
            return slots
        now = dt_util.utcnow()
        return [x for x in self._prices_seen[ent][0] if x.end > now]

    def _base_rates(self) -> RateTable | None:
        s = self.settings
        slots = []
        ent = self._rates_entity()
        st = self.hass.states.get(ent) if ent else None
        if st is not None:
            slots = self._parsed(ent, st) or self._listed(ent, st)
            if not slots:  # a plain price sensor: its state is the price right now
                try:
                    now = dt_util.now()
                    lo = now.replace(minute=(now.minute // 30) * 30, second=0, microsecond=0).astimezone(timezone.utc)   # (as every slot: times of one zone compare by the clock, #924)
                    slots = [Slot(lo, lo + SLOT, _real(st.state))]
                except (TypeError, ValueError):
                    pass
            slots = scaled(slots, per_kwh_scale(st.attributes.get("unit_of_measurement")))     # (a price per MWh: per kWh)
        slots = self._published(ent, st, slots)
        k = typed_scale(self, slots) if s.rates_unit == "auto" else 1.0
        peak, off, dear = (None if v is None else round(v * k, 6) for v in (s.price_peak, s.price_offpeak, getattr(s, "price_dear", None)))
        a, b = s.offpeak_start, s.offpeak_end
        inf = self._tariff if s.offpeak_auto and ent else None
        if inf is not None:   # anything the user typed in wins; history only fills the blanks
            if (a is None or b is None) and not s.offpeak_extra:   # typed-in extra periods mean the user knows the hours
                a, b = cast("tuple[Any, Any]", self.history_window())     # there is one: inf is the history's window
            peak = inf.peak if peak is None else peak
            off = inf.offpeak if off is None else off
        dear_w = getattr(s, "dear_windows", None) or []      # the peak rate's hours (#421)
        if len(slots) <= 1:
            # a "price now" sensor (a Glow's or the DCC's unit rate) with prices or hours left blank: the tariff its recorded
            # history shows (the IHD tab's Tariff card) fills them, so there is something to plan with (#612). Typed wins.
            peak, off, a, b, dear, dear_w, extra = self._band_fill(ent, slots, peak, off, a, b, dear, dear_w)
            if s.anker_rate_prices:         # what is still blank: from the X1's rate plan in the Anker app (Settings, #636)
                peak, off, a, b, dear, dear_w, extra = self._fill(self.anker_tariff(), ent, slots, peak, off, a, b, dear, dear_w, extra)
        else:
            extra = s.offpeak_extra
        if not slots and peak is None and off is None and (dear is None or not dear_w):
            return None
        if (a is None or b is None) and extra:      # only the extra windows were entered: the first is the main one
            (a, b), rest = extra[0], extra[1:]
            return RateTable(slots, peak, off, a, b, rest, dear=dear, dear_windows=dear_w)
        return RateTable(slots, peak, off, a, b, extra, dear=dear, dear_windows=dear_w)

    def band_prices(self, rates: RateTable | None) -> dict[str, Any] | None:
        """For Settings: the tariff the price sensor's history shows (main units), while it fills blank prices (#612)."""
        from .core.tariff_bands import as_tariff

        found, ent = self.tariff_bands, self._rates_entity()
        if rates is None or len(rates.slots) > 1 or not found or not ent or found.get("entity") != ent:
            return None
        return as_tariff(found)

    def _band_fill(self, ent: str, slots: list[Slot], peak: Any, off: Any, a: Any, b: Any, dear: Any,
                   dear_w: list[Any]) -> tuple[Any, Any, Any, Any, Any, list[Any], list[Any]]:
        """Blank prices and hours filled from the tariff the price sensor's history shows (#612), in the sensor's own unit
        (the bands are in main units: pence again for a sensor in p/kWh). What was typed is kept."""
        from .core.tariff_bands import as_tariff

        s, found = self.settings, self.tariff_bands
        t = as_tariff(found) if found and ent and found.get("entity") == ent else None
        return self._fill(t, ent, slots, peak, off, a, b, dear, dear_w, list(s.offpeak_extra or []))

    def anker_tariff(self) -> dict[str, Any] | None:
        """The X1's rate plan in the Anker app as a tariff to plan with (main units; core.tariff_bands.as_tariff): today's prices
        and hours, from the first X1 whose plan has any (#636). None without an Anker login or such a plan."""
        from .core import anker_app
        from .core.tariff_bands import as_tariff, from_slots

        running = self.manager.anker
        today = dt_util.now().date()
        for site in running.sites if running is not None else []:
            got = anker_app.rate_slots(site.rate_plan, today)
            if got is not None:
                return as_tariff(from_slots(got))
        return None

    def _fill(self, t: dict[str, Any] | None, ent: str, slots: list[Slot], peak: Any, off: Any, a: Any, b: Any, dear: Any,
              dear_w: list[Any], extra: list[Any]) -> tuple[Any, Any, Any, Any, Any, list[Any], list[Any]]:
        """Blank prices and hours filled from the tariff t (main units: pence again for a price sensor in p/kWh)."""
        from datetime import time as _tm

        if t is None:
            return peak, off, a, b, dear, dear_w, extra
        s = self.settings
        kind = s.rates_unit if s.rates_unit != "auto" else own_kind(self, ent) or ("main" if _small_unit(self) else None)
        k = 100.0 if kind == "pence" or (kind is None and slots and abs(slots[0].price) >= 5) else 1.0

        def times(ws: list[tuple[str, str]]) -> list[tuple[Any, Any]]:
            return [(_tm.fromisoformat(x), _tm.fromisoformat(y)) for x, y in ws]

        off = t["offpeak"] * k if off is None else off
        peak = t["peak"] * k if peak is None else peak
        if dear is None and t["dear"] is not None:
            dear, dear_w = t["dear"] * k, dear_w or times(t["dear_windows"])
        if (a is None or b is None) and not extra and t["cheap_windows"]:
            (a, b), *extra = times(t["cheap_windows"])
        return peak, off, a, b, dear, dear_w, extra

    async def _refresh_tariff(self) -> None:
        """Learn the cheap (night) window from the rates sensor's recorded price history (every few hours)."""
        s, ent = self.settings, self._rates_entity()
        key = (ent, s.offpeak_auto)
        if not (ent and s.offpeak_auto):
            self._tariff, self._tariff_key = None, key
            return
        if self.hass.states.get(ent) is None:       # not there (yet): its unit is not known, so nor what its history means (#815)
            if key != self._tariff_key:
                self._tariff = None
            return
        if (key == self._tariff_key and _time.monotonic() - self._tariff_checked < TARIFF_REFRESH_S) or self._tariff_busy:
            return
        self._tariff_busy, self._tariff_key, self._tariff_checked = True, key, _time.monotonic()
        try:
            from homeassistant.components.recorder import get_instance, history
            end = dt_util.utcnow()

            def load() -> list[Any]:
                return history.get_significant_states(self.hass, end - timedelta(days=TARIFF_HISTORY_DAYS), end, [ent],
                                                      include_start_time_state=True, significant_changes_only=False,
                                                      no_attributes=True).get(ent, [])

            samples = []
            now_st = self.hass.states.get(ent)
            k = per_kwh_scale(now_st.attributes.get("unit_of_measurement") if now_st is not None else None)
            for st in await get_instance(self.hass).async_add_executor_job(load):
                try:
                    samples.append((st.last_changed, _real(st.state) * k))
                except (TypeError, ValueError):
                    continue
            found = infer_offpeak(samples, end, dt_util.DEFAULT_TIME_ZONE)
            if found != self._tariff:
                self._log("tariff", (f"cheap window from price history: {found.start:%H:%M}-{found.end:%H:%M} "
                                     f"({found.offpeak:g} vs {found.peak:g})") if found else "no repeating cheap window in the price history")
            self._tariff = found
        except Exception as err:  # noqa: BLE001 - recorder missing/unavailable: keep what we had
            _LOGGER.debug("tariff history unavailable: %s", err)
        finally:
            self._tariff_busy = False

    async def _refresh_bands(self) -> None:
        """Hourly: the tariff the price sensor's recent history shows, each rate level with its times (#280)."""
        ent = self._rates_entity()
        if not ent:
            self.tariff_bands = None
            return
        if self.hass.states.get(ent) is None:       # (as in _refresh_tariff; bands of another sensor are not used: band_prices)
            return
        if self._bands_busy or (ent == self._bands_for and _time.monotonic() - self._bands_at < BANDS_EVERY_S):
            return
        self._bands_busy, self._bands_for, self._bands_at = True, ent, _time.monotonic()
        try:
            from homeassistant.components.recorder import get_instance, history

            from .core.tariff_bands import DAYS, bands
            end = dt_util.utcnow()

            def load() -> list[Any]:
                return history.get_significant_states(self.hass, end - timedelta(days=DAYS + 1), end, [ent],
                                                      include_start_time_state=True, significant_changes_only=False,
                                                      no_attributes=True).get(ent, [])

            st = self.hass.states.get(ent)
            unit = st.attributes.get("unit_of_measurement") if st is not None else None
            k, kind = per_kwh_scale(unit), unit_kind(unit) or self._unit(self._rates())
            samples: list[tuple[datetime, float | None]] = []
            for x in await get_instance(self.hass).async_add_executor_job(load):
                try:
                    samples.append((x.last_changed, to_main_units(_real(x.state) * k, kind)))
                except (TypeError, ValueError):
                    samples.append((x.last_changed, None))        # unknown, unavailable: the price before it still holds
            found = bands(samples, end, dt_util.DEFAULT_TIME_ZONE)
            self.tariff_bands = None if found is None else {**found, "entity": ent}
        except Exception:  # noqa: BLE001 - recorder missing/unavailable: keep what was shown
            _LOGGER.debug("tariff bands unavailable", exc_info=True)
        finally:
            self._bands_busy = False

    def _export_better(self, rates: RateTable | None, now: datetime) -> bool:
        """Is spare solar worth more exported than stored? True when the export price beats buying the same energy back at
        the cheapest upcoming import price (allowing ~10% for what is lost going through the battery), less the wear that
        storing it would put on the battery."""
        exp = self._export_price_now(rates, now)
        if not exp or rates is None:
            return False
        cheapest = self._cheapest_price(rates, now)
        if cheapest is None:
            return False
        return exp + self._wear(rates) > to_main_units(cheapest, self._unit(rates)) / 0.9

    def _forecast_saves(self, rates: RateTable | None, now: datetime) -> bool | None:
        """Is it cheaper for a goal to buy less when sun is coming? The room is filled either from the grid at the cheap price or
        with sun that would have been sold: only where selling pays less than the cheap rate (or nothing). False: filling up at
        the cheap rate and selling the sun pays more (7p nights, 15p export). None: it depends on the day (#928)."""
        local = now.astimezone(dt_util.DEFAULT_TIME_ZONE)
        noon = local.replace(hour=12, minute=0, second=0, microsecond=0) + timedelta(days=int(local.hour >= 12))
        sells = self._export_price_now(rates, noon)
        if not sells:
            return True

        def many(t: RateTable | None) -> bool:             # half-hourly prices, not two or three rates
            return t is not None and len({x.price for x in t.slots}) > 3
        if many(rates) and many(getattr(self, "_exp_table", None)):
            return True                                    # (measured on 100 days of Agile and Agile Outgoing, #917)
        ahead = sorted(x.price for x in rates.slots_between(now, now + timedelta(hours=24))) if rates is not None else []
        if not ahead:
            return None
        cheap = to_main_units(sum(ahead[:6]) / len(ahead[:6]), self._unit(rates))
        if sells < cheap:
            return True
        # (with an export limit the sun a full battery leaves over may not all go out)
        return None if many(rates) or sells <= cheap * 1.1 or self.settings.engine.export_limit_w else False

    def _export_table(self) -> RateTable | None:
        """Export prices from the sensor chosen in Settings (Agile Outgoing, Flux, Nord Pool...): price slots in its attributes,
        or a plain sensor whose state is the export price right now."""
        ent = self.settings.export_rates_entity
        st = self.hass.states.get(ent) if ent else None
        slots: list[Slot] = []
        if st is not None:
            slots = self._parsed(ent, st) or self._listed(ent, st)
            if not slots:
                try:
                    now = dt_util.now()
                    lo = now.replace(minute=(now.minute // 30) * 30, second=0, microsecond=0).astimezone(timezone.utc)   # (as every slot: times of one zone compare by the clock, #924)
                    slots = [Slot(lo, lo + SLOT, _real(st.state))]
                except (TypeError, ValueError):
                    pass
            slots = scaled(slots, per_kwh_scale(st.attributes.get("unit_of_measurement")))
        slots = self._published(ent, st, slots)
        return RateTable(slots) if slots else None

    def _export_price_now(self, rates: RateTable | None, now: datetime) -> float | None:
        """What exporting a kWh pays right now (main units): the export sensor's slot, else the fixed export price, or the one
        for the peak or the cheap hours when it is one of those and that price is set (Flux pays more at the peak, #421)."""
        t = getattr(self, "_exp_table", None)
        p = t.price_at(now) if t is not None else None
        if p is None:
            s, tt = self.settings, now.astimezone(dt_util.DEFAULT_TIME_ZONE).time()
            dear, cheap = getattr(s, "export_price_dear", None), getattr(s, "export_price_cheap", None)
            if dear is not None and rates is not None and rates.in_dear_window(tt):
                p = dear
            elif cheap is not None and rates is not None and rates.in_cheap_window(tt):
                p = cheap
            else:
                p = s.export_price
            return None if p is None else self._typed_main(p, rates)
        elif self.settings.rates_unit == "auto" and (kind := own_kind(self, self.settings.export_rates_entity)):
            return to_main_units(p, kind)             # the export sensor says its own unit, which may not be the import one's (#709)
        return self._typed_main(p, rates, 2)

    def _typed_main(self, p: float, rates: RateTable | None, which: int = 1) -> float:
        """A price typed in Settings (or, `which` 2, an export sensor's that names no unit), in main units."""
        k = cast(float, _units(self, rates)[which]) if rates is not None and self.settings.rates_unit == "auto" else 1.0
        return to_main_units(round(p * k, 6), self._unit(rates))

    def _zero_device(self) -> str | None:
        """The battery HomePower keeps the grid at 0 W with; none when the one chosen does that better by itself (#1199)."""
        zid = self.settings.engine.zero_import_device
        return None if any(a.config.device_id == zid and a.config.extra.get("driver") in OWN_ZERO_DRIVERS for a in self.adapters) else zid

    def _wear(self, rates: RateTable | None) -> float:
        """Battery wear per kWh cycled (main units); 0 when not set."""
        w = getattr(self.settings, "wear_cost", None)
        return self._typed_main(w, rates) if w else 0.0

    def _buyback_price(self, rates: RateTable | None, now: datetime) -> float | None:
        """The cheapest import price in the next 24 h (main units): what a kWh exported now costs to buy back."""
        p = self._cheapest_price(rates, now)
        return None if p is None else to_main_units(p, self._unit(rates))

    def _export_keep_pct(self, rates: RateTable | None, now: datetime) -> int:
        """How low paid export may take the batteries: the user's setting, raised to cover the house's usual use until the
        cheapest coming price (when buying it back is cheap again). Unknown use counts as nothing (the setting still holds)."""
        keep = int(getattr(self.settings, "export_keep_pct", 0) or 0)
        if rates is None:
            return keep
        ahead = rates.slots_between(now, now + timedelta(hours=24))
        if not ahead:
            return keep
        cheapest = min(ahead, key=lambda s: s.price)
        hours = max(0.0, (cheapest.start - now).total_seconds() / 3600)      # both are real instants
        cap = sum(a.config.caps.capacity_wh for a in self.adapters)
        need = (self.profile.expected_wh(now, hours, guess=True) or 0.0) / self._given() if hours >= 0.5 else 0.0      # (what they lose on the way out too, #877)
        if not need or cap <= 0:
            return keep
        base = max((self._floor_pct(a) for a in self.adapters), default=0)       # (its own backup reserve too, #1153)
        return min(100, max(keep, base + int(-(-need * 100 // cap))))

    def _event_entities(self) -> list[str]:
        return [e.strip() for e in str(getattr(self.settings, "event_entity", "") or "").split(",") if e.strip()]

    def _event_windows(self) -> list[Any]:
        """Start and end of the events the chosen entities describe (a calendar, the Octopus saving-session entities...)."""
        return self._session_windows(self._event_entities())

    def _free_windows(self) -> list[Any]:
        """Start and end of the free electricity sessions (#1442)."""
        return self._session_windows(self.settings.free_entities)

    def _free_view(self) -> dict[str, Any] | None:
        """For the panel: whether a session runs, and when the next one starts and ends; None with no entity chosen."""
        if not self.settings.free_entities:
            return None
        nxt = self.free_next
        return {"on": self.free_now, "start": nxt[0].isoformat() if nxt else None, "end": nxt[1].isoformat() if nxt else None,
                "known": any(self.hass.states.get(e) is not None for e in self.settings.free_entities)}

    def _session_windows(self, entities: Iterable[str]) -> list[Any]:
        from .core.events import event_windows

        out = []
        for ent in entities:
            st = self.hass.states.get(ent)
            if st is not None:
                out += event_windows(dict(st.attributes), dt_util.DEFAULT_TIME_ZONE)
        return sorted(set(out))

    def _event_goal(self, now: datetime) -> Goal | None:
        """Settings > Grid events: a goal that charges the batteries up, in the cheapest half-hours, before the next event starts."""
        pct = int(getattr(self.settings, "event_charge_pct", 0) or 0)
        if not pct:
            return None
        from .core.events import charge_goal, next_event_start

        return charge_goal(next_event_start(self._event_windows(), now), pct, now)

    def _day_plan(self, rates: RateTable | None, now: datetime, actuals: dict[str, Any], floor_pct: int = 0) -> DayPlan | None:
        """Where the stored energy is worth most until refilling is cheapest (core/dayplan.py). Only when paid export or 'keep
        stored energy for dearer hours' is on, and prices are known. `floor_pct`: the reserve no battery is discharged below
        now (a dull day, frost, backup mode): not energy to plan with (#710)."""
        from .core.dayplan import plan_day
        from .core.models import Mode
        from .core.sunplan import plan_hold

        s = self.settings
        if rates is None or not (s.engine.export_discharge or s.engine.hold_for_dearer):
            return None
        unit = self._unit(rates)
        horizon = self._plan_horizon(now)
        imp = [Slot(x.start, x.end, to_main_units(x.price, unit)) for x in rates.slots_between(now, now + timedelta(hours=horizon))]
        if s.engine.export_discharge and self._exp_table is not None:
            imp = cut_at(imp, self._exp_table.slots)
        keep = int(getattr(s, "export_keep_pct", 0) or 0) if s.engine.export_discharge else 0   # the export setting's floor, only for export
        budget = full = export_w = house_w = 0.0
        planned = {}
        for a in self.adapters:
            act, c = actuals.get(a.config.device_id), a.config.caps
            if not (act and act.online and not act.protected and act.soc is not None and a.config.extra.get("control_enabled", True)):
                continue
            budget += max(0.0, act.soc - max(self._floor_pct(a), keep, floor_pct)) / 100 * c.capacity_wh * self._one_way(a.config.device_id)      # (as it comes out, #877)
            full += max(0.0, (own_charge_limit(act) or 100) - max(self._floor_pct(a), keep, floor_pct)) / 100 * c.capacity_wh * self._one_way(a.config.device_id)
            planned[a.config.device_id] = c
            house_w += c.max_discharge_w or 0
            if c.power_control and Mode.DISCHARGE in c.supported_modes and a.config.device_id != self._zero_device():
                export_w += c.max_discharge_w
        export_at = (lambda t: self._export_price_now(rates, t)) if s.engine.export_discharge else None
        plan = plan_day(now, imp, export_at, lambda t, h: self.profile.expected_wh(t, h, guess=True), budget, export_w, self._wear(rates),
                        horizon_h=horizon, discharge_max_w=house_w or None, export_limit_w=self._plan_export_limit(actuals),
                        round_trip=self._round_trip(), refill=not s.engine.export_discharge or self._refills(now))
        sun = self._sun_ahead(now) if plan is not None and s.engine.hold_for_dearer and s.hold_with_sun else None
        if plan is None or sun is None:
            return plan
        # kept for dearer hours only where the sun does not bring it back first (core/sunplan.py, #1188)
        takers = {a.config.device_id for a in self.adapters if self._has_solar(a.config)} | self._takes_other_solar(actuals)
        with_sun = plan_hold(now, imp, lambda t, h: self.profile.expected_wh(t, h, guess=True), sun, budget, full,
                             sum(c.max_charge_w or 0 for did, c in planned.items() if did in takers), self._wear(rates), horizon_h=horizon,
                             discharge_max_w=house_w or None, round_trip=self._round_trip(), refill=self._sun_refill(now))
        if with_sun is None or not s.engine.export_discharge:
            return with_sun or plan
        plan.hold_now, plan.hold_on = plan.hold_now and with_sun.hold_now, plan.hold_on and with_sun.hold_on     # (selling stays as planned)
        return plan

    def _sun_refill(self, now: datetime) -> str:
        """What the grid does for the batteries beside the sun to come (core/sunplan.py): fills them all the same, only adds what
        the forecast leaves (a goal that uses it, or one that leaves room for it), or nothing."""
        from .core.sunplan import GRID, NONE, REST

        if not self._refills(now):
            return REST if self._grid_goals(now) else NONE
        room = any(b["ceiling"] < 100 for b in self.solar_room.get("batteries", {}).values())
        return REST if room and not self._grid_refills(now)[1] else GRID

    def _refills(self, now: datetime) -> bool:
        """Does something charge the batteries from the grid: a goal due soon, a charge schedule, or (told elsewhere) what they
        did this last week? If not, energy sold is not bought back at the cheapest price (#914). Nor by a goal that charges less for
        the sun to come: it leaves what was sold to the sun, and where that does not come the house pays (#919)."""
        due, charging = self._grid_refills(now)
        if charging or not due:
            return charging or self.ledger.refilled(now.strftime("%Y-%m-%d"))
        return any(not g.use_forecast for g in self._grid_goals(now)) or not self._forecast_by_day(now)

    def _x1_export_limit(self, actuals: dict[str, Any]) -> float | None:
        """The tightest export limit an Anker X1 that measures the whole house reports in itself (an installer's grid-code
        limit; None: none known). It limits the whole house's export, whatever HomePower tells the batteries (#687)."""
        lims = [a.export_limit_w for d in self.adapters if d.config.extra.get("house_meter") and self._measures_house(d.config)
                and (a := actuals.get(d.config.device_id)) is not None and a.online and a.export_limit_w is not None]
        return min(lims) if lims else None

    def _plan_export_limit(self, actuals: dict[str, Any]) -> float | None:
        """The export limit the day plan keeps paid export within: HomePower's own (Settings > Limits) and, with "plan within
        the X1's own export limit" on, the X1's, whichever is lower (#686, #687); 0 = nothing may go out (the X1's, #693)."""
        s = self.settings
        lims = [float(x) for x in (s.engine.export_limit_w, self._x1_export_limit(actuals) if s.x1_export_limit_plan else None) if x is not None]
        return min(lims) if lims else None

    def _plan_horizon(self, now: datetime) -> float:
        """How far the day plan may look (core/dayplan.plan_horizon_h): past 24 hours only up to the first time a goal refills
        the batteries from the grid, and not at all while a charge schedule may."""
        from .core.dayplan import plan_horizon_h

        return plan_horizon_h(now, *self._grid_refills(now))

    def _grid_goals(self, now: datetime) -> list[Goal]:
        """The goals that charge from the grid, the charge before a grid event included."""
        goals = list(getattr(self, "goals", []) or []) + [g for g in (self._event_goal(now), self._full_goal(now)) if g is not None]
        return [g for g in goals if g.enabled and g.source != "solar" and self._can_refill(g.device_ids)]

    def _can_refill(self, ids: frozenset[str]) -> bool:
        """Is one of these batteries (none named: all) one HomePower can tell to charge? A goal or schedule for monitor-only ones
        buys nothing back (#1240); what their own apps charge is seen in the ledger."""
        from .core.models import Mode

        return any((not ids or a.config.device_id in ids) and a.config.extra.get("control_enabled", True)
                   and Mode.CHARGE in a.config.caps.supported_modes for a in self.adapters)

    def _grid_refills(self, now: datetime) -> tuple[list[datetime], bool]:
        """When goals next charge the batteries from the grid (within the longest look-ahead), and whether a schedule does."""
        from .core.dayplan import MAX_HORIZON_H
        from .core.goals import next_deadline
        from .core.models import Mode

        refills = [d for g in self._grid_goals(now) if (d := next_deadline(g, now, int(MAX_HORIZON_H))) is not None]
        charging = any(e.desired.mode is Mode.CHARGE and e.source != "solar" and e.present(self.away) and e.runs_soon(now)
                       and self._can_refill(e.device_ids)
                       for e in getattr(self, "schedules", []) or [])
        return refills, charging

    def _grid_event_on(self) -> bool:
        """Is a demand-flexibility event running (a saving session)? Any of the chosen entities on: a binary sensor, a calendar
        while one of its events runs, or an input_boolean. One that drops out during its event still counts for EVENT_LOST_S (#803)."""
        return self._session_on(self._event_entities())

    def _free_on(self) -> bool:
        """Is a free electricity session running? Told as a grid event is."""
        return bool(self.settings.free_entities) and self._session_on(self.settings.free_entities)

    def _session_on(self, entities: Iterable[str]) -> bool:
        from .core.events import all_day

        on, mono = False, _time.monotonic()
        for e in entities:
            st = self.hass.states.get(e)
            if st is not None and st.state == "on" and not all_day(dict(st.attributes)):
                self._event_seen[e] = mono
                on = True                # (a calendar is on all day for an all-day entry: that is a note, not a session)
            elif _lost(st) and mono - self._event_seen.get(e, -1e18) < EVENT_LOST_S:
                on = True
            else:
                self._event_seen.pop(e, None)
        if on:
            return True
        now = dt_util.now()          # an entity that lists the events (not on / off): one of them is running now
        return any(s <= now < e for s, e in self._session_windows(entities))

    def _free_ceilings(self, now: datetime, actuals: dict[str, Any], rates: RateTable | None, floor_pct: int) -> dict[str, int]:
        """How full each battery may be bought before the next free electricity session (core/freepower.py); none while one runs."""
        from .core import freepower

        nxt = freepower.coming(self._free_windows(), now)
        self.free_next = nxt
        if nxt is None or nxt[0] <= now:
            return {}
        # the charge ends with the cheap hours before the session; without any, it may end at any time from now
        t0 = rates.next_cheap_end(now) if rates is not None and rates.windows else None
        t0 = now if t0 is None or t0 >= nxt[0] else t0
        hours = (nxt[0].timestamp() - t0.timestamp()) / 3600
        use = self.profile.expected_wh(t0, hours)
        use = FREE_HOUSE_W * hours if use is None else use
        if (sun := self._sun_ahead(now)) is not None:
            use -= sun(t0, hours)
        limit = self.settings.engine.import_limit_w
        cells = {}
        for a in self.adapters:
            did, c, act = a.config.device_id, a.config.caps, actuals.get(a.config.device_id)
            if act is not None and act.online and a.config.extra.get("control_enabled", True) and c.max_charge_w > 0:
                cells[did] = freepower.Battery(c.capacity_wh, c.max_charge_w, max(self._floor_pct(a), floor_pct), own_charge_limit(act) or 100, self._one_way(did))
        return freepower.ceilings(cells, *nxt, use, None if not limit else limit - FREE_HOUSE_W)

    def _unit(self, rates: RateTable | None) -> str:
        """pence or main units for the prices in use. With "auto" the whole table decides (any price of 5 or more means pence),
        not each price on its own: otherwise a 3.5p slot or a 4.1p export rate would be read as 3.50 / 4.10 pounds."""
        if self.settings.rates_unit != "auto":
            return self.settings.rates_unit
        return unit_of(self, rates) if rates is None else _units(self, rates)[0]

    def _is_cheap(self, rates: RateTable | None, now: datetime, price: float | None) -> bool | None:
        """Is `now` a cheap-rate period? From the prices where they tell; else from the cheap hours typed in (a sensor that
        gives only the price now, as a smart meter's rate does, is no table to compare with); None when neither can say."""
        if rates is None or price is None:
            return None
        if rates.peak is not None and rates.offpeak is not None and rates.peak != rates.offpeak:
            return price <= to_main_units((rates.peak + rates.offpeak) / 2, self._unit(rates))
        # the 24 hours from the start of this price, each price by how long it lasts: the answer changes only when the price
        # does, not part-way through it as the hours looked at move on (#805)
        lo = next((s.start for s in rates.slots if s.start <= now < s.end), now).astimezone(now.tzinfo)
        ahead = rates.slots_between(lo, later(lo, timedelta(hours=24)))
        horizon = [s.price for s in ahead]
        if len(horizon) < 4 or max(horizon) == min(horizon):
            return rates.in_cheap_window(now.astimezone(dt_util.DEFAULT_TIME_ZONE).time()) if rates.windows else None
        mean = sum(s.price * (s.end - s.start).total_seconds() for s in ahead) / sum((s.end - s.start).total_seconds() for s in ahead)
        return to_main_units(mean, self._unit(rates)) > price * 1.1

    def _price_now(self, rates: RateTable | None, now: datetime) -> float | None:
        p = rates.price_at(now) if rates else None
        return None if p is None else to_main_units(p, self._unit(rates))

    def tariff_comparison(self, days: int = 30) -> dict[str, Any]:
        """The recorded half-hourly usage priced under each tariff typed in Settings (see core/tariffs.py)."""
        from .core.tariffs import compare, parse_tariffs
        return compare(self.usage.days, parse_tariffs(self.settings.compare_tariffs, True), days)

    def _price_later_max(self, rates: RateTable | None, now: datetime, hours: int = 6) -> float | None:
        """The dearest import price in the next few hours (main units), for 'keep it for later'."""
        if rates is None:
            return None
        ahead = [to_main_units(x.price, self._unit(rates)) for x in rates.slots_between(now, now + timedelta(hours=hours))]
        return max(ahead) if ahead else None

    async def _check_tariff_drift(self, wall: float) -> None:
        """Alert when the cheap hours in the price history no longer match the hours typed into Settings."""
        s, inf = self.settings, self._tariff
        msg = window_drift(s.offpeak_start, s.offpeak_end, inf.start, inf.end) if inf is not None and inf.days >= 5 else None
        ev = self.alerts.observe("tariffdrift", bool(msg), wall, 6 * 3600)
        if ev:
            await self._notify("tariffdrift", msg or "Your cheap-rate hours match the price history again.", ev == "raised")

    def _cheapest_price(self, rates: RateTable | None, now: datetime) -> float | None:
        """The cheapest import price in the next 24 hours (rates unit). Asked for three times a cycle: worked out once (#907)."""
        if rates is None:
            return None
        last = self.__dict__.get("_cheapest_was")
        if last is None or last[0] is not rates or last[1] != now:
            ahead = [x.price for x in rates.slots_between(now, now + timedelta(hours=24))]
            last = self.__dict__["_cheapest_was"] = (rates, now, min(ahead) if ahead else rates.offpeak)
        return cast("float | None", last[2])

    def _cheap_spans(self, now: datetime, hours: int) -> list[dict[str, str]]:
        """The cheap window's half-hours over the next `hours`, from the windows alone: with a "price now" sensor (a Glow's
        rate) and no typed prices only the half-hour now has a price, and the plan calendar's cheap periods came from the
        prices (#584). Stepped as real instants from a local half-hour, so a clock change keeps them on the local half-hours."""
        rates = self._rates()
        if rates is None or not rates.windows:
            return []
        lo = now.replace(minute=(now.minute // 30) * 30, second=0, microsecond=0)
        only = RateTable([], 1.0, 0.0, extra_windows=rates.windows, dear=None if rates.dear is None else 2.0, dear_windows=rates.dear_windows)
        return [{"start": x.start.isoformat(), "end": x.end.isoformat()}         # (cut where a window begins off the half-hour: #721)
                for x in only.slots_between(lo, later(lo, timedelta(hours=hours))) if x.price == 0.0]

    def cheap_ahead(self, now: datetime, hours: int) -> list[tuple[datetime, datetime]]:
        """The times over the next `hours` that will count as cheap (`_is_cheap`), for a plan that depends on it (#1264): with
        half-hourly prices those are not the cheap hours typed in. Where a price is not known yet, the typed hours tell."""
        rates = self._rates()
        if rates is None:
            return []
        lo = now.replace(minute=(now.minute // 30) * 30, second=0, microsecond=0).astimezone(timezone.utc)
        end = now.astimezone(timezone.utc) + timedelta(hours=hours)
        # (cut wherever a price or the typed hours change, on the half-hour or not)
        typed = {datetime.fromisoformat(x[k]).astimezone(timezone.utc) for x in self._cheap_spans(now, hours) for k in ("start", "end")}
        edges = sorted({lo + timedelta(minutes=30 * i) for i in range(2 * hours + 1)} | typed
                       | {s.start for s in rates.slots_between(lo.astimezone(now.tzinfo), end.astimezone(now.tzinfo))})
        edges = [x for x in edges if x < end]
        out: list[tuple[datetime, datetime]] = []
        for a, b in zip(edges, [*edges[1:], end]):
            t = a.astimezone(now.tzinfo)
            price = self._price_now(rates, t)
            if rates.in_cheap_window(t.time()) if price is None else self._is_cheap(rates, t, price):
                out.append((a, b))
        return out

    def _price_slots(self, now: datetime, hours: int) -> list[dict[str, Any]]:
        rates = self._rates()
        if rates is None:
            return []
        lo = now.replace(minute=(now.minute // 30) * 30, second=0, microsecond=0)
        found = rates.slots_between(lo, later(lo, timedelta(hours=hours)))
        mean = sum(x.price for x in found) / len(found) if found else 0.0   # per-slot tariffs: 'cheap' = well below average
        # the peak hours (#421): the ones typed in; else, with prices of three levels or more (Flux, Agile), the dearest of them,
        # those nearer the top price than the middle one (a two-rate tariff has none: its day rate is the standard one), and
        # only when the top is clearly dearer than the middle (a price-now sensor a penny over the typed standard rate is not)
        ps = sorted(x.price for x in found)
        med = ps[len(ps) // 2] if ps else 0.0
        top = (med + ps[-1]) / 2 if len(set(ps)) >= 3 and ps[-1] - med > 0.15 * abs(med) else None

        def dear(x: Slot) -> bool:
            if rates.dear_windows:
                return rates.in_dear_window(x.start.astimezone(now.tzinfo).time())
            return top is not None and x.price > top
        return [{"start": x.start.isoformat(), "end": x.end.isoformat(), "price": round(to_main_units(x.price, self._unit(rates)), 4),
                 "cheap": rates.in_cheap_window(x.start.astimezone(now.tzinfo).time()) if rates.windows else (x.price < mean - 0.1 * abs(mean)),
                 "dear": dear(x)}
                for x in found]

    def _export_view(self, rates: RateTable | None, now: datetime) -> dict[str, Any]:
        """Paid export, for the panel: what exporting pays now, what buying it back costs, and whether it is worth it."""
        from .core.engine import export_pays

        exp, buy, wear = self._export_price_now(rates, now), self._buyback_price(rates, now), self._wear(rates)
        return {"price_now": exp, "buyback": buy, "wear": wear or None, "pays": export_pays(exp, buy, wear, self._round_trip()),
                "on": self.settings.engine.export_discharge, "sensor": bool(self._exp_table),
                "keep_pct": (None if not self.settings.engine.export_discharge else int(self.settings.export_keep_pct or 0)
                             if getattr(self, "day_plan", None) else self._export_keep_pct(rates, now)),
                "planned": bool(getattr(self, "day_plan", None)),
                "x1_limit_w": self._x1_export_limit({k: v.actual for k, v in self._snap.devices.items()}),
                "export_now_w": self.day_plan.export_now_w if getattr(self, "day_plan", None) else None}

    def _day_ahead(self, rates: RateTable | None, now: datetime) -> list[float]:
        """The import prices of the next 24 h, for _cycling: the same for every battery, so worked out once (#766)."""
        if rates is None:
            return []
        unit = self._unit(rates)
        return [to_main_units(x.price, unit) for x in rates.slots_between(now, now + timedelta(hours=24))]

    def _cycling(self, did: str, rates: RateTable | None, now: datetime, ahead: list[float] | None = None) -> dict[str, Any] | None:
        """What storing a kWh in this battery is worth right now: the cheapest import in the next 24 h against the dearest
        price it could avoid, at this battery's own measured round-trip efficiency (or an 85 % estimate until it has one)."""
        if rates is None:
            return None
        if ahead is None:
            ahead = self._day_ahead(rates, now)
        if len(ahead) < 2:
            return None
        eff = self.health.overall(did, RECENT_WEEKS)        # its last few judged weeks: one week alone can be off
        measured = eff is not None
        out = cycling_margin(min(ahead), max(ahead), (eff / 100) if eff is not None else 0.85, self._wear(rates))
        out["measured"] = measured
        return out
