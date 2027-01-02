"""The decision engine: given the state of the world, what should every battery do, and why?

Pure and HA-free so every policy can be tested. The coordinator only gathers inputs and applies results.

Priority, highest first:
  manual override > backup reserve > grid event > schedule > paid to import > goal plan > zero-import battery >
  paid export
then, for batteries still without an instruction: peak shaving / export limiting, and finally
"hand back to the battery's own control" for ones we previously forced.
Safety clamps always apply: device limits, SOC limits (with hysteresis), load rules, overall caps.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Callable, cast

from .carbon import rank
from .dayplan import DEFAULT_LOAD_W, ROUND_TRIP, DayPlan
from .calibrate import GOAL_ID as FULL_GOAL_ID
from .events import GOAL_ID as EVENT_GOAL_ID
from .goals import Goal, next_deadline
from .insights import auto_target_soc
from .grid import BACKUP_MARGIN, DRIFT_W, PEAK_MARGIN, apply_load_rules, backup_desired, better_alone, export_guard, kept_split, peak_shave, split_power
from .limits import LEAST_W, apply_totals, charge_ceiling, needs_a_little, soc_guard
from .models import Actual, Capabilities, Desired, DeviceConfig, Mode
from .report import hold_for_dearer
from .weather import boost_points
from .planner import MIN_POWER_W, MIN_REMAINING_WH, Alloc, Need, adjust_target_for_forecast, plan_charge, power_now
from .rates import RateTable, Slot
from .reconcile import clamp
from .schedule import ScheduleEntry, resolve_entry
from .grid_lag import meter_net_w
from .zero_import import desired_for, setpoint
from .cold import cold_limit, heat_note
from .wear import rest_target

SOLAR_START_W = 100   # spare solar has to reach this before a battery is told to charge from it
SOC_MARGIN = 2  # batteries this close to their floor are not asked to discharge more


@dataclass
class DevIn:
    config: DeviceConfig
    actual: Actual
    release_pending: bool = False
    guard_held: bool = False
    controllable: bool = True   # False = monitor-only: shown, never used to satisfy a guard
    has_solar: bool | None = None   # panels attached to this battery? None = not known
    heats: bool = False         # heats itself when asked for full power in the cold (its option, and not found otherwise: #689)
    kept_pct: int = 0           # what its own backup reserve keeps back from everyday use (#790)
    out: bool = False           # takes no orders now: offline for a while, or protecting itself (#1051)
    commanded: Mode | None = None   # what HomePower last told it to do (None = nothing): not every battery reports its mode
    told_w: int | None = None       # its last order (W, + discharging), while its own reading is from before it (#1352)
    lately_let_go: bool = False     # in Result.let_go so lately that holding it again would use up its commands for the day
    flaps: bool = False             # its commands are counted, and our own hold, or one for the limits, came and went within minutes: it stays as it is a while (#1387)
    held_why: str = ""              # the reason of such a hold, while it is held
    due_w: int | None = None        # its last order (W, + discharging), while that is so new that it may not have carried it out yet (#1384)


@dataclass
class Settings:
    charge_cap_w: int | None = None
    discharge_cap_w: int | None = None
    import_limit_w: int | None = None
    export_limit_w: int | None = None
    zero_import_device: str | None = None
    peak_shaving: bool = False
    backup_pct: int = 50
    save_for_peak: bool = False   # during cheap hours, hold batteries instead of letting them discharge
    hold_for_dearer: bool = False   # hold stored energy when a clearly dearer price is coming within hours
    forecast_share: float = 0.5
    export_discharge: bool = False   # discharge to the grid while exporting pays more than buying the energy back later
    wear_cost: float = 0.0           # what a kWh through the battery costs in wear (main units): trading must beat it
    paid_import: bool = False        # below-zero prices: charge while paid to import, soak up solar while exporting costs money
    carbon_weight: float = 0.0       # goals: 0 = cheapest half-hours, 1 = lowest-carbon ones, a blend between
    away_rest_pct: int = 0           # while away: goals charge no higher than this (0 = off)
    auto_margin: float = 1.15        # a goal following usual use charges for this much more than that use (Settings, #258)
    temp_load: bool = False          # a goal's usual use follows tomorrow's forecast temperature (#288)
    spread_charge: bool = False      # goals spread grid charging evenly over half-hours of one price, at the lowest power (#286)


@dataclass
class World:
    now: datetime
    devices: list[DevIn]
    settings: Settings = field(default_factory=Settings)
    schedules: list[ScheduleEntry] = field(default_factory=list)
    goals: list[Goal] = field(default_factory=list)
    overrides: dict[str, Desired] = field(default_factory=dict)
    grid_w: float | None = None
    grid_fresh: bool = True      # False = the grid reading is too old to steer charging by
    condition_ok: Callable[[str], bool] | None = None
    backup_active: bool = False
    reserve_floor_pct: int = 0                     # never discharge below this (set ahead of a poor solar day)
    away: bool = False
    away_long: bool = True      # away for long enough to rest the batteries (the coordinator: a day, or HomePower's own Away switch, #608)
    load_blocks: set[str] = field(default_factory=set)
    rates: RateTable | None = None
    forecast_kwh: float | None = None              # solar forecast for the coming day (today until sunset, then tomorrow)
    forecast_by_day: dict[str, float] = field(default_factory=dict)   # {ISO date: kWh}, for goals: which day counts depends on the deadline
    sunsets: dict[str, datetime] = field(default_factory=dict)        # {ISO date: sunset}
    export_better: bool = False                    # selling surplus pays more than storing it and buying cheap later
    cheap_now: bool | None = None                  # is this a cheap-rate period? None = unknown / flat tariff
    usage_wh: Callable[[datetime, float], float | None] | None = None   # learned household use: (from, hours) -> Wh
    solar_ceiling: dict[str, int] = field(default_factory=dict)   # battery -> highest charge that leaves room for the coming solar
    free_ceiling: dict[str, int] = field(default_factory=dict)    # ... and for a free electricity session (core/freepower.py, #1442)
    free_now: bool = False                                        # one is running: charge as while importing pays
    efficiency: dict[str, float] = field(default_factory=dict)    # battery -> charging efficiency (measured, else the default is used)
    given: dict[str, float] = field(default_factory=dict)    # battery -> the part of its stored energy that comes out (measured, else all)
    round_trip: float = ROUND_TRIP                 # energy back out for each unit put in, all batteries together (measured, else usual)
    wear: dict[str, float] = field(default_factory=dict)          # battery -> share multiplier for shared discharge (core/wear.py)
    cold_extra_wh: float = 0.0                     # extra energy expected tomorrow because it is colder than lately
    cold_note: str = ""                             # the temperatures behind that, for the plan
    price_now: float | None = None                 # current import price (main units)
    price_scale: float = 1.0                       # `rates` prices x this = main units (0.01 for a tariff in pence)
    price_later_max: float | None = None           # the dearest import price in the next few hours
    export_price_now: float | None = None          # what exporting pays right now (main units)
    buyback_price: float | None = None             # the cheapest import price coming in the next 24 h (main units)
    export_keep_pct: int = 0                       # paid export never takes a battery below this (what the house needs until it is cheap again)
    grid_event: bool = False                       # a demand-flexibility event (e.g. a saving session) is running: discharge, buy nothing
    day_plan: DayPlan | None = None                # where stored energy is worth most until refilling is cheapest (core/dayplan.py)
    dispatching: bool = False                      # an Intelligent Octopus dispatch is running: the house is on the cheap rate (the car charges)
    carbon_at: Callable[[datetime], float | None] | None = None   # the grid's carbon intensity forecast (gCO2/kWh), when there is one
    fill: str | None = None                        # the battery whose turn it is to be charged to 100 %, overdue a full charge (#1250)
    refill: bool = False                           # ... and it was emptied for it: taken back up to its minimum straight away
    empty: str | None = None                       # the battery being emptied before its full charge (#1250)


@dataclass
class Result:
    wants: dict[str, Desired] = field(default_factory=dict)
    reasons: dict[str, str] = field(default_factory=dict)
    guard_held: dict[str, bool] = field(default_factory=dict)
    allocs: list[Alloc] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    heating: set[str] = field(default_factory=set)      # cold batteries asked for full power so that they heat themselves (#689)
    let_go: set[str] = field(default_factory=set)       # needed for the import limit, and take no order to discharge: left to themselves (#1383)


SELL_START_PTS = 5         # paid export starts only when this much can be bought back cheaply before a goal is due (it goes on with SOC_MARGIN)
KEEP_POWER = 1.5           # a goal lowers a battery's charging power only when it is more than this many times what is needed
KEEP_TOTAL = 0.995         # batteries sharing a limit keep their split of it only while they use it all (but for rounding)
KEEP_LESS = 1.25          # (selling may also go on at this much less than planned)
GOAL_TOLERANCE_PTS = 1.5   # an idle battery this close to a goal's target is left alone (see the goal planning below)
GOAL_WAIT_PTS = 3.5        # ... and this close while as good a price comes with WAIT_ROOM times the room it needs (#1165)
WAIT_ROOM = 4
LAST_PTS = 1.25            # a point of charge, with what is lost charging it
TOP_UP_PTS = 5              # while importing pays, a battery without Hold is filled again once it is this far below full
EXPORT_REASON = "paid export"
ASKED_REASONS = ("schedule '", "goal '", "backup reserve")
SUN_AGAIN = timedelta(hours=20)      # a goal due no sooner than this has a day's sun before it
OWN_SUN_ROOM = 0.9         # a battery's own panels giving more than this of its power may be cut back when it is held: left to charge it
EVENT_REASON = "grid event"
COVERED_W = 100             # the meter this near 0 beside a battery on its own control: that one covers the rest
NO_ROOM = " (held: the power limits in Settings leave no room for it)"
SALE_REASON = "held: another battery is selling, and it would charge from that"
A_LITTLE = " (it cannot hold: charging a little instead)"
OWN_HOLDS = ("held: ", "kept in reserve", "saving charge", "zero-import, held", "paid to import", "free electricity")      # held by HomePower's own choice, not as asked
EMPTY_REASON = "emptied before its full charge"
FILL_REASON = "to 100%: a full charge is due"
REFILL_REASON = "back up to its minimum after being emptied"
REFILL_PCT = 5             # a battery with no minimum set is taken back up to this after being emptied (#1250)
LOAD_REASON = "held: a protected load is running"
PAID_REASON = "paid to import"
FREE_REASON = "free electricity"
SOAK_REASON = "export price below zero"
DISPATCH_REASON = "Intelligent Octopus dispatch (the house is on the cheap rate)"


def export_pays(export_now: float | None, buyback: float | None, wear: float = 0.0, round_trip: float = ROUND_TRIP) -> bool:
    """Is a kWh sent out now worth more than the kWh bought back later at the cheapest coming price, allowing for the losses
    of putting it back into the battery and the wear of cycling it?"""
    if export_now is None or buyback is None:
        return False
    return export_now > max(0.0, buyback) / round_trip + max(0.0, wear)


def _soc(d: DevIn) -> float:
    """The charge of a battery the caller has already checked reports one (mypy cannot follow those filters)."""
    return cast(float, d.actual.soc)


def _can_discharge(d: DevIn, above: int) -> bool:
    caps, act = d.config.caps, d.actual
    # (one already told to goes on down to the level itself: started and stopped at the same point, it would do both in turn)
    return (d.controllable and act.online and act.soc is not None and Mode.DISCHARGE in caps.supported_modes
            and caps.max_discharge_w > 0 and caps.power_control and act.soc > above + (0 if d.commanded is Mode.DISCHARGE else SOC_MARGIN))


def _can_charge(d: DevIn) -> bool:
    caps, act = d.config.caps, d.actual
    return (act.online and act.soc is not None and act.soc < _full_at(d) and Mode.CHARGE in caps.supported_modes
            and caps.max_charge_w > 0)


def _floor(caps: Capabilities, w: World) -> int:
    floor = max(caps.min_soc, w.reserve_floor_pct)
    return max(floor, w.settings.backup_pct) if w.backup_active else floor


def _fills(w: World, d: DevIn) -> bool:
    """Is it this battery's turn to be charged to 100 % (#1250)? Not while away with the batteries kept at rest."""
    return d.config.device_id == w.fill and not (w.away and w.away_long and w.settings.away_rest_pct)


def _fill_level(d: DevIn, slots: list[Slot], w: World, deadline: datetime) -> int:
    """How far a full charge goes by the deadline: to the top, as far as the half-hours no dearer than the day's average allow. It can
    wait for another night; bought at the day rate, a point at a time, the battery only gave each one back to the house (#1256)."""
    top = _full_at(d)
    if not slots:
        return top
    # (the average of the whole day up to the deadline: of what is left of it after the cheap hours, the day rate is the average, #1262)
    day = w.rates.slots_between(min(w.now, deadline - timedelta(days=1)), deadline) if w.rates is not None else slots
    mean = sum(s.price * (s.end - s.start).total_seconds() for s in day) / sum((s.end - s.start).total_seconds() for s in day)
    wh = sum((s.end - max(s.start, w.now)).total_seconds() / 3600 for s in slots if s.price <= mean + 1e-9) * d.config.caps.max_charge_w
    gain = wh * w.efficiency.get(d.config.device_id, 0.92) / max(1, d.config.caps.capacity_wh) * 100
    return min(top, int(_soc(d) + gain))


def _paid(w: World) -> bool:
    """Is it worth importing all that fits in: a price below zero (Settings > Tariff), or a free electricity session (#1442)?"""
    return w.free_now or w.settings.paid_import and w.price_now is not None and w.price_now < 0


def _ceiling(w: World, did: str) -> tuple[int | None, str]:
    """How full this battery may be bought, and what the rest of it is kept for."""
    sun, free = w.solar_ceiling.get(did), w.free_ceiling.get(did)
    return (free, "the free electricity session") if free is not None and (sun is None or free < sun) else (sun, "solar")


def _empties(w: World, d: DevIn) -> bool:
    """Is it emptied into the house now, before its full charge (#1250)? Whatever its charge is kept for comes first: a power
    cut, a grid event (and the charge before one), a dull or frosty day, a busy load, being paid to import. Without a meter that
    can be steered by it goes on as usual (#1260)."""
    caps, act = d.config.caps, d.actual
    return (d.config.device_id == w.empty and w.empty not in w.overrides and act.online and act.soc is not None and not act.off_grid and w.grid_w is not None and w.grid_fresh
            and Mode.DISCHARGE in caps.supported_modes and caps.power_control and caps.max_discharge_w > 0
            and not (w.backup_active or w.grid_event or "discharge" in w.load_blocks or w.reserve_floor_pct > caps.min_soc)
            and not _paid(w)
            and not (w.away and w.away_long and w.settings.away_rest_pct)
            and not any(g.id == EVENT_GOAL_ID and g.covers(d.config.device_id) for g in w.goals))


