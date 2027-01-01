"""Optional advice built on the readings (HA-free, tested without Home Assistant), each behind its own setting:

- battery losses per day and what they cost, and the drain while idle (#256)
- import at the standard rate while the batteries still hold charge, and why each battery was not covering it (#257)
- how high the batteries are charged against how low they go (sizing the overnight charge, #258)
- the house's always-on night load, split into the sockets HomePower knows and the rest, and whether it has risen (#259)
- a frost heater's energy on cold nights, to keep that much back before the next one (#263)
- energy and cost of each run of an appliance (a per-cycle energy sensor or a power sensor, #262)

Everything here only records and works out figures; the coordinator decides what to show or do with them."""
from __future__ import annotations

from collections import deque
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from math import ceil
from statistics import median
from typing import Any, cast

from .energy import finite, is_day

IDLE_W = 15.0                 # a battery moving less than this is idle: a falling charge level then is its own drain
MAX_STEP_S = 120.0            # a longer gap between readings (offline, a restart) is not counted as one step
PEAK_MIN_USABLE_KWH = 1.0     # standard-rate import only counts while at least this much is stored above the batteries' floors
NIGHT_HOURS = (1, 5)          # the always-on load is the house's use from 01:00 to 05:00, when little else runs
NIGHT_MIN_SAMPLES = 60        # a night seen for less than this many readings (a restart at 4:30) is not used
RISE_W, RISE_SHARE = 80.0, 0.2  # the always-on load has risen: the last 3 nights this much (and this share) above the 14 before


def _num(v: Any) -> float | None:
    f = finite(v, float("nan"))
    return None if f != f else f


def _day_dict(data: Any) -> dict[str, Any]:
    return {k: v for k, v in data.items() if is_day(k) and isinstance(v, dict)} if isinstance(data, dict) else {}


def _trim(days: dict[str, Any], keep: int) -> None:
    for old in sorted(days)[:-keep]:
        del days[old]


# ---------------------------------------------------------------- battery losses (#256)


class LossLog:
    """Each battery's energy in and out per day, its stored energy at the day's first and last reading, what the charging
    cost (the price paid for each kWh put in, solar free: not the ledger's cost per stored kWh, which has the losses in it
    already), and the energy it lost while idle. A day's loss is what went in less what came out, less what it still holds more
    than at the start: so a day that ends fuller is not counted as a loss."""

    KEEP_DAYS = 21

    def __init__(self, data: dict[str, Any] | None = None) -> None:
        self.days: dict[str, dict[str, dict[str, float | None]]] = {}
        for day, devs in _day_dict(data).items():
            for did, r in devs.items():
                if isinstance(r, dict):
                    self.days.setdefault(day, {})[str(did)] = {k: (_num(r.get(k)) if k in ("s0", "s1") else finite(r.get(k)))
                                                              for k in ("in", "out", "s0", "s1", "cost", "priced", "idle", "idle_s")}
        self._idle: dict[str, tuple[float, float]] = {}      # battery -> (stored kWh, wall time) at the last idle reading
        self._seen: dict[str, tuple[float, float]] = {}      # battery -> (stored kWh, wall time) at its last reading with a level
        from .baddata import NONE
        self.bad = NONE      # periods marked as bad data (#285): a day touching one is left out of the view (set by the coordinator)

    def dump(self) -> dict[str, Any]:
        return self.days

    def forget(self, did: str) -> None:
        for devs in self.days.values():
            devs.pop(did, None)
        self._idle.pop(did, None)
        self._seen.pop(did, None)

    def add(self, day: str, did: str, wall: float, in_kwh: float, out_kwh: float, stored_kwh: float | None, power_w: float | None,
            price: float | None) -> None:
        """One step for one battery: energy in and out since the last reading, the energy it holds now (None unknown), its
        power now and what a kWh of the energy going in costs now (main units, None unknown)."""
        r = self.days.setdefault(day, {}).setdefault(did, {"in": 0.0, "out": 0.0, "s0": None, "s1": None, "cost": 0.0,
                                                            "priced": 0.0, "idle": 0.0, "idle_s": 0.0})
        r["in"] = (r["in"] or 0.0) + max(0.0, in_kwh)
        r["out"] = (r["out"] or 0.0) + max(0.0, out_kwh)
        if price is not None and in_kwh > 0:
            r["cost"] = (r["cost"] or 0.0) + in_kwh * price
            r["priced"] = (r["priced"] or 0.0) + in_kwh
        if stored_kwh is not None:
            seen = self._seen.get(did)
            if r["s0"] is None:
                r["s0"] = stored_kwh
            elif r["s1"] is not None and (seen is None or wall - seen[1] > MAX_STEP_S):
                # not read for a while (offline, or Home Assistant restarted: nothing seen yet since): what its level did
                # meanwhile was not counted in or out, so it is neither a loss nor a gain: the day's start moves by it
                r["s0"] += stored_kwh - r["s1"]
            r["s1"] = stored_kwh
            self._seen[did] = (stored_kwh, wall)
        last = self._idle.pop(did, None)
        if stored_kwh is not None and power_w is not None and abs(power_w) < IDLE_W:
            if last is not None and 0 < wall - last[1] <= MAX_STEP_S:
                r["idle_s"] = (r.get("idle_s") or 0.0) + wall - last[1]       # how long it sat idle: its drain is per hour of that
                # its net fall: a level that moves a tenth up and down loses nothing (only the falls gave 9 % a day, #849)
                r["idle"] = (r["idle"] or 0.0) + last[0] - stored_kwh
            self._idle[did] = (stored_kwh, wall)
        _trim(self.days, self.KEEP_DAYS)

    @staticmethod
    def _loss(r: dict[str, float | None]) -> float | None:
        if r["s0"] is None or r["s1"] is None:
            return None
        return max(0.0, (r["in"] or 0.0) - (r["out"] or 0.0) - (r["s1"] - r["s0"]))

    def view(self, did: str, today: str, days: int = 7) -> dict[str, Any] | None:
        """The last `days` whole days (today left out: it is not over) and their averages; None with no whole day yet."""
        rows: list[dict[str, Any]] = []
        left_out, paid, priced = 0, 0.0, 0.0
        for day in sorted(d for d in self.days if d < today)[-days:]:
            r = self.days[day].get(did)
            if r is None:
                continue
            if self.bad.day(did, day):
                left_out += 1
                continue
            loss = self._loss(r)
            price = (r["cost"] or 0.0) / r["priced"] if r["priced"] else None
            paid, priced = paid + (r["cost"] or 0.0), priced + (r["priced"] or 0.0)
            rows.append({"day": day, "in_kwh": round(r["in"] or 0.0, 2), "out_kwh": round(r["out"] or 0.0, 2),
                         "loss_kwh": None if loss is None else round(loss, 2),
                         "cost": None if loss is None or price is None else round(loss * price, 3),
                         "idle_kwh": round(max(0.0, r["idle"] or 0.0), 2), "idle_h": round((r.get("idle_s") or 0.0) / 3600, 2)})
        if not rows:
            return {"days": [], "loss_kwh_day": None, "cost_day": None, "idle_kwh_day": None, "share": None,
                    "left_out": left_out} if left_out else None
        known = [x for x in rows if x["loss_kwh"] is not None]
        costed = [x for x in known if x["cost"] is not None]
        put_in = sum(x["in_kwh"] for x in known)
        lost = sum(x["loss_kwh"] for x in known)
        return {"days": rows,
                "loss_kwh_day": round(sum(x["loss_kwh"] for x in known) / len(known), 2) if known else None,
                "cost_day": round(sum(x["cost"] for x in costed) / len(costed), 3) if costed else None,
                "idle_kwh_day": round(sum(x["idle_kwh"] for x in rows) / len(rows), 2),
                "charge_price": round(paid / priced, 5) if priced else None,       # what a kWh going in cost: putting back what drained away costs that
                # more lost than went in: the rest came out of what it already held (standby drain, its own column), so a share
                # of what went in says nothing ("153.8% of what went in", #399)
                "share": round(100 * lost / put_in, 1) if put_in >= 0.5 and lost <= put_in else None,
                "left_out": left_out}


