"""Learning and bookkeeping that sits on top of the live readings (HA-free, tested without Home Assistant):
the household's usual load by time of day, daily self-consumption / cheap-rate shares, weekly battery health,
the combined "home battery" figures, and saved scenes."""
from __future__ import annotations

from typing import Any

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from statistics import median

from .clock import later

# ---------------------------------------------------------------- usual load by time of day



def week_words(week: str) -> str:
    """'2026-W50' as people read it: 'the week of 07-12-2026' (its Monday, day first); anything else as it is."""
    try:
        y, w = str(week).split("-W")
        return f"the week of {date.fromisocalendar(int(y), int(w), 1):%d-%m-%Y}"
    except ValueError:
        return f"week {week}"

class LoadProfile:
    """Average house load for each half-hour of the day, learned across days.

    Readings arrive every few seconds, so each visit to a half-hour is first averaged on its own, and that visit average is
    then blended into the long-term figure (so a slot reflects the whole half-hour, not just its last minutes). Weekdays and
    weekends are kept apart, and so is the use while the house is empty (`away`), which goes by only then: learned as the usual
    use, a fortnight of it left the goals short for days after coming home (#1336). A slot is only trusted after MIN_VISITS days,
    so a fresh profile never invents a number."""

    ALPHA = 0.25            # weight of the newest day against the history
    MIN_VISITS = 2
    MIN_SAMPLES_PER_VISIT = 6   # ignore a half-hour that was barely observed (e.g. Home Assistant restarted in it)

    def __init__(self, data: dict[str, Any] | None = None) -> None:
        from .energy import finite

        d = data if isinstance(data, dict) else {}
        self.avg: dict[str, list[float]] = {k: [0.0] * 48 for k in ("wd", "we", "aw")}
        self.n: dict[str, list[int]] = {k: [0] * 48 for k in ("wd", "we", "aw")}
        self.away = False                     # away long enough that the house is empty (set by the coordinator each cycle)
        for k in ("wd", "we", "aw"):
            # A damaged save (nulls, text, NaN, wrong length) starts that half of the week afresh: a bad number here would stop
            # every goal with an automatic target, and junk would stop HomePower starting at all.
            avg, n = (d.get("avg") or {}), (d.get("n") or {})
            a_k, n_k = (avg.get(k) if isinstance(avg, dict) else None), (n.get(k) if isinstance(n, dict) else None)
            if isinstance(a_k, list) and isinstance(n_k, list) and len(a_k) == 48 and len(n_k) == 48:
                self.avg[k] = [max(0.0, finite(x)) for x in a_k]
                self.n[k] = [max(0, int(finite(x))) for x in n_k]
        # saved before the sockets on the batteries' backup ports counted in it (#784): with_ports adds what is missing, once
        self.ports_missing = bool(d) and d.get("ports") is not True and any(any(n) for n in self.n.values())
        self._cur: list[Any] | None = None    # [(kind, slot, date), sum, count]
        # the half-hour under way when it was saved: picked up again, so a restart inside it adds to the same visit rather
        # than blending a second one for the same half-hour (#334)
        cur = d.get("cur")
        try:
            if isinstance(cur, list) and len(cur) == 5 and cur[0] in ("wd", "we", "aw") and 0 <= int(cur[1]) < 48:
                total, count = finite(cur[3]), int(finite(cur[4]))
                if total >= 0 and count > 0:
                    self._cur = [(cur[0], int(cur[1]), date.fromisoformat(str(cur[2]))), total, count]
        except (TypeError, ValueError):
            self._cur = None

    @staticmethod
    def _slot(t: datetime) -> tuple[str, int]:
        return ("we" if t.weekday() >= 5 else "wd"), t.hour * 2 + t.minute // 30

    def _blend(self, avg: dict[str, Any], n: dict[str, Any], cur: list[Any] | None) -> None:
        """Blend a finished visit into `avg`/`n` (the long-term figures)."""
        if cur is None:
            return
        (kind, i, _), total, count = cur
        if count < self.MIN_SAMPLES_PER_VISIT:
            return
        mean = total / count
        avg[kind][i] = mean if n[kind][i] == 0 else avg[kind][i] + self.ALPHA * (mean - avg[kind][i])
        n[kind][i] = min(n[kind][i] + 1, 10**6)

    def _fold(self) -> None:
        cur, self._cur = self._cur, None
        self._blend(self.avg, self.n, cur)

    def record(self, t: datetime, load_w: float | None) -> None:
        if load_w is None or not 0 <= load_w <= 50000:          # also refuses NaN, which would stick in the average for good
            return
        kind, i = self._slot(t)
        kind = "aw" if self.away else kind
        key = (kind, i, t.date())
        if self._cur is None or self._cur[0] != key:
            self._fold()
            self._cur = [key, 0.0, 0]
        self._cur[1] += load_w
        self._cur[2] += 1

    def with_ports(self, sockets: dict[str, dict[str, Any]], on_ports: set[str], counted: dict[str, dict[str, list[float]]], today: str) -> None:
        """The learned use made whole (#875): a profile from before the backup ports' sockets counted in it (#784) took in their
        use a quarter at a time, so a weekend's stayed too low for a month. `sockets`: each day's {socket: {"kwh": 48 half-hours}}
        (SocketLog.days), `on_ports`: the sockets on the ports, `counted`: UsageHistory.days, whose "port" says which days'
        readings had them already."""
        from .energy import is_day

        if not self.ports_missing:
            return
        self.ports_missing = False
        days = [d for d in sorted(sockets) if d < today and is_day(d)]
        for kind in ("wd", "we"):
            mine = [d for d in days if (date.fromisoformat(d).weekday() >= 5) == (kind == "we")]
            had = [counted[d]["port"] for d in mine if "port" in counted.get(d, {})]
            for i in range(48):
                if mine and self.n[kind][i]:
                    kwh = sum(v["kwh"][i] for d in mine for sid, v in sockets[d].items() if sid in on_ports) / len(mine)
                    self.avg[kind][i] += kwh * 2000 * (1 - self.ALPHA) ** sum(1 for p in had if p[i] > 0)

    def known(self, t: datetime) -> bool:
        kind, i = self._slot(t)
        return self.n[kind][i] >= self.MIN_VISITS

    def expected_wh(self, start: datetime, hours: float, guess: bool = False) -> float | None:
        """Energy the house is expected to use from `start` for `hours`; None if any half-hour has not been learned yet.
        `guess`: a half-hour not learned yet is taken from the other half of the week, or from its one visit so far (the first
        weekend is closer to a weekday than to a flat figure, #902); None then only where nothing at all was seen."""
        tz = start.tzinfo
        utc = timezone.utc
        total, t, end = 0.0, start.astimezone(utc), start.astimezone(utc) + timedelta(hours=hours)      # real time: clock-change days keep their length
        while t < end:
            local = t.astimezone(tz) if tz else t
            kind, i = self._slot(local)
            if self.away and self.n["aw"][i] >= self.MIN_VISITS:
                kind = "aw"
            elif self.n[kind][i] < self.MIN_VISITS:
                other = "wd" if kind == "we" else "we"
                if not guess or not (self.n[kind][i] or self.n[other][i]):
                    return None
                if min(self.n[other][i], self.MIN_VISITS) > self.n[kind][i]:
                    kind = other
            nxt = min(end, t + timedelta(minutes=30 - local.minute % 30, seconds=-local.second, microseconds=-local.microsecond))
            total += self.avg[kind][i] * (nxt - t).total_seconds() / 3600
            t = nxt
        return total

    def dump(self) -> dict[str, Any]:
        # The visit in progress is saved as it is (not folded: folding it on every save, every few minutes, would turn one
        # half-hour into many "visits"); loaded again, it carries on, or is folded once the next half-hour begins (#334)
        out: dict[str, Any] = {"avg": {k: [round(x, 1) for x in v] for k, v in self.avg.items()}, "n": {k: list(v) for k, v in self.n.items()}}
        if not self.ports_missing:
            out["ports"] = True
        if self._cur is not None:
            (kind, i, day), total, count = self._cur
            out["cur"] = [kind, i, day.isoformat(), round(total, 1), count]
        return out