def _emptying(w: World, d: DevIn) -> Desired:
    """The house's use and no more, down to 0 %: never out to the grid. Held in cheap hours (the house is run from the grid
    then) and with solar to spare."""
    if w.cheap_now or w.dispatching:
        return Desired(Mode.HOLD)
    # What another battery gives the house of its own accord is this one's to give instead: beside one that follows the meter
    # there is nothing left at the meter to see, and it would never empty (#1251). One told to discharge is left to it.
    others = sum(max(0.0, -meter_net_w(o.actual)) for o in w.devices if o is not d and o.actual.online
                 and (o.commanded is not Mode.DISCHARGE or o.config.device_id == w.settings.zero_import_device))
    want = _zero_import(replace(w, grid_w=None if w.grid_w is None else w.grid_w + others),
                        replace(d, config=replace(d.config, caps=replace(d.config.caps, min_soc=0))))
    return replace(want, reserve_soc=0) if want.mode is Mode.DISCHARGE else Desired(Mode.HOLD)


def _zero_import(w: World, dev: DevIn) -> Desired:
    act, caps = dev.actual, dev.config.caps
    if w.grid_w is None or not w.grid_fresh or not act.online:
        # fail safe: HOLD. A reading too old to steer by (a sensor stuck on its last value) would be chased for good: stuck on
        # exporting, the battery would charge from the grid; on importing, run itself down to its floor
        return desired_for(None, caps, act.soc)
    # another battery charging from its own panels never passes the house meter, so only the rest of its charging is "other charge"
    other_charge = sum(max(0.0, (o.actual.power_w or 0.0) - max(0.0, o.actual.pv_w or 0.0)) for o in w.devices if o is not dev and o.actual.online)
    cur = act.set_power_w or 0
    does = act.mode if act.mode is not None or dev.commanded is None or not act.could_be(dev.commanded) else dev.commanded
    signed_cur = cur if does is Mode.DISCHARGE else -cur if does is Mode.CHARGE else 0
    given = sum(max(0.0, -(o.actual.power_w or 0.0)) for o in w.devices if o is not dev and o.actual.online)
    if dev.commanded is Mode.CHARGE:
        # (the house takes that in place of the sun another one stores on its own control: it is not what this one charges with. Let go for
        # it, it took in that sun as well, was told to charge with less, and so on, #1427)
        given -= sum(_stored_sun(o) for o in w.devices if o is not dev and o.actual.online and o.commanded in (None, Mode.AUTO))
    sp = setpoint(
        w.grid_w, own_net_discharge_w=-(act.power_w or 0.0), other_charge_w=other_charge,
        max_discharge_w=caps.max_discharge_w, max_charge_w=caps.max_charge_w, current_set_w=signed_cur,
        other_discharge_w=given,
    )
    told = dev.told_w
    if told is None and abs(w.grid_w) < COVERED_W and any(o is not dev and o.actual.online and o.commanded in (None, Mode.AUTO) for o in w.devices):
        told = dev.due_w            # (one that is slow to obey shows what it was told before that, #1384)
    if sp is not None and told is not None:
        # worked out from before its last order: half way there, or two such answers take turns for good beside a battery that
        # follows the meter by itself (#1352)
        sp = round((sp + told) / 2)
    return desired_for(sp, caps, act.soc)


def own_charge_limit(act: Actual) -> int | None:
    """The charge limit the battery itself is set to (Solarbank, in the Anker app), where it reports one."""
    lim = act.limits[0] if act.limits else None
    return int(lim) if isinstance(lim, (int, float)) and not isinstance(lim, bool) and 0 < lim <= 100 else None


def _full_at(d: DevIn) -> int:
    """Where this battery is full: at its own charge limit, where it has one."""
    return own_charge_limit(d.actual) or 100


def _topped(d: DevIn) -> bool:
    """Is it as good as full (one that cannot be held: full but for what it soon gives the house)?"""
    margin = SOC_MARGIN if Mode.HOLD in d.config.caps.supported_modes else TOP_UP_PTS
    return d.actual.soc is not None and d.actual.soc >= _full_at(d) - margin


def _spent(d: DevIn) -> bool:
    """Is it down at its own discharge limit or reserve (let go a little higher than it is held)?"""
    soc, margin = d.actual.soc, SOC_MARGIN if d.guard_held or d.commanded is Mode.HOLD else 0.5
    return d.kept_pct > 0 and soc is not None and soc < d.kept_pct + margin


def _idle_spent(d: DevIn) -> bool:
    """Down at its own limit and giving nothing, whatever it is told (one that gives all the same is counted as giving, #1152)."""
    return _spent(d) and (d.actual.power_w or 0.0) > -50


def _stands(d: DevIn) -> bool:
    """Was it last told to stand still: held, or, without a Hold, charged with as little as that takes (#1403)?"""
    return d.commanded is Mode.HOLD or d.commanded is Mode.CHARGE and needs_a_little(d.config.caps) and 0 < _set_to(Mode.CHARGE, d) <= 1.5 * LEAST_W


def _by_itself(d: DevIn) -> float:
    """What it takes in by itself (+) or gives: not what it stores of its sun while held, nor the little it is told to take instead (#1408)."""
    return (0.0 if d.commanded is Mode.CHARGE else meter_net_w(d.actual)) if _stands(d) else d.actual.power_w or 0.0


def _own_in(d: DevIn) -> float:
    """What it puts away of its own panels' sun."""
    return max(0.0, d.actual.power_w or 0.0) - max(0.0, meter_net_w(d.actual))


def _stored_sun(d: DevIn) -> float:
    """What of that the house could have instead: not what its inverter is too full to pass on (#1410)."""
    own = _own_in(d)
    return min(own, max(0.0, d.config.caps.max_discharge_w - (d.actual.pv_w or 0.0) + own))


def _more_in(d: DevIn, x: Desired) -> float:
    """How much more (+) or less (-) than now it takes in with this order, as far as it was not told so before: one that does not do it
    is not counted on a second time."""
    now = d.actual.power_w or 0.0
    most = d.config.caps.max_charge_w if x.mode is Mode.CHARGE else d.config.caps.max_discharge_w
    then = float(x.power_w if x.power_w is not None else most) * (-1 if x.mode is Mode.DISCHARGE else 1) if x.mode is not Mode.HOLD else _own_in(d)
    # (what its inverter has no room for goes in whatever it is told)
    then = max(then, (d.actual.pv_w or 0.0) - d.config.caps.max_discharge_w)
    told = [now, *(-float(v) for v in (d.told_w, d.due_w) if v is not None)]
    if x.mode is not Mode.HOLD and d.commanded is x.mode:
        told.append(_set_to(x.mode, d) * (-1.0 if x.mode is Mode.DISCHARGE else 1.0))
    return max(0.0, then - max(told)) if then > now else min(0.0, then - min(told))


def _filled(d: DevIn) -> bool:
    """Does it give less than it was told, because its own panels' sun goes out through the same inverter and fills it (#1377)? Only
    where that shows: there are batteries that give all they are told beside their sun, and those would go over the export limit."""
    gives, sun, most = max(0.0, -(d.actual.power_w or 0.0)), max(0.0, d.actual.pv_w or 0.0), d.config.caps.max_discharge_w
    return sun > 0 and gives < 0.9 * _set_to(Mode.DISCHARGE, d) and gives + sun >= OWN_SUN_ROOM * most


def _can_give(d: DevIn, told_w: float | None) -> float:
    """What comes of telling it to discharge at this (None = its full power)."""
    most = float(d.config.caps.max_discharge_w)
    asked = most if told_w is None else float(told_w)
    return min(asked, max(most - (d.actual.pv_w or 0.0), -(d.actual.power_w or 0.0), 0.0)) if _filled(d) else asked


def _given(w: World, devs: list[DevIn]) -> float:
    """The part of these batteries' stored energy that comes out again, by their size (#877)."""
    cap = sum(d.config.caps.capacity_wh for d in devs)
    return sum(d.config.caps.capacity_wh * w.given.get(d.config.device_id, 1.0) for d in devs) / cap if cap > 0 else 1.0


def _auto_target(w: World, g: Goal, devs: list[DevIn], deadline: datetime, res: Result) -> int:
    """The goal's target follows the household's usual use after the deadline (up to the next cheap period),
    never above the target the user set. Falls back to that target until the usage has been learned."""
    hours = 16.0
    nxt = w.rates.minutes_to_cheap(deadline.time()) if w.rates is not None else None
    if nxt is not None:
        hours = max(4.0, min(24.0, (nxt[0] or 1440) / 60))
    use = w.usage_wh(deadline, hours) if w.usage_wh else None
    cap = sum(d.config.caps.capacity_wh for d in devs)
    floor = max((max(_floor(d.config.caps, w), d.kept_pct) for d in devs), default=0)
    auto = auto_target_soc(use, cap, floor, w.settings.auto_margin, given=_given(w, devs))
    if auto is None:
        res.notes.append(f"goal '{g.id}': still learning your usual use, so it aims for {g.target_soc}% for now")
        return g.target_soc
    target = min(g.target_soc, auto)
    res.notes.append(f"goal '{g.id}': auto target {target}% (about {cast(float, use) / 1000:.1f} kWh of usual use over the {hours:.0f} h after the deadline)")
    return target


def _goal_solar_kwh(w: World, deadline: datetime) -> float | None:
    """The solar that follows a goal's deadline: that day's when it is due before sunset, else the next day's (None
    when not known, so nothing is taken off). Without a sunset time, midday decides."""
    if not w.forecast_by_day:
        return w.forecast_kwh
    day = deadline.date()
    sunset = w.sunsets.get(day.isoformat())
    if deadline >= sunset if sunset else deadline.hour >= 12:
        day += timedelta(days=1)
    return w.forecast_by_day.get(day.isoformat())


def _free_wh(slot: Slot, d: DevIn, allocs: list[Alloc], now: datetime, deadline: datetime, top: int | None = None) -> float:
    """What this battery could still charge in a price slot before the deadline, beyond what is planned there (Wh). `top`: the limit
    all batteries share; what the others are to charge then is not free (#1350)."""
    lo, hi = max(slot.start, now), min(slot.end, deadline)
    planned = max((a.power_w for a in allocs if a.device_id == d.config.device_id and a.start <= lo < a.end), default=0)
    free = float(d.config.caps.max_charge_w - planned)
    if top is not None:
        by: dict[str, int] = {}
        for a in allocs:
            if a.start <= lo < a.end:
                by[a.device_id] = max(by.get(a.device_id, 0), a.power_w)
        free = min(free, top - sum(by.values()))
    return max(0.0, free) * (hi - lo).total_seconds() / 3600


def _later_wh(slots: list[Slot], d: DevIn, now: datetime) -> float:
    """What this battery can take in the half-hours to come that cost no more than the one under way (0: none is under way)."""
    if not slots or slots[0].start > now:
        return 0.0
    return sum(d.config.caps.max_charge_w * (x.end - x.start).total_seconds() / 3600 for x in slots[1:] if x.price <= slots[0].price)


def _can_wait(d: DevIn, watts: int, slots: list[Slot], allocs: list[Alloc], now: datetime) -> bool:
    """Whether charging `watts` slower than planned leaves no more than a point of charge for the next half-hour, which costs no
    more and has room for it."""
    if len(slots) < 2 or slots[0].start > now or slots[1].start > slots[0].end or slots[1].price > slots[0].price:
        return False
    left = watts * (slots[0].end - now).total_seconds() / 3600
    return left <= LAST_PTS / 100 * d.config.caps.capacity_wh and left <= _free_wh(slots[1], d, allocs, now, slots[1].end)


def _buy_back(free: list[tuple[float, float]], wh: float) -> float | None:
    """The price up to which this much can still be bought: (free Wh, price) of each slot, added up from the cheapest. A quarter
    of an hour alone rarely has room for it, and with such prices nothing was ever sold (#1160). None = there is no room for it."""
    for f, p in sorted(free, key=lambda x: x[1]):
        wh -= f
        if wh <= 0:
            return p
    return None


def _set_to(mode: Mode, d: DevIn) -> int:
    """The power a battery told to charge (or discharge) is set to (0 = not told to, or it does not say). One that does not
    report its mode does what it was told, as far as anyone knows (#1184)."""
    told = d.commanded is mode and d.actual.could_be(mode)
    return min(int(d.actual.set_power_w or 0), d.config.caps.max_charge_w if mode is Mode.CHARGE else d.config.caps.max_discharge_w) if told else 0


