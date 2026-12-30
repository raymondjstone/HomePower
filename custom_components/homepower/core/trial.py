"""Guided first control with a trial period (HA-free).

Taking a battery from monitor-only to control in steps, each watched:
  1. hold    an hour on Hold: it must stop discharging (its own panels may still charge it)
  2. charge  an hour charging at a low power (or discharging, if it is too full to charge): it must follow
  3. watch   normal control for the trial's days, with how closely it follows the plan checked every cycle
then a verdict. A step it does not follow, or a plan it stops following, ends the trial: the battery is handed back to
its own control and control is switched off again, and the user is told why. The coordinator does the sending and
handing back; this only keeps the state and judges the readings."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from typing import Any

from .models import Actual, Capabilities, Desired, Mode

STEP_MIN = 60                 # each guided step lasts an hour
SETTLE_MIN = 5                # readings in a step's first minutes are not judged (10 for batteries that pick their own rate)
SLOW_SETTLE_MIN = 10
FULL_PCT = 98                 # a battery this full has stopped charging by itself: its readings are not judged
TAPER_PCT = 10                # this close to full a battery charges more slowly by itself: only that it charges is judged (#1213)
MIN_READINGS = 10             # fewer readings than this in a step: it is not judged, it starts again
MAX_TRIES = 3                 # hours of a step with readings that say nothing (no power figure, too cold): then it is not tried again (#937)
STEP_PASS = 0.7               # share of the judged readings that must follow the step
TEST_W = 500                  # the guided charge/discharge power (capped at the battery's own limit)
WATCH_FIRST_H = 6             # the plan is first judged this many hours into the watch
WATCH_GAP_MIN = 15            # no reading for this long in the watch (HA off, paused, battery offline): it does not count (#842)
WATCH_MIN_PCT = 60            # followed the plan less than this: the trial ends
STAGES = ("hold", "charge", "watch")


@dataclass
class Trial:
    device_id: str
    days: int
    stage: str                          # hold | charge | watch | passed | failed | stopped
    started: str                        # ISO times (kept across a restart)
    stage_started: str
    mode: str = "charge"                # the guided step's direction: charge | discharge | "" (skipped)
    power_w: int = 0
    ok: int = 0                         # judged readings in this step that followed it, of `n`
    n: int = 0
    offline: int = 0
    skipped: int = 0                    # readings in this step that could not be judged
    tries: int = 0                      # hours of this step that ended with nothing but those
    reason: str = ""                    # why it ended (failed / stopped), or a note on a passed trial
    steps: list[dict[str, Any]] = field(default_factory=list)    # each finished step: name, ok, detail
    seen: str = ""                      # the watch's last reading: time without any is added on at its end (#842)
    hand_back: bool = False             # its control is still to be switched off (a save that failed is tried again each cycle)

    @property
    def active(self) -> bool:
        return self.stage in STAGES

    def dump(self) -> dict[str, Any]:
        return asdict(self)


def load(raw: Any) -> dict[str, Trial]:
    """Saved trials; a damaged one is dropped."""
    out: dict[str, Trial] = {}
    for did, r in (raw.items() if isinstance(raw, dict) else ()):
        try:
            t = Trial(**{k: r[k] for k in r if k in Trial.__dataclass_fields__})
            aware = all(datetime.fromisoformat(x).tzinfo is not None for x in (t.stage_started, t.started, t.seen or t.started))  # (else: fails with now)
            # its counts whole numbers, its step a direction and its days as a trial can have (a huge one would overflow the
            # date it ends): anything else would fail the trial's step or its view every cycle
            counts = all(isinstance(x, int) and not isinstance(x, bool) and x >= 0 for x in (t.power_w, t.ok, t.n, t.offline, t.skipped, t.tries))
            parts = (t.mode in ("charge", "discharge", "") and isinstance(t.reason, str) and isinstance(t.steps, list)
                     and all(isinstance(x, dict) for x in t.steps) and isinstance(t.hand_back, bool))
            if (aware and counts and parts and t.device_id == did and t.stage in STAGES + ("passed", "failed", "stopped")
                    and isinstance(t.days, int) and not isinstance(t.days, bool) and 1 <= t.days <= 60):
                out[did] = t
        except (TypeError, ValueError, KeyError):
            continue
    return out


def own_range(act: Actual) -> tuple[float, float]:
    """The charge levels (lowest, highest) the battery's own app keeps it between, where it reports them (0-100 where not) (#1054)."""
    high, low = (act.limits[0], act.limits[1]) if act.limits else (None, None)
    return (float(low) if isinstance(low, (int, float)) and 0 <= low < 100 else 0.0,
            float(high) if isinstance(high, (int, float)) and 0 < high <= 100 else 100.0)


