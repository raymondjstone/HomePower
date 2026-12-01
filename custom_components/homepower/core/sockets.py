"""Sockets: Home Assistant sensors that measure power used inside the house (smart plugs, sub-meters, appliance monitors).
Always added by hand; read, never controlled (HA-free).

Each socket is one sensor (power in W / kW, or an energy counter in Wh / kWh, worked out into power as a meter's is), with
"Reverse" for one that reads negative while drawing power. Each socket is its own branch on the Flow chart, by
its name; its location (a room: "Kitchen") is shown under the name, and sockets in the same location sit side by side. A socket is powered from the house, or from a battery's own backup sockets (a circuit run from the battery, not
plugged in to the house): the Flow chart then draws it from that battery, and it is not part of the house's use (the house
socket total, Unallocated, its share of the house). A socket that feeds a battery HomePower already counts (a plug-in battery's charger) is shown on its own but kept
out of the house's use, or that power would be counted twice.

HomePower keeps each socket's energy per half hour of each day, with what it cost, for the Sockets tab and Insights."""
from __future__ import annotations
from typing import Any

import re
from datetime import date, timedelta

from .energy import finite
from .serde import ValidationError, _flag

SOCKET_MAX_W = 25_000.0     # more than one circuit can carry: a misread, not a socket
NOISE_W = 15.0              # a plug's reading drifting a little below 0 at rest: 0
STALE_S = 3600.0            # drawing power, yet no update for this long: its last figure is not counted as "now" (a plug at
                            # rest, or a steady load, may send nothing for long stretches: only a reported 0 is trusted for ever)
KEEP_DAYS = 35
_ENTITY_ID = re.compile(r"[a-z0-9_]+\.[a-z0-9_]+")
_ICON = re.compile(r"mdi:[a-z0-9-]{1,60}")


def _text(v: Any, what: str, most: int) -> str:
    if v is None:
        return ""
    if not isinstance(v, str):
        raise ValidationError(f"the socket's {what} is not valid")
    t: str = v.strip()
    if len(t) > most:
        raise ValidationError(f"the socket's {what} is too long (up to {most} characters)")
    return t


def socket_from_dict(raw: Any) -> dict[str, Any]:
    """A stored socket, checked and tidied. Raises ValidationError with a message for the user."""
    if not isinstance(raw, dict):
        raise ValidationError("the socket settings are not valid")
    sid = v if isinstance(v := raw.get("socket_id"), str) else ""
    if not re.fullmatch(r"[a-z0-9_]{1,80}", sid):
        raise ValidationError("the socket's id may only have lower-case letters, digits and _")
    name = _text(raw.get("name"), "name", 80)
    if not name:
        raise ValidationError("give the socket a name (up to 80 characters)")
    ent = _text(raw.get("entity"), "sensor", 255)
    if not ent:
        raise ValidationError("pick the sensor that measures this socket")
    if not _ENTITY_ID.fullmatch(ent) or not ent.startswith("sensor."):
        raise ValidationError(f"'{ent}' is not a Home Assistant sensor")
    icon = _text(raw.get("icon"), "icon", 64)
    if icon and not _ICON.fullmatch(icon):
        raise ValidationError("the icon should look like mdi:power-socket-uk")
    parent = _text(raw.get("parent"), "battery", 200)         # "": the house; else the battery whose backup sockets power it
    return {"socket_id": sid, "name": name, "entity": ent, "invert": _flag(raw.get("invert"), "reverse", False),
            "group": _text(raw.get("group"), "group", 40), "icon": icon,
            "feeds_battery": _flag(raw.get("feeds_battery"), "feeds a battery", False), "parent": parent}


def branch_key(s: dict[str, Any]) -> str:
    """The Flow chart branch of a socket: the socket itself, under the house or under the battery it is powered from
    ("b:<battery>:..."). The panel works out the same keys (panel-flow.js)."""
    own = "s:" + s["socket_id"]
    return f"b:{s['parent']}:{own}" if s.get("parent") else own


def clash(sock: dict[str, Any], used: dict[str, str]) -> str | None:
    """Why this socket's sensor cannot be used (`used`: sensor -> what already uses it), or None."""
    what = used.get(sock["entity"])
    return f"{sock['entity']} is already used by {what}" if what else None


def socket_watts(w: float | None, invert: bool) -> tuple[float | None, str | None]:
    """A socket's reading as HomePower uses it (W drawn), and what is wrong with it when it cannot be used."""
    if w is None or w != w:
        return None, None
    w = -w if invert else w
    if w < -NOISE_W:
        return None, "it reads below 0: tick Reverse if it reads negative while drawing power"
    if w > SOCKET_MAX_W:
        return None, f"it reads {w:.0f} W, more than a socket can draw"
    return max(0.0, w), None