def _plan_goals(w: World, res: Result, show_watched: bool, settled: set[str], kept: dict[str, int]) -> dict[str, tuple[Desired, str, str]]:
    out: dict[str, tuple[Desired, str, str]] = {}      # device -> (instruction, reason, source: grid / solar / both)
    if not w.goals:
        return out
    if w.rates is None and any(g.enabled and g.source != "solar" for g in w.goals):
        res.notes.append("Goals need price data: set a rates entity or a fixed tariff")
    if w.settings.carbon_weight > 0 and w.carbon_at is None:
        res.notes.append("Lowest-carbon charging is on but there is no carbon forecast yet: goals use the cheapest half-hours")
    # (the one due first is planned first: what it takes of the house limit is not there for the next, #1018)
    due = [(t, g) for g in w.goals if g.enabled and not (w.rates is None and g.source == "grid") and (t := next_deadline(g, w.now)) is not None]
    for deadline, g in sorted(due, key=lambda x: x[0]):
        able = [d for d in w.devices if g.covers(d.config.device_id) and (d.controllable or show_watched) and d.actual.online and d.actual.soc is not None
                and Mode.CHARGE in d.config.caps.supported_modes and d.config.caps.max_charge_w > 0]
        devs = [d for d in able if not _empties(w, d)]         # (one being emptied is charged after it, #1250)
        if able and not devs:
            continue
        if not devs:
            if any(g.covers(d.config.device_id) and (d.controllable or show_watched or d.out) for d in w.devices):
                res.notes.append(f"goal '{g.id}': none of its batteries can charge right now (offline, or charge control is not "
                                 "supported: check the battery's control settings)")
            continue
        target = g.target_soc
        if g.auto_target:
            target = _auto_target(w, g, devs, deadline, res)
        if g.use_forecast:
            target = adjust_target_for_forecast(
                target, _goal_solar_kwh(w, deadline), sum(d.config.caps.capacity_wh for d in devs) / 1000, w.settings.forecast_share)
        if w.cold_extra_wh > 0 and not (g.auto_target and w.settings.temp_load):     # (its usual use already follows the temperature, #288)
            pts = boost_points(w.cold_extra_wh, sum(d.config.caps.capacity_wh for d in devs), given=_given(w, devs))
            top = g.target_soc if g.auto_target else 100          # an auto target stays within the target the user set
            if pts and min(top, target + pts) > target:
                target = min(top, target + pts)
                res.notes.append(f"goal '{g.id}': target raised to {target}% for the cold ({w.cold_note}: about {w.cold_extra_wh / 1000:.1f} kWh more use)")
        rested = rest_target(target, w.away and w.away_long, w.settings.away_rest_pct)
        if rested < target and g.id != EVENT_GOAL_ID:          # (a saving session's charge is sold: not kept at rest)
            target = rested
            res.notes.append(f"goal '{g.id}': away, so it charges no higher than the rest level, {rested}%")

        slots = w.rates.slots_between(w.now, deadline) if g.source != "solar" and w.rates is not None else []
        fill_to = next((_fill_level(d, slots, w, deadline) for d in devs if _fills(w, d)), 0)

        def tgt(d: DevIn, target: int = target, fill_to: int = fill_to) -> int:
            # grid charging stops short of the battery's room-for-solar ceiling; solar-only charging may fill it, and so may the
            # charge before a grid event (the energy is to be sold during the event, so there is no point leaving room for solar)
            if _fills(w, d):                         # its turn for a full charge (#1250)
                return max(fill_to, 0 if g.id == FULL_GOAL_ID else min(target, _full_at(d)))
            c, _ = _ceiling(w, d.config.device_id)
            t = target if c is None or g.source == "solar" or g.id == EVENT_GOAL_ID else min(target, c)
            own = own_charge_limit(d.actual)        # never above the battery's own charge limit: it would not take the rest,
            return t if own is None else min(t, own)    # and planning for it buys dearer half-hours for nothing

        for d in devs:
            if tgt(d) < target and not _fills(w, d):
                what = _ceiling(w, d.config.device_id)[1]
                res.notes.append(f"goal '{g.id}': {d.config.name} charges to {tgt(d)}% from the grid, leaving room for {'the solar forecast' if what == 'solar' else what}")
        allocs: list[Alloc] = []
        waiting, stuck = False, set[str]()
        if g.source != "solar" and w.rates is not None:
            def soc_for_plan(d: DevIn) -> float:
                # A battery that is idle and within GOAL_TOLERANCE_PTS of its target counts as there: otherwise, while the house draws a
                # little from it, it would be topped up again and again (one command each time), usually at the dearest rate.
                # A battery we told to charge carries on to the target even if it does not report its mode.
                short = tgt(d) - _soc(d)
                # Further below it, it waits while as good a price comes with time to spare: one whose own panels keep it from being
                # held gave a point to the house and bought it back, over and over, all afternoon (#1165).
                sunny = (d.actual.pv_w or 0) >= 100
                wait = GOAL_WAIT_PTS if sunny and _later_wh(slots, d, w.now) >= WAIT_ROOM * GOAL_WAIT_PTS / 100 * d.config.caps.capacity_wh else GOAL_TOLERANCE_PTS
                return float(tgt(d)) if not charging_now(d) and 0 < short < wait else _soc(d)

            # (while charging is stopped, one held until it may go on keeps its place: the others run the house and are soon the
            # emptier ones, #1178)
            spare = charge_ceiling(w.settings.charge_cap_w, w.settings.import_limit_w, w.grid_w if w.grid_fresh else None,
                                   sum(meter_net_w(x.actual) for x in w.devices if x.actual.online))
            waiting = "charge" in w.load_blocks or spare is not None and spare < SOLAR_START_W
            # One that charges flat out or not at all has a place in the plan where the limit has room for it, but the house may leave it
            # none now: meanwhile the others have what there is (#1392)
            stuck = {d.config.device_id for d in w.devices if not d.config.caps.power_control and spare is not None and d.config.caps.max_charge_w > spare}
            needs = [Need(d.config.device_id, soc_for_plan(d), d.config.caps.capacity_wh, d.config.caps.max_charge_w, tgt(d),
                          not d.config.caps.power_control, w.efficiency.get(d.config.device_id), d.config.priority,
                          charging_now(d) or waiting and d.commanded is Mode.HOLD, _set_to(Mode.CHARGE, d)) for d in devs]
            # By the published prices alone, though last night's say a cheap night is to come (#912, tried and measured on 214 days of
            # real Agile prices): waiting for it cost 1 to 3 % more, the battery filled at midday's cheap hour carries the dear evening.
            if not slots:
                res.notes.append(f"goal '{g.id}': no price data before {deadline:%H:%M}")
                if g.source == "grid":
                    continue
            else:
                weight = w.settings.carbon_weight if w.carbon_at is not None else 0.0
                house = _house_ceiling(w, devs, deadline)
                together = min((x for x in (g.max_power_w, house) if x is not None), default=None)
                booked = [a for a in res.allocs if a.device_id not in stuck or not a.start <= w.now < a.end]
                left = _booked(house, booked, devs) if house is not None else None
                allocs, unmet = plan_charge(w.now, deadline, needs, slots, together, key=rank(slots, w.carbon_at, weight), spread=w.settings.spread_charge, left=left)
                if any(a.device_id in stuck and a.start <= w.now < a.end for a in allocs) and (free_to := [n for n in needs if n.device_id not in stuck]):
                    others = plan_charge(w.now, deadline, free_to, slots, together, key=rank(slots, w.carbon_at, weight), spread=w.settings.spread_charge, left=left)[0]
                    allocs = sorted([a for a in allocs if a.device_id in stuck or not a.start <= w.now < a.end] + [a for a in others if a.start <= w.now < a.end],
                                    key=lambda a: (a.start, a.device_id))
                allocs = [replace(a, goal=g.id) for a in allocs]
                said = f"Goals: half-hours chosen by price and the grid's carbon ({round(100 * weight)}% carbon)"
                if weight > 0 and said not in res.notes:      # (once: it is one setting, the same for every goal, #1121)
                    res.notes.append(said)
                res.allocs += allocs
                for d in devs:
                    # What this battery gives away now (or sells) is bought back before the deadline, in the cheapest half-hour the
                    # plan has not filled yet. Nothing clearly cheaper left: it would be bought back at this price or more, with a tenth
                    # lost, again and again (#725, #821). It may be sold only for more than that costs (#820).
                    did, c = d.config.device_id, d.config.caps
                    free = [(_free_wh(x, d, allocs, w.now, deadline), x.price) for x in slots if x.start > w.now or x is slots[0]]
                    back = _buy_back(free, max(MIN_REMAINING_WH, SOC_MARGIN / 100 * c.capacity_wh))
                    now_or_never = slots[0].start <= w.now and (back is None or back / w.round_trip >= slots[0].price)
                    if now_or_never and _soc(d) < tgt(d) + 1:
                        settled.add(did)
                    # (selling starts only with clearly room for more than that: the sun lifts the charge over that point again and again.
                    # And what the others charge under the shared limit (the house's, or the goal's own) is no room to buy it back in, #1350)
                    if w.export_price_now is not None:
                        free = [(min(_free_wh(x, d, res.allocs, w.now, deadline, house), _free_wh(x, d, allocs, w.now, deadline, g.max_power_w)), x.price)
                                for x in slots if x.start > w.now or x is slots[0]]
                        back = _buy_back(free, max(MIN_REMAINING_WH, (SOC_MARGIN if d.commanded is Mode.DISCHARGE else SELL_START_PTS) / 100 * c.capacity_wh))
                    if now_or_never or w.export_price_now is None or back is None or w.price_scale * back / w.round_trip >= w.export_price_now:
                        kept[did] = max(kept.get(did, 0), tgt(d))
                for d in devs:                     # (by its name, as the other notes: not the id the user never sees)
                    if d.config.device_id in unmet:
                        res.notes.append(f"goal '{g.id}': cannot fully reach {max(target, tgt(d))}% by {deadline:%H:%M} on {d.config.name}")
        if g.source != "grid" and w.export_better:
            res.notes.append(f"goal '{g.id}': exporting pays more than storing right now, so spare solar is left to export")
        # What is sold below the target the sun would only put back, with the losses: round and round, all afternoon (#1164). Due only
        # after another day's sun, it may be sold in the dear evening, and the goal takes no sun in meanwhile (#1169).
        later = deadline - w.now >= SUN_AGAIN
        selling = later and _sells_now(w)
        if g.source != "grid" and not w.export_better and not later:
            for d in devs:
                kept[d.config.device_id] = max(kept.get(d.config.device_id, 0), _sun_top(d, 100 if _fills(w, d) else target))
        steady = _same_split(allocs, devs, w.now)
        # (also by the limit they share: one that kept more left the others too little of it, and a slow one ended short, #1338)
        tops = [x for x in (g.max_power_w, _house_ceiling(w, devs, deadline) if len(devs) > 1 else None) if x is not None]
        # The goal due first keeps what it takes of the house limit now, also on batteries this goal charges too: another one put on
        # top went over it, and the limit then stopped the battery that the first goal could spare least (#1173)
        room: int | None = None
        has: dict[str, int] = {}
        for a in res.allocs:
            if a.goal != g.id and a.start <= w.now < a.end and a.device_id not in stuck:
                has[a.device_id] = max(has.get(a.device_id, 0), a.power_w)
        if any(d.config.device_id in has for d in devs) and (limit := _house_ceiling(w, devs, deadline)) is not None:
            room = max(0, limit - sum(has.values()))
        for d in devs:
            did = d.config.device_id
            p = steady.get(did) or power_now(allocs, did, w.now)
            # (one held until there is room counts as charging, as in the plan: let go for a crumb, it was held again the next cycle, #1351)
            if p > 0 and not (charging_now(d) or waiting and d.commanded is Mode.HOLD) and _crumb(allocs, d, w.now):
                p = 0
            # What it charges at already does, while it is enough and not much more: worked out again from a level read in whole per
            # cent, the power went up and down some fifteen times a night (#923). Faster within a half-hour costs the same.
            cur = _set_to(Mode.CHARGE, d)
            if p < cur <= KEEP_POWER * p and (not tops or cur + sum(
                    max(_set_to(Mode.CHARGE, o), power_now(allocs, o.config.device_id, w.now)) for o in devs if o is not d) <= min(tops)):
                p = cur
            # Nor faster for the last point of charge, which is read only once it is there, where the next half-hour costs no more (#1165).
            elif 0 < cur < p and tgt(d) - _soc(d) <= 1 and _can_wait(d, p - cur, slots, allocs, w.now):
                p = cur
            if room is not None and (more := p - has.get(did, 0)) > 0:
                more = min(more, room) if d.config.caps.power_control or more <= room else 0
                p = has.get(did, 0) + more if has.get(did, 0) + more >= MIN_POWER_W else 0
                room -= more if p else 0
            # a grid slot always beats another goal's solar-only entry: that one may draw nothing at all, and the deadline would be missed
            if p > 0 and (did not in out or out[did][2] == "solar" or p > (out[did][0].power_w or 0)):
                out[did] = (Desired(Mode.CHARGE, p, target_soc=tgt(d)), f"goal '{g.id}'", "both" if g.source == "both" else "grid")
            elif (p <= 0 and g.source != "grid" and not w.export_better and not selling and did not in out
                  and _soc(d) < (top := _sun_top(d, 100 if _fills(w, d) else target)) - (0 if d.commanded is Mode.CHARGE else GOAL_TOLERANCE_PTS)
                  and d.config.caps.power_control):
                # no grid slot right now: take whatever solar would otherwise be exported (and nothing from the grid), up to the
                # battery's own charge limit (at it, the battery takes nothing more, and asking would keep it from its own control);
                # not started for the last point either: its own control takes that in, and it would start and stop all afternoon (#821)
                out[did] = (Desired(Mode.CHARGE, g.max_power_w, target_soc=top), f"goal '{g.id}'", "solar")
    return out


def charging_now(d: DevIn) -> bool:
    """It charges, or was told to (not every battery reports its mode)."""
    return d.actual.mode is Mode.CHARGE or d.commanded is Mode.CHARGE


def _sells_now(w: World) -> bool:
    """Is it a time to sell stored energy, by the day plan or, without one, by the prices now?"""
    if not w.settings.export_discharge:
        return False
    return w.day_plan.export_now_w > 0 if w.day_plan is not None else export_pays(w.export_price_now, w.buyback_price, w.settings.wear_cost, w.round_trip)


def _sun_top(d: DevIn, target: int) -> int:
    """How full a goal fills this battery from the sun: to its target, or to the battery's own charge limit."""
    own = own_charge_limit(d.actual)
    return target if own is None else min(target, own)


def _same_split(allocs: list[Alloc], devs: list[DevIn], now: datetime) -> dict[str, int]:
    """What the batteries charge at, while together it is what the plan gives them and gets each of them there in time: split
    again by levels read in whole per cent, a limit two of them share went to and fro between them at every reading (#1163)."""
    plan = {d.config.device_id: power_now(allocs, d.config.device_id, now) for d in devs}
    cur = {d.config.device_id: _set_to(Mode.CHARGE, d) if d.config.caps.power_control else plan[d.config.device_id] if charging_now(d) else 0 for d in devs}
    total = sum(plan.values())
    mine = [a for a in allocs if a.device_id in plan and a.end > now]
    hours = sum((end - max(start, now)).total_seconds() for start, end in {(a.start, a.end) for a in mine}) / 3600
    here = min((a.price for a in mine if a.start <= now), default=0.0)

    def enough(k: str) -> bool:      # (one the plan leaves out now goes on only if its own half-hours to come are no cheaper)
        own = [a for a in mine if a.device_id == k]
        wh = sum(a.power_w * (a.end - max(a.start, now)).total_seconds() for a in own) / 3600
        return cur[k] * hours * KEEP_LESS >= wh > 0 and (plan[k] > 0 or min(a.price for a in own) >= here) if cur[k] else not plan[k]

    # or in the half-hour under way it makes less difference than a per cent of charge, which no reading shows (#1187)
    left = min(((a.end - now).total_seconds() / 3600 for a in mine if a.start <= now), default=0.0)
    near = all(enough(k) for k in plan) or all(
        bool(cur[k]) == bool(plan[k]) and abs(cur[k] - plan[k]) * left * 100 <= c.capacity_wh for k, c in ((d.config.device_id, d.config.caps) for d in devs))
    return cur if sum(p > 0 for p in cur.values()) > 1 and near and KEEP_TOTAL * total <= sum(cur.values()) <= total else {}


