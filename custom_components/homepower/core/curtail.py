"""Limiting plug-in solar output when exporting it does harm (#498). HA-free.

Optional, off by default (Settings > 'Limit plug-in solar output'). A solar inverter with no battery (an APsystems EZ1, Hoymiles
through OpenDTU, a Zendure SolarFlow with no battery pack, or any inverter whose output limit Home Assistant shows as a number entity) is turned down only while:

  * the export price is below zero (exporting costs money), or
  * export is over the export limit set in Settings,

and only by what is still exported after the batteries have taken what they can: the grid reading is what is left, so a
battery soaking up the solar leaves nothing to cut. A cut waits for the excess to be seen on two checks in a row (the batteries'
own control gets its turn first), and the limit goes back up step by step as the house takes more (a battery on its own control
that gives the house what it takes hides it from the grid reading: its discharge counts, #1055) or the batteries have room,
then back to the user's own limit when there is no reason left, on a pause, in a test run, with the setting off and when
HomePower stops.

Wear: some inverters keep the limit in flash or EEPROM (older EZ1 firmware; Hoymiles' persistent limit, which HomePower never
uses), so a limit is changed at most once per check, and only when it moves by MIN_STEP_W or MIN_STEP_PCT of the inverter's
size. A limit the user changes while HomePower holds it is theirs: it is left alone and not put back.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

CUT_OVER_W = 30.0            # export this far over what is allowed: cut
RAISE_UNDER_W = 150.0        # export this far under what is allowed (or importing): raise again
CONFIRM_CHECKS = 2           # the excess seen on this many checks in a row before the first cut
MIN_STEP_W = 25.0
MIN_STEP_PCT = 3.0           # (of the inverter's most output)
OURS_TOL_W = 10.0
OURS_TOL_PCT = 2.0
EVERY_S = 30.0               # how often the limits are looked at
ROOM_STEP_W = 500.0          # what it goes up by at most in one check for a battery to store
ROOM_AFTER_S = 600.0         # not for this long after a cut: that battery may not take it in after all
SETTLE_S = 300.0             # how long an inverter (or its integration) may still show the limit it had before the last one sent


class CurtailError(Exception):
    """An output limit that cannot be read or set: said in the log, the meter left alone."""


@dataclass
class Held:
    base: float | None       # the user's own limit, put back afterwards (None: it had none HomePower could read: its most)
    set_to: float            # what HomePower set


def held_from(v: Any) -> Held | None:
    try:
        set_to = float(v["set_to"])
        base = None if v.get("base") is None else float(v["base"])
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    ok = set_to == set_to and 0 <= set_to < 1e6 and (base is None or (base == base and 0 <= base < 1e6))
    return Held(base, set_to) if ok else None


def held_dump(held: dict[str, Held]) -> dict[str, dict[str, float | None]]:
    return {k: {"base": h.base, "set_to": h.set_to} for k, h in held.items()}


def sent_from(v: Any) -> tuple[float, None, Held | None] | None:
    """A limit sent before a restart and not shown by then: (the limit it showed, when: not known, held if it was put back)."""
    try:
        before = float(v["before"])
    except (KeyError, TypeError, ValueError):
        return None
    return (before, None, held_from(v.get("held"))) if 0 <= before < 1e6 else None


@dataclass
class Inverter:
    id: str
    limit_w: float | None    # its limit now (None: not readable)
    min_w: float             # the lowest limit it takes
    max_w: float             # its most output (the highest limit)
    solar_w: float | None    # what it gives now
    step: float = 0.0        # the steps its limit goes in (W), where they are known


def step_w(inv: Inverter) -> float:
    return max(MIN_STEP_W, inv.max_w * MIN_STEP_PCT / 100, inv.step)


def is_ours(inv: Inverter, h: Held) -> bool:
    return inv.limit_w is None or abs(inv.limit_w - h.set_to) <= max(OURS_TOL_W, inv.max_w * OURS_TOL_PCT / 100, inv.step / 2 + 1)


def allowance(active: bool, export_price: float | None, export_limit_w: int | None) -> float | None:
    """How much may be exported now before solar is cut (W), or None: no reason to cut at all."""
    if not active:
        return None
    if export_price is not None and export_price < 0:
        return 0.0
    return float(export_limit_w) if export_limit_w else None


def reason(export_price: float | None, export_limit_w: int | None) -> str:
    return "exporting costs money" if export_price is not None and export_price < 0 else f"over the export limit ({export_limit_w} W)"


def reason_code(export_price: float | None) -> str:
    """The reason for the panel, which says it in the user's language: 'price' or 'limit'."""
    return "price" if export_price is not None and export_price < 0 else "limit"