def efficient_first_weights(efficiency: dict[str, float | None]) -> dict[str, float]:
    """Settings > "use the most efficient battery first": a shared discharge leans hard towards the battery that gives back
    most of what it takes (its share weighted by its round trip against the best one's, to the fourth power: 98 % against
    66 % is about 5 to 1). Batteries with no measured round trip count as average; with fewer than two measured, no change."""
    known = {k: v for k, v in efficiency.items() if v is not None and v > 0}
    if len(known) < 2:
        return {k: 1.0 for k in efficiency}
    best, mid = max(known.values()), median(known.values())
    return {k: round(max(0.05, ((known.get(k) or mid) / best) ** 4), 3) for k in efficiency}


# ---------------------------------------------------------------- efficiency by power level (#287)

BANDS = ((0, 1000, "<1 kW"), (1000, 2000, "1-2 kW"), (2000, 3000, "2-3 kW"), (3000, 10 ** 9, "3+ kW"))
BAND_MIN_KWH = 1.0          # a band is given a figure once this much has gone through it


def band_of(power_w: float) -> int:
    p = abs(power_w)
    return next(i for i, (lo, hi, _n) in enumerate(BANDS) if lo <= p < hi)


class PowerEff:
    """Each battery's one-way efficiency at each power level, per day: while charging, the stored energy gained (from its
    charge level) per kWh that went in; while discharging, the kWh that came out per kWh of stored energy it used. Their
    product is the round trip for that pair of powers. Days marked as bad data (#285) are left out.

    The charge level moves in steps (whole points, some batteries minutes late), so a step says nothing of the power at that
    moment: it is set against all the energy since the step before (#751). A stretch between two steps counts when it all went
    one way, nearly all of it at one power level, without standing idle for long in between; the others are left out. So is one
    whose first step went the other way: turned round just after it, the level steps back over the same edge after next to no
    energy (#903). And one before which the battery worked at another level: a charge level that comes late is still that one's
    (#1340)."""

    KEEP_DAYS = 30
    WAY = 4                  # how the days kept were measured: those saved before #751, #903 and #1340 counted steps wrongly, and are dropped (#777)
    MOSTLY = 0.8             # this much of a stretch's energy at one power level: the stretch is that level's
    IDLE_MAX_S = 600.0       # idle this long within a stretch: its own drain is in the step too
    LATE_S = 240.0           # at the same power level for (MOSTLY of) this long before the stretch too: a charge level may be 3 minutes old

    def __init__(self, data: dict[str, Any] | None = None) -> None:
        self.days: dict[str, dict[str, dict[str, list[list[float]]]]] = {}
        for day, devs in _day_dict(data.get("days") if isinstance(data, dict) and data.get("way") == self.WAY else None).items():
            for did, r in devs.items():
                if not isinstance(r, dict):
                    continue
                for side in ("c", "d"):
                    rows = r.get(side)
                    if isinstance(rows, list) and len(rows) == len(BANDS):
                        self.days.setdefault(day, {}).setdefault(str(did), {})[side] = [
                            [finite(x[0]), finite(x[1])] if isinstance(x, list) and len(x) == 2 else [0.0, 0.0] for x in rows]
        self._last: dict[str, tuple[float, float]] = {}     # battery -> (stored kWh, wall time) at its last reading
        # battery -> the energy since its level last changed: (side, band) -> kWh, and the seconds idle ("" , 0). None until a first change
        self._open: dict[str, dict[tuple[str, int], float] | None] = {}
        self._up: dict[str, bool] = {}                     # battery -> did its level's last change go up?
        self._recent: dict[str, deque[tuple[float, float, tuple[str, int]]]] = {}      # battery -> its last LATE_S: (until when, for how long, at what)
        self._before: dict[str, dict[tuple[str, int], float]] = {}                     # battery -> the same when the stretch under way began: what -> seconds
        from .baddata import NONE
        self.bad = NONE

    def dump(self) -> dict[str, Any]:
        return {"way": self.WAY, "days": self.days}

    def forget(self, did: str) -> None:
        for devs in self.days.values():
            devs.pop(did, None)
        self._last.pop(did, None)
        self._open.pop(did, None)
        self._up.pop(did, None)
        self._recent.pop(did, None)
        self._before.pop(did, None)

    def add(self, day: str, did: str, wall: float, stored_kwh: float | None, power_w: float | None, in_kwh: float, out_kwh: float) -> None:
        last = self._last.pop(did, None)
        if stored_kwh is None:
            return
        self._last[did] = (stored_kwh, wall)
        if last is None or power_w is None or not 0 < wall - last[1] <= MAX_STEP_S:
            self._open.pop(did, None)                    # energy missed: wait for the next change of level
            self._recent.pop(did, None)
            return
        recent = self._recent.setdefault(did, deque())
        recent.append((wall, wall - last[1], ("", 0) if abs(power_w) < IDLE_W else ("c" if power_w > 0 else "d", band_of(power_w))))
        while recent[0][0] <= wall - self.LATE_S:
            recent.popleft()
        part = self._open.get(did)
        if part is not None:
            if abs(power_w) < IDLE_W:
                part["", 0] = part.get(("", 0), 0.0) + wall - last[1]
            else:
                key = ("c" if power_w > 0 else "d", band_of(power_w))
                part[key] = part.get(key, 0.0) + max(0.0, in_kwh if power_w > 0 else out_kwh)
        moved = stored_kwh - last[0]
        if moved == 0:
            return
        self._open[did] = {}
        before, self._before[did] = self._before.get(did) or {}, {}
        for _at, secs, what in recent:
            self._before[did][what] = self._before[did].get(what, 0.0) + secs
        turned = self._up.get(did) is not (up := moved > 0)
        self._up[did] = up
        if not part or turned or part.pop(("", 0), 0.0) > self.IDLE_MAX_S or len({side for side, _b in part}) != 1:
            return
        energy, (side, b) = sum(part.values()), max(part, key=lambda k: part[k])
        if energy <= 0 or part[side, b] < self.MOSTLY * energy or before.get((side, b), 0.0) < self.MOSTLY * self.LATE_S:
            return
        r = self.days.setdefault(day, {}).setdefault(did, {})
        rows = r.setdefault(side, [[0.0, 0.0] for _ in BANDS])
        rows[b][0] += energy
        rows[b][1] += moved if side == "c" else -moved
        _trim(self.days, self.KEEP_DAYS)

    def view(self, did: str) -> dict[str, Any] | None:
        """{"charge": [pct or None per band], "discharge": [...], "kwh": {"charge": [...], "discharge": [...]}}, None when
        nothing is recorded. A one-way figure is capped at 100 % (the charge level's whole points can read a little high)."""
        tot = {"c": [[0.0, 0.0] for _ in BANDS], "d": [[0.0, 0.0] for _ in BANDS]}
        seen = False
        for day, devs in self.days.items():
            r = devs.get(did)
            if r is None or self.bad.day(did, day):
                continue
            for side, rows in r.items():
                seen = True
                for i, (e, st) in enumerate(rows):
                    tot[side][i][0] += e
                    tot[side][i][1] += st
        if not seen:
            return None

        def pct(side: str) -> list[float | None]:
            out: list[float | None] = []
            for e, st in tot[side]:
                if e < BAND_MIN_KWH:
                    out.append(None)
                else:
                    ratio = st / e if side == "c" else (e / st if st > 0 else 0.0)
                    out.append(round(100 * max(0.0, min(1.0, ratio)), 1))
            return out

        return {"bands": [n for _lo, _hi, n in BANDS], "charge": pct("c"), "discharge": pct("d"),
                "kwh": {"charge": [round(e, 1) for e, _s in tot["c"]], "discharge": [round(e, 1) for e, _s in tot["d"]]}}

    def discharge_at(self, did: str, power_w: float) -> float | None:
        """The battery's measured discharge efficiency (%) at that power, None until known."""
        v = self.view(did)
        return None if v is None else v["discharge"][band_of(power_w)]