def auto_target_soc(usage_wh: float | None, capacity_wh: float, floor_pct: float, margin: float = 1.15,
                    lo: int = 20, hi: int = 100, given: float = 1.0) -> int | None:
    """The charge level that covers `usage_wh` of expected use on top of the battery's own floor. `given`: the part of the
    energy stored that comes out again (#877)."""
    if usage_wh is None or capacity_wh <= 0:
        return None
    pct = floor_pct + 100 * usage_wh * margin / given / capacity_wh
    return int(max(lo, min(hi, round(pct + 0.4999))))


# ---------------------------------------------------------------- daily self-consumption / cheap-rate share


class DailyStats:
    KEEP_DAYS = 120

    def __init__(self, data: dict[str, Any] | None = None) -> None:
        from .energy import finite, is_day
        blank = {"pv": 0.0, "export": 0.0, "import": 0.0, "import_cheap": 0.0, "import_known": 0.0}
        # every figure present (a damaged saved day missing one must not break today's percentages or the next update)
        self.days: dict[str, dict[str, float]] = {k: {**blank, **{kk: finite(vv) for kk, vv in v.items()}}
                                                  for k, v in (data.items() if isinstance(data, dict) else ()) if isinstance(v, dict) and is_day(k)}

    def add(self, day: str, pv_kwh: float = 0.0, export_kwh: float = 0.0, import_kwh: float = 0.0, cheap: bool | None = None,
            pv_used_kwh: float | None = None, battery_export_kwh: float = 0.0) -> None:
        """battery_export_kwh: the part of the export that came out of the batteries (paid export): no solar left unused (#905).
        pv_used_kwh: the part of the solar the inverters passed on (no clipped solar), when it is counted. A day only
        keeps it when it was counted from the day's start, so a day half counted is not judged on a part of it."""
        if pv_kwh <= 0 and export_kwh <= 0 and import_kwh <= 0 and not pv_used_kwh:
            return
        if day not in self.days:
            self.days[day] = {"pv": 0.0, "export": 0.0, "import": 0.0, "import_cheap": 0.0, "import_known": 0.0}
            if pv_used_kwh is not None:
                self.days[day]["pv_used"] = 0.0
        d = self.days[day]
        d["pv"] += pv_kwh
        if "pv_used" in d and pv_used_kwh is not None:
            d["pv_used"] += pv_used_kwh
        d["export"] += export_kwh
        d["import"] += import_kwh
        if battery_export_kwh > 0:
            d["bat_export"] = d.get("bat_export", 0.0) + battery_export_kwh
        if cheap is not None:
            d["import_known"] += import_kwh
            if cheap:
                d["import_cheap"] += import_kwh
        for old in sorted(self.days)[:-self.KEEP_DAYS]:
            del self.days[old]

    def self_consumption(self, day: str) -> float | None:
        """Share (0-100) of the solar generated that was used in the house or stored rather than exported (what the batteries
        sold is not solar left unused). Over the solar
        the inverters passed on, where the day has it: weak solar they cannot start on (clipped) is neither exported nor
        used, and counting it would lift the share."""
        d = self.days.get(day)
        pv = d.get("pv_used", d["pv"]) if d else 0.0
        if not d or pv < 0.2:
            return None
        return round(100 * (1 - min(max(0.0, d["export"] - d.get("bat_export", 0.0)), pv) / pv), 1)

    def cheap_share(self, day: str) -> float | None:
        d = self.days.get(day)
        if not d or d["import_known"] < 0.2:
            return None
        return round(100 * d["import_cheap"] / d["import_known"], 1)

    def dump(self) -> dict[str, Any]:
        return {k: {kk: round(vv, 4) for kk, vv in v.items()} for k, v in self.days.items()}


