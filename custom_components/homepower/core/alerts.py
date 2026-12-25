"""Debounced alert tracking: raise once when a problem persists, clear once when it ends."""
from __future__ import annotations

from typing import Any


class AlertTracker:
    def __init__(self) -> None:
        self._since: dict[str, float] = {}
        self._raised: set[str] = set()

    def observe(self, key: str, active: bool, now_s: float, after_s: float = 0.0) -> str | None:
        """Returns "raised" / "cleared" on a transition, else None. A problem must last `after_s`
        seconds before it is raised, so a blip does not notify."""
        if active:
            first = self._since.setdefault(key, now_s)
            if key not in self._raised and now_s - first >= after_s:
                self._raised.add(key)
                return "raised"
            return None
        self._since.pop(key, None)
        if key in self._raised:
            self._raised.discard(key)
            return "cleared"
        return None

    def active(self) -> set[str]:
        return set(self._raised)

    def keys(self) -> set[str]:
        """Every alert being watched: raised, or a problem seen and not yet lasted long enough."""
        return set(self._since) | self._raised

    def forget(self, key: str) -> list[str]:
        """Drop one alert (an exact key), or every alert under a prefix that ends in ":". Returns the raised ones dropped, so the
        caller can dismiss their notifications. (An exact match matters: "offline:garage" must not also drop "offline:garage_2".)"""
        hit = [k for k in set(self._since) | self._raised if k == key or (key.endswith(":") and k.startswith(key))]
        dropped = [k for k in hit if k in self._raised]
        for k in hit:
            self._since.pop(k, None)
            self._raised.discard(k)
        return dropped


OFTEN = 3                    # the phone is told of the same alert this many times in a day, then once that it keeps happening
OFTEN_DAY_S = 86400.0
OFTEN_LASTS_S = 3600.0       # after that, only of one that has lasted this long
ALWAYS = ("grid", "alarm", "protect", "trial")       # a power cut, the battery's own alarms: each one matters
KEEPS_ON = " This has happened several times today: from now on your phone is told only when it lasts an hour."


class Often:
    """Phone messages about an alert that comes and goes, a battery on a weak link say: about 100 a day without this (#855)."""

    def __init__(self) -> None:
        self._times: dict[str, list[float]] = {}          # when each alert was raised in the last day
        self._untold: dict[str, tuple[float, str]] = {}   # raised without telling the phone: (when, the message)

    def raised(self, key: str, message: str, now: float) -> str | None:
        """What the phone is told of an alert raised now; None: nothing."""
        kind, _, target = key.partition(":")
        if not target or kind in ALWAYS:
            return message
        times = self._times[key] = [*(t for t in self._times.get(key, []) if 0 <= now - t < OFTEN_DAY_S), now]
        if len(times) <= OFTEN:
            return message
        if len(times) == OFTEN + 1:
            return message.rstrip(". ") + "." + KEEPS_ON
        self._untold[key] = (now, message)
        return None

    def ended(self, key: str) -> bool:
        """An alert is over: was the phone told of it (and so is to be told that it is over)?"""
        return self._untold.pop(key, None) is None

    def lasting(self, now: float) -> list[tuple[str, str]]:
        """The alerts the phone was not told of that have lasted: to be sent now (key, message)."""
        out = [(k, m) for k, (t, m) in self._untold.items() if now - t >= OFTEN_LASTS_S]
        for k, _m in out:
            del self._untold[k]
        return out


def silenceable(key: Any) -> bool:
    """Whether `key` can name a silenced alert: one battery's or meter's ("kind:id"), or the tariff check. A saved or restored
    one that cannot (damaged) is dropped, rather than failing to end its snooze every cycle (#650)."""
    return isinstance(key, str) and 0 < len(key) <= 300 and (":" in key or key == "tariffdrift")