# ---------------------------------------------------------------- import at the standard rate while charge is stored (#257)

CAUSES = ("reserve", "limit", "fixed_output", "not_discharging", "following", "told")
# "following" is counted when the output has just moved. On four real batteries an output that follows the house moves in 5 to 30 %
# of the readings and a fixed one in 1 % at most, so this share of them tells the two apart (#874).
FOLLOWS_W, FOLLOWS_SHARE, FOLLOWS_OF, FOLLOWS_MIN = 50.0, 0.15, 0.04, 3
CAUSE_TEXT = {"reserve": "at its lowest allowed charge", "limit": "already giving all it can",
              "fixed_output": "giving a fixed output below the house's use", "not_discharging": "not discharging (its own schedule or mode)",
              "following": "following the house's use, a few seconds behind", "told": "held or charging, as HomePower told it"}


def import_cause(soc: float | None, floor_pct: float, power_w: float | None, max_discharge_w: float, was_w: float | None = None,
                 told: bool = False) -> str | None:
    """Why a battery is not covering the house's import: None when it cannot tell (no charge level). `was_w`: its power a cycle ago;
    `told`: HomePower has it on Hold or charging, so its own app is not where to look (#1233)."""
    if soc is None:
        return None
    if soc <= floor_pct + 2:
        return "reserve"
    p = -(power_w or 0.0)
    if max_discharge_w > 0 and p >= 0.9 * max_discharge_w:
        return "limit"
    was = -(was_w or 0.0)
    if min(p, was) > 30 and abs(p - was) > max(FOLLOWS_W, FOLLOWS_SHARE * max(p, was)):
        return "following"
    return "fixed_output" if p > 30 else "told" if told else "not_discharging"


