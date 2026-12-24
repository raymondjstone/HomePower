"""The backup reserve set in a battery itself (#788): the charge it keeps back for a power cut or bad weather, shown on the battery's
card and changed there. HA-free.

A driver that can read it has `reserve()` (a Reserve, or None when this battery gives none) and `set_reserve(level, on)`. The
level is always the user's own: one HomePower has raised for the moment, to hold or charge the battery, is `raised`, and the
level cannot be changed until that ends (it would be taken for HomePower's own, or put back over the change).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

IN_USE = "HomePower is using the reserve right now to hold or charge this battery: change it once that has ended."
NO_SWITCH = "This battery did not say whether its backup reserve is on, so it is not changed from here."


@dataclass(frozen=True)
class Reserve:
    level: int | None                 # %, the user's own (None: not known)
    lo: int = 0                       # what the battery takes
    hi: int = 100
    step: int = 1
    on: bool | None = None            # a battery with a reserve that is switched on and off; None: no switch
    can_switch: bool = False          # ... and the switch can be changed from here
    raised: int | None = None         # what HomePower has it at for the moment
    locked: str = ""                  # why it cannot be changed now
    note: str = ""
    login: str = ""                   # the vendor's login that is missing for it (or refused): offered on the card (#792)

    def view(self) -> dict[str, Any]:
        return asdict(self)


def percent(v: Any) -> int | None:
    """A level as a battery gives it; anything outside 0-100 is none."""
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 100 else None


def check(r: Reserve, level: Any, on: Any) -> tuple[int, bool | None]:
    """(level, switch) to send for a change, or ValueError saying why not. A level given to a reserve that is off switches it on."""
    if r.locked:
        raise ValueError(r.locked)
    if on is not None and not (isinstance(on, bool) and r.can_switch):
        raise ValueError("this battery's reserve cannot be switched on or off from here")
    if on is False:
        return r.level or r.lo, False
    if isinstance(level, bool) or not isinstance(level, (int, float)) or level != int(level):
        raise ValueError("the reserve needs a whole number")
    n = int(level)
    if not r.lo <= n <= r.hi:
        raise ValueError(f"this battery's reserve must be between {r.lo} and {r.hi} %")
    if (n - r.lo) % r.step:
        raise ValueError(f"this battery's reserve goes in steps of {r.step} %")
    return n, True if r.can_switch else None
