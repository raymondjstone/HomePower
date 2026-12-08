"""Charging a cold battery gently, or not at all (HA-free).

Lithium cells must not be charged hard near freezing. Batteries protect themselves (an Anker lowers the charging power it
offers when cold), but a forced charge from HomePower should not lean on that. Where a battery reports its temperature,
an instruction to charge is:
  - below COLD_STOP_C: turned into Hold (charging from the grid waits until it is warmer);
  - below COLD_SLOW_C: halved;
and wherever the battery says how much charging power it can take now, never above that. A temperature of exactly 0.0 is
taken as "not reported": a battery without the reading answers its register with 0, and halving its charging for ever on
that would be worse than missing a reading of exactly zero. Not so for a battery whose temperature comes from its packs (an X1):
those are whole degrees from packs that answered, so 0 is a real reading."""
from __future__ import annotations

from .models import Actual, Capabilities, Desired, Mode

COLD_STOP_C = 0.0
COLD_SLOW_C = 5.0


def cold_limit(want: Desired, act: Actual, caps: Capabilities) -> tuple[Desired, str]:
    """The instruction made safe for the cold, and a note saying why it changed ("" when it did not)."""
    if want.mode is not Mode.CHARGE or not act.online:
        return want, ""
    # (an X1's comes from its packs, in whole degrees: 0 there is a real reading, and a cold one)
    t = act.temp_c if act.temp_c != 0 or act.packs else None
    if t is not None and t < COLD_STOP_C and Mode.HOLD in caps.supported_modes:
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