class PeakImport:
    """Per day: grid energy bought at the standard (not cheap) rate while the batteries held usable charge, what it cost, from
    when, the most that was stored meanwhile, and how often each battery was in each state (CAUSES)."""

    KEEP_DAYS = 14
    LEAST_KWH = 0.05        # less in a day is a moment's lag: nothing to explain, and too few readings to say why (#1129)

    def __init__(self, data: dict[str, Any] | None = None) -> None:
        self.days: dict[str, dict[str, Any]] = {}
        for day, r in _day_dict(data).items():
            causes = r.get("causes") if isinstance(r.get("causes"), dict) else {}
            self.days[day] = {"kwh": finite(r.get("kwh")), "cost": finite(r.get("cost")), "stored": finite(r.get("stored")),
                              "price": finite(r.get("price")), "from": str(r.get("from") or "")[:5],
                              "causes": {str(d): {c: int(finite(n)) for c, n in v.items() if c in CAUSES}
                                         for d, v in causes.items() if isinstance(v, dict)}}

    def dump(self) -> dict[str, Any]:
        return self.days

    def add(self, now: datetime, import_kwh: float, price: float | None, cheap: bool | None, usable_kwh: float,
            causes: dict[str, str | None]) -> None:
        """One step: grid energy imported since the last reading, the price now (main units), whether it is the cheap rate,
        the energy stored above the floors and why each battery is not covering it."""
        if import_kwh <= 0 or cheap is not False or usable_kwh < PEAK_MIN_USABLE_KWH:
            return
        day = now.strftime("%Y-%m-%d")
        r = self.days.setdefault(day, {"kwh": 0.0, "cost": 0.0, "stored": 0.0, "price": 0.0, "from": f"{now:%H:%M}", "causes": {}})
        r["kwh"] += import_kwh
        r["cost"] += import_kwh * (price or 0.0)
        r["stored"] = max(r["stored"], usable_kwh)
        r["price"] = max(r["price"], price or 0.0)
        for did, c in causes.items():
            if c is not None:
                per = r["causes"].setdefault(did, {})
                per[c] = per.get(c, 0) + 1
        _trim(self.days, self.KEEP_DAYS)

    def forget(self, did: str) -> None:
        for r in self.days.values():
            r["causes"].pop(did, None)

    @staticmethod
    def main_cause(r: dict[str, Any], did: str) -> str | None:
        per = dict(r["causes"].get(did) or {})
        moved, still = per.pop("following", 0), per.get("fixed_output", 0)
        if moved >= FOLLOWS_MIN and moved >= FOLLOWS_OF * (moved + still):
            per.pop("fixed_output", None)                 # between two moves it was following just the same
            per["following"] = moved + still
        elif moved:
            per["fixed_output"] = moved + still
        return max(per, key=lambda c: (per[c], -CAUSES.index(c))) if per else None

    def view(self, days: int = 7) -> list[dict[str, Any]]:
        return [{"day": d, "kwh": round(r["kwh"], 2), "cost": round(r["cost"], 3), "stored_kwh": round(r["stored"], 1),
                 "price": round(r["price"], 4), "from": r["from"], "causes": {did: self.main_cause(r, did) for did in r["causes"]}}
                for d, r in sorted(self.days.items())[-days:] if r["kwh"] >= self.LEAST_KWH]