IMPOSSIBLE_HALF_HOUR_KWH = 50.0      # 100 kW for half an hour: more than a home's supply can carry


def drop_impossible(usage: "UsageHistory", daily: DailyStats) -> float:
    """Take out solar and house-use half-hours no home could produce (v0.3.12-beta.122 read an X1's solar total the wrong
    way round just after a restart). Returns the solar removed, kWh."""
    removed = 0.0
    for day, d in usage.days.items():
        for key in ("pv", "load"):
            for i, v in enumerate(d.get(key) or []):
                if v > IMPOSSIBLE_HALF_HOUR_KWH:
                    d[key][i] = 0.0
                    usage.kept.pop(day, None)
                    if key == "pv":
                        removed += v
                        if day in daily.days:
                            daily.days[day]["pv"] = max(0.0, daily.days[day]["pv"] - v)
    return removed


class UsageHistory:
    """Grid import / export per half-hour of each day (kWh), kept for the tariff comparison."""

    KEEP_DAYS = 200

    def __init__(self, data: dict[str, Any] | None = None) -> None:
        self.days: dict[str, dict[str, list[float]]] = {}
        self.kept: dict[str, dict[str, list[float]]] = {}       # the days as last saved, but for those changed since
        def num(x: Any) -> float:
            f = float(x)
            if f != f or f in (float("inf"), float("-inf")):
                raise ValueError("not finite")
            return f

        from .energy import is_day
        for k, v in (data.items() if isinstance(data, dict) else ()):
            if not is_day(k) or not isinstance(v, dict) or not isinstance(v.get("imp"), list) or not isinstance(v.get("exp"), list):
                continue
            if len(v["imp"]) == 48 and len(v["exp"]) == 48:
                try:
                    self.days[k] = {"imp": [num(x) for x in v["imp"]], "exp": [num(x) for x in v["exp"]]}
                except (TypeError, ValueError):
                    continue                                                           # damaged day: dropped
                try:
                    if isinstance(v.get("load"), list) and isinstance(v.get("pv"), list) and len(v["load"]) == 48 and len(v["pv"]) == 48:      # days recorded before house load was kept have neither
                        self.days[k]["load"], self.days[k]["pv"] = [num(x) for x in v["load"]], [num(x) for x in v["pv"]]
                        if isinstance(v.get("port"), list) and len(v["port"]) == 48:
                            self.days[k]["port"] = [num(x) for x in v["port"]]
                except (TypeError, ValueError):
                    pass                                                               # damaged: that day simply has no load figures

    def add(self, t: datetime, import_kwh: float, export_kwh: float, load_kwh: float = 0.0, pv_kwh: float = 0.0,
            port_kwh: float = 0.0) -> None:
        """`port_kwh`: used by the sockets on the batteries' backup ports, which the house's load leaves out (#784)."""
        if import_kwh <= 0 and export_kwh <= 0 and load_kwh <= 0 and pv_kwh <= 0 and port_kwh <= 0:
            return
        day = t.strftime("%Y-%m-%d")
        self.kept.pop(day, None)
        d = self.days.setdefault(day, {"imp": [0.0] * 48, "exp": [0.0] * 48, "load": [0.0] * 48, "pv": [0.0] * 48})
        i = t.hour * 2 + t.minute // 30
        d["imp"][i] += import_kwh
        d["exp"][i] += export_kwh
        if "load" in d:              # a day that began before the upgrade stays without load figures: they would be half a day
            d["load"][i] += load_kwh
            d["pv"][i] += pv_kwh
            if port_kwh > 0:
                d.setdefault("port", [0.0] * 48)[i] += port_kwh
        for old in sorted(self.days)[:-self.KEEP_DAYS]:
            del self.days[old]

    def dump(self) -> dict[str, Any]:
        """For the save, which Home Assistant waits for: a day that is over is not rounded again (200 of them: 40,000 figures)."""
        self.kept = {k: self.kept.get(k) or {n: [round(x, 4) for x in v[n]] for n in ("imp", "exp", "load", "pv", "port") if n in v}
                     for k, v in self.days.items()}
        return dict(self.kept)


# ---------------------------------------------------------------- weekly battery health


RECENT_WEEKS = 4      # the planning and the advice take a battery's round trip over its last few judged weeks


MORE_LOST = 1.15       # a week's losses (kWh) must be this many times the usual for its lower round trip to be a fault