def start(did: str, days: int, now: datetime, caps: Capabilities, soc: float | None, own: tuple[float, float] = (0.0, 100.0)) -> Trial:
    """A new trial. The guided step after Hold charges if the battery has room, else discharges if it has charge to spare,
    else is skipped."""
    s = 50.0 if soc is None else soc
    if Mode.CHARGE in caps.supported_modes and caps.max_charge_w > 0 and s < own[1] - 10:
        mode, pw = "charge", min(TEST_W, caps.max_charge_w)
    elif Mode.DISCHARGE in caps.supported_modes and caps.max_discharge_w > 0 and caps.power_control and s > max(caps.min_soc, own[0]) + 15:
        mode, pw = "discharge", min(TEST_W, caps.max_discharge_w)
    else:
        mode, pw = "", 0
    first = "hold" if Mode.HOLD in caps.supported_modes else "charge" if mode else "watch"
    iso = now.isoformat()
    return Trial(did, days, first, iso, iso, mode, pw)


def desired(t: Trial) -> Desired | None:
    """What the battery is told during a guided step (None in the watch: normal control decides)."""
    if t.stage == "hold":
        return Desired(Mode.HOLD)
    if t.stage == "charge":
        return Desired(Mode.CHARGE if t.mode == "charge" else Mode.DISCHARGE, t.power_w)
    return None


def _follows(t: Trial, act: Actual, caps: Capabilities, sent_w: int | None = None) -> bool:
    """Is it doing what the step asks? Judged against the power really sent (`sent_w`: a cold battery is sent less)."""
    p = act.power_w or 0.0
    asked = sent_w if sent_w else t.power_w
    if t.stage == "hold":
        return p >= -max(50.0, 0.05 * caps.max_discharge_w)        # not discharging (its own panels may charge it)
    if t.mode == "charge":
        need = asked * 0.5 if caps.power_control else 50.0           # a battery that picks its own rate: just that it charges
        return p >= need
    return p <= -asked * 0.5


def _cannot(t: Trial, act: Actual, caps: Capabilities, sent_w: int | None) -> bool:
    """A reading the step cannot be judged on: the battery filled up (or ran down to its lowest charge) during the step, or
    it was held instead (too cold to charge: `sent_w` 0). Such readings are left out; a step with too few left starts again."""
    if t.stage != "charge":
        return False
    if (t.mode == "charge" and act.soc is not None and act.soc >= own_range(act)[1] - TAPER_PCT and (act.power_w or 0.0) >= 50.0
            and not _follows(t, act, caps, sent_w)):
        return True
    return sent_w == 0 or _spent(t, act, caps)


def _spent(t: Trial, act: Actual, caps: Capabilities) -> bool:
    """Full for a charge step (or at its own charge limit), or at its lowest for a discharge one: HomePower holds it then."""
    soc = act.soc
    if soc is None:
        return False
    low, high = own_range(act)
    return soc >= min(FULL_PCT, high) if t.mode == "charge" else soc <= max(caps.min_soc, low) + 2


def _next(t: Trial, now: datetime, name: str, ok: bool, detail: str) -> None:
    t.steps.append({"name": name, "ok": ok, "detail": detail})
    t.ok = t.n = t.offline = t.skipped = t.tries = 0
    t.stage_started = now.isoformat()
    t.seen = ""
    if not ok:
        t.stage, t.reason = "failed", detail
    elif t.stage == "hold":
        t.stage = "charge" if t.mode else "watch"
    else:
        t.stage = "watch"