def peak_text(r: dict[str, Any], names: dict[str, str], currency: str) -> str:
    """'Imported 0.8 kWh at £0.289 from 22:00 with 25.0 kWh stored: X not discharging (its own schedule or mode).'"""
    why = "; ".join(f"{names.get(did, did)} {CAUSE_TEXT[c]}" for did, c in sorted(r["causes"].items()) if c)
    return (f"Imported {r['kwh']:.1f} kWh at up to {currency}{r['price']:.3f} from {r['from']} with {r['stored_kwh']:.1f} kWh stored"
            + (f": {why}." if why else "."))


# ---------------------------------------------------------------- charge levels and the always-on load (#258, #259)


class HouseNights:
    """Per day: the combined charge level's highest and lowest (sizing the overnight charge), and the house's and each
    socket's average power in the small hours (the always-on load)."""

    KEEP_DAYS = 30

    def __init__(self, data: dict[str, Any] | None = None) -> None:
        self.days: dict[str, dict[str, Any]] = {}
        for day, r in _day_dict(data).items():
            soc = r.get("soc") if isinstance(r.get("soc"), list) and len(r["soc"]) == 2 else None
            house = r.get("house") if isinstance(r.get("house"), list) and len(r["house"]) == 2 else None
            socks = r.get("sockets") if isinstance(r.get("sockets"), dict) else {}
            self.days[day] = {"soc": None if soc is None else [finite(soc[0]), finite(soc[1])],
                              "house": None if house is None else [finite(house[0]), int(finite(house[1]))],
                              "sockets": {str(k): [finite(v[0]), int(finite(v[1]))] for k, v in socks.items()
                                          if isinstance(v, list) and len(v) == 2}}

    def dump(self) -> dict[str, Any]:
        return self.days

    def move(self, old: str, new: str) -> None:
        """A socket (a meter's circuit) is known by another id now: its nights go with it (#1323)."""
        for r in self.days.values():
            if old in r["sockets"]:
                r["sockets"][new] = r["sockets"].pop(old)

    def forget(self, sid: str) -> None:
        """A socket was removed: another one with the same name starts afresh (#1324)."""
        for r in self.days.values():
            r["sockets"].pop(sid, None)

    def _day(self, day: str) -> dict[str, Any]:
        r = self.days.setdefault(day, {"soc": None, "house": None, "sockets": {}})
        _trim(self.days, self.KEEP_DAYS)
        return r

    def add(self, now: datetime, soc: float | None, house_w: float | None, sockets: dict[str, float | None]) -> None:
        day = now.strftime("%Y-%m-%d")
        r = self._day(day)
        if soc is not None:
            r["soc"] = [soc, soc] if r["soc"] is None else [max(r["soc"][0], soc), min(r["soc"][1], soc)]
        if NIGHT_HOURS[0] <= now.hour < NIGHT_HOURS[1] and house_w is not None and house_w >= 0:
            h = r["house"] or [0.0, 0]
            r["house"] = [h[0] + house_w, h[1] + 1]
            for sid, w in sockets.items():
                if w is not None and w >= 0:
                    s = r["sockets"].setdefault(sid, [0.0, 0])
                    s[0] += w
                    s[1] += 1

    def night(self, day: str) -> dict[str, Any] | None:
        """That night's always-on load: the house's and each socket's average power (W), None if too little was seen."""
        r = self.days.get(day)
        if r is None or not r["house"] or r["house"][1] < NIGHT_MIN_SAMPLES:
            return None
        n = r["house"][1]
        # a socket read for only part of the night is averaged over its own readings (it reports less often)
        return {"house_w": r["house"][0] / n, "sockets": {k: v[0] / v[1] for k, v in r["sockets"].items() if v[1] >= NIGHT_MIN_SAMPLES / 4}}

    def nights(self, today: str, n: int) -> list[tuple[str, dict[str, Any]]]:
        """The last `n` usable nights up to and including today's (once today's small hours are over)."""
        out = [(d, x) for d in sorted(self.days) if d <= today and (x := self.night(d)) is not None]
        return out[-n:]

    @staticmethod
    def _done(today: str, now_hour: int) -> str:
        """The last night whose small hours are over: today's from 05:00, else yesterday's."""
        return today if now_hour >= NIGHT_HOURS[1] else (date.fromisoformat(today) - timedelta(days=1)).isoformat()

    def base_load(self, today: str, now_hour: int, sockets: list[str]) -> dict[str, Any] | None:
        """The always-on load from the last 7 nights (median), split into the sockets and what no socket measures."""
        rows = self.nights(self._done(today, now_hour), 7)
        if not rows:
            return None
        house = median(x["house_w"] for _, x in rows)
        per = {sid: median(v) for sid in sockets if (v := [x["sockets"][sid] for _, x in rows if sid in x["sockets"]])}
        return {"nights": len(rows), "house_w": round(house), "sockets": {k: round(v, 1) for k, v in per.items()},
                "unmetered_w": round(max(0.0, house - sum(per.values())))}

    def risen(self, today: str, now_hour: int) -> tuple[float, float] | None:
        """(the last 3 nights' always-on load, the 14 nights' before) when it has risen and stayed up, else None. Only
        finished nights count: one still being measured could tip it either way."""
        rows = self.nights(self._done(today, now_hour), 17)
        if len(rows) < 10:
            return None
        now_w = median(x["house_w"] for _, x in rows[-3:])
        before = median(x["house_w"] for _, x in rows[:-3])
        # a lower spell among those nights is time away, not the usual: where it stood as high as now before that spell, coming
        # home is not something new staying on (#736)
        older = [x["house_w"] for _, x in self.nights(self._done(today, now_hour), self.KEEP_DAYS)[:-3]]
        low = next((i for i in range(len(older) - 1, -1, -1) if older[i] < now_w - RISE_W / 2), 0)
        if sum(1 for w in older[:low] if w >= now_w - RISE_W / 2) >= 3:
            return None
        if now_w - before >= RISE_W and now_w >= before * (1 + RISE_SHARE) and min(x["house_w"] for _, x in rows[-3:]) > before + RISE_W / 2:
            return round(now_w), round(before)
        return None

    def levels(self, today: str, n: int = 7) -> dict[str, Any] | None:
        """The usual highest and lowest combined charge level over the last `n` whole days (today left out)."""
        rows = [r["soc"] for d, r in sorted(self.days.items()) if d < today and r["soc"] is not None][-n:]
        if len(rows) < 3:
            return None
        return {"days": len(rows), "top_pct": round(median(x[0] for x in rows)), "low_pct": round(median(x[1] for x in rows))}


