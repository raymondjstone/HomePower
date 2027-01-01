"""Solar string health for inverters that report each PV input (the Anker X1's PV1-PV8): HA-free.

Two checks, both comparing a string with the other strings on the same inverter, so the weather cancels out:
  * dead: a string that normally produces gives (almost) nothing for half an hour while the others produce well
    (a blown fuse, a pulled connector, a failed optimiser or MPPT input);
  * weak: on the last two whole days with enough sun to judge (dull days are passed over), a string's share of the day's
    solar is well below its usual share
    (new shading, soiling, a failing panel). Daily shares are used because strings facing different ways share the
    output differently through the day; over a whole day the share is steady.
"""
from __future__ import annotations

from typing import Any, cast

from statistics import median

from .energy import is_day

KEEP_DAYS = 21          # daily energy per string kept for the usual share
MIN_TOTAL_W = 300       # only judge while the inverter as a whole sees real light
USED_V = 30.0           # a string seen above this voltage has panels on it
MIN_DAY_WH = 1000       # a day with less solar than this is too dull to judge shares by
MIN_SHARE = 0.05        # strings that normally give under 5 % are too small to judge
DEAD_SHARE = 0.01       # "nothing": under 1 % of the inverter's PV power
DEAD_AFTER_S = 1800
WEAK_RATIO = 0.6        # a day's share under 60 % of the usual share is weak ...
WEAK_OTHERS = 0.5       # ... and so is one giving under half its usual against the other strings (#1318)
GREW = 1.4              # the other strings' best day lately is this many times their best before: one of them has recovered
GREW_DAYS = 10          # (looked for in this many days: about as long as the usual share still has it as it was)
BASELINE_DAYS = 3       # days needed (before the two being judged) to know a string's usual share
MAX_STEP_S = 120        # a gap longer than this (restart, offline) is not filled in


def _num(x: Any) -> float:
    f = float(x)
    if f != f or abs(f) == float("inf"):
        raise ValueError("not finite")
    return f


def _weak(share: float, usual: float, wh: float, best_wh: float) -> bool:
    """A day's share of the solar well below the usual one. A large string's own loss lowers the total it is a share of (one of two
    equal strings at 45 % still gives 31 % of it, against 50 %), so it is judged against what the other strings gave too. That looks
    the same when another string has recovered (repaired, or out of the shade): then this one still gives as much as it did on its
    better days (`best_wh`), and is not weak."""
    return share < WEAK_RATIO * usual or (share * (1 - usual) < WEAK_OTHERS * usual * (1 - share) and wh < WEAK_RATIO * best_wh)


