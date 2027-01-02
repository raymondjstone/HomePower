"""Plain-language checks and summaries built from what HomePower already knows. No Home Assistant imports."""
from __future__ import annotations
from typing import Any

from datetime import date, datetime, time, timedelta
from math import sqrt
from statistics import mean


HW_ASK_DAYS = 3        # days of control after Test control passed before asking for a hardware report
HW_ASK_PLAN_PCT = 80   # and how well it must follow the plan (as the report's "proven")


def hw_report_due(batteries: list[dict[str, Any]], asked: set[str], never: bool, now: datetime) -> list[str]:
    """The battery types worth a hardware report now: Test control passed at least HW_ASK_DAYS ago and the battery follows
    the plan, and the user has not been asked about that type before (or said never). Each entry: kind, test_ok, test_at
    (ISO time), plan_pct."""
    if never:
        return []
    out: list[str] = []
    for b in batteries:
        kind = str(b.get("kind") or "")
        if not kind or kind in asked or kind in out or not b.get("test_ok") or (b.get("plan_pct") or 0) < HW_ASK_PLAN_PCT:
            continue
        try:
            at = datetime.fromisoformat(str(b.get("test_at")))
            if (now - at).total_seconds() < HW_ASK_DAYS * 86400:
                continue
        except (TypeError, ValueError):
            continue
        out.append(kind)
    return out


def ecoflow_report(results: list[dict[str, Any]], match_pct: int | None, rate_w: int | None, verdict: str,
                   control_on: bool = True) -> dict[str, Any]:
    """A one-glance summary of how well control of a battery that picks its own rate has worked (from the command log).
    `control_on`: False for a monitor-only battery, which is sent no commands at all."""
    sent = len(results)
    worked = sum(1 for r in results if r.get("ok"))
    times = [r["reaction_s"] for r in results if r.get("ok") and isinstance(r.get("reaction_s"), (int, float))]
    avg = round(mean(times)) if times else None
    if sent < 3 and not control_on:    # (#402)
        advice = "Monitor only: control is off for this battery, so HomePower sends it no commands. Turn control on to see how well it follows them."
    elif sent < 3:
        advice = "Not enough commands yet: leave control on for a few days, then check back."
    elif verdict == "unreliable":
        advice = ("Charge is not working on this battery, so HomePower no longer sends it Charge (schedules that ask for it leave the battery on its own control). Check its app (operating mode, backup reserve), "
                  "or leave it on its own control. HomePower tries it again a week after the last time.")
    elif worked / sent >= 0.8 and (match_pct is None or match_pct >= 70):
        advice = "Control looks reliable: it reacts to commands and follows the plan."
    elif worked / sent >= 0.8:
        advice = "It reacts to commands but does not follow the plan well: something else (its app or a schedule on the battery) may be overriding it."
    else:
        advice = "Mixed results: some commands had no effect. Keep an eye on it, and run Test control again."
    return {"sent": sent, "worked": worked, "avg_reaction_s": avg, "charge_rate_w": rate_w, "follows_plan_pct": match_pct,
            "verdict": verdict, "advice": advice}


def _name(d: dict[str, Any]) -> str:
    return d.get("name") or d.get("device_id") or "a battery"


def _picked(row: dict[str, Any], by_id: dict[str, Any], out: list[str]) -> list[dict[str, Any]]:
    """The batteries a schedule or goal is for: those it names, all of them when it names none. Naming only ones that are not
    here (left out of a restore, say), it is for none: said in `out` (#876)."""
    ids = row.get("device_ids") or []
    picked = [by_id[i] for i in ids if i in by_id]
    if ids and not picked:
        out.append("None of the batteries this is for is in HomePower, so it does nothing.")
    return picked if ids else list(by_id.values())