def yearly_cost(watts: float, price: float | None) -> float | None:
    """What a steady load costs in a year at a price per kWh (main units)."""
    return None if price is None else round(watts / 1000 * 24 * 365 * price, 2)


def sized_target(use_kwh: float | None, solar_kwh: float | None, share: float, capacity_kwh: float, floor_pct: float,
                 margin_pct: float, given: float = 1.0) -> int | None:
    """The overnight charge level that covers the coming day's use after the cheap rate, less the solar that will reach the
    batteries, plus a margin, on top of the batteries' floor (#258). `given`: the part of the energy stored that comes out
    again (#877). None until the usual use is known."""
    if use_kwh is None or capacity_kwh <= 0:
        return None
    need = max(0.0, use_kwh * (1 + margin_pct / 100) - max(0.0, solar_kwh or 0.0) * share)
    return int(max(floor_pct, min(100, ceil(floor_pct + 100 * need / given / capacity_kwh))))


# ---------------------------------------------------------------- storm from a number (#261)


def storm_from_number(value: float | None, below: float | None, above: float | None) -> bool:
    """Lightning closer than `below` (a distance sensor), or gusts / strikes above `above`: a likely outage."""
    if value is None:
        return False
    return (below is not None and value < below) or (above is not None and value > above)


def max_gust(forecast: list[Any], now: datetime, hours: float = 12) -> float | None:
    """The strongest gust (else wind) a weather entity's hourly forecast gives for the next `hours`."""
    end, best = now + timedelta(hours=hours), None
    for f in forecast if isinstance(forecast, list) else []:
        if not isinstance(f, dict):
            continue
        try:
            t = datetime.fromisoformat(str(f.get("datetime")))
        except ValueError:
            continue
        v = _num(f.get("wind_gust_speed")) if f.get("wind_gust_speed") is not None else _num(f.get("wind_speed"))
        if v is not None and now - timedelta(hours=1) <= t.astimezone(now.tzinfo) <= end:
            best = v if best is None else max(best, v)
    return best


# ---------------------------------------------------------------- frost heaters on cold nights (#263)


def calendar_spans(reply: Any, entity: str) -> list[tuple[datetime, datetime, str]]:
    """The events in a calendar.get_events reply: (start, end, summary), with times (an all-day event: its whole days)."""
    items = ((reply or {}).get(entity) or {}).get("events") if isinstance(reply, dict) else None
    out: list[tuple[datetime, datetime, str]] = []
    for ev in items if isinstance(items, list) else []:
        if not isinstance(ev, dict):
            continue
        try:
            a, b = datetime.fromisoformat(str(ev.get("start"))), datetime.fromisoformat(str(ev.get("end")))
        except ValueError:
            continue
        if (a.tzinfo is None) == (b.tzinfo is None) and b > a:
            out.append((a, b, str(ev.get("summary") or "")[:120]))
    return out          # (sorted once all-day ones have the home's time zone: outage_window)


def outage_window(spans: list[tuple[datetime, datetime, str]], now: datetime, lead_h: float) -> dict[str, Any] | None:
    """Planned power cuts (#293): the one being prepared for or under way (from `lead_h` hours before it until it ends),
    else the next one; None with none ahead. An all-day event's dates are taken at the home's midnight."""
    def aware(t: datetime) -> datetime:
        return t if t.tzinfo is not None else t.replace(tzinfo=now.tzinfo)

    ahead = sorted(((aware(a), aware(b), n) for a, b, n in spans if aware(b) > now), key=lambda x: x[0])
    if not ahead:
        return None
    a, b, name = ahead[0]
    # (in UTC: taken off the local time, the hours before it are one out over a clock change, #857)
    active = a.astimezone(timezone.utc) - timedelta(hours=lead_h) <= now
    return {"start": a.isoformat(), "end": b.isoformat(), "summary": name, "active": active, "under_way": a <= now}


