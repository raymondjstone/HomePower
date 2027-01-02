"""Desired-vs-actual comparison and safe re-application policy."""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from .models import Actual, Desired, Mode


class Decision(StrEnum):
    OK = "ok"                          # matches
    APPLY = "apply"                    # mismatch, safe to (re)apply
    WAIT = "wait"                      # mismatch, but in cooldown / settling
    SKIP_PROTECTED = "skip_protected"  # manufacturer protection takes precedence
    OFFLINE = "offline"                # cannot read or write


@dataclass(frozen=True, slots=True)
class Diff:
    field: str
    desired: object
    actual: object


def _close(name: str, want: int, have: int, step: float = 0.0) -> bool:
    """Devices round setpoints; a power within a few watts / 3% (or half the setpoint's own step, where it is coarse) counts
    as 'the same' so we do not re-send the command every cooldown."""
    if name != "power_w":
        return want == have
    return abs(want - have) <= max(20, 0.03 * max(want, have), step / 2 + 1)


def diff(desired: Desired, actual: Actual) -> list[Diff]:
    """Managed fields that differ. Unmanaged (None) desired fields are ignored."""
    out: list[Diff] = []
    if not actual.could_be(desired.mode):
        out.append(Diff("mode", desired.mode, actual.mode or " / ".join(m.value for m in actual.maybe)))
    for name, want, have in (
        ("power_w", desired.power_w, actual.set_power_w),
        ("target_soc", desired.target_soc, actual.target_soc),
        ("reserve_soc", desired.reserve_soc, actual.reserve_soc),
    ):
        if name == "power_w" and want is not None and actual.set_power_top_w is not None:
            want = min(want, actual.set_power_top_w)
            have = None if have is None else min(have, actual.set_power_top_w)       # held at its hardware's most: sending it again changes nothing (#760)
        if want is not None and have is not None and not _close(name, want, have, actual.set_power_step_w or 0.0):
            out.append(Diff(name, want, have))
    return out


def in_words(diffs: list[Diff], sending: bool = True) -> str:
    """The differences for people (the Activity list): "hold (now discharge), 904 W (now 703 W)" (#909)."""
    out = []
    for d in diffs:
        unit, name = (" W", "") if d.field == "power_w" else ("", "") if d.field == "mode" else ("%", d.field.removesuffix("_soc") + " ")
        want, have = (f"{x.value if isinstance(x, Mode) else round(x) if isinstance(x, float) else 'not known' if x == '' else x}{unit}" for x in (d.desired, d.actual))
        out.append(f"{name}{want} (now {have})" if sending else f"{name}{have}, not {want}")
    return ", ".join(out)


UNSAID = "again, as HomePower has started since: it would run out"


LEVEL_STEP = 3                      # a stop level moved by less than this (the room left for solar does, all night) can wait


def other_level(told: float | None, want: float | None, mode: Mode, soc: float | None = None) -> str | None:
    """In words, when a battery was told to stop at another charge level than is wanted now (#1208). One only a little different
    is not sent until the battery would stop too early by it (#1216): some keep every write in their settings memory."""
    if told is None or want is None or told == want:
        return None
    if soc is not None and abs(want - told) < LEVEL_STEP:
        early = want > told and soc >= told - 1 if mode is Mode.CHARGE else want < told and soc <= told + 1
        if not early:
            return None
    return f"to stop at {want:g}% (now {told:g}%)"


def decide(
    desired: Desired,
    actual: Actual,
    *,
    now: float,
    last_apply: float | None,
    cooldown_s: float = 120.0,
) -> tuple[Decision, list[Diff]]:
    """Never blindly overwrite: protection wins, and re-applies are rate-limited."""
    if not actual.online:
        return Decision.OFFLINE, []
    diffs = diff(desired, actual)
    if not diffs:
        return Decision.OK, []
    if actual.protected:
        return Decision.SKIP_PROTECTED, diffs
    if last_apply is not None and now - last_apply < cooldown_s:
        return Decision.WAIT, diffs
    return Decision.APPLY, diffs


def clamp(desired: Desired, *, max_charge_w: int, max_discharge_w: int, min_soc: int) -> Desired:
    """Enforce device limits before anything is sent."""
    power = desired.power_w
    if power is not None:
        limit = max_charge_w if desired.mode is Mode.CHARGE else max_discharge_w
        power = max(0, min(power, limit))
    reserve = desired.reserve_soc
    if reserve is not None:
        reserve = max(reserve, min_soc)
    return Desired(desired.mode, power, desired.target_soc, reserve)


def power_change(prev: Desired | None, new: Desired) -> int:
    """-1 where `new` only lowers the power of the last order, 1 where it only raises it, else 0."""
    if prev is None or prev.mode is not new.mode or new.mode not in (Mode.CHARGE, Mode.DISCHARGE) or prev.power_w == new.power_w:
        return 0
    return 1 if new.power_w is None or prev.power_w is not None and new.power_w > prev.power_w else -1


def relieves(prev: Desired | None, new: Desired, over_import: bool, over_export: bool, over_charge: bool, over_discharge: bool) -> bool:
    """Does this change of power bring the house, or all batteries together, back under a limit it is over now? Then it does not
    wait out the cooldown, however small it is (#1402)."""
    change = power_change(prev, new)
    if new.mode is Mode.CHARGE:
        return change < 0 and (over_import or over_charge) or change > 0 and over_export
    return change < 0 and (over_export or over_discharge) or change > 0 and over_import


def materially_different(prev: Desired | None, new: Desired, min_w: int = 150, frac: float = 0.15) -> bool:
    """Is `new` a genuinely new instruction (so it should not wait out the re-apply cooldown)?

    The cooldown exists to stop re-sending the SAME command to a device that is slow to confirm it.
    A different mode, or a power change that is more than noise, is applied straight away.
    """
    if prev is None or prev.mode != new.mode:
        return True
    if prev.power_w is None or new.power_w is None:
        return prev.power_w != new.power_w
    return abs(prev.power_w - new.power_w) >= max(min_w, frac * max(prev.power_w, new.power_w))
