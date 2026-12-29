"""Where the energy already stored is worth most (HA-free): running the house in the dearest half-hours, or exporting in the
best-paid ones, between now and the cheapest coming import price (when refilling is cheap again).

Every half-hour offers two uses for stored energy: covering the house's usual load there (worth that half-hour's import
price) and, beyond the load, exporting at the batteries' power up to the export limit (worth the export price). The uses are taken best-paid
first while energy lasts, and only while a use is worth more than buying the energy back later (the cheapest coming price
divided by the round trip, plus battery wear). Exporting in a half-hour also uses the battery for the house there first,
because a battery always covers the house before anything reaches the grid.

What it decides for now:
  * export: the power to send out now (0 = none: a better-paid half-hour is coming, or it does not pay);
  * hold: keep the stored energy now (the house is better run from the grid at this price: the energy earns more later).
Charging stays with goals and schedules; this plans the other half of the day."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from .rates import Slot

ROUND_TRIP = 0.85             # energy back out of a battery for each unit put in, until its own is measured
CHARGE_EFF = 0.9              # what is left of a kWh of spare solar once it has been stored
DEFAULT_LOAD_W = 400.0        # the house's draw where its usual use has not been learned yet
MIN_CHUNK_WH = 10.0
NO_REFILL_SHARE = 0.5         # nothing charges from the grid: sold only for more than this share of the average price (measured on 120 days of
#                               real Agile prices: 0.5 to 0.8 alike, up to 11 pounds better than by the cheapest price; #914)
NOW_FIRST = 1.002             # selling now counts for this much more than later: no stopping and starting between equals
BASE_HORIZON_H = 24.0         # how far ahead the plan looks at least (where prices are known)
MAX_HORIZON_H = 48.0          # and at most, when tomorrow's prices are out and nothing refills the batteries from the grid sooner


def plan_horizon_h(now: datetime, refills: list[datetime], grid_schedules: bool) -> float:
    """How far ahead the day plan may look. The plan values stored energy against the cheapest price before its end, as if the
    batteries were refilled there; a goal or a charge schedule refills them at its own time, so the plan must not look past the
    first one to a cheaper price later (it would sell energy that the goal then buys back dearer). So: 24 hours while a charge
    schedule exists, else up to the first grid-charging goal's deadline (never less than 24 hours, never more than 48)."""
    if grid_schedules:
        return BASE_HORIZON_H
    ahead = [(r.astimezone(timezone.utc) - now.astimezone(timezone.utc)).total_seconds() / 3600 for r in refills if r > now]   # real hours
    first = min(ahead, default=MAX_HORIZON_H)
    return max(BASE_HORIZON_H, min(MAX_HORIZON_H, first))


@dataclass(slots=True)
class PlanSlot:
    start: datetime
    end: datetime
    import_price: float
    export_price: float | None
    load_wh: float
    house_wh: float = 0.0      # stored energy planned to run the house here
    export_wh: float = 0.0     # stored energy planned to go out to the grid here

    @property
    def hours(self) -> float:
        return (self.end - self.start).total_seconds() / 3600

    def as_dict(self) -> dict[str, Any]:
        return {"start": self.start.isoformat(), "end": self.end.isoformat(), "import": self.import_price, "export": self.export_price,
                "load_wh": round(self.load_wh), "house_wh": round(self.house_wh), "export_wh": round(self.export_wh)}