class PvHealth:
    """Per battery (inverter): which strings are used, energy per string per day, and the live "dead" timers."""

    def __init__(self, data: dict[str, Any] | None = None) -> None:
        self.used: dict[str, list[bool]] = {}
        self.days: dict[str, dict[str, list[float]]] = {}
        self.known: dict[str, list[float]] = {}     # each string's usual share when it last produced: a dead one is judged by it (#731)
        d = data if isinstance(data, dict) else {}
        for did, row in d.items():           # a damaged save starts that battery afresh, it must never stop start-up
            if not isinstance(did, str) or not isinstance(row, dict):
                continue
            used = row.get("used")
            if isinstance(used, list) and len(used) == 8:
                self.used[did] = [bool(u) for u in used]
            known = row.get("known")
            try:
                if isinstance(known, list) and len(known) == 8:
                    self.known[did] = [max(0.0, _num(v)) for v in known]
            except (TypeError, ValueError):
                pass
            days = row.get("days")
            if isinstance(days, dict):
                good: dict[str, list[float]] = {}
                for day, vals in days.items():
                    try:
                        if is_day(day) and isinstance(vals, list) and len(vals) == 8:
                            good[day] = [max(0.0, _num(v)) for v in vals]
                    except (TypeError, ValueError):
                        continue
                self.days[did] = good
        self._last: dict[str, float] = {}           # monotonic time of the last reading per battery
        # (battery, string) -> [seconds it has given nothing while the others produced, when that was last seen]. Only time in
        # good light counts: a string that went quiet at dusk must not count the whole night as 'dead'.
        self._quiet: dict[tuple[str, int], list[float]] = {}

    def dump(self) -> dict[str, Any]:
        return {did: {"used": self.used.get(did, [False] * 8), "days": self.days.get(did, {}), **({"known": self.known[did]} if did in self.known else {})}
                for did in set(self.used) | set(self.days)}

    def forget(self, did: str) -> None:
        self.used.pop(did, None)
        self.days.pop(did, None)
        self.known.pop(did, None)
        self._last.pop(did, None)
        for k in [k for k in self._quiet if k[0] == did]:
            del self._quiet[k]

    def observe(self, did: str, day: str, strings: Any, now_s: float) -> None:
        """One reading: `strings` is ((volts, amps), ...) for PV1-PV8, `day` the local date (YYYY-MM-DD)."""
        try:
            pts = [(_num(v), _num(a)) for v, a in (strings or ())][:8]
        except (TypeError, ValueError):
            return
        if len(pts) < 8:
            return
        power = [max(0.0, v * a) for v, a in pts]
        total = sum(power)
        used = self.used.setdefault(did, [False] * 8)
        for i, (v, _) in enumerate(pts):
            if v >= USED_V:
                used[i] = True
        last, self._last[did] = self._last.get(did), now_s
        step = 0.0 if last is None else now_s - last
        if total >= MIN_TOTAL_W and 0 < step <= MAX_STEP_S:
            row = self.days.setdefault(did, {}).setdefault(day, [0.0] * 8)
            for i in range(8):
                row[i] += power[i] * step / 3600
            days = self.days[did]
            for old in sorted(days)[:-KEEP_DAYS]:
                del days[old]
        usual = self.usual_shares(did, day)
        if any(u is not None for u in usual):
            self.known[did] = [round(u or 0.0, 4) for u in usual]
        for i in range(8):
            key = (did, i)
            judged = used[i] and (usual[i] or 0) >= MIN_SHARE
            if not judged:
                self._quiet.pop(key, None)
            elif total < MIN_TOTAL_W:
                continue                 # too little light to tell: a string already quiet stays quiet (no clear-and-raise with each cloud)
            elif power[i] < DEAD_SHARE * total:
                q = self._quiet.get(key)
                if q is None:
                    self._quiet[key] = [0.0, now_s]
                else:
                    gap = now_s - q[1]
                    if 0 < gap <= MAX_STEP_S:          # a longer gap (night, restart, offline) is not counted
                        q[0] += gap
                    q[1] = now_s
            else:
                self._quiet.pop(key, None)

    def _shares(self, row: list[float]) -> list[float] | None:
        tot = sum(row)
        return [x / tot for x in row] if tot >= MIN_DAY_WH else None

    def usual_shares(self, did: str, before: str, skip: int = 0) -> list[float | None]:
        """Each string's usual share of a day's solar: the median over the finished days before `before`, leaving out the
        last `skip` of them. None for a string until BASELINE_DAYS good days are known. Days a string gave nothing do not
        count towards its usual share: with them in, one left dead for a fortnight looked usual, and was said to be producing
        again (#731). With too few days left on which it gave something, its share from when it did stands."""
        days = self.days.get(did, {})
        good = [s for d in sorted(days) if d < before and (s := self._shares(days[d])) is not None]
        good = good[:-skip] if skip else good
        if len(good) < BASELINE_DAYS:
            return [None] * 8
        out: list[float | None] = []
        for i in range(8):
            gave = [s[i] for s in good if s[i] >= DEAD_SHARE]
            known = self.known.get(did, [0.0] * 8)[i]
            out.append(median(gave) if len(gave) >= BASELINE_DAYS else known or median(s[i] for s in good))
        return out

    def status(self, did: str, today: str, now_s: float) -> list[dict[str, Any]]:
        """Per string: in use, today's energy and share, the usual share, and a state: ok / weak / dead / unused / learning."""
        used = self.used.get(did, [False] * 8)
        days = self.days.get(did, {})
        finished = [d for d in sorted(days) if d < today and self._shares(days[d]) is not None]
        usual = self.usual_shares(did, today)                 # shown, and what "dead" is judged by
        base = self.usual_shares(did, today, skip=2)          # the weak check compares the last two days with the days before them
        recent = [self._shares(days[d]) for d in finished[-2:]]
        best = [max((days[d][i] for d in finished[:-2]), default=0.0) for i in range(8)]
        others = [[sum(days[d]) - days[d][i] for d in finished] for i in range(8)]
        # one of the others repaired, or out of the shade: this one's share falls with nothing wrong with it (#1318)
        grew = [max(o[-GREW_DAYS:], default=0.0) > GREW * max(o[:-GREW_DAYS], default=float("inf")) for o in others]
        now_row = days.get(today, [0.0] * 8)
        now_shares = self._shares(now_row)
        out = []
        for i in range(8):
            if not used[i]:
                out.append({"string": i + 1, "state": "unused"})
                continue
            item: dict[str, Any] = {"string": i + 1, "today_wh": round(now_row[i]), "today_share": None if now_shares is None else round(now_shares[i] * 100, 1),
                    "usual_share": None if usual[i] is None else round(cast(float, usual[i]) * 100, 1), "state": "ok", "note": ""}
            quiet = self._quiet.get((did, i))
            if quiet is not None and quiet[0] >= DEAD_AFTER_S:
                item["state"] = "dead"
                item["note"] = f"PV{i + 1} has given almost nothing for {int(quiet[0] // 60)} min while the other strings produce"
            elif usual[i] is None:
                item["state"] = "learning"
            elif (base[i] is not None and cast(float, base[i]) >= MIN_SHARE and len(recent) == 2 and not grew[i]
                  and all(r is not None and _weak(r[i], cast(float, base[i]), days[d][i], best[i]) for d, r in zip(finished[-2:], recent))):
                item["state"] = "weak"
                r0, r1 = cast("list[list[float]]", recent)          # both there: checked just above
                item["note"] = (f"PV{i + 1} gave {r0[i] * 100:.0f}% and {r1[i] * 100:.0f}% of the solar on the last two days with enough sun to judge, "
                                f"against its usual {cast(float, base[i]) * 100:.0f}% (new shading, dirt or a failing panel?)")
            out.append(item)
        return out

    def warnings(self, did: str, today: str, now_s: float) -> dict[int, str]:
        """String number -> what is wrong, for the alerts."""
        return {s["string"]: s["note"] for s in self.status(did, today, now_s) if s["state"] in ("dead", "weak")}