def observe(t: Trial, now: datetime, act: Actual | None, caps: Capabilities, plan_pct: float | None = None,
            sent_w: int | None = None) -> str | None:
    """One cycle's reading. Returns what changed ("next", "failed", "passed") or None. `plan_pct` = how closely the battery
    has followed the plan since the watch began (None until there is enough to judge); `sent_w` = the power the step's
    instruction really went out with (less than asked for a cold battery), when known."""
    if not t.active:
        return None
    since = now - datetime.fromisoformat(t.stage_started)
    if t.stage in ("hold", "charge"):
        settle = SLOW_SETTLE_MIN if not caps.power_control else SETTLE_MIN
        if since >= timedelta(minutes=settle):
            if act is None or not act.online:
                t.offline += 1
            elif act.power_w is not None and not _cannot(t, act, caps, sent_w):     # (no power figure: not judged, #546)
                t.n += 1
                t.ok += _follows(t, act, caps, sent_w)
            else:
                t.skipped += 1
        if since < timedelta(minutes=STEP_MIN):
            return None
        name = "Hold for an hour" if t.stage == "hold" else f"{t.mode.capitalize()} at {t.power_w} W for an hour"
        read = t.n + t.skipped                   # (one that filled up was read all the same, #1213)
        if t.n + t.offline < MIN_READINGS or t.n < MIN_READINGS and t.offline <= read:
            if (t.stage == "charge" and act is not None and act.online and act.soc is not None
                    and _spent(t, act, caps)):
                # full (or at its lowest) now: the same step would only be left unjudged again, for ever (#326). It turns
                # round, as the trial's start would choose now; with no other way to go it is skipped
                again = start(t.device_id, t.days, now, caps, act.soc, own_range(act))
                if again.mode:
                    t.mode, t.power_w = again.mode, again.power_w
                    hold_step(t, now)
                    return None
                _next(t, now, name, True, "not judged: it was full or at its lowest charge, with no other way to test it")
                return "next"
            t.tries += t.skipped >= MIN_READINGS
            if t.tries >= MAX_TRIES:             # it would be kept in this step for good (#937)
                if act is not None and act.power_w is None:
                    _next(t, now, name, False, "it gives no power reading, so what it does cannot be judged")
                    return "failed"
                _next(t, now, name, True, "not judged: it could not be asked to, for being too cold, say")
                return "next"
            hold_step(t, now)                    # HomePower was not running for most of the step (a restart): it starts again
            return None
        if t.offline > read:
            _next(t, now, name, False, "it could not be read for most of the step")
        else:
            share = t.ok / t.n
            ok = share >= STEP_PASS
            _next(t, now, name, ok, f"followed in {share:.0%} of the readings" + ("" if ok else
                  (" (it kept discharging)" if name.startswith("Hold") else f" (it did not {t.mode} as asked: check its app for a mode "
                                                                             "or schedule that overrides HomePower)")))
        return "failed" if t.stage == "failed" else "next"
    # the watch: normal control, judged on how closely the plan is followed
    if act is None or not act.online:
        return None
    gap = now - datetime.fromisoformat(t.seen or t.stage_started)
    t.seen = now.isoformat()
    if gap > timedelta(minutes=WATCH_GAP_MIN):      # not watched meanwhile: it lasts that much longer
        since -= gap
        t.stage_started = (now - since).isoformat()
    if plan_pct is not None and since >= timedelta(hours=WATCH_FIRST_H) and plan_pct < WATCH_MIN_PCT:
        _next(t, now, "Normal control", False, f"it followed the plan only {plan_pct:.0f}% of the time")
        return "failed"
    if since >= timedelta(days=t.days):
        t.steps.append({"name": "Normal control", "ok": True,
                        "detail": f"{t.days} day{'s' if t.days != 1 else ''}" + (f", plan followed {plan_pct:.0f}%" if plan_pct is not None else "")})
        t.stage, t.stage_started = "passed", now.isoformat()
        return "passed"
    return None


def hold_step(t: Trial, now: datetime) -> bool:
    """While nothing is sent (paused, a test run) a guided step cannot be followed: it starts again from now, so it gets its
    whole hour once commands go out again. True when the trial is in a guided step."""
    if t.stage not in ("hold", "charge"):
        return False
    t.stage_started, t.ok, t.n, t.offline, t.skipped = now.isoformat(), 0, 0, 0, 0
    return True


def stop(t: Trial, now: datetime, reason: str) -> None:
    t.stage, t.reason, t.stage_started = "stopped", reason, now.isoformat()


def view(t: Trial, now: datetime) -> dict[str, Any]:
    """For the panel: the stage, how far through it, the steps so far and why it ended."""
    since = (now - datetime.fromisoformat(t.stage_started)).total_seconds()
    total = STEP_MIN * 60 if t.stage in ("hold", "charge") else t.days * 86400 if t.stage == "watch" else 0
    return {"stage": t.stage, "days": t.days, "mode": t.mode, "power_w": t.power_w, "started": t.started,
            "progress": round(min(1.0, since / total), 2) if total else 1.0,
            "ends": (datetime.fromisoformat(t.stage_started) + timedelta(seconds=total)).isoformat() if total else None,
            "followed_pct": round(100 * t.ok / t.n) if t.n else None, "steps": list(t.steps), "reason": t.reason}