def _crumb(allocs: list[Alloc], d: DevIn, now: datetime) -> bool:
    """What the plan has for this battery in the half-hour under way is next to nothing, and its next comes only after a
    break: not worth starting it. The charge level is read in whole per cent, and each step of it moved a few minutes' charging in and out of the plan (#1018)."""
    mine = [a for a in allocs if a.device_id == d.config.device_id]
    here = sum(a.power_w * (a.end - max(a.start, now)).total_seconds() / 3600 for a in mine if a.start <= now < a.end)
    ends = max((a.end for a in mine if a.start <= now < a.end), default=now)
    if goes_on := [a.price for a in mine if a.start == ends]:
        # (then only at a dearer price, and only the point that a level on the edge comes and goes by, #1166)
        # (and the little the plan leaves out: a step over that edge brings both at once, #1349)
        point = LAST_PTS / 100 * d.config.caps.capacity_wh + MIN_REMAINING_WH
        return here < point and min(goes_on) < max((a.price for a in mine if a.start <= now < a.end), default=0.0)
    return here < SOC_MARGIN / 100 * d.config.caps.capacity_wh and any(a.start > ends for a in mine)


def _house_ceiling(w: World, devs: list[DevIn], deadline: datetime) -> int | None:
    """The most the batteries can take together by the limits in Settings: the total charge cap, and the import limit less the
    house's usual use until then. Planned without those, a goal put all its energy in the few cheapest
    half-hours, the limit cut it there, and the rest was bought dearer or not at all (#1018)."""
    tops = [w.settings.charge_cap_w] if w.settings.charge_cap_w else []
    if w.settings.import_limit_w:
        hours = max(0.5, (deadline - w.now).total_seconds() / 3600)
        use = w.usage_wh(w.now, hours) if w.usage_wh else None
        room = w.settings.import_limit_w - (DEFAULT_LOAD_W if use is None else use / hours)
        # one that charges flat out or not at all is planned if the limit has room for it at all: the house's use is only a guess
        whole = [d.config.caps.max_charge_w for d in devs if not d.config.caps.power_control and d.config.caps.max_charge_w <= w.settings.import_limit_w]
        tops.append(int(max(room, MIN_POWER_W, *whole)))
    return min(tops) if tops else None


def _booked(house_w: int, allocs: list[Alloc], devs: list[DevIn]) -> dict[datetime, int]:
    """What is left of the house limit in each half-hour that earlier goals charge other batteries in."""
    mine = {d.config.device_id for d in devs}
    took: dict[datetime, dict[str, int]] = {}
    for a in allocs:
        if a.device_id not in mine:
            took.setdefault(a.start, {})[a.device_id] = max(took.get(a.start, {}).get(a.device_id, 0), a.power_w)
    return {start: max(0, house_w - sum(by.values())) for start, by in took.items()}


def compute(w: World) -> Result:
    """What every battery should do. Monitor-only batteries are sent nothing, so the decision is made without them: an
    instruction that is never sent must not take its share of the total charge limit, a goal's power or the import / export
    headroom from the batteries HomePower does control. What its schedules, goals and so on WOULD tell a monitor-only battery
    (never the guards: peak shaving, export limiting, holds, paid export) is filled in afterwards, to show; a battery
    HomePower was holding is still handed back. In the same way the others are decided without a battery that takes no orders
    now (#1051); its own are what they would be if it took them, for when it does."""
    zero = w.settings.zero_import_device
    if zero and any(d.config.device_id == zero and not d.config.caps.power_control for d in w.devices):
        # (it takes no power, so it cannot be steered by the meter: on its own control it keeps the grid at 0 W itself, #1411)
        w = replace(w, settings=replace(w.settings, zero_import_device=None))
    out = {d.config.device_id for d in w.devices if d.out and d.controllable}
    res = _compute(w if not out else replace(w, devices=[replace(d, controllable=False) if d.config.device_id in out else d for d in w.devices]))
    if out:
        own = _compute(w)
        for did in out:
            for part in (res.wants, res.reasons, res.guard_held):
                part.pop(did, None)
            if did in own.wants:
                res.wants[did], res.reasons[did], res.guard_held[did] = own.wants[did], own.reasons[did], own.guard_held.get(did, False)
        res.heating = res.heating - out | own.heating & out
        res.allocs += [a for a in own.allocs if a.device_id in out]
        if len(out) == len(w.devices):
            res.notes = own.notes
    watched = {d.config.device_id for d in w.devices if not d.controllable}
    if not watched:
        return res
    preview = _compute(w, show_watched=True)
    for did in watched:
        if did not in res.wants and did in preview.wants:
            res.wants[did], res.reasons[did] = preview.wants[did], preview.reasons[did]
            res.guard_held[did] = preview.guard_held.get(did, False)
    res.allocs += [a for a in preview.allocs if a.device_id in watched]
    if len(watched) == len(w.devices):                # nothing is controlled: the notes are about what it would do
        res.notes += [n for n in preview.notes if n not in res.notes]
    return res