def night_of(now: datetime) -> str | None:
    """The night a reading belongs to (the date it started), 18:00 to 09:00; None in the day."""
    if now.hour >= 18:
        return now.date().isoformat()
    if now.hour < 9:
        return (now.date() - timedelta(days=1)).isoformat()
    return None


def night_low(forecast: list[Any], night: date, tz: Any) -> float | None:
    """The lowest temperature a weather forecast gives for the night that starts on `night` (18:00 to 09:00): hourly
    readings where it has them, else the next day's daily low. In the forecast's own unit."""
    start = datetime.combine(night, datetime.min.time()).replace(hour=18, tzinfo=tz)
    end, hourly, daily = start + timedelta(hours=15), [], None
    for f in forecast if isinstance(forecast, list) else []:
        if not isinstance(f, dict):
            continue
        try:
            t = datetime.fromisoformat(str(f.get("datetime"))).astimezone(tz)
        except ValueError:
            continue
        if f.get("templow") is not None and t.date() == night + timedelta(days=1):
            daily = _num(f.get("templow"))
        v = _num(f.get("temperature"))
        if v is not None and start <= t <= end and f.get("templow") is None:
            hourly.append(v)
    return min(hourly) if hourly else daily


class FrostLog:
    """Per night: the frost heater's energy (kWh) and the lowest outdoor temperature seen."""

    KEEP_NIGHTS = 120

    def __init__(self, data: dict[str, Any] | None = None) -> None:
        self.nights: dict[str, dict[str, float | None]] = {
            k: {"kwh": finite(v.get("kwh")), "low": _num(v.get("low"))} for k, v in _day_dict(data).items()}

    def dump(self) -> dict[str, Any]:
        return self.nights

    def add(self, now: datetime, kwh: float, temp_c: float | None) -> None:
        night = night_of(now)
        if night is None:
            return
        r = self.nights.setdefault(night, {"kwh": 0.0, "low": None})
        r["kwh"] = (r["kwh"] or 0.0) + max(0.0, kwh)
        if temp_c is not None:
            r["low"] = temp_c if r["low"] is None else min(r["low"], temp_c)
        _trim(self.nights, self.KEEP_NIGHTS)

    def reserve_kwh(self, below_c: float, before: str) -> tuple[float | None, int]:
        """What the heater used on the past nights as cold as `below_c` (median, kWh) and how many such nights there were."""
        cold = [r["kwh"] or 0.0 for d, r in self.nights.items() if d < before and r["low"] is not None and r["low"] <= below_c + 1
                and (r["kwh"] or 0.0) > 0.05]
        return (round(median(cold), 2) if cold else None), len(cold)


def frost_left(kwh: float, used_kwh: float) -> float:
    """What of the night's `kwh` is still to be kept once the heater has used `used_kwh`: the level came down for nobody, and the
    heater ran on the grid beside it (#1335). In quarters, so that the battery is let go a few times a night, not at every per cent."""
    return ceil(max(0.0, 1 - used_kwh / kwh) * 4) / 4 * kwh if kwh > 0 else 0.0


def frost_floor_pct(reserve_kwh: float, capacity_kwh: float, base_pct: float, given: float = 1.0) -> int:
    """The charge level that keeps `reserve_kwh` for the heater above the batteries' own floor. `given`: the part of what is
    stored that comes out (#877)."""
    if capacity_kwh <= 0 or reserve_kwh <= 0:
        return 0
    return int(min(100, ceil(base_pct + 100 * reserve_kwh / given / capacity_kwh)))


# ---------------------------------------------------------------- appliance runs (#262)


RUN_GAP_S = 2 * 3600          # a per-cycle energy that has not risen for this long: the run is over
POWER_ON_W = 30.0             # a power-sensor appliance (a 3D printer) is running above this
POWER_OFF_S = 600             # and its run is over after this long below it
KEEP_RUNS = 10


@dataclass
class _Live:
    kwh: float = 0.0
    cost: float = 0.0
    priced: bool = True
    start: str = ""
    last_t: float = 0.0       # wall time of the last rise (energy) / of the last reading above POWER_ON_W (power)
    last_v: float | None = None


