"""Grid-facing policies: balancing, peak shaving, export limiting, load rules, backup reserve."""
from __future__ import annotations

from collections.abc import Sequence

from .models import Capabilities, Desired, Mode

PEAK_MARGIN = 0.95  # aim a little under the limit
DRIFT_W = 50.0      # a battery that keeps the meter at 0 by itself is this far off at times
SPLIT_KEEP = 0.25   # batteries keep their split of a charge while each share is within this much of what it would be now


def split_power(total_w: float, items: Sequence[tuple[str, float, float]]) -> dict[str, int]:
    """Share `total_w` across batteries in proportion to weight, never above each one's max (water-filling).

    items: (id, weight, max_w). Anything that can't be placed is simply not allocated.
    """
    alloc = {i: 0.0 for i, _, _ in items}
    active = [(i, max(w, 0.0), m) for i, w, m in items if m > 0]
    left = max(0.0, float(total_w))
    while active and left > 1e-6:
        wsum = sum(w for _, w, _ in active)
        spent, saturated = 0.0, set()
        for i, w, m in active:
            share = left * (w / wsum if wsum > 0 else 1 / len(active))
            give = min(share, m - alloc[i])
            alloc[i] += give
            spent += give
            if alloc[i] >= m - 1e-6:
                saturated.add(i)
        left -= spent
        active = [a for a in active if a[0] not in saturated]
        if spent < 1e-6:
            break
    # Whole watts that never add up to more than was shared (rounding each share on its own can go a watt over a limit): each
    # share's whole part, then the watts left over to the largest fractions.
    out = {i: int(v + 1e-9) for i, v in alloc.items()}
    spare = int(sum(alloc.values()) + 1e-6) - sum(out.values())
    for i in sorted(out, key=lambda k: -(alloc[k] - out[k])):
        if spare <= 0:
            break
        if alloc[i] - out[i] > 1e-9:
            out[i] += 1
            spare -= 1
    return out


def better_alone(
    need_w: float, most: float, pool: Sequence[tuple[str, float, float, float]], told: set[str], resting: set[str] | None = None,
) -> set[str]:
    """Which of these batteries do more by themselves than HomePower may tell them, when `need_w` is wanted and the total limit in
    Settings (`most`) leaves less: told their part of it, one that took in all the sun took in half, and the rest went out (#1379),
    or gave the house half of what it gave, and the peak got higher (#1380).

    pool: (id, W now, max W, weight), as the guards take it. told: those doing what HomePower told them: they go on. resting: those
    held for something that has to give way now, let go only when the others cannot do it: what they do by themselves is not known before (#1381). (Nor is one
    the limit leaves nothing for told to stand still: it may as well do what it does.)"""
    left, own = list(pool), set[str]()
    while left and need_w > most:
        part = split_power(max(0.0, most), [(i, w, m) for i, _, m, w in left])
        free = [c for c in left if c[0] not in told]
        out = [c for c in free if c[1] > part[c[0]] or part[c[0]] <= 0] or [c for c in free if c[0] in (resting or set())]
        if not out:
            break
        own |= {c[0] for c in out}
        left, need_w = [c for c in left if c not in out], need_w - sum(c[1] for c in out)
    return own


def peak_shave(grid_w: float, limit_w: float, candidates: Sequence[tuple[str, float, float, float]]) -> dict[str, int]:
    """Discharge to keep whole-house import under the limit.

    candidates: (id, current_discharge_w, max_discharge_w, weight) for batteries free to be commanded.
    The grid reading already includes their current discharge, so the new total is current + excess.
    """
    if not candidates:
        return {}
    target = limit_w * PEAK_MARGIN
    cur = sum(c[1] for c in candidates)
    want = cur + (grid_w - target)
    if want <= 0:
        return {}
    res = split_power(want, [(i, w, m) for i, _, m, w in candidates])
    return {k: v for k, v in res.items() if v > 0}