def _monitor_only(row: dict[str, Any], by_id: dict[str, Any]) -> list[str]:
    """Batteries picked by name that HomePower only reads (control off, or not offered at all, #952): the schedule or goal does
    nothing to them."""
    return [f"{_name(by_id[i])} can only be read: HomePower cannot send it anything, so this does nothing to it."
            if len(by_id[i].get("supported_modes") or [0, 0]) < 2 else
            f"{_name(by_id[i])} is monitor-only (control is off in its battery settings), so this does nothing to it until you turn control on."
            for i in (row.get("device_ids") or []) if i in by_id and by_id[i].get("control_enabled") is False]


def _is_past(s: dict[str, Any], now: datetime) -> bool:
    """A one-off schedule whose only window has ended (`now` in local time)."""
    try:
        day, a, b = date.fromisoformat(str(s["on_date"])), str(s.get("start") or "00:00"), str(s.get("end") or "23:59")
        end = datetime.combine(day, time.fromisoformat("00:00" if s.get("all_day") else b))
        return end + timedelta(days=1 if s.get("all_day") or b <= a else 0) <= now.replace(tzinfo=None)
    except (KeyError, ValueError, OverflowError):
        return False


def schedule_warnings(s: dict[str, Any], devices: list[dict[str, Any]], now: datetime | None = None) -> list[str]:
    """Things worth telling the user about right after they save a schedule (it is still saved)."""
    by_id = {d["device_id"]: d for d in devices}
    mode, out = s.get("mode"), _monitor_only(s, by_id)
    picked = _picked(s, by_id, out)
    if now is not None and s.get("on_date") and _is_past(s, now):
        out.append(f"Its date ({date.fromisoformat(s['on_date']):%d-%m-%Y}) has passed, so this schedule never runs.")       # (#1044)
    if (mode in ("charge", "discharge") and s.get("power_w") == 0 and not s.get("total_power_w")
            and (mode == "discharge" or s.get("source", "grid") != "both")):
        # (grid + solar charging still takes the spare solar on top of its 0 W)
        out.append(f"The power is 0 W, so this schedule holds the batteries instead of making them {mode}. Choose a power above 0, "
                   "or the Hold mode if holding is what you want.")
    for d in picked:
        if d.get("control_enabled") is False:
            continue
        modes = set(d.get("supported_modes") or [])
        # ("both" with 0 W from the grid is spare solar only, for one that picks its own rate, #1344)
        solar = s.get("source") == "solar" or (s.get("source") == "both" and s.get("power_w") == 0 and not s.get("total_power_w")
                                               and d.get("power_control") is False)
        # (spare solar only: Hold does for one that cannot be told to charge, its own panels go on charging it, #945)
        if mode in ("charge", "discharge", "hold") and modes and mode not in modes and not (mode == "charge" and solar and "hold" in modes):
            out.append(f"{_name(d)} cannot {mode} on command, so this schedule will not do anything to it.")
        elif mode == "charge" and solar and (modes and "charge" not in modes or d.get("power_control") is False):
            # what the engine does with it: Hold never buys, and its own panels go on (#1414); without panels it is left alone (#1235)
            out.append(f"{_name(d)} cannot be made to follow your spare solar and has no panels of its own, so this schedule will not do anything to it."
                       if d.get("solar") == "no" else
                       f"{_name(d)} cannot be made to follow your spare solar, so this schedule holds it, and leaves it to its own control while there is "
                       "solar to spare. Held, it is charged by its own panels only, and does not run the house.")
        elif mode == "charge" and d.get("power_control") is False and s.get("power_w"):
            out.append(f"{_name(d)} picks its own charge rate, so the power you set is ignored: it charges at its own speed and stops at the target.")
        # (what a discharge stops at is its reserve_soc, "don't discharge below"; a target only ever stops a charge, #939)
        tgt, keep, floor = s.get("target_soc"), s.get("reserve_soc"), d.get("min_soc")
        if mode == "charge" and tgt is not None and floor is not None and tgt <= floor:
            out.append(f"The target ({tgt}%) is not above {_name(d)}'s minimum charge ({floor}%), so it would not charge past it.")
        elif mode == "discharge" and (kept := d.get("kept_pct") or 0) > max(keep or 0, floor or 0):
            out.append(f"{_name(d)} keeps {kept}% back itself (its own backup reserve), so it may stop discharging at {kept}%.")
        elif mode == "discharge" and keep is not None and floor is not None and keep < floor:     # discharging down to the minimum is normal
            out.append(f"The level not to discharge below ({keep}%) is under {_name(d)}'s minimum charge ({floor}%), so it stops at {floor}% instead.")
    return out