class Health:
    """Weekly charged/discharged energy per battery (from the lifetime counters) -> round-trip efficiency trend.

    A week's efficiency is what came out plus what it holds more at the end of the week than at the start, over what went
    in: a week spent mostly charging (winter, a battery held full) keeps its energy, it does not lose it. Only weeks in which
    the battery really cycled (MIN_KWH in and out) are judged."""

    KEEP_WEEKS = 26
    MIN_KWH = 1.0
    MAX_EFF = 1.05     # a week a little over 100 % is rounding (what it holds is read from its charge level): 100 %

    def __init__(self, data: dict[str, Any] | None = None) -> None:
        from .energy import finite
        d = data if isinstance(data, dict) else {}

        def pair(v: Any) -> dict[str, float] | None:
            """{"in": kWh, "out": kWh[, "stored": kWh]}, or None when damaged (then dropped). "stored": in a week, how much more
            it held at the end than at the start; in the base, what it held then (absent: not known)."""
            if not isinstance(v, dict):
                return None
            out = {"in": finite(v.get("in")), "out": finite(v.get("out"))}
            if v.get("own") in (0, 1, 0.0, 1.0, True, False):
                out["own"] = float(bool(v.get("own")))         # (in a base) the battery's own counters, not HomePower's
            st = v.get("stored")
            if isinstance(st, (int, float)) and not isinstance(st, bool) and st == st and abs(st) != float("inf"):
                out["stored"] = float(st)
            return out

        weeks: Any = d.get("weeks") if isinstance(d.get("weeks"), dict) else {}
        self.weeks: dict[str, dict[str, dict[str, float]]] = {
            w: {k: p for k, v in x.items() if (p := pair(v))} for w, x in weeks.items() if isinstance(x, dict)}
        base: Any = d.get("base") if isinstance(d.get("base"), dict) else {}
        self.base: dict[str, dict[str, float]] = {k: p for k, v in base.items() if (p := pair(v))}
        week: Any = d.get("base_week")
        self.base_week: str = week if isinstance(week, str) else ""
        from .baddata import NONE
        self.bad = NONE           # periods marked as bad data (#285): a week touching one is not judged (set by the coordinator)

    def update(self, week: str, lifetime: dict[str, tuple[Any, ...]]) -> None:
        """`lifetime` = {device_id: (charged_kwh_total, discharged_kwh_total[, stored_kwh_now or None[, own]])} as of now;
        own = True when the totals are the battery's own lifetime counters rather than HomePower's. A week that began on
        one and ends on the other, or whose counters jumped (a firmware counting in other steps), is not judged."""
        def start(v: tuple[Any, ...]) -> dict[str, float]:
            rec = {"in": float(v[0]), "out": float(v[1]), "own": float(bool(len(v) > 3 and v[3]))}
            if len(v) > 2 and v[2] is not None:
                rec["stored"] = float(v[2])
            return rec

        if week != self.base_week:           # a new week: close the previous one against its starting totals
            if self.base_week:
                done = self.weeks.setdefault(self.base_week, {})
                for did, v in lifetime.items():
                    b = self.base.get(did)
                    if b is None or b.get("own", 0.0) != float(bool(len(v) > 3 and v[3])):
                        continue
                    d_in, d_out = float(v[0]) - b["in"], float(v[1]) - b["out"]
                    if d_in < 0 or d_out < 0:
                        continue                 # a counter reset: no week to judge
                    # a change of steps (a firmware counting in other units) is only possible in the battery's own counters:
                    # HomePower's own counting is young and a busy battery moves more than half of it in a week (an X1 at
                    # 10 kWh a day, two months in), which is no jump
                    if b.get("own") and any(d > 50 and d > 0.5 * base for d, base in ((d_in, b["in"]), (d_out, b["out"]))):
                        continue
                    rec = {"in": d_in, "out": d_out, "own": b.get("own", 0.0)}
                    if len(v) > 2 and v[2] is not None and "stored" in b:
                        rec["stored"] = float(v[2]) - b["stored"]
                    done[did] = rec
            self.base = {did: start(v) for did, v in lifetime.items()}
            self.base_week = week
            for old in sorted(self.weeks)[:-self.KEEP_WEEKS]:
                del self.weeks[old]
        else:
            for did, v in lifetime.items():
                b = self.base.setdefault(did, start(v))
                if b.get("own", 0.0) != float(bool(len(v) > 3 and v[3])):
                    self.base[did] = b = start(v)        # it began reporting its own counters (or stopped): this week starts here
                if ("stored" not in b and len(v) > 2 and v[2] is not None and abs(b["in"] - float(v[0])) < 1e-9
                        and abs(b["out"] - float(v[1])) < 1e-9):
                    b["stored"] = float(v[2])        # nothing charged or discharged since the week began: still its start

    def forget(self, did: str) -> None:
        """A battery was removed: a new one with the same name must not inherit its efficiency history."""
        self.base.pop(did, None)
        for w in self.weeks.values():
            w.pop(did, None)

    def _judged(self, did: str) -> list[tuple[str, float, float, float]]:
        """(week, kWh in, kWh out plus what it kept, own) for each week that can be judged."""
        out = []
        for w in sorted(self.weeks):
            r = self.weeks[w].get(did)
            if r and self.bad.week(did, w):
                continue                     # marked as bad data (#285): left out, not deleted
            if r and r["in"] >= self.MIN_KWH and r["out"] >= self.MIN_KWH:      # it really cycled that week
                kept = r.get("stored", 0.0)                                       # (older weeks did not record it)
                gave = max(0.0, r["out"] + kept)
                if gave / r["in"] > self.MAX_EFF:
                    # more out than went in: impossible, so something was not counted (what it held at the start, a dropout
                    # in the counting). No figure for that week: shown as 100 %, it would also lift the weeks a later one
                    # is judged against, and warn of a fall that never happened.
                    continue
                out.append((w, r["in"], gave, r.get("own", 0.0)))
        return out

    def _weeks(self, did: str) -> list[tuple[str, float, float]]:
        return [(w, round(100 * min(1.0, gave / cin), 1), own) for w, cin, gave, own in self._judged(did)]

    def overall(self, did: str, last: int | None = None) -> float | None:
        """The round trip over the weeks kept that can be judged (the `last` few of them, if given), counted the same way
        as the latest (HomePower's counting or the battery's own counters): what went in against what came out or was
        kept. Weeks marked as bad data are left out, so a faulty spell does not drag the figure for good. None with no
        such week."""
        weeks = self._judged(did)
        if not weeks:
            return None
        same = [(cin, gave) for _w, cin, gave, own in weeks if own == weeks[-1][3]][-(last or len(weeks)):]
        cin, gave = sum(c for c, _g in same), sum(g for _c, g in same)
        return round(100 * min(1.0, gave / cin), 1)

    def so_far(self, did: str, cin: float, cout: float, stored: float | None, capacity_kwh: float) -> float | None:
        """The round trip before any week can be judged, from the totals so far. What the battery holds more or less than at the
        start counts as energy lost or found there (a first day of charging read 40 %, a battery first seen full 200 %, #906):
        over many fillings that is little; before then this week is taken, with what it holds counted; else None."""
        if cin >= max(self.MIN_KWH, 5 * capacity_kwh):
            return round(100 * min(1.0, cout / cin), 1)
        b = self.base.get(did)
        if b is None or stored is None or "stored" not in b or b.get("own"):
            return None
        w_in, gave = cin - b["in"], cout - b["out"] + stored - b["stored"]
        if w_in < max(self.MIN_KWH, 0.2 * capacity_kwh) or cout - b["out"] < self.MIN_KWH or not 0 < gave <= self.MAX_EFF * w_in:
            return None
        return round(100 * min(1.0, gave / w_in), 1)

    def left_out(self, did: str) -> int:
        """How many of the battery's recorded weeks are left out as bad data (#285)."""
        return sum(1 for w, x in self.weeks.items() if did in x and self.bad.week(did, w))

    def efficiency(self, did: str) -> list[tuple[str, float]]:
        return [(w, v) for w, v, _own in self._weeks(did)]

    def degraded(self, did: str, drop: float = 10.0) -> str | None:
        """A message if the latest full week's efficiency fell well below the weeks before it."""
        fall = self._fall(did, drop)
        if fall is None or not fall[3]:
            return None
        week, latest, base, _more = fall
        return f"round-trip efficiency fell to {latest:g}% in {week_words(week)} (it was about {round(base)}%)"

    def less_used(self, did: str) -> bool:
        """Its efficiency fell, but it loses no more energy than before: less goes through it, not a fault (#776)."""
        fall = self._fall(did)
        return fall is not None and not fall[3]

    def _fall(self, did: str, drop: float = 10.0) -> tuple[str, float, float, bool] | None:
        """(the latest week, its efficiency, the usual before it, whether more energy is lost too) when it fell well below."""
        # only weeks measured the same way as the latest: HomePower's counting and the battery's own counters can differ
        # (an X1 under-reporting charging), and a switch from one to the other is no change in the battery
        # nor a week that read 100 %: shown (a little over is rounding), but no battery really gives back all it took, so as a
        # baseline it is as wrong as one over 100 % and would warn of a fall from it (an Ultra X: 100 %, 77 %, then 73 %)
        weeks = self._weeks(did)
        if not weeks or weeks[-1][1] >= 100:
            return None
        eff = [(w, v) for w, v, own in weeks if own == weeks[-1][2] and v < 100]
        if len(eff) < 3:
            return None
        # what it draws standing by is lost whatever goes through it: in a week less used that is a bigger share, and the round
        # trip falls with nothing wrong. A battery wearing out loses more energy, not just a bigger share (#736)
        lost = {w: cin - gave for w, cin, gave, _own in self._judged(did)}
        *before, (week, latest) = eff[-5:]
        base = median(v for _, v in before)
        if base - latest < drop:
            return None
        return week, latest, base, lost[week] >= MORE_LOST * median(lost[w] for w, _v in before)

    def dump(self) -> dict[str, Any]:
        return {"weeks": self.weeks, "base": self.base, "base_week": self.base_week}


