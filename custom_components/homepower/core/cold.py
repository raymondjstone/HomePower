"""Charging a cold battery gently, or not at all (HA-free).

Lithium cells must not be charged hard near freezing. Batteries protect themselves (an Anker lowers the charging power it
offers when cold), but a forced charge from HomePower should not lean on that. Where a battery reports its temperature,
an instruction to charge is:
  - below COLD_STOP_C: turned into Hold (charging from the grid waits until it is warmer); a battery that has no Hold is left to
    its own control by the engine's last step (#993);
  - below COLD_SLOW_C: halved;
and wherever the battery says how much charging power it can take now, never above that. A temperature of exactly 0.0 is
taken as "not reported": a battery without the reading answers its register with 0, and halving its charging for ever on
that would be worse than missing a reading of exactly zero. Not so for a battery whose temperature comes from its packs (an X1):
those are whole degrees from packs that answered, so 0 is a real reading. Nor for one that read near freezing just before: many
report whole degrees, and pass through 0 on the way (ZeroSeen, #994)."""
from __future__ import annotations

from .models import Actual, Capabilities, Desired, Mode

COLD_STOP_C = 0.0
COLD_SLOW_C = 5.0


class ZeroSeen:
    """Whether a battery's 0 °C is a real reading: its last other temperature was within COLD_SLOW_C of it."""

    def __init__(self) -> None:
        self._last: dict[str, float] = {}

    def forget(self, did: str) -> None:
        self._last.pop(did, None)

    def real(self, did: str, temp_c: float | None) -> bool:
        if temp_c:
            self._last[did] = temp_c
        return temp_c == 0 and abs(self._last.get(did, COLD_SLOW_C + 1)) <= COLD_SLOW_C


def _temp(act: Actual) -> float | None:
    """The battery's temperature; None when it does not say, or its 0 may be a register with no value."""
    # (an X1's comes from its packs, in whole degrees: 0 there is a real reading, and a cold one)
    return act.temp_c if act.temp_c != 0 or act.packs or act.temp_zero else None


def cold_limit(want: Desired, act: Actual, caps: Capabilities) -> tuple[Desired, str]:
    """The instruction made safe for the cold, and a note saying why it changed ("" when it did not)."""
    if want.mode is not Mode.CHARGE or not act.online:
        return want, ""
    t = _temp(act)
    if t is not None and t < COLD_STOP_C and caps.supported_modes & {Mode.HOLD, Mode.AUTO}:
        return Desired(Mode.HOLD), f"too cold to charge ({t:.0f} °C): held until it is warmer"
    # no power named (a charge schedule may leave it out): the battery charges as fast as it can, so that is what is limited
    full = want.power_w if want.power_w is not None else caps.max_charge_w
    if not caps.power_control or full <= 0:
        return want, ""
    pw = full
    note = ""
    if t is not None and t < COLD_SLOW_C:
        pw, note = max(1, pw // 2), f"cold ({t:.0f} °C): charging at half power"
    avail = act.avail_charge_w
    if avail is not None and 0 < avail < pw:
        pw = int(avail)
        note = note or f"charging at {pw} W, all the battery offers now"
    if pw == full:
        return want, ""
    return Desired(Mode.CHARGE, pw, want.target_soc, want.reserve_soc), note


# ---- a battery that heats itself (#689; its own option on the battery's form, off by default)
# Anker: "heating is triggered by the charge power you request, not by whether the battery can reach it right now. Below ~11 °C
# the battery lowers its accepted charge rate; if your target is above that, the heating film switches on" (ha-anker-solix-official
# #172). Others report a cold one refusing such a power (#199 there), so the answer is watched: HeatWatch.
HEAT_BELOW_C = 11.0
HEAT_TRY_S = 900.0        # asked this long with neither charging nor heating to show for it: asking does not heat this one
HEAT_AGAIN_S = 3600.0     # then the careful limits above for this long, before it is asked again


def heat_note(act: Actual) -> str:
    """Why a cold battery that heats itself is asked for its full power ("" when it is not cold, or does not say)."""
    t = _temp(act)
    return f"cold ({t:.0f} °C): full power asked for, so that it heats itself" if t is not None and t < HEAT_BELOW_C else ""


class HeatWatch:
    """Whether asking cold batteries for their full power works: one that refuses it, or neither charges nor heats, is asked
    only for what it offers again for a while."""

    def __init__(self) -> None:
        self._since: dict[str, float] = {}
        self._until: dict[str, float] = {}

    def allowed(self, did: str, now: float) -> bool:
        return now >= self._until.get(did, now)

    def watch(self, did: str, asked: bool, refused: bool, working: bool, now: float) -> bool:
        """One cycle; True when it was just given up for now."""
        if not asked:
            self._since.pop(did, None)
            return False
        since = self._since.setdefault(did, now)
        if refused or (not working and now - since >= HEAT_TRY_S):
            self._until[did] = now + HEAT_AGAIN_S
            del self._since[did]
            return True
        if working:
            self._since[did] = now
        return False