def goal_warnings(g: dict[str, Any], devices: list[dict[str, Any]]) -> list[str]:
    by_id = {d["device_id"]: d for d in devices}
    out = _monitor_only(g, by_id)
    picked = _picked(g, by_id, out)
    able = [d for d in picked if "charge" in set(d.get("supported_modes") or ["charge"]) and d.get("control_enabled") is not False]
    if any(d.get("control_enabled") is not False for d in picked) and not able:
        out.append("None of the batteries this goal covers can charge on command, so it cannot be met.")
    elif able:
        out += [f"{_name(d)} cannot charge on command, so this goal does nothing to it."          # (#1045)
                for d in picked if d not in able and d.get("control_enabled") is not False]
    for d in able:
        if g.get("source") == "solar" and d.get("power_control") is False:
            out.append(f"{_name(d)} picks its own charging power, so HomePower cannot make it follow your spare solar: this goal does nothing "
                       "to it (on its own control it stores spare solar by itself).")
        floor = d.get("min_soc")
        if floor is not None and g.get("target_soc") is not None and g["target_soc"] <= floor and not g.get("auto_target"):
            out.append(f"The target ({g['target_soc']}%) is not above {_name(d)}'s minimum charge ({floor}%).")
    return out


def _minutes(t: time) -> int:
    return t.hour * 60 + t.minute


def window_drift(cfg_start: time | None, cfg_end: time | None, seen_start: time | None, seen_end: time | None,
                 tol_min: int = 60) -> str | None:
    """The cheap-rate window you typed in against the one the price history shows. A message if they now differ clearly."""
    if cfg_start is None or cfg_end is None or seen_start is None or seen_end is None:
        return None

    def gap(a: time, b: time) -> int:
        d = abs(_minutes(a) - _minutes(b))
        return min(d, 1440 - d)

    if gap(cfg_start, seen_start) <= tol_min and gap(cfg_end, seen_end) <= tol_min:
        return None
    def f(t: time) -> str:
        return t.strftime("%H:%M")
    return (f"Your prices look to have changed: the cheap rate now seems to run {f(seen_start)}-{f(seen_end)}, but HomePower is set "
            f"to {f(cfg_start)}-{f(cfg_end)}. Update the cheap-rate hours in Settings if that is right.")


def startup_summary(restored: dict[str, int], unreachable: list[str], later: list[str] | None = None) -> str:
    """One line after a restart: what HomePower picked up again, and which batteries it could not reach (`later`: those of
    them that have answered since, so the line still read later does not say a battery working now is out of reach)."""
    bits = [f"{n} {what}" for what, n in restored.items() if n]
    text = f"Started. Restored {', '.join(bits)}." if bits else "Started. Nothing to restore (a fresh start)."
    if unreachable:
        text += " Could not reach: " + ", ".join(unreachable) + "."
    if later:
        text += f" {', '.join(later)} did not answer at the start but {'has' if len(later) == 1 else 'have'} since."
    return text


def hold_for_dearer(price_now: float | None, price_later_max: float | None, margin: float = 0.15) -> bool:
    """Is it worth keeping stored energy for later? Yes when a clearly dearer price is coming (the energy is already stored,
    so waiting costs nothing but the margin that stops it flapping between nearly equal prices)."""
    if price_now is None or price_later_max is None or price_later_max <= 0:
        return False
    return price_later_max > price_now * (1 + margin) and price_later_max - price_now > 0.01


def charge_efficiency(round_trip_pct: float | None, default: float = 0.92) -> float:
    """Efficiency of the charging half of a battery's round trip (the square root of the whole), kept within sensible bounds."""
    if not round_trip_pct or round_trip_pct <= 0:
        return default
    return min(0.99, max(0.75, sqrt(round_trip_pct / 100)))