class GridEvents:
    """When each battery reported the grid down: start, end, and the charge level at both."""

    KEEP = 50

    def __init__(self, data: list[Any] | None = None) -> None:
        def aware(v: Any) -> bool:
            try:
                return isinstance(v, str) and datetime.fromisoformat(v).tzinfo is not None
            except ValueError:
                return False
        # times with their zone (one without, or junk, would fail sorting and comparing them with now, failing the view)
        self.events: list[dict[str, Any]] = [dict(e) for e in (data if isinstance(data, list) else []) if isinstance(e, dict)
                                             and aware(e.get("start")) and (e.get("end") is None or aware(e.get("end")))
                                             and isinstance(e.get("did"), str) and e.get("did")][-self.KEEP:]

    def observe(self, did: str, name: str, off_grid: bool | None, now: datetime, soc: float | None) -> None:
        if off_grid is None:
            return
        open_ev = next((e for e in reversed(self.events) if e["did"] == did and e.get("end") is None), None)
        if off_grid and open_ev is None:
            self.events.append({"did": did, "name": name, "start": now.isoformat(timespec="seconds"), "end": None, "soc_start": soc, "soc_end": None})
            del self.events[:-self.KEEP]
        elif not off_grid and open_ev is not None:
            open_ev["end"], open_ev["soc_end"] = now.isoformat(timespec="seconds"), soc

    def forget(self, did: str, now: datetime) -> None:
        """A battery was removed: an outage still open for it ends now, so the list does not show it down for ever."""
        for e in self.events:
            if e["did"] == did and e.get("end") is None:
                e["end"] = now.isoformat(timespec="seconds")

    def dump(self) -> list[dict[str, Any]]:
        return self.events

    def outages_since(self, cutoff_iso: str, now: datetime) -> tuple[int, float]:
        """(number of outages, total minutes) since `cutoff_iso`, with batteries that saw the same outage counted once:
        overlapping reports are merged, so two batteries do not double the figures."""
        merged = self._merged(cutoff_iso, now)
        return len(merged), sum((b - a).total_seconds() for a, b in merged) / 60

    def spans(self, cutoff_iso: str, now: datetime) -> list[tuple[datetime, datetime]]:
        """The outages since `cutoff_iso` that are over, merged, in order."""
        running = [datetime.fromisoformat(e["start"]) for e in self.events if not e.get("end")]
        return [(a, b) for a, b in self._merged(cutoff_iso, now) if not any(a <= t <= b for t in running)]

    def _merged(self, cutoff_iso: str, now: datetime) -> list[tuple[datetime, datetime]]:
        if not self.events:
            return []
        spans, cutoff = [], datetime.fromisoformat(cutoff_iso)
        for e in self.events:
            if datetime.fromisoformat(e["start"]) < cutoff:
                continue
            a = datetime.fromisoformat(e["start"])             # (each one read when loaded: a time with its zone)
            b = datetime.fromisoformat(e["end"]) if e.get("end") else now
            spans.append((a, max(a, b)))
        spans.sort()
        merged: list[list[Any]] = []
        for a, b in spans:
            if merged and a <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], b)
            else:
                merged.append([a, b])
        return [(a, b) for a, b in merged]

    def view(self, n: int = 20) -> list[dict[str, Any]]:
        return list(reversed(self.events[-n:]))


