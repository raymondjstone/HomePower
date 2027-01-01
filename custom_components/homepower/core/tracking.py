"""Per battery, per day: how its own lifetime counters compare with what HomePower counted (readings missed?), and how much
of the time it could be read (dropouts). No Home Assistant imports."""
from __future__ import annotations

from datetime import date
from typing import Any

from .energy import is_day

KEEP_DAYS = 14
GAP_MIN_KWH = 2.0        # a day the battery moved less than this is not judged
GAP_SHARE = 0.8          # HomePower counting less than this share of what the battery itself counted: readings are missed
JUMP_KWH = 50.0          # a counter rising more than this, and by more than half its value, changed scale (firmware): a new start


def _num(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) != float("inf") else None


def _pair(v: Any) -> list[float] | None:
    if isinstance(v, (list, tuple)) and len(v) == 2 and all(_num(x) is not None for x in v):
        return [float(v[0]), float(v[1])]
    return None


class OwnCounters:
    """The battery's own charged/discharged totals (kWh) against HomePower's for the same battery, day by day."""

    def __init__(self, data: Any = None) -> None:
        self.days: dict[str, dict[str, dict[str, list[float]]]] = {}
        for did, days in (data.items() if isinstance(data, dict) else ()):
            if not isinstance(days, dict):
                continue
            kept = {}
            for day, rec in days.items():
                if is_day(day) and isinstance(rec, dict) and all(_pair(rec.get(k)) for k in ("own0", "hp0", "own", "hp")):
                    kept[str(day)] = {k: _pair(rec[k]) for k in ("own0", "hp0", "own", "hp")}
                    if held := _pair(rec.get("held")):          # (kWh it held at the day's first and last reading, #1319)
                        kept[str(day)]["held"] = held
            if kept:
                self.days[str(did)] = kept        # type: ignore[assignment]

    def update(self, day: str, did: str, own: tuple[float, float] | None, hp: tuple[float, float],
               held: float | None = None) -> None:
        """`held`: what the battery holds now (kWh), where its charge level is known."""
        if own is None or _pair(own) is None:
            return
        own_l, hp_l = [float(own[0]), float(own[1])], [float(hp[0]), float(hp[1])]
        days = self.days.setdefault(did, {})
        rec, now_held = days.get(day), _num(held)
        fresh = {"own0": own_l, "hp0": hp_l, "own": own_l, "hp": hp_l} | ({} if now_held is None else {"held": [now_held, now_held]})
        if rec is None:
            days[day] = fresh
            for old in sorted(days)[:-KEEP_DAYS]:
                del days[old]
            return
        for i in (0, 1):
            rise = own_l[i] - rec["own"][i]
            if rise < 0 or (rise > JUMP_KWH and rise > 0.5 * rec["own"][i]):
                # a reset or a change of steps: today's figures start again from here (both sides, so they stay comparable)
                days[day] = fresh
                return
        rec["own"], rec["hp"] = own_l, hp_l
        if "held" in rec and now_held is not None:
            rec["held"] = [rec["held"][0], now_held]

    def forget(self, did: str) -> None:
        self.days.pop(did, None)

    def latest(self, since: str, read: dict[str, dict[str, dict[str, float]]]) -> dict[str, tuple[float, float]]:
        """Each battery's own totals as last kept (#695): those from before the day `since` only while it has not been read on
        a day after them (Home Assistant off, or the battery out of reach, for days: #878). Read without them, it has stopped
        reporting them. `read`: Availability.days."""
        out = {}
        for did, kept in self.days.items():
            day = max(kept, default="")
            if day and (day >= since or not any(d > day and r["ok_s"] > 0 for d, r in read.get(did, {}).items())):
                out[did] = (kept[day]["own"][0], kept[day]["own"][1])
        return out

    def dump(self) -> dict[str, Any]:
        return self.days

    def rows(self, did: str, n: int = 7) -> list[dict[str, Any]]:
        """The last n days: what the battery counted and what HomePower counted (kWh), and HomePower's share of it."""
        out = []
        for day in sorted(self.days.get(did, {}))[-n:]:
            r = self.days[did][day]
            own_in, own_out = r["own"][0] - r["own0"][0], r["own"][1] - r["own0"][1]
            hp_in, hp_out = r["hp"][0] - r["hp0"][0], r["hp"][1] - r["hp0"][1]
            share = None
            if own_in + own_out >= GAP_MIN_KWH:
                share = round(100 * min(2.0, (hp_in + hp_out) / (own_in + own_out)))

            def pct(hp: float, own: float) -> int | None:      # charging and discharging apart (1 kWh or more of it)
                return round(100 * min(2.0, hp / own)) if own >= 1.0 else None
            out.append({"day": day, "own_in": round(own_in, 2), "own_out": round(own_out, 2), "hp_in": round(hp_in, 2),
                        "hp_out": round(hp_out, 2), "counted_pct": share, "in_pct": pct(hp_in, own_in), "out_pct": pct(hp_out, own_out)})
        return out

    def round_trip(self, did: str) -> float | None:
        """The battery's own round-trip figure over the days kept: what it says went out, and what it holds more now than at
        the start, over what it says went in. (Just after a night's charge that energy is in it, not lost, #1319.)"""
        rows = self.rows(did, KEEP_DAYS)
        kept = sum(r["held"][1] - r["held"][0] for r in self.days.get(did, {}).values() if "held" in r)
        i, o = sum(r["own_in"] for r in rows), sum(r["own_out"] for r in rows)
        return round(100 * max(0.0, o + kept) / i, 1) if i >= 5 and o >= 1 else None

    def gap(self, did: str, today: str) -> str | None:
        """A message when HomePower counted clearly less than the battery itself on the last two whole days: less in all, or
        less charging alone. (Charging alone matters: an X1 short of a third of its charging while its discharging matches
        can still be 80 % counted in all, and its round trip then reads over 100 %. Charging counted on the AC side reads
        more than at the cells, never less, so a shortfall there is energy missed.)"""
        def short(r: dict[str, Any]) -> bool:
            return r["counted_pct"] is not None and (r["counted_pct"] < GAP_SHARE * 100
                                                     or (r["in_pct"] is not None and r["in_pct"] < GAP_SHARE * 100))
        done = [r for r in self.rows(did, KEEP_DAYS) if r["day"] < today][-2:]
        if len(done) < 2 or not all(short(r) for r in done):
            return None
        last = done[-1]
        when = f"{date.fromisoformat(last['day']):%d-%m-%Y}"          # (day first, #1033)
        if last["counted_pct"] < GAP_SHARE * 100:
            head = (f"HomePower counted only {last['counted_pct']}% of the energy the battery itself counted on {when} "
                    f"({last['hp_in'] + last['hp_out']:.1f} of {last['own_in'] + last['own_out']:.1f} kWh in and out), two days running: ")
        else:     # its charging alone
            head = (f"HomePower counted only {last['in_pct']}% of the charging the battery itself counted on {when} "
                    f"({last['hp_in']:.1f} of {last['own_in']:.1f} kWh in), two days running: ")
        if all(r["out_pct"] is not None and r["out_pct"] >= 90 and r["in_pct"] is not None and r["in_pct"] < GAP_SHARE * 100 for r in done):
            # discharging matches and only charging is short: its power reading under-reports charging (a firmware fault
            # seen on Anker X1s charging from AC), not readings missed
            return head + ("its discharging matches, but its power reading shows less charging than it really does (a known "
                           "Anker X1 firmware fault when it charges from AC). Its own totals are the ones to trust. Insights > "
                           "Energy check has the figures.")
        return head + "some of its readings are being missed. Insights > Energy check has the figures."


