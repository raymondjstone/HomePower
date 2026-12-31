"""Guided first control with a trial period (core/trial.py): starting, stepping and ending a trial on the real batteries.

Part of HomePowerCoordinator (coordinator.py), kept in its own file so each file has one concern: the methods run on
the coordinator itself and use its state."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from datetime import datetime, timedelta

from homeassistant.util import dt as dt_util

from .core import trial as tr
from .core.clock import later
from .core.models import Actual, Desired, Mode

if TYPE_CHECKING:
    from .adapters.base import DeviceAdapter
    from .coord_base import Snapshot
    from .core.insights import PlanLog
    from .manager import HomePowerManager

MAX_DAYS = 14


class TrialMixin:
    if TYPE_CHECKING:    # used here but defined on the class this is mixed into: declared for the type checker only
        adapters: list[DeviceAdapter]
        manager: HomePowerManager
        overrides: dict[str, tuple[Desired, datetime]]
        plan_log: PlanLog
        testing: set[str]
        trials: dict[str, tr.Trial]
        paused: Any
        settings: Any
        shown_actual: Any
        _log: Any
        _log_failure: Any
        _notify: Any
        _snap: Snapshot

    def _trial_steer(self, t: tr.Trial, now: datetime, prev: str = "") -> None:
        """Tell the battery what this step needs (an override that lasts the step and a little more). Leaving a guided step
        (`prev` = hold or charge) takes the trial's override away, so normal control decides."""
        want = tr.desired(t)
        if want is not None:
            self.overrides[t.device_id] = (want, later(now, timedelta(minutes=tr.STEP_MIN + 5)))
        elif prev in ("hold", "charge"):
            self.overrides.pop(t.device_id, None)

    def _otherwise(self, t: tr.Trial, act: Actual | None) -> bool:
        """Is something other than this guided step what the battery does now: an order given by hand, a control test, or its own
        protection (or a power cut, with it running the house: sent nothing then)? No fault of the battery's (#1231)."""
        want, ov = tr.desired(t), self.overrides.get(t.device_id)
        return want is not None and (ov is not None and ov[0] != want or t.device_id in self.testing
                                     or act is not None and act.online and act.protected)

    async def start_trial(self, device_id: str, days: int) -> dict[str, Any]:
        """Switch control on for a monitor-only battery and walk it through the guided steps, then `days` of watched control."""
        a = next((x for x in self.adapters if x.config.device_id == device_id), None)
        if a is None:
            raise ValueError("unknown battery")
        if not 1 <= days <= MAX_DAYS:
            raise ValueError(f"a trial lasts 1 to {MAX_DAYS} days")
        if len(a.config.caps.supported_modes) < 2:
            raise ValueError(f"{a.config.name} cannot be controlled (it is read only)")
        if self.manager.safe:
            raise ValueError("Safe mode is on: HomePower sends no commands until you switch it off")
        cur = self.trials.get(device_id)
        if cur is not None and cur.active:
            raise ValueError(f"a trial of {a.config.name} is already running")
        if self.manager.being_let_go(device_id):
            raise ValueError(f"{a.config.name} is still being handed back to its own control: try again in a moment")     # (#1083)
        act = self.shown_actual(device_id)
        if act is None or not act.online:
            raise ValueError(f"{a.config.name} is not reporting: a trial needs its readings")
        if act.power_w is None:
            raise ValueError(f"{a.config.name} gives no power reading: a trial needs one to see what it does")
        now = dt_util.now()
        t = tr.start(device_id, days, now, a.config.caps, act.soc, tr.own_range(act))
        dev = self.manager.devices.get(device_id) or {}
        if not dev.get("control_enabled", True):
            await self.manager.save_device({**dev, "control_enabled": True})     # (a refusal here leaves no trial behind)
        self.trials[device_id] = t
        self.manager.confirmed.add(device_id)            # starting the trial is the go-ahead for its first command
        self._trial_steer(t, now)
        self._log(device_id, f"trial of control started: {t.stage} first, then {days} day{'s' if days != 1 else ''} of normal control")
        await self.manager.save_runtime()
        return tr.view(t, now)

    async def stop_trial(self, device_id: str, keep: bool) -> None:
        """End a running trial: keep control as it is, or hand the battery back and switch control off."""
        t = self.trials.get(device_id)
        if t is None or not t.active:
            raise ValueError("no trial of that battery is running")
        now = dt_util.now()
        prev = "" if keep and self._otherwise(t, None) else t.stage          # (an order given by hand goes on, #1231)
        tr.stop(t, now, "ended early, control kept" if keep else "ended early, handed back")
        self._trial_steer(t, now, prev)
        try:
            if not keep:
                await self._trial_hand_back(device_id)     # (failing, it is kept as still to do and tried again each cycle)
        finally:
            self._log(device_id, f"trial of control {t.reason}")
            await self.manager.save_runtime()

    async def _trial_hand_back(self, device_id: str) -> None:
        """Switch its control off (hands the battery back to its own control). Kept as still to do until that is saved: a
        failed save would otherwise leave HomePower controlling a battery its trial says was handed back."""
        t = self.trials.get(device_id)
        if t is not None:
            t.hand_back = True
        dev = self.manager.devices.get(device_id)
        if dev is not None and dev.get("control_enabled", True):
            await self.manager.save_device({**dev, "control_enabled": False})
        if t is not None:
            t.hand_back = False

    async def _watch_trials(self, now: datetime, actuals: dict[str, Actual]) -> None:
        """Each cycle: judge every running trial's step, move it on, or end it. Not while paused or in a test run: nothing
        is sent then, so the battery cannot follow anything, and a guided step starts again afterwards."""
        for did, t in list(self.trials.items()):
            if t.hand_back and not t.active and not self.manager.being_let_go(did):
                # a hand-back whose save failed: tried again (paused or not: it sends nothing); not one still going on (#1082)
                try:
                    await self._trial_hand_back(did)
                    self._log(did, "trial of control: handed back to its own control (the earlier try had failed)")
                    await self.manager.save_runtime()
                except Exception:  # noqa: BLE001 - tried again at the next cycle
                    self._log_failure(f"trial hand back {did}", "could not hand %s back after its trial", did)
        if self.paused or self.settings.dry_run:
            for t in self.trials.values():       # a guided step starts again once commands go out (its override kept alive)
                if tr.hold_step(t, now) and not self._otherwise(t, None):
                    self._trial_steer(t, now)
            return
        for did, t in list(self.trials.items()):
            a = next((x for x in self.adapters if x.config.device_id == did), None)
            if a is None or not t.active:
                continue
            if not a.config.extra.get("control_enabled", True):        # switched off by hand: the trial simply ends
                prev = t.stage
                tr.stop(t, now, "control was switched off")
                self._trial_steer(t, now, prev)
                self._log(did, "trial of control ended: control was switched off")
                await self.manager.save_runtime()
                continue
            if self._otherwise(t, actuals.get(did)):       # not judged: the step starts again once that has ended (#1231)
                tr.hold_step(t, now)
                continue
            pct = None
            if t.stage == "watch":
                hours = int((now - datetime.fromisoformat(t.stage_started)).total_seconds() // 3600)
                pct = self.plan_log.view(did, now, max(1, min(24, hours))).get("match_pct") if hours >= 1 else None
            prev = t.stage
            st = self._snap.devices.get(did)
            # what really went out: its power, or 0 when the step's charge was turned into Hold (too cold); None when not known
            sent = (None if st is None or st.desired is None else 0 if t.stage == "charge" and st.desired.mode is Mode.HOLD
                    else st.desired.power_w)
            ev = tr.observe(t, now, actuals.get(did), a.config.caps, pct, sent)
            if ev is None:
                # a step that started again (or an override lost over a restart) is told again, for its whole hour
                ov, end = self.overrides.get(did), datetime.fromisoformat(t.stage_started) + timedelta(minutes=tr.STEP_MIN)
                if tr.desired(t) is not None and (ov is None or ov[1] < end):
                    self._trial_steer(t, now)
                continue
            name = a.config.name
            self._trial_steer(t, now, prev)
            if ev == "next":
                self._log(did, f"trial of control: {t.steps[-1]['name']} passed ({t.steps[-1]['detail']}); now {t.stage}")
            elif ev == "failed":
                try:
                    await self._trial_hand_back(did)
                except Exception:  # noqa: BLE001 - kept as still to do (t.hand_back): tried again at the next cycle
                    self._log_failure(f"trial hand back {did}", "could not hand %s back after its trial", did)
                msg = f"{name}: the trial of control ended and it was handed back to its own control ({t.reason}). It is monitor-only again."
                self._log(did, msg)
                await self._notify(f"trial:{did}", msg, True)
            else:
                msg = f"{name} passed its trial of control: HomePower keeps controlling it. {t.steps[-1]['detail']}."
                self._log(did, msg)
                await self._notify(f"trial:{did}", msg, True)
            await self.manager.save_runtime()

    def trials_view(self, now: datetime) -> dict[str, Any]:
        known = {a.config.device_id for a in self.adapters}
        return {did: tr.view(t, now) for did, t in self.trials.items() if did in known}