class HealthTrend:
    """Daily highest battery temperature and how far apart the battery packs' voltages are (percent of their mean).
    A pack drifting away from the others, or running hot, shows here well before it becomes a fault."""

    KEEP_DAYS = 60
    MIN_DAYS = 5          # days of history needed before the drift check speaks
    SETTLED_DAYS = 7      # the last week is not part of "usual": a slow drift is judged against where it began
    ABS_SPREAD = 1.5      # percentage points: a spread under this is never worth a warning
    HOT_C = 65.0          # an inverter's internal temperature runs well above the air around it

    def __init__(self, data: dict[str, Any] | None = None) -> None:
        from .energy import is_day
        self.days: dict[str, dict[str, dict[str, Any]]] = {}
        for did, rows in (data.items() if isinstance(data, dict) else ()):
            if isinstance(rows, dict):
                def num(x: Any) -> float | None:
                    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) and x == x and abs(x) != float("inf") else None
                # a damaged day (not a date) would sort after the real ones and be taken as today
                self.days[did] = {d: {"tmax": num(v.get("tmax")), "spread": num(v.get("spread"))} for d, v in rows.items()
                                  if isinstance(v, dict) and is_day(d)}

    def update(self, day: str, did: str, temp_c: float | None, pack_v: tuple[Any, ...]) -> None:
        rec = self.days.setdefault(did, {}).setdefault(day, {"tmax": None, "spread": None})
        if temp_c is not None:
            rec["tmax"] = temp_c if rec["tmax"] is None else max(rec["tmax"], temp_c)
        if len(pack_v) >= 2 and (mean := sum(pack_v) / len(pack_v)) > 0:
            sp = round(100 * (max(pack_v) - min(pack_v)) / mean, 2)
            rec["spread"] = sp if rec["spread"] is None else max(rec["spread"], sp)
        for old in sorted(self.days[did])[:-self.KEEP_DAYS]:
            del self.days[did][old]

    def series(self, did: str, n: int = 14) -> list[list[Any]]:
        d = self.days.get(did, {})
        return [[k, d[k]["tmax"], d[k]["spread"]] for k in sorted(d)[-n:]]

    def warning(self, did: str, today: str | None = None) -> str | None:
        """`today`: the heat is only spoken of for today's readings (a battery that went quiet on a hot day is not still
        "at 66 °C today" a week later)."""
        d = self.days.get(did, {})
        # (a day after today: written while the clock was wrong. Taken as the newest, nothing would be said until it came, #1225)
        keys = sorted(k for k in d if today is None or k <= today)
        if not keys:
            return None
        last = d[keys[-1]]
        if last["tmax"] is not None and last["tmax"] >= self.HOT_C and (today is None or keys[-1] == today):
            return f"it reached {last['tmax']:g} °C today"
        before = [d[k]["spread"] for k in keys[:-1] if d[k]["spread"] is not None]
        # "usual" is judged on the days at least SETTLED_DAYS back where there are enough: a pack drifting a little more each
        # day would otherwise lift its own baseline and never be found (an X1 went from about 2.5 % to 5 % over two weeks)
        cut = (date.fromisoformat(keys[-1]) - timedelta(days=self.SETTLED_DAYS)).isoformat()
        settled = [d[k]["spread"] for k in keys[:-1] if k <= cut and d[k]["spread"] is not None]
        if len(settled) >= self.MIN_DAYS:
            before = settled
        # two of the last three days: a day's spread is its highest reading, and one moment (the end of a charge) can double it
        # in packs that are fine the next day (#750). Today's is small just after midnight, so with only today and yesterday
        # looked at, a standing drift would be over every midnight and raised again later (#732)
        newest = date.fromisoformat(keys[-1])
        spreads = sorted(x for i in range(3) if (x := (d.get((newest - timedelta(days=i)).isoformat()) or {}).get("spread")) is not None)
        if len(spreads) >= 2 and len(before) >= self.MIN_DAYS:
            base, spread = median(before), spreads[-2]
            if spread >= max(self.ABS_SPREAD, 2 * base):
                return f"its battery packs have drifted apart ({spread:.1f}% voltage spread, usually {base:.1f}%)"
        return None

    def dump(self) -> dict[str, Any]:
        return self.days


# ---------------------------------------------------------------- the combined "home battery"


@dataclass
class BatteryFigures:
    capacity_wh: float
    soc: float | None
    online: bool
    power_w: float | None      # + charging
    min_soc: float
    load_w: float | None = None
    max_charge_w: float = 0.0
    one_way: float = 1.0       # the part of the energy kept going in, and again coming out (measured; 1 until it is)
    full_pct: float = 100.0    # where it stops charging: its own charge limit, if it has one (#1046)