@dataclass(slots=True)
class DayPlan:
    slots: list[PlanSlot] = field(default_factory=list)
    until: datetime | None = None      # the cheapest coming import slot: the plan covers the time up to it
    budget_wh: float = 0.0
    threshold: float = 0.0             # a kWh must be worth more than this to be used (buying it back, losses, wear)
    sell_above: float = 0.0            # and more than this to be sold (higher where nothing charges the batteries from the grid)
    export_now_w: int = 0
    hold_now: bool = False
    hold_on: bool = False              # the same for a battery that is held already: let go a good deal later than it is held (#1158)
    room_wh: float | None = None       # what more stored energy could still earn clearly more with than going out now (None: selling now does not pay)
    horizon_h: float = BASE_HORIZON_H   # how far ahead it looked (more than 24 h when tomorrow's prices are known)

    @property
    def export_wh(self) -> float:
        """Everything planned to go out to the grid."""
        return sum(s.export_wh for s in self.slots)

    @property
    def to_sell_wh(self) -> float:
        """The stored energy there is to sell: all of it but what runs the house where buying costs more than selling pays now.
        Unlike `export_wh` not only what fits in the half-hours with a known export price: a price sensor without prices ahead
        gives just the current one, of which minutes may be left."""
        sells_at = self.slots[0].export_price if self.slots else None
        if sells_at is None:
            return self.export_wh
        return max(self.export_wh, self.budget_wh - sum(s.house_wh for s in self.slots if s.import_price > sells_at))

    @property
    def used_wh(self) -> float:
        return sum(s.house_wh + s.export_wh for s in self.slots)

    def as_dict(self) -> dict[str, Any]:
        return {"until": self.until.isoformat() if self.until else None, "budget_wh": round(self.budget_wh), "used_wh": round(self.used_wh),
                "threshold": round(self.threshold, 4), "export_now_w": self.export_now_w, "hold_now": self.hold_now, "horizon_h": self.horizon_h,
                "slots": [s.as_dict() for s in self.slots]}


def _export_value(p: PlanSlot, house_cap_w: float, export_max_w: float, out_cap_w: float) -> float:
    """What a stored kWh earns by exporting in this half-hour. Exporting means running the house first: where buying is cheaper
    than the export price, that part earns less, so a half-hour with little of it is better than one with much (#727)."""
    price = p.export_price or 0.0
    house = min(p.load_wh, house_cap_w * p.hours)
    out = min(export_max_w * p.hours - house, out_cap_w * p.hours)
    if out <= 0 or p.import_price >= price:
        return price                    # (a dearer half-hour's house use is taken before its export, on its own)
    return (house * p.import_price + out * price) / (house + out)