def branches(sockets: list[dict[str, Any]], readings: dict[str, dict[str, Any]], house_w: float | None) -> dict[str, Any]:
    """The Flow chart's branches out of the house (or out of a battery, for sockets on its backup sockets): each socket, by
    its name and with its location, with what it draws now, then "Unallocated" (`other_w`: the house's use the sockets do not
    measure, never below 0). A socket with no reading, or an old one, adds
    nothing to its branch (a branch with none of its sockets read has no figure). A socket feeding a battery is kept out:
    that power is the battery's charging, not the house's use."""
    out: dict[str, dict[str, Any]] = {}
    for s in sockets:
        if s.get("feeds_battery"):
            continue
        key = branch_key(s)
        b = out.setdefault(key, {"key": key, "name": s["name"], "group": s.get("group") or "", "icon": s.get("icon") or "", "ids": [],
                                 "w": None, "parent": s.get("parent") or ""})
        b["ids"].append(s["socket_id"])
        r = readings.get(s["socket_id"]) or {}
        if r.get("w") is not None and not r.get("stale"):
            b["w"] = (b["w"] or 0.0) + r["w"]
    # what the house's sockets draw: not those on a battery's backup sockets (that power never reaches the house's own
    # figure, which is the house side of the batteries)
    measured = sum(b["w"] or 0.0 for b in out.values() if not b["parent"])
    other = None if house_w is None else max(0.0, house_w - measured)
    over = house_w is not None and measured > house_w + max(50.0, 0.1 * house_w)
    return {"branches": list(out.values()), "measured_w": round(measured, 1), "other_w": None if other is None else round(other, 1),
            "over": over}


class SocketLog:
    """Each socket's energy per half hour of each day (kWh), and what it cost (main units), kept KEEP_DAYS days."""

    def __init__(self, data: dict[str, Any] | None = None) -> None:
        self.days: dict[str, dict[str, dict[str, Any]]] = {}
        for day, socks in (data or {}).items():
            if not isinstance(day, str) or not isinstance(socks, dict):
                continue
            for sid, v in socks.items():
                if isinstance(v, dict) and isinstance(v.get("kwh"), list) and len(v["kwh"]) == 48:
                    self.days.setdefault(day, {})[str(sid)] = {"kwh": [max(0.0, finite(x)) for x in v["kwh"]],
                                                               "cost": finite(v.get("cost")),    # below 0 with negative prices
                                                               "priced": max(0.0, finite(v.get("priced")))}

    def add(self, day: str, slot: int, sid: str, kwh: float, price: float | None) -> None:
        if kwh <= 0 or kwh != kwh or not 0 <= slot < 48:
            return
        d = self.days.setdefault(day, {}).setdefault(sid, {"kwh": [0.0] * 48, "cost": 0.0, "priced": 0.0})
        d["kwh"][slot] += kwh
        if price is not None and price == price:
            d["cost"] += kwh * price
            d["priced"] += kwh           # the part of the energy a price was known for
        for old in sorted(self.days)[:-KEEP_DAYS]:
            del self.days[old]

    def forget(self, sid: str) -> None:
        for socks in self.days.values():
            socks.pop(sid, None)

    def day(self, day: str, sid: str) -> dict[str, Any] | None:
        return (self.days.get(day) or {}).get(sid)

    def view(self, sid: str, today: str, house_today_kwh: float | None, days: int = 7) -> dict[str, Any]:
        """One socket for the Sockets tab: today's energy, share of the house's use and cost, today's half hours and the last
        `days` days' totals (oldest first)."""
        d = self.day(today, sid)
        kwh = sum(d["kwh"]) if d else 0.0
        # the calendar days up to today, a day with nothing recorded (Home Assistant stopped) as 0, so the bars are a week
        t = date.fromisoformat(today)
        past = [(t - timedelta(days=i)).isoformat() for i in range(days - 1, -1, -1)]
        return {"today_kwh": round(kwh, 3),
                "today_cost": round(d["cost"], 2) if d and d["priced"] > 0 else None,
                "cost_part": round(d["priced"] / kwh, 2) if d and kwh > 0 else None,    # how much of today's energy had a price
                "share": round(kwh / house_today_kwh, 3) if house_today_kwh and house_today_kwh > 0.05 else None,
                "slots": [round(x, 4) for x in d["kwh"]] if d else [0.0] * 48,
                "days": [{"day": k, "kwh": round(sum(((self.days.get(k) or {}).get(sid) or {"kwh": [0.0]})["kwh"]), 3)} for k in past]}

    def dump(self) -> dict[str, Any]:
        return {day: {sid: {"kwh": [round(x, 5) for x in v["kwh"]], "cost": round(v["cost"], 4), "priced": round(v["priced"], 5)}
                      for sid, v in socks.items()} for day, socks in self.days.items()}