def export_guard(
    grid_w: float, limit_w: float, discharging: dict[str, float], chargers: Sequence[tuple[str, float, float, float]],
    commanded: dict[str, float] | None = None, held: set[str] | None = None, told: float | None = None,
    turning: dict[str, float] | None = None, most: int | None = None, due: dict[str, float] | None = None,
) -> tuple[dict[str, int], dict[str, int]]:
    """Keep export under the limit: first trim scheduled discharge, then absorb the rest by charging.

    discharging: id -> discharge W now. commanded: id -> discharge W it is about to be told (None = the same).
    chargers: (id, current_charge_w, max_charge_w, weight) for batteries free to be commanded. held: those already
    charging because we told them to. told: the discharge W asked for last time (None = the discharge now). turning: id -> W that a battery
    in `discharging` takes from the house now: told to discharge it stops taking that in too, so that much more goes out (#1155).
    most: the total charge limit in Settings. due: what a battery told something new only just now is to give (who is cut first goes by that).
    Returns (new discharge W for trimmed batteries, charge W for chargers).

    The grid reading includes what the guard did last time, so both are worked out from it with that added back:
    otherwise a reading at the limit would look like "all clear", undo the guard, and switch it on again next time.
    """
    # what our own charging takes in counts as going out: under the limit it is let go before anything discharges into the room,
    # or one battery would charge from what another gives out, for good (#819)
    ours = sum(c[1] for c in chargers if c[0] in (held or set()))
    excess = (-grid_w) - limit_w * PEAK_MARGIN + ours
    want = dict(discharging if commanded is None else commanded)
    now, ends = sum(discharging.values()), turning or {}
    room = max(0.0, now - sum(ends.values()) - excess)
    last = now if told is None else told
    if (now > 0 or last > 0) and room > last + 20:
        # less is kept to at once, more is taken up half at a time: a meter one reading behind shows the last change as room once
        # more, and taking all of it swings the discharge up and down for good (#823)
        room = last + (room - last) / 2
    cut = sum(want.values()) - room     # asked for beyond what the limit has room for
    trims: dict[str, int] = {}
    # the one that gives least of what it is asked for is cut first: an all but empty one took the whole sale from a full one each
    # time the sun had put a point or two back, and was empty again minutes later (#1167)
    gives = {**discharging, **(due or {})}
    for did, w in sorted(want.items(), key=lambda kv: (round(min(1.0, gives.get(kv[0], 0.0) / max(kv[1], 1.0)), 1), -kv[1])):
        if cut < 1:
            break
        off = min(w, cut)
        trims[did] = int(round(w - off))
        cut -= off
    # over (+) or under (-) the limit with the discharge as it is about to be: the room left under the limit is spent once, by
    # the discharge above or by letting charging go, never by both (more discharge and less charging in one go overshoots)
    left = excess + sum(trims.get(k, w) for k, w in want.items()) - sum(discharging.values())
    left += sum(w for k, w in ends.items() if k not in {c[0] for c in chargers})     # (a charger's own charge now is counted below)
    if left > ours + 1:                                  # (a trim is whole watts: a fraction over is the trim's rounding)
        pool, extra = chargers, left - ours + sum(c[1] for c in chargers)
    else:                                                # under the limit: only what we are already charging may carry on
        pool = [c for c in chargers if c[0] in (held or set())]
        # from its whole charge now, own panels included: that is what the command sets
        extra = left
    if not held and left <= limit_w * (1 - PEAK_MARGIN):
        extra = 0.0                                      # still under the limit itself: charging is not started for the margin alone
    if extra <= DRIFT_W:
        extra = 0.0                                      # taken over for a few watts, one that follows the meter could not run the house (#1357)
    charges: dict[str, int] = {}
    if extra > 0 and pool:
        res = split_power(extra if most is None else min(extra, most), [(i, w, m) for i, _, m, w in pool])
        res = kept_split(res, {c[0]: c[1] for c in pool})
        charges = {k: v for k, v in res.items() if v > 0}
    return trims, charges


def kept_split(split: dict[str, int], now: dict[str, float]) -> dict[str, int]:
    """What the batteries take in already, while together it is the same and each share is about right: split again by levels read
    in whole per cent, it went to and fro between them every other minute (#1168)."""
    if len(split) < 2 or abs(sum(now.values()) - sum(split.values())) > 20:
        return split
    return {k: int(now[k]) for k in split} if all(abs(now[k] - p) <= max(50, SPLIT_KEEP * p) for k, p in split.items()) else split


def apply_load_rules(d: Desired, blocks: set[str]) -> Desired:
    """Never charge/discharge into a load the user said to protect (EV charger, heat pump...)."""
    if (d.mode is Mode.DISCHARGE and "discharge" in blocks) or (d.mode is Mode.CHARGE and "charge" in blocks):
        return Desired(Mode.HOLD)
    return d


BACKUP_MARGIN = 2   # points above the reserve where the battery is held, so it settles there instead of dipping under and being topped up again


def backup_desired(soc: float | None, pct: int, caps: Capabilities, held: bool = False, charging: bool = False) -> Desired | None:
    """Backup mode: top the battery up to the reserve (charging allowed only if the model can), then keep it from falling
    below it: just above the reserve it is held, so the reserve stays instead of being used and bought back again. `held`: it is
    held now, and let go a point higher than it is held, or it changed on every step over the line (#1154). `charging`: it is charged now; one that cannot be held goes on to a little above
    the reserve, or it was started for every point it gave the house (#1183)."""
    if soc is None:
        return None
    # (held: not for a reading that goes back and forth over the edge of a point, #1184)
    if soc < pct - (1 if held else 0) and Mode.CHARGE in caps.supported_modes:
        return Desired(Mode.CHARGE, caps.max_charge_w, target_soc=pct)
    if charging and soc < (top := min(100, pct + BACKUP_MARGIN + 1)) and Mode.CHARGE in caps.supported_modes and Mode.HOLD not in caps.supported_modes:
        return Desired(Mode.CHARGE, caps.max_charge_w, target_soc=top)
    if soc < pct + BACKUP_MARGIN + (1 if held else 0) and Mode.HOLD in caps.supported_modes:
        # also below the reserve when it cannot be told to charge: left alone it would run itself down further
        return Desired(Mode.HOLD, reserve_soc=pct)
    return None