def plan_day(now: datetime, import_slots: list[Slot], export_price_at: Callable[[datetime], float | None] | None,
             usage_wh: Callable[[datetime, float], float | None] | None, budget_wh: float, export_max_w: float,
             wear: float = 0.0, horizon_h: float = 24.0, discharge_max_w: float | None = None,
             export_limit_w: float | None = None, round_trip: float = ROUND_TRIP, refill: bool = True) -> DayPlan | None:
    """`import_slots`: price slots (main units) covering at least now..now+horizon. `export_max_w`: the discharge power of the
    batteries that can be told to export; `discharge_max_w`: of all the batteries (what can run the house; None = no limit).
    `export_limit_w`: the house's export limit (None = none, 0 = no export at all): what can go out to the grid in a half-hour beyond the house's
    load, whatever the batteries' power, so a limited half-hour is not given more energy than can leave (#686). `round_trip`: the
    batteries' own, where it has been measured (#880). `refill`: something charges the batteries from the grid; if not, what is
    sold is not bought back at the cheapest price, and must earn at least NO_REFILL_SHARE of the average one (#914).
    Returns None without enough prices to plan."""
    house_cap_w = float("inf") if discharge_max_w is None else max(0.0, discharge_max_w)
    out_cap_w = float("inf") if export_limit_w is None else max(0.0, float(export_limit_w))
    now_u = now.astimezone(timezone.utc)
    ahead = sorted((s for s in import_slots if s.end > now_u and s.start < now_u + timedelta(hours=horizon_h)), key=lambda s: s.start)
    if len(ahead) < 2:
        return None
    cheapest = min(ahead, key=lambda s: (s.price, s.start))
    plan = DayPlan(until=cheapest.start if cheapest.start > now_u else now_u, budget_wh=max(0.0, budget_wh),
                   threshold=max(0.0, cheapest.price) / round_trip + max(0.0, wear), horizon_h=horizon_h)
    plan.sell_above = plan.threshold
    if not refill:
        spans = [(s.end - s.start).total_seconds() for s in ahead]
        plan.sell_above = max(plan.threshold, NO_REFILL_SHARE * sum(s.price * h for s, h in zip(ahead, spans)) / sum(spans))
    for s in ahead:
        if s is cheapest:
            break                                  # from here refilling is cheapest: the plan covers the time before it
        lo, hi = max(s.start, now_u), s.end
        hours = (hi - lo).total_seconds() / 3600
        if hours <= 0:
            continue
        local = lo.astimezone(now.tzinfo) if now.tzinfo else lo
        load = usage_wh(local, hours) if usage_wh else None
        load = DEFAULT_LOAD_W * hours if load is None or load != load or load < 0 else load
        exp = export_price_at(lo) if export_price_at else None
        plan.slots.append(PlanSlot(lo, hi, s.price, exp, load))
    if not plan.slots:
        return plan
    # the uses, best-paid first: (value per kWh, slot index, kind)
    uses = []
    for i, p in enumerate(plan.slots):
        uses.append((p.import_price, i, "house"))
        if p.export_price is not None and export_max_w > 0:
            # (as good as later: now. The same export price all day is worth the same in every half-hour but for the rounding of the
            # sums, and selling stopped and started on that, #820)
            uses.append((_export_value(p, house_cap_w, export_max_w, out_cap_w) * (NOW_FIRST if i == 0 else 1.0), i, "export"))
    uses.sort(key=lambda u: (-u[0], u[1], u[2] != "house"))
    left = plan.budget_wh
    for value, i, kind in uses:
        if left < MIN_CHUNK_WH or value <= plan.threshold:
            break
        if kind == "export" and value <= plan.sell_above:
            continue
        p = plan.slots[i]
        hours = p.hours
        house_room = max(0.0, min(p.load_wh, house_cap_w * hours) - p.house_wh)   # the batteries cannot run more than their power
        if kind == "house":
            take = min(left, house_room)
            p.house_wh += take
            left -= take
        else:
            house = min(left, house_room)            # the house is covered first: exporting here means running it too
            out = min(left - house, max(0.0, export_max_w * hours - p.house_wh - house - p.export_wh),
                      max(0.0, out_cap_w * hours - p.export_wh))
            # only when something goes out, and the two together beat refilling: otherwise this would only run the house in a
            # half-hour where buying is cheaper than refilling (the batteries' power all taken by the house, or nothing left)
            if out <= 1e-6 or house * p.import_price + out * (p.export_price or 0.0) <= plan.threshold * (house + out):
                continue
            p.house_wh += house
            p.export_wh += out
            left -= house + out
    sells_at = plan.slots[0].export_price
    if sells_at is not None and export_max_w > 0 and sells_at > plan.sell_above:
        plan.room_wh = sum(max(0.0, min(p.load_wh, house_cap_w * p.hours) - p.house_wh) for p in plan.slots if p.import_price * CHARGE_EFF > sells_at)
        plan.room_wh += sum(max(0.0, min(export_max_w * p.hours - p.house_wh, out_cap_w * p.hours) - p.export_wh) for p in plan.slots[1:]
                            if p.export_price is not None and _export_value(p, house_cap_w, export_max_w, out_cap_w) * CHARGE_EFF > sells_at)
    # What to do now is read as shares of the current half-hour, not amounts, so the last seconds of a half-hour (tiny amounts)
    # decide the same as the rest of it and nothing is switched off and on again at every half-hour.
    first = plan.slots[0]
    hours = first.hours
    if first.export_wh > 1e-6 and hours > 0:
        plan.export_now_w = int(round(min(export_max_w, (first.house_wh + first.export_wh) / hours)))
    coverable = min(first.load_wh, house_cap_w * hours)           # what the batteries could run here at most
    # held for what is planned later; the last of it, planned for this very half-hour, is not kept back until its end
    later = coverable > 0 and plan.used_wh - first.house_wh - first.export_wh >= MIN_CHUNK_WH
    plan.hold_now, plan.hold_on = (later and first.house_wh < share * coverable for share in (0.5, 0.75))
    return plan