def _compute(w: World, show_watched: bool = False) -> Result:
    S, res = w.settings, Result()
    by_id = {d.config.device_id: d for d in w.devices}
    settled: set[str] = set()          # batteries whose goal could buy nothing cheaper than now before it is due
    kept: dict[str, int] = {}          # batteries whose goal would have to buy back dearer what is sold below this level
    goal_plan = _plan_goals(w, res, show_watched, settled, kept)

    def sell_to(d: DevIn) -> int:
        """How low paid export may take this battery."""
        return max(_floor(d.config.caps, w), w.export_keep_pct, kept.get(d.config.device_id, 0))
    # one being emptied covers the house alone, unless it needs more than that one can give (#1251). In a moment it gives nothing
    # too: another that steps in then only has the two take turns. Not in cheap hours, when it is held
    giving = [(d, _emptying(w, d)) for d in w.devices if _empties(w, d) and d.controllable]
    covered = not (w.cheap_now or w.dispatching) and any((o.power_w or 0) < d.config.caps.max_discharge_w for d, o in giving)
    entries: dict[str, ScheduleEntry] = {}
    goal_src: dict[str, str] = {}      # batteries whose instruction comes from a goal -> its charge source
    soak: set[str] = set()              # batteries soaking up solar while exporting would cost money (charged from surplus only)
    # Below-zero prices (Settings > Tariff, off by default): while importing pays, every battery that can charge fills up whatever
    # the goals say; while exporting costs money, batteries nobody has instructed take the surplus instead of letting it go out.
    paid = _paid(w)
    because = FREE_REASON if w.free_now else PAID_REASON
    costly_export = S.paid_import and not paid and w.export_price_now is not None and w.export_price_now < 0

    # ---- 1. who wants what
    # Paid export: with a day plan, only in the half-hours it picked (a better-paid one later gets the energy) and at its power,
    # shared by stored energy; without one, whenever exporting beats buying back.
    # Battery power that passes the house meter. Charging from a battery's own panels never does: counting it would make the house
    # look like it imports less than it does, and the import-limit headroom would let the others charge past the limit.
    online_net = sum(meter_net_w(x.actual) for x in w.devices if x.actual.online)
    # Never get in the way of solar charging: not this battery's own panels, nor surplus from anywhere else in the house. Surplus a
    # battery is soaking up never shows at the meter, and a battery's discharge going out is not solar: so the batteries are taken out of
    # the reading (else: hold, release, hold...).
    # Another battery's panels count only where no meter tells: what they give that battery never reaches the house, and what is over
    # shows at the meter. A little sun on one had every other let go, with the house importing (#1157).
    before = w.grid_w - online_net if w.grid_w is not None and w.grid_fresh else None      # the meter without the batteries
    # (what goes straight out of a battery's own panels is out of `before` already: what goes into the batteries from them is not)
    stored_w = sum(_stored_sun(x) for x in w.devices if x.actual.online)
    export_w: dict[str, int] = {}

    freed: set[str] = set()

    def told_to_charge() -> float:
        """What the batteries told to charge take from the house now (W): no use of the house, which another battery should run."""
        return sum(max(0.0, (d.actual.power_w or 0.0) - max(0.0, d.actual.pv_w or 0.0)) for d in w.devices if d.actual.online
                   and (d.commanded is Mode.CHARGE or (x := res.wants.get(d.config.device_id)) is not None and x.mode is Mode.CHARGE))

    def let_go(did: str, why: str) -> None:
        """Left to its own control. One HomePower never took over gets no order at all: told "auto", it would be switched out of a
        schedule its owner set in its own app."""
        freed.add(did)
        if by_id[did].release_pending:
            res.wants[did], res.reasons[did] = Desired(Mode.AUTO), why
        else:
            for told in (res.wants, res.reasons):
                told.pop(did, None)

    def taken(d: DevIn) -> bool:
        """Told something else first in the loop below (an override, backup, a grid event, a schedule, a goal): it never
        exports, so it must not take a share of the planned export power from the batteries that do."""
        did = d.config.device_id
        return (did in w.overrides or did in goal_plan or _empties(w, d) or bool(w.grid_event and d.actual.online)
                or (w.backup_active and backup_desired(d.actual.soc if d.actual.online else None, S.backup_pct, d.config.caps, d.commanded is Mode.HOLD,
                                                           d.commanded is Mode.CHARGE) is not None)
                or resolve_entry(w.schedules, did, w.now, w.condition_ok, w.away) is not None)
    if S.export_discharge and w.day_plan is not None:
        exporters = [d for d in w.devices if d.config.device_id != S.zero_import_device and "discharge" not in w.load_blocks
                     and _can_discharge(d, sell_to(d)) and not taken(d)]
        exporters = [d for d in exporters if not _idle_spent(d)] or exporters       # (one that gives nothing takes no share, #1152)
        # started only with something worth sending out, then carried on until nothing is planned: a little at a time, started
        # and stopped every time the charge level or the plan moves a point, is only wear (#820)
        worth_wh = SOC_MARGIN / 100 * sum(d.config.caps.capacity_wh for d in exporters)
        if (w.day_plan.export_now_w > 0 and exporters
                and (w.day_plan.to_sell_wh >= worth_wh or any(d.commanded is Mode.DISCHARGE for d in exporters))):
            sell_w, now_w = w.day_plan.export_now_w, {d.config.device_id: _set_to(Mode.DISCHARGE, d) for d in exporters}
            if (w.price_now is not None and w.export_price_now is not None and w.price_now > w.export_price_now and not w.dispatching
                    and w.grid_w is not None and w.grid_fresh):
                # The plan's power is what the house is expected to use, and what is sold on top. While it uses more than that, at a price
                # above the one it is sold for, the batteries give that too: it was bought dear beside batteries selling cheaper (#1382)
                # (what another battery charges is not the house's use: the energy would only go round)
                taken_w = sum(max(0.0, meter_net_w(d.actual)) for d in w.devices if d.actual.online)
                sell_w = max(sell_w, int(w.grid_w - taken_w - sum(min(0.0, meter_net_w(d.actual)) for d in exporters)))
            export_w = split_power(sell_w, [
                (d.config.device_id, max(1.0, d.config.caps.capacity_wh * _soc(d) / 100) * w.wear.get(d.config.device_id, 1.0),
                 d.config.caps.max_discharge_w) for d in exporters])
            # near enough already: as a goal's charging power (#923), it moved every other minute with a level read in whole per cent (#925)
            if all(now_w.values()) and sell_w / KEEP_LESS <= sum(now_w.values()) <= KEEP_POWER * sell_w:
                export_w = now_w
        export_ok = bool(export_w)
    else:
        export_ok = S.export_discharge and export_pays(w.export_price_now, w.buyback_price, S.wear_cost, w.round_trip)
    # While importing pays, the batteries fill up and stay full: exporting from a full one would be charged straight back (a
    # flip between full-power export and charge every cycle, wearing the battery for nothing)
    export_ok = export_ok and not paid
    # Not while the house needs more from the batteries to stay under its import limit than they may be told to give in all (max total
    # discharge): told that, they gave the house less than they do by themselves (#1383). (A lesser load over the cap does not stop it:
    # every kettle would.)
    if export_ok and S.peak_shaving and S.import_limit_w and S.discharge_cap_w and before is not None:
        export_ok = before - stored_w - S.discharge_cap_w <= S.import_limit_w * (1 if any(d.commanded is Mode.DISCHARGE for d in w.devices) else PEAK_MARGIN)
    panels = before is None and any((o.actual.pv_w or 0) > 50 for o in w.devices if o.actual.online)

    def sun_about(d: DevIn) -> bool:
        # (a held battery waits for a little more of it, and one that is not held for a little more import: no holding and releasing
        # around nothing. Asked of each battery: a full one that stays held took that margin from the others, #821)
        surplus_w, import_w, own_w = (150, 100, 100) if _stands(d) else (50, 250, 50)
        return panels or (d.actual.pv_w or 0) > own_w or before is not None and cast(float, w.grid_w) <= import_w and before < -surplus_w      # clearly importing: not surplus

    def sun_used(d: DevIn, taken_w: float | None) -> bool:
        """All of the sun is used as it comes, with `taken_w` used by the house (and by batteries charging from the grid): left alone, a
        battery with panels of its own gives its stored energy on top of its sun, and Hold keeps no sun from anybody (#1371).
        (Not near its inverter's power, where Hold may cut its panels back.)"""
        return (taken_w is not None and taken_w - stored_w >= (-SOLAR_START_W if _stands(d) else SOLAR_START_W)
                and 0 < (d.actual.pv_w or 0) < OWN_SUN_ROOM * d.config.caps.max_discharge_w)

    for d in w.devices:
        did, caps = d.config.device_id, d.config.caps
        want, reason = None, ""
        solar_about = sun_about(d)
        if not d.controllable and not show_watched:
            # monitor-only: sent nothing, so it is given nothing either (an instruction that is never sent would still take
            # its share of the total charge limit, a goal's power and the import / export headroom from the others); one
            # HomePower was holding is still handed back below
            continue
        if did in w.overrides:
            want, reason = w.overrides[did], "manual override"
        elif w.backup_active and (b := backup_desired(d.actual.soc if d.actual.online else None, S.backup_pct, caps, d.commanded is Mode.HOLD,
                                                         d.commanded is Mode.CHARGE)):
            want, reason = b, "backup reserve"
        elif w.grid_event and d.controllable and d.actual.online:
            # A saving session or similar: every battery that can runs the house (and exports) down to its floor, and nothing
            # charges from the grid. One that cannot be told to discharge is handed to its own control, which powers the house.
            if _can_discharge(d, _floor(caps, w)):
                want, reason = Desired(Mode.DISCHARGE, caps.max_discharge_w, reserve_soc=_floor(caps, w)), EVENT_REASON
            elif d.release_pending:
                want, reason = Desired(Mode.AUTO), EVENT_REASON + " (own control)"
            else:
                continue
        elif _empties(w, d):
            want, reason = _emptying(w, d), EMPTY_REASON
        elif (e := resolve_entry(w.schedules, did, w.now, w.condition_ok, w.away)) is not None:
            want, reason, entries[did] = e.desired, f"schedule '{e.id}'", e
            if want.mode is Mode.CHARGE and (want.target_soc or 100) < 100 and _fills(w, d):
                want, reason = replace(want, target_soc=100), f"{reason} ({FILL_REASON})"
        # (one that is as good as full and is held, gives for peak shaving, or cannot be held and was let go, is not topped up for a trifle: #1177, #1356)
        elif paid and _can_charge(d) and not (_topped(d) and (
                d.commanded in (Mode.HOLD, Mode.DISCHARGE) or d.commanded is not Mode.CHARGE and Mode.HOLD not in caps.supported_modes)):
            want, reason = (Desired(Mode.CHARGE, caps.max_charge_w, target_soc=100),
                            f"{because} session" if w.free_now else f"{because}: the price is {cast(float, w.price_now):.3f} a kWh")
        elif w.refill and goal_plan.get(did, (None, "", "solar"))[2] == "solar" and _fills(w, d) and _can_charge(d) and "charge" not in w.load_blocks and _soc(d) < (
                low := max(caps.min_soc, REFILL_PCT)) - (0 if d.commanded is Mode.CHARGE else SOC_MARGIN):
            # emptied, with its cheap hours still to come: not left flat until then, its own idle use would drain it further
            want, reason = Desired(Mode.CHARGE, caps.max_charge_w, target_soc=low), REFILL_REASON
        elif did in goal_plan:
            want, reason, goal_src[did] = goal_plan[did]
            if goal_src[did] == "grid" and caps.power_control and (costly_export or did == S.zero_import_device):
                goal_src[did] = "both"      # (it takes the spare sun without a goal: not less for having one, #1179)
        elif did == S.zero_import_device:
            # during a dispatch the house is on the cheap rate, and while importing pays it is paid for: following the meter would
            # empty the battery into the car, or turn down paid import (a full battery that cannot charge it). Spare solar is stored all
            # the same during a dispatch (#1412)
            want, reason = _zero_import(w, d), "zero-import"
            if paid or w.dispatching and want.mode is not Mode.CHARGE:
                want, reason = Desired(Mode.HOLD), f"zero-import, held: {DISPATCH_REASON if w.dispatching else because}"
            else:
                if (S.save_for_peak and w.cheap_now and (not solar_about or w.day_plan is not None and sun_used(d, before)) and want.mode is Mode.DISCHARGE
                        and Mode.HOLD in caps.supported_modes):
                    # its charge is kept for the dear hours, as every other battery's is (#725): left to peak shaving and the hold below
                    if d.controllable:
                        continue
                    want, reason = Desired(Mode.HOLD), "zero-import, held: saving charge for peak-rate hours"      # (only shown: control is off)
                elif covered and want.mode is Mode.DISCHARGE and Mode.HOLD in caps.supported_modes:
                    # two that follow one meter would each cover the whole house, half of it going out to the grid
                    want, reason = Desired(Mode.HOLD), "zero-import, held: another battery is being emptied before its full charge"
                elif (did in settled and not solar_about and want.mode is Mode.DISCHARGE and Mode.HOLD in caps.supported_modes):
                    want, reason = Desired(Mode.HOLD), "zero-import, held: its goal would only buy the charge back at this price or more"
        elif costly_export and _can_charge(d) and caps.power_control:
            want, reason = Desired(Mode.CHARGE, caps.max_charge_w, target_soc=100), f"{SOAK_REASON}: soaking up spare solar"
            soak.add(did)
        elif (export_ok and "discharge" not in w.load_blocks and _can_discharge(d, sell_to(d))
              and (w.day_plan is None or export_w.get(did, 0) > 0)):
            keep = sell_to(d)
            want = Desired(Mode.DISCHARGE, export_w.get(did, caps.max_discharge_w), reserve_soc=keep)
            pays = f"{w.export_price_now:.3f}" if w.export_price_now is not None else "?"
            buy = f"{w.buyback_price:.3f}" if w.buyback_price is not None else "?"
            back = f"buying back costs {buy}"
            if w.day_plan is not None and w.day_plan.sell_above > w.day_plan.threshold:      # (not simply bought back: #914, #919)
                back = f"sold above {w.day_plan.sell_above:.3f}, as it is not simply bought back"
            reason = (f"{EXPORT_REASON}: exporting pays {pays}, {back} (down to {keep}%"
                      + (", planned: the best-paid half-hours for what is stored)" if w.day_plan is not None else ")"))
        if want is None:
            continue
        nothing = want.mode is Mode.CHARGE and want.power_w == 0 and not caps.power_control and not (did in entries and entries[did].total_power_w)
        # (0 W: one that picks its own rate would charge at all of it, #1344. With "both": only what the sun has to spare)
        if nothing and not (did in entries and entries[did].source != "grid") and {Mode.CHARGE, Mode.HOLD} <= caps.supported_modes:
            want = Desired(Mode.HOLD, reserve_soc=want.reserve_soc)
        if (did in entries and want.mode is Mode.CHARGE and (entries[did].source == "solar" or nothing and entries[did].source == "both")
                and (Mode.CHARGE not in caps.supported_modes or not caps.power_control) and Mode.HOLD in caps.supported_modes):
            if d.has_solar is False:
                res.notes.append(f"{d.config.name}: solar-only charging does nothing for a battery without panels that cannot be told to charge; left alone")
                continue
            # No charge command on this battery, but Hold stops it discharging while its own panels keep charging it.
            want, reason = Desired(Mode.HOLD, reserve_soc=want.reserve_soc), reason + " (solar only)"
        ceiling, keeps = _ceiling(w, did)
        if (ceiling is not None and did in entries and want.mode is Mode.CHARGE and entries[did].source != "solar"
                and ceiling < (want.target_soc if want.target_soc is not None else 100)):
            want, reason = replace(want, target_soc=ceiling), f"{reason} (up to {ceiling}%: room left for {keeps})"
        if want.mode not in caps.supported_modes:
            res.notes.append(f"{d.config.name}: {want.mode.value} is not supported by this battery; left alone")
            continue
        res.wants[did], res.reasons[did] = want, reason

    # ---- 1b. batteries left to themselves while stored energy is being sold. On its own control a battery charges from whatever
    # goes out at the meter, so it is held:
    #  * beside one that sells, with none left to sell itself or not able to: the energy would go round between the two (#818). With
    #    some sun of its own too (#1370): left to charge from that, it took in all that the other one sold;
    #  * with spare solar going out while selling pays and more stored energy could not earn more later: it would take in a little,
    #    sell that, and so on all day long, with the losses and the wear (#820).
    # One with its own panels too, where Hold sends their sun straight out as selling does: told its watts, and with room in its
    # inverter for them (#911). Else they are left to charge it.
    # (one down at its own reserve sells nothing: held for it, the others left the house to the grid, #1152)
    # (a Discharge schedule sells as well where that pays; where it does not, what it sends out is better stored than given away, #1385)
    well_paid = not paid and S.export_discharge and export_pays(w.export_price_now, w.buyback_price, S.wear_cost, w.round_trip)
    selling = [did for did, x in res.wants.items() if x.mode is Mode.DISCHARGE and res.reasons[did].startswith((EXPORT_REASON, EVENT_REASON, *(["schedule '"] if well_paid else [])))
               and not _idle_spent(by_id[did])]
    sellers, alone = tuple(selling), before

    def sold() -> float:
        """What the sellers give, as they are told by now: no more than they can beside their own sun (#1407), or than the total limit
        leaves of it (#1406)."""
        told_w = sum(_can_give(by_id[did], x.power_w) for did in sellers if (x := res.wants.get(did)) is not None and x.mode is Mode.DISCHARGE)
        return min(told_w, S.discharge_cap_w or told_w)

    def leaves(sold_w: float, held: bool) -> bool:
        """Does some of it go out to the grid, or spare sun that leaves no room for it? Else the house takes it all and more, and the others
        may help."""
        return bool(sellers) and (not w.grid_event if alone is None else alone < sold_w + (SOLAR_START_W if held else 0))
    sold_w = sold()
    soaks: dict[str, int] = {}          # what the export guard charges each battery with

    def sun_over(d: DevIn) -> bool:
        """Does the sun alone go over the export limit, by more than the other batteries take in? One that can be told no power to take that in is
        not kept from it by our own choice, then (#1413)."""
        if alone is None or not S.export_limit_w or d.config.caps.power_control or d.actual.soc is None or d.actual.soc >= _full_at(d):
            return False
        over_w = -alone + stored_w - S.export_limit_w - sum(soaks.values()) - sum(
            max(0.0, meter_net_w(x.actual)) for x in w.devices if x is not d and x.actual.online and x.config.device_id not in soaks)
        return over_w > (0 if d.commanded is Mode.HOLD else -2 * DRIFT_W)
    sun_pays = well_paid or bool(w.grid_event) and not paid
    room = w.day_plan.room_wh if w.day_plan is not None and not w.grid_event else 0.0
    full = room is not None and room <= SOC_MARGIN / 100 * sum(d.config.caps.capacity_wh for d in w.devices if d.controllable and d.actual.online)
    waiting: set[str] = set()
    for d in w.devices if selling or sun_pays and full else ():
        did, caps, soc = d.config.device_id, d.config.caps, d.actual.soc
        # Once held, held a little past the line: a battery that was following the meter leaves it at exactly 0, and a meter one
        # reading behind then shows neither spare solar nor anything going out, so it was released and held in turn (#820)
        # (it has no Hold, and on its own control took in all that the other one sold, #1403. Full, it takes nothing anyway)
        a_little = needs_a_little(caps) and (soc or 0) < _full_at(d)
        holding = d.commanded is (Mode.CHARGE if a_little else Mode.HOLD)
        goes_out = leaves(sold_w, holding)
        # (once held, what one on its own control stores of its own sun counts as spare: this one, let go, would take it in instead, #1374)
        put_away = sum(_stored_sun(x) for x in w.devices
                       if holding and x is not d and x.actual.online and x.config.device_id not in res.wants)
        sun_out = sun_pays and alone is not None and alone - put_away < (SOLAR_START_W / 2 if holding else -SOLAR_START_W)
        keep = _floor(caps, w) if w.grid_event else sell_to(d)
        if ((did in res.wants and not (res.wants[did].mode is Mode.AUTO and res.reasons[did].startswith(EVENT_REASON))) or not d.controllable
                or not d.actual.online or soc is None or Mode.HOLD not in caps.supported_modes and not a_little):
            continue
        own_sun = d.actual.pv_w or 0
        # (without a power setting Hold may waste its sun: held only where it would take in far more of what is sold, #1385)
        takes_w = min(caps.max_charge_w - own_sun, sold_w - max(0.0, alone or 0.0)) if goes_out else 0.0
        if own_sun >= 100 and not (own_sun < OWN_SUN_ROOM * caps.max_discharge_w if caps.power_control else 3 * own_sun < takes_w):
            continue
        if goes_out:
            res.reasons[did] = SALE_REASON
        elif sun_out and full and soc > keep:
            res.reasons[did] = "held: spare solar earns more going out now than stored"
        else:
            continue
        res.wants[did] = Desired(Mode.CHARGE, LEAST_W) if a_little else Desired(Mode.HOLD)
        res.reasons[did] += A_LITTLE if a_little else ""
        waiting.add(did)

    # Full, or at its own charge limit, a battery takes nothing more: that is its target too, or its share of the spare solar, of a total or
    # of the import limit would be lost to the others (#1047)
    for did, order in list(res.wants.items()):
        d, top_pct = by_id[did], _full_at(by_id[did])
        if (order.mode is Mode.CHARGE and (order.target_soc is None or order.target_soc > top_pct)
                and (top_pct < 100 or d.guard_held or (d.actual.soc or 0) >= 100)):       # (full without a limit is full too)
            res.wants[did] = replace(order, target_soc=top_pct)

    # Down at its own discharge limit or reserve it gives nothing: another that is told to discharge gives its share (#1050). With
    # no other it is told all the same: not every battery keeps to its reserve when told to discharge.
    givers = [d for d in w.devices if d.actual.online and (x := res.wants.get(d.config.device_id)) is not None and x.mode is Mode.DISCHARGE]
    if any(not _spent(d) and d.actual.soc is not None and d.actual.soc > _floor(d.config.caps, w) for d in givers):
        for d in givers:
            if _spent(d) and res.reasons[d.config.device_id] != "manual override":
                order = res.wants[d.config.device_id]
                res.wants[d.config.device_id] = replace(order, reserve_soc=max(order.reserve_soc or 0, d.kept_pct))

    # ---- 2. schedules that share one total across several batteries
    groups: dict[str, list[str]] = {}
    for did, e in entries.items():
        if did in res.wants and e.total_power_w and res.wants[did].mode in (Mode.CHARGE, Mode.DISCHARGE):
            groups.setdefault(e.id, []).append(did)
    for dids in groups.values():
        e, mode = entries[dids[0]], res.wants[dids[0]].mode
        items = []
        for did in dids:
            c, soc = by_id[did].config.caps, by_id[did].actual.soc
            if not by_id[did].actual.online or (mode is Mode.DISCHARGE and soc is None):
                continue      # sent nothing, or held below (#300): its share would be lost, not given by the others
            stop = soc_guard(clamp(res.wants[did], max_charge_w=c.max_charge_w, max_discharge_w=c.max_discharge_w, min_soc=c.min_soc),
                             soc, replace(c, min_soc=_floor(c, w)), held=by_id[did].guard_held)
            if stop.mode is not mode:
                continue      # at its floor, or at its target: held below (step 3), so the others give the whole total
            soc = 50.0 if soc is None else soc
            weight = c.capacity_wh * ((_full_at(by_id[did]) - soc) if mode is Mode.CHARGE else soc) / 100
            items.append((did, max(weight, 1.0), c.max_charge_w if mode is Mode.CHARGE else c.max_discharge_w))
        split = split_power(cast(int, e.total_power_w), items)        # only entries with a total are grouped
        for did, p in kept_split(split, {did: float(_set_to(mode, by_id[did])) for did in split}).items():
            old = res.wants[did]
            res.wants[did] = replace(old, power_w=p) if p > 0 else Desired(Mode.HOLD)

    # ---- 2b. where the charging energy may come from: the grid (fixed power), solar surplus only, or both
    src = {did: e.source for did, e in entries.items()}
    src.update({did: s for did, s in goal_src.items() if did not in entries})
    src.update({did: "solar" for did in soak})
    trackers = [did for did, s in src.items() if did in res.wants and res.wants[did].mode is Mode.CHARGE and s in ("solar", "both")
                and did not in waiting and by_id[did].config.caps.power_control]      # (nor one charged a little only as it cannot hold, #1404)
    # The battery that keeps the grid at zero shares the sun with them: each left out what the other took, so both took all of it
    # and "solar only" bought as much again from the grid (#1180). (Not beside one that may buy as well: the others have
    # no sun to spare then, as all of it goes to that one.)
    zero = S.zero_import_device
    if (zero in res.wants and zero not in src and res.wants[zero].mode is Mode.CHARGE and res.reasons[zero] == "zero-import"
            and by_id[zero].config.caps.power_control and trackers and all(src[t] == "solar" for t in trackers)):
        src[zero] = "solar"
        trackers.append(zero)
    if trackers:
        # Charging elsewhere that comes through the house meter is not surplus. What a battery charges from its own panels never
        # reaches the meter, so its panels' power is taken off (otherwise it would look like surplus that is not there).
        fixed = sum(max(0.0, (o.actual.power_w or 0.0) - max(0.0, o.actual.pv_w or 0.0)) for o in w.devices
                    if o.actual.online and o.config.device_id not in trackers)
        # nor is a battery's discharge going out: charging with it only moves energy between batteries, with the losses (#707); its
        # own neither, still going out as it is told to charge: it would charge from the grid until the next reading (#818)
        given = sum(max(0.0, -(o.actual.power_w or 0.0)) for o in w.devices if o.actual.online)
        # the sun is shared by those that can take it: not one at its target, or not answering (#1047)
        sharing = sum(1 for o in w.devices if o.config.device_id in trackers and o.actual.online
                      and soc_guard(res.wants[o.config.device_id], o.actual.soc, o.config.caps, held=o.guard_held).mode is Mode.CHARGE) or 1
        # What they take now and what goes out, together: held, one with its own panels may still take in their sun, which is not spare
        # while the house has to buy that much (it was started on it, came down to nothing in a few steps, and so on all day, #1181)
        left = (fixed - w.grid_w - given + sum(max(0.0, by_id[t].actual.power_w or 0.0) for t in trackers if src[t] == "solar" and by_id[t].actual.online)
                if w.grid_w is not None else 0.0)
        for did in trackers:
            source, d, old = src[did], by_id[did], res.wants[did]
            caps = d.config.caps
            shares = did == zero and res.reasons[did] == "zero-import"
            from_goal = did not in entries and not shares
            label = "" if shares else " (solar only)" if source == "solar" else " (grid + solar)"

            def idle() -> None:
                # A schedule's window is explicit, so the battery waits on Hold; a goal can run all day, so the battery is
                # simply left to its own control (it must still be able to power the house).
                if from_goal:
                    del res.wants[did], res.reasons[did]
                else:
                    res.wants[did] = Desired(Mode.HOLD, reserve_soc=old.reserve_soc)
                    res.reasons[did] += label

            if source == "solar" and from_goal and "charge" in w.load_blocks:
                idle()      # (told to charge it was held by the load rule, had no sun to spare then, was let go, and so on, #1182)
                continue
            if w.grid_w is None or not w.grid_fresh or not d.actual.online:
                # Without a live grid reading the surplus is unknown: solar-only waits (never imports), grid+solar uses its fixed power.
                if source == "solar":
                    res.notes.append(f"{d.config.name}: solar-only charging needs a live grid meter reading; waiting until there is one")
                    idle()
                else:
                    res.reasons[did] += label
                continue
            own = max(0.0, d.actual.power_w or 0.0)
            export = -(w.grid_w - fixed) - given               # what the house is sending out of its solar, ignoring deliberate charging
            surplus = max(0.0, min(own + export / sharing, float(caps.max_charge_w)))
            cur = d.actual.set_power_w if d.actual.set_power_w and (d.actual.mode is Mode.CHARGE or d.commanded is Mode.CHARGE and d.actual.could_be(Mode.CHARGE)) else 0
            # started a little later than it is stopped (told to charge counts, its reading may be behind): no flapping around nothing
            if surplus < (30 if cur or d.commanded is Mode.CHARGE else SOLAR_START_W) or d.commanded is Mode.HOLD and left < SOLAR_START_W:
                surplus = 0.0
            elif cur and abs(surplus - cur) < 50:
                surplus = float(cur)                           # small changes do not re-send the command
            if source == "solar":
                cap = old.power_w if old.power_w is not None else caps.max_charge_w
                p = int(min(surplus, cap))
                if p <= 0:
                    idle()
                    continue
                res.wants[did] = replace(old, power_w=p)
            else:
                base = old.power_w if old.power_w is not None else caps.max_charge_w
                res.wants[did] = replace(old, power_w=int(max(base, surplus)))
            res.reasons[did] += label

    # ---- 3. clamps: device limits, SOC limits (with hysteresis), load rules
    for did in list(res.wants):
        d = by_id[did]
        caps = d.config.caps
        if res.reasons[did] == EMPTY_REASON:
            caps = replace(caps, min_soc=0)          # below its minimum on purpose (#1250)
        want = clamp(res.wants[did], max_charge_w=caps.max_charge_w, max_discharge_w=caps.max_discharge_w, min_soc=caps.min_soc)
        floor = max(_floor(caps, w), w.export_keep_pct) if res.reasons[did].startswith(EXPORT_REASON) else _floor(caps, w)
        guarded = soc_guard(want, d.actual.soc if d.actual.online else None, replace(caps, min_soc=floor), held=d.guard_held)
        if (guarded.mode is Mode.DISCHARGE and d.actual.online and d.actual.soc is None
                and res.reasons[did] != "manual override"):
            # read, but its charge level not (its charge sensor unavailable): the floor (its minimum, a backup reserve) cannot
            # be kept, so a schedule's discharge waits until it can be read (#300; every other discharge already needs it)
            guarded = Desired(Mode.HOLD, reserve_soc=want.reserve_soc)
            res.reasons[did] += " (held: its charge level cannot be read)"
        res.guard_held[did] = guarded.mode is not want.mode
        if res.reasons[did] not in ("manual override", "backup reserve"):
            before_rules, guarded = guarded, apply_load_rules(guarded, w.load_blocks)
            if guarded.mode is not before_rules.mode:          # (else it was a Hold by the name of what asked for the opposite, #1234)
                res.reasons[did] += f" ({LOAD_REASON})"
        res.wants[did] = guarded

    # ---- 3b. a battery on its own control follows the house, and would run the car as well, or go below a reserve kept for a
    # dull day or a frosty night: held while such a load is busy (#843) and at that reserve (#844). Not with solar to spare (it
    # goes into the battery), nor while it charges itself; not with the grid down.
    def feeds_load(d: DevIn) -> bool:
        """Left to its own control it would power the house, and whatever runs in it, from its store (not take in spare solar)."""
        # (held, its own panels may still charge it: that is no reason to let it go, and hold it again the next cycle)
        is_held, flow = _stands(d), _by_itself(d)
        return is_held or flow < -50 if before is None else flow <= 50 and before > (-150 if is_held else 50)

    def off_the_load(d: DevIn) -> None:
        did, caps, wanted = d.config.device_id, d.config.caps, res.wants.get(d.config.device_id)
        if (wanted is not None and (wanted.mode is not Mode.AUTO or res.reasons[did] in ("manual override", "backup reserve"))
                or not d.controllable or not d.actual.online or d.actual.off_grid or Mode.HOLD not in caps.supported_modes):
            return
        is_held, soc = d.commanded is Mode.HOLD, d.actual.soc
        reserve = (w.reserve_floor_pct > caps.min_soc and soc is not None        # (released a little higher than it is held)
                   and soc < w.reserve_floor_pct + BACKUP_MARGIN + (1 if is_held else 0))
        if ("discharge" in w.load_blocks or reserve) and feeds_load(d):
            res.wants[did] = Desired(Mode.HOLD)
            res.reasons[did] = LOAD_REASON if "discharge" in w.load_blocks else f"held at the reserve of {w.reserve_floor_pct}%"
    for d in w.devices:
        off_the_load(d)

    # ---- 4. grid guards for batteries nobody has instructed (not on a reading too old to steer by: stuck on export, the
    # export guard would charge from the grid for good; on import, peak shaving would discharge to the floor)
    if w.grid_w is not None and w.grid_fresh:
        free = [d for d in w.devices if d.config.device_id not in res.wants and d.actual.online
                and d.controllable and d.actual.soc is not None]
        raised: dict[str, float] = {}           # selling battery -> W it was raised by for the import limit
        if S.peak_shaving and S.import_limit_w and "discharge" not in w.load_blocks:
            # What other batteries are told to charge from the grid is not a peak to shave: it is cut to the room under the limit
            # below (6.), and a battery discharging for it would only pass its energy on, with the losses (#821)
            # (one that is still charging as it is let go counts too: that stops by itself)
            drawn = w.grid_w - told_to_charge()
            cands = []
            # One that is to charge for a goal or schedule only stood still while the house by itself was over the limit: it helps too,
            # after the others, and charges again once there is room (#1339). Not one asked by hand or charging for a power cut, and not
            # straight from charging: the meter may not show yet that it stopped.
            # (nor does one that stands still for it, waiting for the sun, #1383)
            busy = [by_id[did] for did, x in res.wants.items() if res.reasons[did].startswith(("goal '", "schedule '"))
                    and (x.mode is Mode.CHARGE or x.mode is Mode.HOLD and (did in goal_src or did in entries and entries[did].desired.mode is Mode.CHARGE))
                    and by_id[did].actual.online and by_id[did].controllable and by_id[did].actual.soc is not None
                    and not w.backup_active and (by_id[did].commanded is Mode.DISCHARGE or drawn > S.import_limit_w and by_id[did].commanded is not Mode.CHARGE)]
            own_floor = {d.config.device_id: max(_floor(d.config.caps, w), res.wants[d.config.device_id].reserve_soc or 0) for d in busy}    # (a schedule's own reserve)
            # (those told to discharge come before it: what they are still to give, and their part of the discharge limit)
            told_w = {did: float(x.power_w if x.power_w is not None else by_id[did].config.caps.max_discharge_w) for did, x in res.wants.items()
                      if x.mode is Mode.DISCHARGE and by_id[did].actual.online and not _idle_spent(by_id[did])}
            # (what one takes from the house now stops as well; of one told to charge that is out of `drawn` already)
            stops = sum(max(0.0, meter_net_w(by_id[did].actual)) for did in told_w if by_id[did].commanded is not Mode.CHARGE)
            to_come = stops + sum(max(0.0, _can_give(by_id[did], p) + min(0.0, by_id[did].actual.power_w or 0.0)) for did, p in told_w.items())
            # (the zero-import battery where it is only kept from following the meter: held, the next cycle would stop the shaving, #1348)
            kept_back = [by_id[did] for did, x in res.wants.items() if x.mode is Mode.HOLD and res.reasons[did].startswith("zero-import, held")
                         and by_id[did].actual.online and by_id[did].controllable and by_id[did].actual.soc is not None]
            for d in free + kept_back + busy:
                c = d.config.caps
                # under the limit, only what was already told to shave goes on: a battery that covers the house by itself would
                # be cut down to what the limit needs, and the house would import the rest (#822)
                if (Mode.DISCHARGE in c.supported_modes and c.max_discharge_w > 0 and _soc(d) > own_floor.get(d.config.device_id, _floor(c, w)) + SOC_MARGIN
                        and (drawn > S.import_limit_w * PEAK_MARGIN or d.commanded is Mode.DISCHARGE)):
                    # (one whose own sun fills its inverter gives no more: the others take the rest, #1383. Not with a total discharge
                    # limit: that is given out by what each is told)
                    cands.append((d.config.device_id, max(0.0, -(d.actual.power_w or 0.0)), c.max_discharge_w if S.discharge_cap_w else max(_can_give(d, None), MIN_POWER_W),
                                  max(c.capacity_wh * _soc(d) / 100, 1.0) * w.wear.get(d.config.device_id, 1.0)))
            # (one that gives nothing last, #1050, and not at all beside another told to discharge: it would take a share of the
            # discharge limit from that one, #1152)
            others = any(x.mode is Mode.DISCHARGE and not _idle_spent(by_id[did]) for did, x in res.wants.items())
            cands = [x for x in cands if not _spent(by_id[x[0]])] or [x for x in cands if not (others and _idle_spent(by_id[x[0]]))]
            first, later = [x for x in cands if by_id[x[0]] not in busy], [x for x in cands if by_id[x[0]] in busy]
            if S.discharge_cap_w:
                by_self = better_alone(drawn - S.import_limit_w * PEAK_MARGIN + sum(x[1] for x in first), S.discharge_cap_w - sum(told_w.values()), first,
                                   {x[0] for x in first if by_id[x[0]].commanded is Mode.DISCHARGE}, {x[0] for x in first if by_id[x[0]].commanded is Mode.HOLD})
                for did in by_self:
                    let_go(did, "peak shaving (own control)")
                first = [x for x in first if x[0] not in by_self]
            shaved = peak_shave(drawn, S.import_limit_w, first)
            cap_left = (S.discharge_cap_w or 10 ** 9) - sum(told_w.values()) - sum(shaved.values())
            for did, p in peak_shave(drawn - to_come + sum(x[1] for x in first) - sum(shaved.values()), S.import_limit_w, later).items():
                if (p := int(min(p, cap_left))) >= MIN_POWER_W:
                    shaved[did], cap_left = p, cap_left - p
            # one that is selling gives more than it sells while the house needs it (#1347)
            gives = {did: max(0.0, -(by_id[did].actual.power_w or 0.0)) for did in told_w}
            selling = [did for did in told_w if res.reasons[did].startswith(EXPORT_REASON)]
            others_add = stops + sum(max(0.0, _can_give(by_id[did], p) - gives[did]) for did, p in told_w.items() if did not in selling) + sum(shaved.values()) - sum(x[1] for x in cands if x[0] in shaved)
            for did, p in peak_shave(drawn - others_add, S.import_limit_w, [(did, gives[did], (c := by_id[did].config.caps).max_discharge_w, max(c.capacity_wh * _soc(by_id[did]) / 100, 1.0)
                                                                             * w.wear.get(did, 1.0)) for did in selling]).items():
                if (more := min(p - told_w[did], cap_left)) > 0:
                    res.wants[did], cap_left = replace(res.wants[did], power_w=int(told_w[did] + more)), cap_left - more
                    raised[did] = int(told_w[did] + more) - told_w[did]
            for did, p in shaved.items():
                if not S.discharge_cap_w and _filled(by_id[did]) and p >= int(_can_give(by_id[did], None)):
                    p = max(p, int(_set_to(Mode.DISCHARGE, by_id[did])))      # (counted for less than it is told, which stays as it is)
                res.wants[did] = Desired(Mode.DISCHARGE, p, reserve_soc=own_floor.get(did, _floor(by_id[did].config.caps, w)))
                res.reasons[did] = "peak shaving"
                if not _spent(by_id[did]):          # (one told to discharge that gives nothing would keep its share of the discharge limit, #1174)
                    for other, x in res.wants.items():
                        if x.mode is Mode.DISCHARGE and _idle_spent(by_id[other]) and res.reasons[other] != "manual override":
                            res.wants[other] = Desired(Mode.HOLD, reserve_soc=x.reserve_soc)
                            res.reasons[other] += f" (held: down at its own reserve of {by_id[other].kept_pct}%)"
        if S.export_limit_w:
            # (the emptiest first: of two alike the first is trimmed first, #1167)
            discharging = {did: max(0.0, -(by_id[did].actual.power_w or 0.0)) for did, x in sorted(res.wants.items(), key=lambda kv: by_id[kv[0]].actual.soc or 0.0)
                           if x.mode is Mode.DISCHARGE and res.reasons[did] != "manual override" and by_id[did].actual.online
                           and by_id[did].actual.power_w is not None}      # unknown is not 0: trimming from 0 would flap
            # (not with a total discharge limit: that is given out by what each is told, so the room would go to nobody, or back and forth)
            filled = {did for did in discharging if not S.discharge_cap_w and _filled(by_id[did])}
            commanded = {did: _can_give(by_id[did], x.power_w) if did in filled else float(x.power_w if x.power_w is not None else by_id[did].config.caps.max_discharge_w)
                         for did in discharging for x in (res.wants[did],)}
            commanded = {did: p - raised.get(did, 0.0) for did, p in commanded.items()}
            # One taking power in stops doing that once told to discharge, and that goes out as well (#1155): what it takes from the
            # house for certain; its own panels' sun only if it is told to (held, they go on charging it), so where that does not fit
            # under the limit too it stays held. (Charging because the guard told it to is counted there.)
            guarding = {did for did in discharging if by_id[did].release_pending and by_id[did].commanded is Mode.CHARGE}
            turning = {did: w_in for did in discharging if did not in guarding and (w_in := meter_net_w(by_id[did].actual)) > 0}
            sunny = {did: own for did in discharging if did not in guarding
                     and (own := (by_id[did].actual.power_w or 0.0) - turning.get(did, 0.0)) > 50}
            fits = w.grid_w + S.export_limit_w * PEAK_MARGIN + sum(discharging.values()) - sum(turning.values()) \
                - sum(p for did, p in commanded.items() if did not in sunny)
            for did, own in sorted(sunny.items(), key=lambda kv: kv[1]):
                if fits - own >= SOLAR_START_W:
                    turning[did] = turning.get(did, 0.0) + own
                    fits -= own + commanded[did]
                else:
                    commanded[did] = 0.0
                    res.wants[did] = Desired(Mode.HOLD)
                    res.reasons[did] += " (trimmed for export limit)"
            # what they were asked for last time: a battery slow to follow still shows what it was asked for before that
            given_w = sum(0.0 if (d := by_id[did]).commanded not in (None, Mode.DISCHARGE) else _can_give(d, d.actual.set_power_w) if did in filled else float(d.actual.set_power_w)
                          if d.commanded and (d.actual.mode is Mode.DISCHARGE or d.commanded is Mode.DISCHARGE and d.actual.could_be(Mode.DISCHARGE)) and d.actual.set_power_w else now for did, now in discharging.items())
            chargers, held = [], set()
            # Batteries selling (or held beside one that sells) take in what the sun alone sends over the limit too: the guard
            # charges only once every discharge is trimmed to nothing, and all of them on Hold would let it go out (#819)
            # (nor is one with nothing to give in a grid event handed back while it takes that in: it was told so every other cycle, #1159)
            spare = [d for d in w.devices if d.config.device_id in waiting or (
                     (d.config.device_id in discharging or (x := res.wants.get(d.config.device_id)) is not None and x.mode is Mode.AUTO
                      and d.actual.soc is not None)
                     and res.reasons[d.config.device_id].startswith((EXPORT_REASON, EVENT_REASON)))]
            for d in free + spare:
                c = d.config.caps
                if ((d.config.device_id not in res.wants or d in spare) and Mode.CHARGE in c.supported_modes and c.max_charge_w > 0 and c.power_control
                        and _soc(d) < min(98, _full_at(d)) and "charge" not in w.load_blocks
                        # (trimmed to nothing first, and only then charged: straight from one to the other, a reading behind sends it back)
                        and d.commanded is not Mode.DISCHARGE):
                    chargers.append((d.config.device_id, max(0.0, d.actual.power_w or 0.0), c.max_charge_w,
                                     max(c.capacity_wh * (_full_at(d) - _soc(d)) / 100, 1.0)))
                    if d.release_pending and d.commanded is Mode.CHARGE:
                        held.add(d.config.device_id)
            # Those that follow the sun (zero-import, "solar only") have just been told to take in what is spare by the same reading: that
            # is left to them, or both took all of it, and both let it go again, for good (#1420)
            # (only what they are to take more: less is taken up by one on its own control, or shows in the next reading; and no more than
            # the total charge limit leaves them)
            takes_w = 0.0 if any(by_id[did].commanded is Mode.DISCHARGE for did in discharging) else sum(
                max(0.0, _more_in(by_id[did], x)) for did, x in res.wants.items() if by_id[did].actual.online and by_id[did].config.caps.power_control
                and did not in waiting and did not in discharging and (res.reasons[did] == "zero-import" or res.reasons[did].endswith((" (solar only)", " (grid + solar)"))))
            if S.charge_cap_w:
                takes_w = min(takes_w, max(0.0, S.charge_cap_w - sum(max(0.0, d.actual.power_w or 0.0) for d in w.devices if d.actual.online and d.commanded is Mode.CHARGE)))
            out_w = -w.grid_w - takes_w
            most = S.charge_cap_w
            if most is not None:
                # (what the others are told to charge is part of the same limit)
                most = max(0, most - sum(int(x.power_w if x.power_w is not None else by_id[did].config.caps.max_charge_w) for did, x in res.wants.items()
                                         if x.mode is Mode.CHARGE and by_id[did].controllable))
                by_self = better_alone(out_w - S.export_limit_w * PEAK_MARGIN - sum(discharging.values()) + sum(c[1] for c in chargers), most, chargers,
                                   held, {c[0] for c in chargers if by_id[c[0]].commanded is Mode.HOLD})
                chargers = [c for c in chargers if c[0] not in by_self]
                for did in by_self:
                    let_go(did, "export limit (own control)")
                    for figures in (discharging, commanded, turning):
                        figures.pop(did, None)
            # what a seller was raised by goes first: never another battery cut for it (#1347)
            above = {did: plus for did, plus in raised.items() if commanded.get(did)}
            asked_w = {did: p + above.get(did, 0.0) for did, p in commanded.items()}
            # (one slow to obey still gives what it was told before its last order: by that the two took turns every cycle, #1384)
            due = {did: float(max(0, w_due)) for did in discharging if (w_due := by_id[did].due_w) is not None}
            trims, charges = export_guard(-out_w, S.export_limit_w, discharging, chargers, asked_w, held, given_w, turning, most, due)
            if above and trims:
                cut_w = sum(asked_w[did] - p for did, p in trims.items())
                for did, plus in above.items():
                    less_w = min(plus, cut_w)
                    asked_w[did], cut_w = asked_w[did] - less_w, cut_w - less_w
                    res.wants[did] = replace(res.wants[did], power_w=int(asked_w[did]))
                trims, charges = export_guard(-out_w, S.export_limit_w, discharging, chargers, asked_w, held, given_w, turning, most, due)
            for did in filled - trims.keys():   # (counted for less than it is told: not told more until it gives that, #1377)
                set_w = _set_to(Mode.DISCHARGE, by_id[did])
                if res.wants[did].mode is Mode.DISCHARGE and (res.wants[did].power_w or 10 ** 9) > set_w:
                    trims[did] = set_w
            for did, p in trims.items():
                old = res.wants[did]
                if p < 2 * LEAST_W and needs_a_little(by_id[did].config.caps) and _stands(by_id[did]):
                    p = 0           # (started, it also stops the little it charges with in place of Hold: more than that room, #1419)
                res.wants[did] = replace(old, power_w=p) if p > 0 else Desired(Mode.HOLD)
                res.reasons[did] += " (trimmed for export limit)"
            for did, p in charges.items():
                res.wants[did] = Desired(Mode.CHARGE, p, target_soc=_full_at(by_id[did]))
                res.reasons[did] = "export limit"
            soaks = charges
            for did in waiting:
                if did in res.wants and sun_over(by_id[did]):
                    let_go(did, "export limit (own control)")       # (and nothing is sold meanwhile, or that would go into it as well)
                    for seller in sellers:
                        if (x := res.wants.get(seller)) is not None and x.mode is Mode.DISCHARGE:
                            res.wants[seller] = Desired(Mode.HOLD)
                            res.reasons[seller] += " (trimmed for export limit)"
                    break
            for did in [x for x in waiting if res.reasons.get(x, "").startswith(SALE_REASON)]:      # (the sale may be trimmed to nothing by now, #1407)
                if not leaves(sold(), True):
                    del res.wants[did], res.reasons[did]
                    off_the_load(by_id[did])

    # ---- 4b. hold charge back: a battery kept as reserve, and everything during cheap-rate hours
    def others_have_charge(margin: int) -> bool:
        # (charge it can give now: not one protecting itself, nor what its own backup reserve keeps, #1152)
        return any(o.config.extra.get("role") != "reserve" and o.actual.online and not o.out and o.actual.soc is not None
                   and o.actual.soc > max(_floor(o.config.caps, w), o.kept_pct) + SOC_MARGIN + margin for o in w.devices)

    # Batteries told to charge from the grid (a goal, a schedule, paid import; not from spare solar): on its own control another
    # battery sees that charging as the house's use and gives it its own energy, which only goes round with the losses (#821)
    # (nor, with peak shaving, when the import limit leaves nothing to charge with: the house needs the others to stay under it)
    # All that a battery told to charge takes is shared out again under the limit, what comes from its own panels too: left out here,
    # its own sun was taken off the limit (#1035). One charging from its panels by itself is not in the sharing, and gives no room.
    # Sun that a full inverter cannot pass on goes into its battery whatever that is told: it is no room for the others (#1415).
    told_in = [x for x in w.devices if x.actual.online and (y := res.wants.get(x.config.device_id)) is not None and y.mode is Mode.CHARGE]
    stays_w = {x.config.device_id: w_in for x in told_in if x.config.caps.power_control and (w_in := _own_in(x) - _stored_sun(x)) > DRIFT_W}
    panels_w = sum(_own_in(x) - stays_w.get(x.config.device_id, 0.0) for x in told_in)
    def asked_in(did: str) -> float:
        x = res.wants[did]
        return float(x.power_w if x.power_w is not None else by_id[did].config.caps.max_charge_w)
    # (the total limit is about what they are told)
    ceiling_w = charge_ceiling(S.charge_cap_w and max(1, int(S.charge_cap_w - sum(min(own, asked_in(did)) for did, own in stays_w.items()))), S.import_limit_w,
                               w.grid_w if w.grid_fresh else None, online_net + panels_w)   # (old: the limit itself)
    # Less room is kept to at once, more of it is taken up half at a time: a meter one reading behind shows room that the batteries'
    # last change has already used (or room that is gone), and taking all of it swings the charging up and down for good (#823)
    told = sum(max(0.0, (d.actual.set_power_w if d.actual.set_power_w is not None else max(0.0, d.actual.power_w or 0.0)) - stays_w.get(d.config.device_id, 0.0))
               for d in w.devices if d.actual.online and d.commanded is Mode.CHARGE)
    # (not beside a battery that takes no power setting: it starts only with room for all of its power, which half never is)
    whole = any(x.mode is Mode.CHARGE and not by_id[did].config.caps.power_control for did, x in res.wants.items())
    if ceiling_w is not None and S.import_limit_w and told > 0 and ceiling_w > told + 20 and not whole:
        ceiling_w = int(told + (ceiling_w - told) / 2)
    def within_limits() -> dict[str, Desired]:
        # (what the user asked of a battery by hand comes before what is worked out for the others, #926; with the same priority number a
        # schedule, a goal or the backup reserve does too: not whichever battery was added first, #1376)
        asks = dict(res.wants)
        for did, own in stays_w.items():
            if (x := asks.get(did)) is not None and x.mode is Mode.CHARGE:      # (only what it is to take beyond its own sun is shared out)
                asks[did] = replace(x, power_w=max(0, int(asked_in(did) - own)))
        out = apply_totals({k: (v, by_id[k].config.caps, (res.reasons[k] != "manual override", by_id[k].config.priority, not res.reasons[k].startswith(ASKED_REASONS)))
                            for k, v in asks.items()}, ceiling_w, S.discharge_cap_w)
        for did, own in stays_w.items():
            if (x := res.wants.get(did)) is not None and x.mode is Mode.CHARGE:
                out[did] = replace(x, power_w=min(int(asked_in(did)), int(own) + (out[did].power_w or 0 if out[did].mode is Mode.CHARGE else 0)))
        return out
    # One whose commands are counted, charged and held in turn as a hob near the limit goes on and off, stays held for a while (#1388)
    for did, x in list(res.wants.items()):
        d = by_id[did]
        if x.mode is Mode.CHARGE and d.flaps and d.commanded is Mode.HOLD and d.held_why.endswith(NO_ROOM) and d.held_why.split(" (")[0] == res.reasons[did].split(" (")[0]:
            res.wants[did], res.reasons[did] = Desired(Mode.HOLD, None, x.target_soc, x.reserve_soc), d.held_why
    # (one that takes all of its power or none, and has no room for that whatever the others do, buys nothing: they were held for it, #1423)
    def can_start(d: DevIn) -> bool:
        return d.config.caps.power_control or ceiling_w is None or d.commanded is Mode.CHARGE or d.config.caps.max_charge_w <= ceiling_w
    buying = (not S.peak_shaving or ceiling_w is None or ceiling_w >= SOLAR_START_W) and any(x.mode is Mode.CHARGE and (x.power_w is None or x.power_w > 0) and can_start(by_id[did])
                 and (did in goal_src and goal_src[did] != "solar" or did in entries and entries[did].source != "solar"
                      or res.reasons[did].startswith((PAID_REASON, FREE_REASON, "backup reserve"))) for did, x in res.wants.items())
    # what the house and every battery told to charge take, less the sun: with this much to buy, own sun is no reason to give any (and
    # what they take is what the limits leave them, #1378; what one puts away of its own panels' sun never passes the meter, #1418)
    charging = any(x.mode is Mode.CHARGE for x in res.wants.values())
    to_buy = alone if alone is None or not charging else alone + sum(max(0.0, (x.power_w if x.power_w is not None else by_id[did].config.caps.max_charge_w) - _own_in(by_id[did]))
                                                                     for did, x in within_limits().items() if x.mode is Mode.CHARGE)
    # (what they take is more than the spare solar: none of it is left to go out while the others are held)
    bought = to_buy if buying else None
    # (not at a dear price, with neither a dearer one coming nor anything lost by refilling: there it had better run the house)
    worth_keeping = (w.price_now is None or w.price_later_max is None or w.buyback_price is None
                     or w.price_later_max * 0.9 > w.price_now or w.price_now * 0.9 <= w.buyback_price)

    for d in w.devices:
        did, caps = d.config.device_id, d.config.caps
        # (a little sun is no reason to let it empty itself into the car, #927)
        solar_about = sun_about(d) and not (w.dispatching and feeds_load(d))
        if (paid and did not in res.wants and d.controllable and d.actual.online and Mode.HOLD in caps.supported_modes and not w.grid_event
                and _topped(d) and (not solar_about or to_buy is not None and to_buy >= (-50 if d.release_pending else 50))):
            # full while importing pays: on its own control it gave the house its charge, at a loss, and was filled again a minute
            # later, over and over, with the batteries under one limit taking turns (#1177)
            res.wants[did], res.reasons[did] = Desired(Mode.HOLD), f"{because}: full, and held so that the house uses the grid"
            continue
        used = solar_about and sun_used(d, before if bought is None else bought)
        dull = not solar_about or used and w.day_plan is not None       # (the plan knows of sun still to come, that a full battery could not take)
        if (did in res.wants or did in freed or not d.controllable or not d.actual.online
                or Mode.HOLD not in caps.supported_modes and not (buying and needs_a_little(caps))
                or solar_about and not used and (bought is None or bought < (-50 if d.release_pending else 50)) or w.grid_event):     # during a grid event stored energy is meant to be used, not held
            continue
        if sun_over(d):
            freed.add(did)
            continue
        (ceiling, keeps), soc = _ceiling(w, did), d.actual.soc
        if (not solar_about and ceiling is not None and w.cheap_now and soc is not None
                and (soc >= ceiling and (d.actual.power_w or 0) > 50 or d.release_pending and soc >= ceiling - SOC_MARGIN)):
            # It is charging itself from the cheap rate (its own time-of-use setting): stop at the room-for-solar level.
            res.wants[did], res.reasons[did] = Desired(Mode.HOLD), f"stopped at {ceiling}% to leave room for {keeps}"
            continue
        if not solar_about and w.dispatching and d.actual.soc is not None and _by_itself(d) <= 50:
            # the car charges at the cheap rate, and so does the house: keep the stored energy for when it is dear again (a battery
            # charging itself, from its own cheap-rate setting or its panels, is left to it: Hold would stop that)
            res.wants[did], res.reasons[did] = Desired(Mode.HOLD), f"held: {DISPATCH_REASON}"
            continue
        # (one charging from the grid by itself, a plan in its own app, gives nothing to keep: held, its charge would end, #1409)
        if d.commanded in (None, Mode.AUTO) and meter_net_w(d.actual) > 50 and (before is None or before > 50):
            continue
        # A reserve battery already being held is released a little later than it is taken (no flapping at the edge).
        if (not solar_about or used) and d.config.extra.get("role") == "reserve" and others_have_charge(1 if d.release_pending else 3):
            res.wants[did], res.reasons[did] = Desired(Mode.HOLD), "kept in reserve while other batteries have charge"
        elif dull and S.save_for_peak and w.cheap_now:
            res.wants[did], res.reasons[did] = Desired(Mode.HOLD), "saving charge for peak-rate hours"
        elif (dull and S.hold_for_dearer and Mode.HOLD in caps.supported_modes
              and (w.day_plan.hold_now or d.commanded is Mode.HOLD and w.day_plan.hold_on if w.day_plan is not None
                   else hold_for_dearer(w.price_now, w.price_later_max))
              and d.actual.soc is not None and d.actual.soc > caps.min_soc + 5):
            # not while solar is charging it (Hold would stop that): `dull`; with a day plan, when the stored energy is planned for dearer
            # half-hours later, else when a clearly dearer price is coming within hours
            res.wants[did], res.reasons[did] = Desired(Mode.HOLD), "saving charge for dearer hours later" + (" (planned)" if w.day_plan is not None else "")
        elif ((d.actual.pv_w or 0) < 100 or used) and soc is not None and soc > caps.min_soc:      # (below a raised reserve all the more)
            if did in settled and (d.actual.pv_w or 0) < 100:
                # at its goal with nothing cheaper before the deadline: what it gave the house would be bought back at this
                # price or more, with the losses, and it would start and stop all night (with its own panels: they bring it back)
                res.wants[did], res.reasons[did] = Desired(Mode.HOLD), "held: its goal would only buy the charge back at this price or more"
            elif buying and worth_keeping:
                res.wants[did], res.reasons[did] = Desired(Mode.HOLD), "held: another battery is charging from the grid, and would take it from this one"

    # One whose commands are counted stays held for a while once that comes and goes: a hob going on and off at the power another battery
    # sells had it held and let go twice a minute, and its commands for the day were gone in two hours (#1387)
    for d in w.devices:
        did = d.config.device_id
        if (d.flaps and d.held_why.startswith(OWN_HOLDS) and did != zero and d.commanded is Mode.HOLD and did not in res.wants and did not in freed and d.controllable and d.actual.online
                and not w.grid_event and not w.backup_active and 3 * (d.actual.pv_w or 0) < d.config.caps.max_charge_w):
            res.wants[did], res.reasons[did] = Desired(Mode.HOLD), d.held_why

    # One that cannot be held is charged with as little as it takes instead, while another one buys: on its own control it emptied itself
    # into that one (#1403)
    for did, x in list(res.wants.items()):
        if (x.mode is Mode.HOLD and buying and needs_a_little(by_id[did].config.caps) and by_id[did].actual.soc is not None and not w.grid_event
                and "charge" not in w.load_blocks):         # (the user's rule: nothing is charged now, #1426)
            res.wants[did] = Desired(Mode.CHARGE, LEAST_W)
            res.reasons[did] += A_LITTLE

    # One that takes no power charges at all of it, or not at all: with no room for that under the limits it would stand still. On its own
    # control it takes in the spare solar instead (and helps the house over its import limit, below, #1414)
    limited = within_limits()
    no_room = {did for did, x in limited.items() if res.wants[did].mode is Mode.CHARGE and not by_id[did].config.caps.power_control
               and res.reasons[did] != "manual override" and (x.mode is Mode.HOLD or by_id[did].lately_let_go and by_id[did].commanded in (None, Mode.AUTO))}
    # (the same for a schedule that is to charge it from solar only: held, it stores its own panels' sun and no other)
    for did in [*no_room, *(x for x in entries if x in res.wants and res.reasons[x].endswith(" (solar only)")
                                                 and not (by_id[x].config.caps.power_control and Mode.CHARGE in by_id[x].config.caps.supported_modes))]:
        d = by_id[did]
        if alone is not None and alone - _stored_sun(d) < (-SOLAR_START_W if d.commanded is Mode.HOLD else -20) and (d.actual.soc or 0) < _full_at(d):
            let_go(did, res.reasons[did] + (" (from spare solar, on its own control: the power limits in Settings leave no room for its full power)" if did in no_room
                                            else " (on its own control while there is some to spare)"))
            no_room.discard(did)

    # ---- 4c. peak shaving: one that takes no order to discharge helps when it is let go, so it is not held back by our own choice while the
    # house would be over its limit with it standing still (#1383). The same where the total discharge limit leaves less to tell than that takes.
    if S.peak_shaving and S.import_limit_w and w.grid_w is not None and w.grid_fresh and "discharge" not in w.load_blocks:
        told_out = {did: x for did, x in limited.items() if x.mode is Mode.DISCHARGE and did in res.wants}
        drawn_w = w.grid_w - told_to_charge() - sum(_can_give(by_id[did], x.power_w) + min(0.0, by_id[did].actual.power_w or 0.0)
                                                    for did, x in told_out.items() if by_id[did].actual.online)
        may_tell_w = max(0.0, S.discharge_cap_w - sum(float(x.power_w if x.power_w is not None else by_id[did].config.caps.max_discharge_w)
                                                      for did, x in told_out.items())) if S.discharge_cap_w else None
        helps = [did for did, x in res.wants.items() if (d := by_id[did]).actual.online and d.controllable and d.actual.soc is not None and not _spent(d)
                 and d.actual.soc > _floor(d.config.caps, w) + SOC_MARGIN and (Mode.DISCHARGE not in d.config.caps.supported_modes or may_tell_w is not None)
                 and (did in no_room or x.mode is Mode.DISCHARGE and limited[did].mode is Mode.HOLD and res.reasons[did] != "manual override"      # (#1417)
                      or x.mode is Mode.HOLD and res.reasons[did].startswith(OWN_HOLDS) and res.reasons[did] != LOAD_REASON)]
        gives_w = {did: max(0.0, -(by_id[did].actual.power_w or 0.0)) for did in helps}
        drawn_w += sum(gives_w.values())            # (with all of them standing still)
        if may_tell_w:      # (one that runs the house by itself is told to, next, and that is part of the limit)
            may_tell_w = max(0.0, may_tell_w - sum(max(0.0, -(d.actual.power_w or 0.0)) for d in w.devices if d.actual.online and d.controllable
                                                   and d.config.device_id not in res.wants and Mode.DISCHARGE in d.config.caps.supported_modes))
        for did in helps:
            d, c = by_id[did], by_id[did].config.caps
            is_held, takes_it = d.commanded is Mode.HOLD, Mode.DISCHARGE in c.supported_modes
            if drawn_w > S.import_limit_w * (1 if is_held else PEAK_MARGIN) + (may_tell_w or 0.0) * takes_it:
                let_go(did, "peak shaving (own control)")
                drawn_w -= c.max_discharge_w if is_held else gives_w[did]         # (the next one only when that cannot be enough)
                if not takes_it:
                    res.let_go.add(did)
            elif d.lately_let_go and not takes_it:
                # it stays so for a while: many of these have a cloud with a daily number of commands, which a hob going on and off at
                # the limit used up in two hours
                let_go(did, "peak shaving (own control)")
                drawn_w -= gives_w[did]

    # ---- 5. hand back batteries we forced earlier and nothing wants any more
    for d in w.devices:
        did = d.config.device_id
        if did not in res.wants and d.release_pending:
            res.wants[did], res.reasons[did] = Desired(Mode.AUTO), "handing back to the battery"

    # ---- 6. overall caps across everything combined
    asked = dict(res.wants)
    res.wants.update(within_limits())

    # cut to next to nothing by those limits: not worth starting, and it would start and stop as the house's use moves a little
    for did, x in res.wants.items():
        if (x.mode is Mode.CHARGE and x.power_w is not None and x.power_w < SOLAR_START_W and by_id[did].commanded is not Mode.CHARGE
                and (asked[did].power_w is None or cast(int, asked[did].power_w) >= SOLAR_START_W) and Mode.HOLD in by_id[did].config.caps.supported_modes):
            res.wants[did] = Desired(Mode.HOLD, None, x.target_soc, x.reserve_soc)
    for did, x in res.wants.items():              # said, or it looks as if HomePower does not do what it was told
        want, limits = asked[did], by_id[did].config.caps
        most = limits.max_charge_w if want.mode is Mode.CHARGE else limits.max_discharge_w
        if x.mode is not want.mode:
            res.reasons[did] += NO_ROOM
        elif (res.reasons[did] == "manual override" or did in entries) and x.power_w is not None and x.power_w < min(most, most if want.power_w is None else want.power_w):
            res.reasons[did] += " (less than asked: the power limits in Settings)"

    # ---- 6b. a cold battery is charged gently, or held (core/cold.py); never above the charging it offers now. Not charging
    # that keeps export under the export limit: less of it would put export over the limit (the battery's own protection
    # still limits a cold battery)
    for did in list(res.wants):
        if res.reasons.get(did) == "export limit":
            continue
        want, note = cold_limit(res.wants[did], by_id[did].actual, by_id[did].config.caps)
        if note and by_id[did].heats and (ask := heat_note(by_id[did].actual)):
            want, note = res.wants[did], ask
            res.heating.add(did)
        if note:
            res.wants[did] = want
            res.reasons[did] = f"{res.reasons.get(did, '')} ({note})".strip()

    # ---- 7. never an instruction the battery cannot carry out. The limits above stop charging and discharging with Hold, and a
    # battery set up from Home Assistant entities may have no Hold: it is left to its own control instead (or to nothing).
    # (Not while another one sells: there it took in all that one sent out, and is charged a little instead, as in 1b, #1404.)
    still_w = sold()
    for did in list(res.wants):
        d = by_id[did]
        caps, own_sun = d.config.caps, d.actual.pv_w or 0
        mode = res.wants[did].mode
        if mode in caps.supported_modes:
            continue
        if (mode is Mode.HOLD and needs_a_little(caps) and d.actual.online and d.actual.soc is not None and d.actual.soc < _full_at(d)
                and "charge" not in w.load_blocks and (own_sun < 100 or own_sun < OWN_SUN_ROOM * caps.max_discharge_w)
                and still_w > 0 and leaves(still_w, d.commanded is Mode.CHARGE)
                and (cold := cold_limit(Desired(Mode.CHARGE, LEAST_W), d.actual, caps)[0]).mode is Mode.CHARGE):      # (nor below 0 °C, #1425)
            res.wants[did] = cold
            res.reasons[did] += A_LITTLE
            continue
        if Mode.AUTO in caps.supported_modes:
            res.wants[did] = Desired(Mode.AUTO)
            res.reasons[did] = f"{res.reasons.get(did, '')} (it cannot {mode.value}: left to its own control)".strip()
        else:
            del res.wants[did]
            res.reasons.pop(did, None)
            res.guard_held.pop(did, None)
    return res
