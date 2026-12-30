"""What the coordinator and its parts share: timings, the per-battery status record, alert kinds and small helpers."""
from __future__ import annotations
from collections.abc import Awaitable
from typing import Any

import asyncio
import re
import logging
from collections import deque
from dataclasses import dataclass, field

from .const import DOMAIN
from .core.models import Actual, Desired
from .core.reconcile import Decision

_LOGGER = logging.getLogger(__name__.rsplit(".", 1)[0] + ".coordinator")   # one logger for the coordinator and all its parts
READ_TIMEOUT_S = 20
BRIEF_S = 2.0         # ... and one whose last read failed slowly holds up the cycle, and so all the others, this long at most (#1020)
HANDBACK_TIMEOUT_S = 20   # per battery at shutdown: Home Assistant is waiting
APPLY_TIMEOUT_S = 60   # a command that hangs (e.g. another integration's service call) must not stall control of every battery
POWER_WAIT_S = 30      # how long Test control gives a battery to act on what it was told (#1197)
PERSIST_EVERY_S = 300
ASK_AGAIN_S = 300              # an hourly forecast or calendar that gave nothing (not loaded yet, not answering) is asked again after this
TARIFF_REFRESH_S = 6 * 3600
TARIFF_HISTORY_DAYS = 14
FORECAST_PLATFORMS = {   # solar forecast integrations found automatically: platform -> (today, tomorrow) unique_id endings
    "forecast_solar": ("energy_production_today", "energy_production_tomorrow"),
    "solcast_solar": ("forecast_today", "forecast_tomorrow"),
    "open_meteo_solar_forecast": ("energy_production_today", "energy_production_tomorrow"),      # (no key needed, #807)
}
GLOW_DOMAIN = "hildebrandglow_dcc"  # ha-hildebrandglow-dcc (raymondjstone fork and HandyHat original)
KEEPALIVE_EVERY_S = 60
OFFLINE_ALERT_AFTER_S = 60       # after the battery is shown offline (itself only after the offline-after setting, or known off the network)
PROTECT_ALERT_AFTER_S = 60
UNCONFIRMED_ALERT_AFTER = 3
GRID_SLOW_AFTER_S = 120     # setup check: warn that the grid reading is not live
GRID_STALE_AFTER_S = 300    # control: too old to steer by (solar surplus tracking waits instead)
ACTION_PAUSE, ACTION_HAND_BACK = "HOMEPOWER_PAUSE", "HOMEPOWER_HAND_BACK"   # buttons on phone notifications
ACTION_SNOOZE, ACTION_BACKUP, ACTION_HOLD = "HOMEPOWER_SNOOZE|", "HOMEPOWER_BACKUP", "HOMEPOWER_HOLD"   # ... more of them (#289)
MONEY_SAVED, MONEY_EXPORT = "money:saved", "money:export"   # lifetime money counters, kept with the energy counters
OTHER_SOLAR = "~other_solar"   # in pv_seen: solar from another inverter has been measured (never a battery id: those have no "~")
FORCING_REASONS = ("schedule", "goal", "manual override", "backup reserve")
REPAIR_KINDS = {   # alert kinds shown under Settings > Repairs (until fixed), with the title shown there
    "offline": "battery offline", "unusable": "battery settings cannot be used", "error": "command failed", "unconfirmed": "battery not following commands",
    "grid": "grid down", "protect": "battery protection active", "stuck": "battery not charging", "nothold": "battery not holding its charge", "gridsign": "grid readings disagree",
    "alarm": "battery alarm", "health": "battery health", "trend": "battery health trend", "capacity": "battery capacity", "pv": "solar string",
    "tariffdrift": "cheap-rate hours changed", "meteroffline": "smart meter offline", "solaroffline": "solar inverter offline",
    "griddisagree": "whole-house grid readings disagree", "meterreversed": "smart meter reads the wrong way round",
    "countgap": "battery readings missed", "handback": "choose the mode again in the Anker app",
}


def _cancelling() -> bool:
    """This task itself is being cancelled (an unload, a time limit), not merely handed a CancelledError of someone else's (#682)."""
    task = asyncio.current_task()
    return task is not None and task.cancelling() > 0


def repair_id(key: str) -> str:
    """A Repairs issue id for an alert key: lower-case letters, digits and _ only, unique per key."""
    import hashlib

    slug = re.sub(r"[^a-z0-9]+", "_", key.lower()).strip("_")[:60]
    return f"{slug}_{hashlib.sha1(key.encode()).hexdigest()[:8]}"


def notify_exists(hass: Any, name: str) -> bool:
    """Is there a notify service, or a notify entity (the newer kind, #1092), of this name?"""
    dom, _, svc = name.partition(".")
    return bool(svc) and (hass.services.has_service(dom, svc) or dom == "notify" and hass.states.get(name) is not None)


def clear_repairs(hass: Any) -> None:
    """Drop every problem HomePower filed under Settings > Repairs."""
    try:
        from homeassistant.helpers import issue_registry as ir

        for dom, iid in list(ir.async_get(hass).issues):
            if dom == DOMAIN:
                ir.async_delete_issue(hass, DOMAIN, iid)
    except Exception:  # noqa: BLE001 - Repairs unavailable
        _LOGGER.debug("could not clear old repairs", exc_info=True)


def clear_notifications(hass: Any) -> None:
    """Take down the alerts HomePower has on Home Assistant's notifications (not where an export was saved)."""
    try:
        from homeassistant.components import persistent_notification as pn

        for nid in list(pn._async_get_or_create_notifications(hass)):
            if nid == "homepower_backup" or nid.startswith(("homepower_alert_", "homepower_phone_failed", "homepower_pushover_failed",
                                                            "homepower_discovered", "homepower_lost")):
                pn.async_dismiss(hass, nid)
    except Exception:  # noqa: BLE001 - only tidying up
        _LOGGER.debug("could not take old notifications down", exc_info=True)