def day_notes(name: str, avail: dict[str, Any] | None, counted: dict[str, Any] | None) -> list[str]:
    """Anything unusual about one battery's day, in a sentence each (the daily summary): hard to read, charged but never
    discharged, or HomePower counting clearly less than the battery itself."""
    out = []
    if avail and avail.get("online_pct") is not None and avail["online_pct"] < 95:
        out.append(f"{name} could be read only {avail['online_pct']:g}% of the day ({avail['dropouts']} dropout"
                   f"{'' if avail['dropouts'] == 1 else 's'}, the longest {avail['longest_min']:g} min).")
    if avail and avail.get("in_kwh", 0) >= 1 and avail.get("out_kwh", 0) < 0.1 and (avail.get("online_pct") or 0) >= 90:
        out.append(f"{name} charged {avail['in_kwh']:g} kWh but did not discharge.")
    if counted and counted.get("counted_pct") is not None and counted["counted_pct"] < GAP_SHARE * 100:
        out.append(f"HomePower counted only {counted['counted_pct']}% of what {name} itself counted.")
    return out


class Availability:
    """How much of each day each battery could be read: the share of the time, the dropouts and the longest one."""

    STEP_MAX_S = 120.0     # a longer pause between cycles (Home Assistant busy or stopped) is not counted either way

    def __init__(self, data: Any = None) -> None:
        self.days: dict[str, dict[str, dict[str, float]]] = {}
        for did, days in (data.items() if isinstance(data, dict) else ()):
            if isinstance(days, dict):
                self.days[str(did)] = {str(d): {k: _num(r.get(k)) or 0.0 for k in ("ok_s", "off_s", "drops", "longest_s", "in_kwh", "out_kwh")}
                                       for d, r in days.items() if isinstance(r, dict) and is_day(d)}
        self._last: dict[str, float] = {}           # when each battery was last seen (monotonic)
        self._gap: dict[str, float] = {}            # when its current dropout began (today's part of it)
        self._day: dict[str, str] = {}              # the day of its last cycle

    def update(self, day: str, did: str, online: bool, now_s: float, d_in: float = 0.0, d_out: float = 0.0) -> None:
        """One cycle: whether it could be read, and the energy HomePower counted into and out of it this step."""
        last = self._last.get(did)
        self._last[did] = now_s
        rec = self.days.setdefault(did, {}).setdefault(day, {"ok_s": 0.0, "off_s": 0.0, "drops": 0.0, "longest_s": 0.0})
        rec["in_kwh"] = rec.get("in_kwh", 0.0) + max(0.0, d_in)
        rec["out_kwh"] = rec.get("out_kwh", 0.0) + max(0.0, d_out)
        for old in sorted(self.days[did])[:-KEEP_DAYS]:
            del self.days[did][old]
        step = 0.0 if last is None else min(max(0.0, now_s - last), self.STEP_MAX_S)
        was, self._day[did] = self._day.get(did, day), day
        if was != day:
            self._gap.pop(did, None)        # a dropout running over midnight is part of both days: today's begins now (#734)
        if online:
            rec["ok_s"] += step
            began = self._gap.pop(did, None)
            if began is not None:
                rec["longest_s"] = max(rec["longest_s"], now_s - began)
        else:
            rec["off_s"] += step
            if did not in self._gap:
                self._gap[did] = now_s
                rec["drops"] += 1
            rec["longest_s"] = max(rec["longest_s"], now_s - self._gap[did])      # as it grows: a restart forgets when it began (#1308)

    def forget(self, did: str) -> None:
        self.days.pop(did, None)
        self._last.pop(did, None)
        self._gap.pop(did, None)
        self._day.pop(did, None)

    def view(self, did: str, now_s: float, n: int = 7) -> list[dict[str, Any]]:
        out = []
        days = self.days.get(did, {})
        newest = max(days) if days else None
        for day in sorted(days)[-n:]:
            r = days[day]
            longest = r["longest_s"]
            if day == newest and did in self._gap:                 # a dropout going on now
                longest = max(longest, now_s - self._gap[did])
            seen = r["ok_s"] + r["off_s"]
            out.append({"day": day, "online_pct": round(100 * r["ok_s"] / seen, 1) if seen >= 60 else None,
                        "dropouts": int(r["drops"]), "longest_min": round(longest / 60, 1),
                        "in_kwh": round(r.get("in_kwh", 0.0), 2), "out_kwh": round(r.get("out_kwh", 0.0), 2)})
        return out

    def dump(self) -> dict[str, Any]:
        return self.days


class ReadingLog:
    """The last day of readings, one row every STEP_S: the house's grid power and each battery's (online, charge %, power W,
    solar W, grid W). In memory only; it goes into the debug file so a real day can be replayed (tools/replay.py)."""

    STEP_S = 300
    KEEP = 288

    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []
        self._at: float | None = None

    def add(self, now_iso: str, wall: float, grid_w: float | None, batteries: dict[str, tuple[Any, ...]]) -> None:
        if self._at is not None and 0 <= wall - self._at < self.STEP_S:
            return             # (a clock gone backwards starts the steps again, rather than stopping the log until it catches up)
        self._at = wall
        def r(v: Any) -> float | None:
            return None if v is None else round(float(v), 1)
        self.rows.append({"t": now_iso, "grid_w": r(grid_w),
                          "b": {did: [bool(v[0]), r(v[1]), r(v[2]), r(v[3]), r(v[4])] for did, v in batteries.items()}})
        del self.rows[:-self.KEEP]

    def dump(self) -> dict[str, Any]:
        return {"step_s": self.STEP_S, "columns": ["online", "soc", "power_w", "pv_w", "grid_w"], "rows": list(self.rows)}