class RunLog:
    """Energy and cost of each run of an appliance, priced at the time it ran: from a sensor that counts one cycle's energy
    (it starts again at each programme: a washing machine's) or from its power (a 3D printer's prints)."""

    def __init__(self, data: dict[str, Any] | None = None) -> None:
        src = data if isinstance(data, dict) else {}
        self.runs: dict[str, list[dict[str, Any]]] = {}
        for ent, rows in (src.get("runs") or {}).items() if isinstance(src.get("runs"), dict) else ():
            if isinstance(rows, list):
                self.runs[str(ent)] = [{"start": str(r.get("start") or ""), "end": str(r.get("end") or ""), "kwh": finite(r.get("kwh")),
                                        "cost": _num(r.get("cost"))} for r in rows if isinstance(r, dict)][-KEEP_RUNS:]
        self._live: dict[str, _Live] = {}            # the runs under way, kept over a restart: one is a run, not two halves (#809)
        for ent, r in (src.get("live") or {}).items() if isinstance(src.get("live"), dict) else ():
            t = finite(r.get("last_t")) if isinstance(r, dict) else 0.0
            if t > 0:
                self._live[str(ent)] = _Live(finite(r.get("kwh")), finite(r.get("cost")), bool(r.get("priced", True)), str(r.get("start") or ""),
                                             t, _num(r.get("last_v")))

    def dump(self, clock_ahead_s: float = 0.0) -> dict[str, Any]:
        """`clock_ahead_s`: how far the clock is ahead of the time readings are given by (it was put right since the start,
        #1226): the times are saved as the clock has them, which is what the next start goes by."""
        return {"runs": self.runs, "live": {e: {**asdict(x), "last_t": x.last_t + clock_ahead_s} for e, x in self._live.items()}}

    def keep_only(self, entities: set[str]) -> None:
        for ent in [e for e in self.runs if e not in entities]:
            del self.runs[ent]
        for ent in [e for e in self._live if e not in entities]:
            del self._live[ent]

    def move(self, old: str, new: str) -> bool:
        """A sensor renamed: its runs go by its new id. True when it had any."""
        had = False
        for table in cast("tuple[dict[str, Any], ...]", (self.runs, self._live)):
            if old in table:
                table[new], had = table.pop(old), True
        return had

    def _close(self, ent: str, live: _Live, end: str) -> None:
        if live.kwh >= 0.02:
            self.runs.setdefault(ent, []).append({"start": live.start, "end": end, "kwh": round(live.kwh, 3),
                                                  "cost": round(live.cost, 3) if live.priced else None})
            self.runs[ent] = self.runs[ent][-KEEP_RUNS:]
        self._live.pop(ent, None)

    def energy(self, ent: str, now: datetime, wall: float, kwh: float | None, price: float | None) -> None:
        """A per-cycle energy reading (kWh)."""
        live = self._live.get(ent)
        if live is not None and live.kwh > 0 and wall - live.last_t > RUN_GAP_S:
            self._close(ent, live, (now - timedelta(seconds=wall - live.last_t)).isoformat(timespec="minutes"))
            live = None
        if kwh is None:
            return
        if live is None:
            self._live[ent] = _Live(start="", last_t=wall, last_v=kwh)
            return
        last = live.last_v if live.last_v is not None else kwh
        if kwh < last - 0.005:          # the counter started again: a new programme (the last one is over)
            if live.kwh > 0:            # (it ended when it last used energy, not when the next one began)
                self._close(ent, live, (now - timedelta(seconds=wall - live.last_t)).isoformat(timespec="minutes"))
            self._live[ent] = live = _Live(start="", last_t=wall, last_v=0.0)
            last = 0.0
        rise = kwh - last
        live.last_v = last          # (a smaller rise waits until enough has come: a finely counting sensor lost a fifth, #1315)
        if rise > 0.0005:
            live.last_v = kwh
            if not live.start:
                live.start = now.isoformat(timespec="minutes")
            live.kwh += rise
            live.cost += rise * (price or 0.0)
            live.priced = live.priced and price is not None
            live.last_t = wall

    def power(self, ent: str, now: datetime, wall: float, watts: float | None, step_s: float, price: float | None) -> None:
        """A power reading (W); `step_s` since the last one."""
        live = self._live.get(ent)
        if live is not None and wall - live.last_t > POWER_OFF_S:       # (also one from before a long stop: what runs now is another)
            self._close(ent, live, (now - timedelta(seconds=wall - live.last_t)).isoformat(timespec="minutes"))
            live = None
        on = watts is not None and watts > POWER_ON_W
        if on:
            assert watts is not None
            if live is None:
                live = self._live[ent] = _Live(start=now.isoformat(timespec="minutes"), last_t=wall)
            kwh = watts * min(max(step_s, 0.0), MAX_STEP_S) / 3_600_000
            live.kwh += kwh
            live.cost += kwh * (price or 0.0)
            live.priced = live.priced and price is not None
            live.last_t = wall

    def view(self, ent: str) -> dict[str, Any]:
        live = self._live.get(ent)
        return {"runs": list(reversed(self.runs.get(ent, []))),
                "now": {"start": live.start, "kwh": round(live.kwh, 3), "cost": round(live.cost, 3) if live.priced else None}
                if live is not None and live.kwh > 0 else None}


def delay_value(start: datetime, now: datetime, unit: str | None, lo: float, hi: float, step: float) -> tuple[float, str]:
    """What to set an appliance's own delay-start number to so that it starts at `start` (its unit: h, min or s), and "long"
    when that is cut to the longest delay it allows (it starts earlier than planned) or "short" when it is raised to its
    shortest (later than planned). Rounded down to its step, so otherwise it never starts later than planned."""
    secs = max(0.0, (start.astimezone(timezone.utc) - now.astimezone(timezone.utc)).total_seconds())     # real hours, over a clock change too (#860)
    u = str(unit or "h").strip().lower()
    v = secs / 3600 if u in ("h", "hr", "hrs", "hour", "hours") else secs if u in ("s", "sec", "secs", "second", "seconds") else secs / 60
    st = step if step > 0 else 1.0
    v = round(int(v / st + 1e-9) * st, 6)
    return max(lo, min(hi, v)), "long" if v > hi else "short" if v < lo else ""