def back_to(inv: Inverter, h: Held) -> float:
    return h.base if h.base is not None else inv.max_w


def battery_use(power_w: float | None, soc: float | None, full_pct: float, max_charge_w: float, may_store: bool) -> float:
    """What a battery on its own control would do with more sun: give the house less of its own, and store some, a step at a time."""
    if power_w is None:
        return 0.0
    room = may_store and soc is not None and soc <= full_pct - 5
    return max(0.0, -power_w) + (min(ROOM_STEP_W, max(0.0, max_charge_w - max(0.0, power_w))) if room else 0.0)


def decide(allow: float | None, grid_w: float | None, inverters: list[Inverter], held: dict[str, Held],
           over: int, unmet_w: float = 0.0) -> tuple[list[tuple[str, float]], dict[str, Held], int]:
    """One check: (the limits to set now, meter id -> W; what is held afterwards; the checks in a row with too much export).
    `unmet_w`: what more sun would be used for, though the grid reading does not show it (`battery_use`).
    A limit that is set is held before it is sent: the caller puts back what was held when sending fails."""
    held = dict(held)
    by_id = {i.id: i for i in inverters}
    for mid in [m for m, h in held.items() if m in by_id and not is_ours(by_id[m], h)]:
        held.pop(mid)                                      # changed by the user meanwhile: theirs, not put back
    actions: list[tuple[str, float]] = []
    if allow is None:                                      # no reason (or the setting off, paused...): everything goes back
        for mid, h in list(held.items()):
            if mid in by_id:
                actions.append((mid, back_to(by_id[mid], h)))
                held.pop(mid)
        return actions, held, 0
    if grid_w is None:
        return actions, held, over                         # no grid reading: nothing changes until there is one
    excess = -grid_w - allow
    if excess > CUT_OVER_W:
        over += 1
        if over < CONFIRM_CHECKS:
            return actions, held, over
        left = excess
        for inv in sorted(inverters, key=lambda i: -(i.solar_w or 0.0)):
            if left <= 0 or inv.max_w <= 0:
                continue
            was = held.get(inv.id)
            cap = was.set_to if was is not None else (inv.limit_w if inv.limit_w is not None else inv.max_w)
            giving = cap if inv.solar_w is None else min(cap, max(0.0, inv.solar_w))     # (no reading: as if at its limit)
            target = max(inv.min_w, giving - left)
            if cap - target < step_w(inv):
                continue                                   # (too small a change, or at its lowest already)
            held[inv.id] = Held(was.base if was is not None else inv.limit_w, round(target))
            actions.append((inv.id, round(target)))
            left -= max(0.0, giving - target)
        return actions, held, over
    if excess - unmet_w < -RAISE_UNDER_W:
        room = unmet_w - excess - RAISE_UNDER_W / 2
        for mid, h in list(held.items()):
            one = by_id.get(mid)
            if one is None or room <= 0:
                continue
            inv = one
            top = back_to(inv, h)
            new = h.set_to + room
            if new >= top - step_w(inv):
                actions.append((mid, top))
                held.pop(mid)
                room -= top - h.set_to
            elif new - h.set_to >= step_w(inv):
                held[mid] = Held(h.base, round(new))
                actions.append((mid, round(new)))
                room = 0.0
        return actions, held, 0
    return actions, held, 0