def combine(items: list[BatteryFigures], load_w: float | None = None, draw_w: float | None = None) -> dict[str, Any]:
    """Totals across every online battery: charge level (capacity weighted), stored and usable energy, flow, and how long
    the battery would last at the current draw / take to fill. `draw_w`: the house and the sockets on the batteries' backup
    ports, which the house's figure `load_w` leaves out (#784). What each battery loses on the way counts in both (#877)."""
    draw_w = load_w if draw_w is None else draw_w
    on: list[Any] = [BatteryFigures(b.capacity_wh, max(0.0, min(100.0, b.soc)), b.online, b.power_w, b.min_soc, b.load_w, b.max_charge_w, b.one_way, b.full_pct)
          for b in items if b.online and b.soc is not None and b.capacity_wh > 0]    # a bad reading cannot push totals out of range
    if not on:
        return {"online": 0, "total": len(items), "soc": None, "stored_kwh": None, "usable_kwh": None, "capacity_kwh": None,
                "flow_w": None, "load_w": load_w, "draw_w": draw_w, "runtime_h": None, "full_in_h": None, "full_pct": None}
    cap = sum(b.capacity_wh for b in on)
    stored = sum(b.capacity_wh * b.soc / 100 for b in on)
    usable = sum(b.capacity_wh * max(0.0, b.soc - b.min_soc) / 100 for b in on)
    flow = sum(b.power_w or 0.0 for b in on)
    draw = max(0.0, -flow) if flow < -20 else (draw_w if draw_w and draw_w > 20 else None)
    runtime = sum(b.capacity_wh * max(0.0, b.soc - b.min_soc) / 100 * b.one_way for b in on) / draw if draw else None
    room = sum(b.capacity_wh * max(0.0, b.full_pct - b.soc) / 100 / b.one_way for b in on)
    full = room / flow if flow > 20 else None
    return {"online": len(on), "total": len(items), "soc": round(100 * stored / cap, 1), "stored_kwh": round(stored / 1000, 2),
            "usable_kwh": round(usable / 1000, 2), "capacity_kwh": round(cap / 1000, 2), "flow_w": round(flow),
            "load_w": None if load_w is None else round(load_w), "draw_w": None if draw_w is None else round(draw_w),
            "runtime_h": None if runtime is None else round(runtime, 1), "full_in_h": None if full is None else round(full, 1),
            "full_pct": round(sum(b.capacity_wh * b.full_pct for b in on) / cap, 1)}


# ---------------------------------------------------------------- scenes

SCENE_FLAGS = ("backup", "away", "paused")
SCENE_SETTINGS = ("peak_shaving", "import_limit_w", "export_limit_w", "total_charge_limit_w", "total_discharge_limit_w")

DEFAULT_SCENES = [
    {"name": "Normal", "backup": False, "away": False, "paused": False, "settings": {}},
    {"name": "Holiday", "backup": False, "away": True, "paused": False, "settings": {}},
    {"name": "Storm coming", "backup": True, "away": False, "paused": False, "settings": {}},
    {"name": "Hands off", "backup": False, "away": False, "paused": True, "settings": {}},
]


class SceneError(ValueError):
    pass


def clean_scene(raw: dict[str, Any]) -> dict[str, Any]:
    from .settings import _bool                      # "false" from a restored or hand-edited file is off, not on
    name = str(raw.get("name") or "").strip()
    if not name:
        raise SceneError("give the scene a name")
    if len(name) > 40:
        raise SceneError("keep the scene's name to 40 characters")    # cut short, it could replace another scene
    out: dict[str, Any] = {"name": name}
    for k in SCENE_FLAGS:
        try:
            out[k] = _bool(raw.get(k, False))
        except ValueError as err:
            raise SceneError(f"{k}: {err}") from err
    st: Any = raw.get("settings") if isinstance(raw.get("settings"), dict) else {}
    out["settings"] = {}
    for k in SCENE_SETTINGS:
        if k in st and st[k] not in (None, ""):
            try:
                out["settings"][k] = _bool(st[k]) if k == "peak_shaving" else int(float(st[k]))
                low = k != "peak_shaving" and float(st[k]) < 0
            except (TypeError, ValueError, OverflowError) as err:
                raise SceneError(f"{k} is not a number") from err
            if low:                                  # (0 is "no limit": never what a negative figure asks for, #1282)
                raise SceneError(f"{k} cannot be negative")
    return out


# ---------------- solar-surplus diverter


class Diverter:
    """Switch a chosen load on while the batteries are full and power is being exported; off again when it would
    need the grid. Both directions must hold for HOLD_S so a passing cloud or a kettle does not toggle it."""

    HOLD_S = 120
    LEAST_W = 50       # a battery covering the house keeps the grid at 0 W: that is no surplus, whatever export is asked for (#1132)

    def __init__(self) -> None:
        self.on = False
        self._since: float | None = None
        self._want: bool | None = None

    @property
    def starting(self) -> bool:
        """There is spare solar for it: it goes on once that has lasted HOLD_S."""
        return self._want is True and not self.on

    def decide(self, now_s: float, soc: float | None, grid_w: float | None, export_w: int, min_soc: int, cheap: bool = False) -> str | None:
        """Returns "on" / "off" when the switch should change, else None. grid_w: + importing, - exporting.
        `cheap`: it is a cheap-rate period, so the load may run (and keeps running) whatever the sun is doing."""
        if cheap and soc is not None:
            want = True if not self.on else None
        elif soc is None or grid_w is None:
            want = False if self.on else None          # no data: release the load rather than leave it running blind
        elif not self.on:
            want = True if (soc >= min_soc and -grid_w >= max(export_w, self.LEAST_W)) else None
        else:
            want = False if (grid_w > 100 or soc < min_soc - 5) else None
        if want is None or want == self.on:
            self._since = self._want = None
            return None
        if self._want != want:
            self._want, self._since = want, now_s
            return None
        if self._since is None or now_s - self._since < self.HOLD_S:
            return None
        self.on, self._since, self._want = want, None, None
        return "on" if want else "off"