def tell_limits_left(hass: Any, device_id: str, name: str) -> None:
    """An X1 deleted, or HomePower removed, with the limits HomePower wrote still in the inverter: the user is told."""
    try:
        from homeassistant.components import persistent_notification

        persistent_notification.async_create(
            hass, f"HomePower could not take the import/export limits it set off {name} before letting go of it: "
            "the X1 did not answer or did not take the change. Check them in the Anker app.",
            title="HomePower", notification_id=f"homepower_x1_limits_{device_id}")
    except Exception:  # noqa: BLE001 - what it is about goes on without it
        _LOGGER.debug("could not create the notification", exc_info=True)


def tell_still_held(hass: Any, names: list[str]) -> None:
    """Batteries HomePower had set and could not hand back, and never will now (deleted, or HomePower removed): the user is
    told, not only the log (#1100)."""
    try:
        from homeassistant.components import persistent_notification as pn

        one = len(names) == 1
        pn.async_create(hass, f"{', '.join(names)} did not answer, so HomePower could not hand {'it' if one else 'them'} back to {'its' if one else 'their'} "
                        f"own control before letting go. {'It' if one else 'They'} may stay on the last command (hold, charge or discharge): "
                        f"once {'it answers' if one else 'they answer'} again, choose {'its' if one else 'their'} usual mode in the maker's app.",
                        title="HomePower", notification_id="homepower_still_held")
    except Exception:  # noqa: BLE001 - what it is about goes on without it
        _LOGGER.debug("could not create the notification", exc_info=True)


def x1_limits_take(state: dict[str, Any], did: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """The X1 limits HomePower wrote for a battery ({"export": W}) and what those slots had before ({"export": [mode, W]}),
    taken out of the saved state (put them back with x1_limits_keep). Kept as flag keys so they survive a restart:
    "x1lim:<id>:<label>:<W>" and "x1orig:<id>:<label>:<mode>:<W>"."""
    mine: dict[str, Any] = {}
    orig: dict[str, Any] = {}
    for k in [k for k in state if k.startswith((f"x1lim:{did}:", f"x1orig:{did}:"))]:
        parts = k[len("x1lim:" if k.startswith("x1lim:") else "x1orig:") + len(did) + 1:].split(":")
        if k.startswith("x1lim:") and len(parts) == 2 and parts[1].isdigit():
            mine[parts[0]] = int(parts[1])
        elif k.startswith("x1orig:") and len(parts) == 3 and parts[1].isdigit() and parts[2].isdigit():
            orig[parts[0]] = [int(parts[1]), int(parts[2])]
        del state[k]
    return mine, orig


def x1_limits_keep(state: dict[str, Any], did: str, mine: dict[str, Any], orig: dict[str, Any]) -> None:
    for label, w in mine.items():
        state[f"x1lim:{did}:{label}:{int(w)}"] = True
    for label, (mode, w) in orig.items():
        if label in mine:                      # only while HomePower's own limit is still in that slot
            state[f"x1orig:{did}:{label}:{int(mode)}:{int(w)}"] = True


@dataclass(slots=True)
class DeviceStatus:
    desired: Desired | None = None
    actual: Actual | None = None
    decision: Decision | None = None
    reason: str = ""
    last_apply: float | None = None
    last_error: str | None = None
    release_pending: bool = False   # we forced this device; hand it back when no longer managed
    guard_held: bool = False        # software SOC limit is currently holding this device
    last_read_ok: float | None = None
    ok_mono: float | None = None          # monotonic time of the last read that worked (for the offline-after time)
    last_good: Actual | None = None       # the last reading that worked (shown while the readings are only stale)
    link: str = "online"                  # online | stale (reads failing for less than the offline-after time) | offline
    unconfirmed: int = 0
    awaiting_confirm: bool = False  # the first command to an unproven battery is waiting for the user
    waited: int = 0                 # cycles a slow (cloud) battery has been given to show a command's effect
    last_keepalive: float = 0.0
    last_command: dict[str, Any] | None = None
    last_applied: Desired | None = None   # what we last sent, to tell a new instruction from a retry
    last_said: tuple[str, Desired, float] | None = None   # (kind, instruction, when) of the last line about one NOT sent (#708)


@dataclass(slots=True)
class Snapshot:
    devices: dict[str, DeviceStatus] = field(default_factory=dict)
    events: deque[Any] = field(default_factory=lambda: deque(maxlen=200))  # diagnostics log


_PRIVATE_KEY = re.compile(r"ssid|wifi|passw|pwd|mac|sn$|serial|lat$|lon$|lng$|latitude|longitude|addr|ip$|token", re.I)
# (sn$: EcoFlow's packSn, bmsSn too; passw, not pass: its bypass settings stay in; lat$, not lat: latestQuotas)


ANSWER_S = 60                 # the longest wait for another integration's answer


async def answer(asked: Awaitable[Any]) -> Any:
    """Another integration's answer; one that never comes is an error after a minute, not a refresh stuck until a restart (#813)."""
    async with asyncio.timeout(ANSWER_S):
        return await asked


def _real(v: Any) -> float:
    """A sensor's number, or ValueError. "nan" and "inf" parse as floats but are no reading: let one through and a forecast,
    price or temperature turns the plan into NaN, which stops the decision engine every cycle."""
    try:
        f = float(v)
    except OverflowError as err:             # (a whole number of hundreds of digits)
        raise ValueError("not a finite number") from err
    if f != f or f in (float("inf"), float("-inf")):
        raise ValueError("not a finite number")
    return f
