"""Share the work towards the batteries that wear least for it (HA-free).

When several batteries share a discharge (peak shaving, paid export), each one's share is normally in proportion to the
energy it holds. That share is nudged by wear: a battery that has done more full cycles than the others gets a little
less, and one with better measured round-trip efficiency a little more. The nudges are kept small (at most half again or
half as much), so the stored energy still decides most of it and no battery is left idle."""
from __future__ import annotations

from statistics import median

CYCLE_EASE = 50.0           # cycles added to both sides, so a few cycles' difference on new batteries counts for little
LIMITS = (0.5, 1.5)
EFF_LIMITS = (0.8, 1.2)


def _clamp(x: float, lo_hi: tuple[float, float]) -> float:
    return max(lo_hi[0], min(lo_hi[1], x))


def full_cycles(discharged_kwh: float, capacity_wh: float) -> float | None:
    """Equivalent full cycles: energy taken out over the usable capacity."""
    return discharged_kwh * 1000 / capacity_wh if capacity_wh > 0 and discharged_kwh >= 0 else None


def wear_weights(cycles: dict[str, float | None], efficiency: dict[str, float | None]) -> dict[str, float]:
    """A weight multiplier per battery (1 = no change). Only batteries with a figure are compared; with fewer than two to
    compare, everything is 1."""
    out = {k: 1.0 for k in set(cycles) | set(efficiency)}
    cyc = {k: v for k, v in cycles.items() if v is not None}
    if len(cyc) >= 2:
        mid = median(cyc.values())
        for k, v in cyc.items():
            out[k] *= _clamp((mid + CYCLE_EASE) / (v + CYCLE_EASE), LIMITS)
    eff = {k: v for k, v in efficiency.items() if v is not None and v > 0}
    if len(eff) >= 2:
        mid = median(eff.values())
        for k, v in eff.items():
            out[k] *= _clamp(v / mid, EFF_LIMITS)
    return {k: round(_clamp(v, LIMITS), 3) for k, v in out.items()}


def rest_target(target: int, away: bool, rest_pct: int) -> int:
    """While away for a long time with a rest level set, charging stops at that level (cells age slowest about half full)."""
    return min(target, rest_pct) if away and rest_pct > 0 else target