# ---------------------------------------------------------------- plan versus actual


def told_slot(r: dict[str, list[float]], i: int) -> tuple[float, float] | None:
    """(planned, actual) W of a half-hour of a PlanLog day, both over the minutes the battery was told something. Told for part of it only
    (a goal reached, paid export starting), what it did on its own the rest of the time says nothing about following (#908).
    None when it was told nothing, or (recorded before this was kept) for part of it only."""
    if not r["pn"][i] or not r["an"][i]:
        return None
    if "nt" in r:
        return (r["ps"][i] / r["pn"][i], r["at"][i] / r["nt"][i]) if r["nt"][i] else None
    return (r["ps"][i] / r["pn"][i], r["as"][i] / r["an"][i]) if r["pn"][i] >= r["an"][i] else None


class PlanLog:
    """What each battery was told to do against what it really did, averaged per half hour, for the last few days.

    Power is signed like the readings: charging positive, discharging negative. A battery left to its own control has no
    planned figure for that slot (None), only an actual one. ps, pn / as, an: sum and count of the planned / actual readings;
    at, nt: of the actual ones taken while it was told something."""

    KEEP_DAYS = 8
    KEYS = ("ps", "pn", "as", "an", "at", "nt")

    def __init__(self, data: dict[str, Any] | None = None) -> None:
        self.days: dict[str, dict[str, dict[str, list[float]]]] = {}
        self.kept: dict[str, dict[str, dict[str, list[float]]]] = {}     # as UsageHistory.kept
        from .energy import is_day
        for day, devs in (data.items() if isinstance(data, dict) else ()):
            for did, r in (devs.items() if isinstance(devs, dict) and is_day(day) else ()):
                try:
                    if "nt" not in r:                       # (saved before these were kept: known where it was told all along)
                        whole = [p >= n for p, n in zip(r["pn"], r["an"])]
                        r = {**r, "at": [x if w else 0 for x, w in zip(r["as"], whole)], "nt": [x if w else 0 for x, w in zip(r["an"], whole)]}
                    if all(len(r[k]) == 48 for k in self.KEYS):
                        rows = {k: [float(x) for x in r[k]] for k in self.KEYS}
                        if all(x == x and abs(x) != float("inf") for v in rows.values() for x in v):
                            self.days.setdefault(day, {})[did] = rows     # (a NaN would fail the chart's rounding for good)
                except (KeyError, TypeError, ValueError):
                    continue                                    # a damaged day is dropped, never fatal

    def add(self, t: datetime, did: str, planned_w: float | None, actual_w: float | None) -> None:
        if planned_w is None and actual_w is None:
            return
        day = t.strftime("%Y-%m-%d")
        self.kept.pop(day, None)
        r = self.days.setdefault(day, {}).setdefault(did, {k: [0.0] * 48 for k in self.KEYS})
        i = t.hour * 2 + t.minute // 30
        if planned_w is not None:
            r["ps"][i] += planned_w
            r["pn"][i] += 1
        if actual_w is not None:
            r["as"][i] += actual_w
            r["an"][i] += 1
            if planned_w is not None:
                r["at"][i] += actual_w
                r["nt"][i] += 1
        for old in sorted(self.days)[:-self.KEEP_DAYS]:
            del self.days[old]

    def forget(self, did: str) -> None:
        self.kept.clear()
        for devs in self.days.values():
            devs.pop(did, None)

    def view(self, did: str, now: datetime, hours: int = 24) -> dict[str, Any]:
        """The last `hours` hours as half-hour rows [start iso, planned W, actual W] (None = no reading), plus how closely
        the battery followed the plan over the slots that had both. In a half-hour it was told something for part of, the planned
        figure takes the rest as what it did, so the two differ only by what it did not follow (#908)."""
        end = later(now.replace(minute=(now.minute // 30) * 30, second=0, microsecond=0), timedelta(minutes=30))
        end_utc, local = end.astimezone(timezone.utc), now.tzinfo
        rows, num, den, both = [], 0.0, 0.0, 0
        for k in range(hours * 2):
            # step in real time and only then look at the local clock, so rows stay evenly spaced when the clocks change
            start = (end_utc - timedelta(minutes=30 * (hours * 2 - k))).astimezone(local)
            r = self.days.get(start.strftime("%Y-%m-%d"), {}).get(did)
            i = start.hour * 2 + start.minute // 30
            p = r["ps"][i] / r["pn"][i] if r and r["pn"][i] else None
            a = r["as"][i] / r["an"][i] if r and r["an"][i] else None
            told = told_slot(r, i) if r else None
            if r and a is not None and told is not None:
                num += abs(told[0] - told[1])
                den += max(abs(told[0]), abs(told[1]), 1.0)
                both += 1
                p = a + (told[0] - told[1]) * min(1.0, r["nt"][i] / r["an"][i])
            rows.append([start.isoformat(), None if p is None else round(p), None if a is None else round(a)])
        return {"rows": rows, "match_pct": round(100 * (1 - num / den)) if both >= 4 and den > 0 else None}

    def dump(self) -> dict[str, Any]:
        self.kept = {d: self.kept.get(d) or {did: {k: [round(x, 1) for x in v] for k, v in r.items()} for did, r in devs.items()}
                     for d, devs in self.days.items()}
        return dict(self.kept)
