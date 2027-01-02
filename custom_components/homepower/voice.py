"""Voice (Assist) for HomePower (Settings > Voice, #292): ask the battery level and how long the batteries would last,
switch backup mode on or off, pause or resume HomePower.

Home Assistant reads extra sentences from `<config>/custom_sentences/<language>/`. With the setting on, HomePower writes its
own English sentences there (a file marked as HomePower's: one that is not is never touched), registers the intents
they lead to and reloads the conversation agent; switched off, both go again. The replies' wording is in reply()."""
from __future__ import annotations

import asyncio
import logging
import os
from typing import TYPE_CHECKING, Any

from homeassistant.helpers import intent

from ._schema import vol

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .coordinator import HomePowerCoordinator

_LOGGER = logging.getLogger(__name__)
MARK = "# Written by HomePower (Settings > Voice): removed again when that setting is switched off."
LEVEL, RUNTIME, BACKUP, PAUSE = "HomePowerBatteryLevel", "HomePowerRuntime", "HomePowerBackup", "HomePowerPause"
INTENTS = (LEVEL, RUNTIME, BACKUP, PAUSE)
SENTENCES = MARK + '''
language: "en"
intents:
  HomePowerBatteryLevel:
    data:
      - sentences:
          - "(what is|what's|whats) the [home] battery level"
          - "how (full|charged) (is|are) the [home] batter(y|ies)"
          - "how much (charge|energy) is (in|left in) the [home] batter(y|ies)"
  HomePowerRuntime:
    data:
      - sentences:
          - "how long (would|will|could|can) the [home] batter(y|ies) last"
          - "how long (would|will|could|can) the [home] batter(y|ies) last (if the (grid|power) (went|goes|is|was) (down|off|out)|in a power cut)"
  HomePowerBackup:
    data:
      - sentences:
          - "(start|turn on|switch on) [the] [battery] backup mode"
        slots:
          state: "on"
      - sentences:
          - "(stop|turn off|switch off|end) [the] [battery] backup mode"
        slots:
          state: "off"
  HomePowerPause:
    data:
      - sentences:
          - "pause home power"
          - "pause homepower"
        slots:
          state: "on"
      - sentences:
          - "(resume|unpause) (home power|homepower)"
        slots:
          state: "off"
'''


def _n(v: float, unit: str) -> str:
    """A figure and its unit, as said: "1 hour", "2.5 hours"."""
    return f"{v:g} {unit}{'' if v == 1 else 's'}"


def _held(coord: HomePowerCoordinator) -> str:
    """Why nothing is sent to the batteries now, in a few words; "" when something is (#1280)."""
    if coord._sends() or not coord.adapters:
        return ""
    if coord.paused:
        return "HomePower is paused"
    if coord.settings.dry_run:
        return "a test run is on"
    return "HomePower only monitors the battery" if len(coord.adapters) == 1 else "HomePower only monitors the batteries"


def reply(kind: str, coord: HomePowerCoordinator, state: str | None = None) -> str:
    """What HomePower says back."""
    if kind == LEVEL:
        c = coord._combined(coord.shown_actuals())
        if c.get("soc") is None:
            return "HomePower cannot read the batteries right now."
        # the level is of the batteries that read: the others are said, not left to look empty or full (#545)
        off = max(0, int(c.get("total") or 0) - int(c.get("online") or 0))
        who = "The battery is" if int(c.get("total") or 0) == 1 else "The batteries are"
        return (f"{who} at {round(c['soc'])} percent, {c['stored_kwh']:.1f} kilowatt hours"
                + (f"; {off} {'battery is' if off == 1 else 'batteries are'} not reading." if off else "."))
    if kind == RUNTIME:
        r = coord.readiness()
        if not r or r.get("hours") is None:
            return "HomePower does not know yet how long the batteries would last."
        more = "more than " if r.get("capped") else ""
        who = "battery" if len(coord.adapters) == 1 else "batteries"
        return (f"If the grid went down now, the {who} would last about {more}{_n(r['hours'], 'hour')} at {r['basis']}, "
                f"from {_n(r['usable_kwh'], 'kilowatt hour')}, ignoring solar"
                + (", if they can power the house in a power cut." if r.get("assumes_house") else "."))
    if kind == BACKUP:
        if state == "on":
            who = "battery is" if len(coord.adapters) == 1 else "batteries are"
            return f"Backup mode is on, but {held}, so the {who} not topped up." if (held := _held(coord)) else "Backup mode is on."
        # a storm warning or a planned power cut keeps it on whatever the switch says (as the panel says, #293)
        why = {"storm": "a storm warning", "outage": "a planned power cut", "warning": "a weather warning"}.get(str(coord.backup_by()))
        return f"Backup mode stays on for {why}." if why else "Backup mode is off."
    if state == "on":
        return "HomePower is paused."
    return f"HomePower is no longer paused, but {held.replace('HomePower', 'it')}: nothing is sent." if (held := _held(coord)) else "HomePower is running again."


# what an AI assistant is told of each: Home Assistant offers the intents to it as tools (#1114)
ABOUT = {
    LEVEL: "How full the home batteries are together: charge in percent and energy stored in kilowatt hours",
    RUNTIME: "How long the home batteries would run the house if the grid went down now",
    BACKUP: "Switches HomePower's backup mode on or off: on, the home batteries are kept charged for a power cut",
    PAUSE: "Pauses HomePower (state on) or lets it run again (state off): paused, it sends the home batteries no commands",
}


class _Handler(intent.IntentHandler):
    def __init__(self, coord: HomePowerCoordinator, kind: str) -> None:
        self.coord, self.intent_type, self.description = coord, kind, ABOUT[kind]

    @property
    def slot_schema(self) -> dict[Any, Any] | None:      # (a property in Home Assistant's own handlers)
        return {vol.Required("state"): vol.In(["on", "off"])} if self.intent_type in (BACKUP, PAUSE) else None

    async def async_handle(self, intent_obj: intent.Intent) -> intent.IntentResponse:
        state = str(((intent_obj.slots or {}).get("state") or {}).get("value") or "") or None
        # (Home Assistant leaves the check to the handler: without it a request with no state, or "ON", was taken as off, #1223)
        if self.intent_type in (BACKUP, PAUSE) and state not in ("on", "off"):
            raise intent.InvalidSlotInfo(f"Received invalid slot info for {self.intent_type}: state must be on or off")
        if self.intent_type == BACKUP:
            await self.coord.manager.set_backup(state == "on")
        elif self.intent_type == PAUSE:
            await self.coord.manager.set_paused(state == "on")
        resp = intent_obj.create_response()
        resp.async_set_speech(reply(self.intent_type, self.coord, state))
        return resp


def forget_intents(hass: HomeAssistant) -> None:
    """HomePower unloaded: its intents go (a handler would point at a coordinator that no longer runs)."""
    for kind in INTENTS:
        intent.async_remove(hass, kind)


def _path(hass: HomeAssistant) -> str:
    return hass.config.path("custom_sentences", "en", "homepower.yaml")


def _write(path: str) -> bool:
    """Write the sentences unless a file not written by HomePower is there. True when ours is in place."""
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            if not f.read().startswith(MARK):
                return False
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(SENTENCES)
    return True


def _remove(path: str) -> bool:
    """Remove HomePower's sentences file; True when there was one."""
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            ours = f.read().startswith(MARK)
        if ours:
            os.remove(path)
            return True
    return False


def one_at_a_time(hass: HomeAssistant) -> asyncio.Lock:
    """Changes to the voice commands wait for each other: run together, the older could end last (#1292)."""
    lock: asyncio.Lock = hass.data.setdefault("homepower_voice", asyncio.Lock())
    return lock


async def remove_sentences(hass: HomeAssistant) -> None:
    """HomePower deleted: its sentences file goes (if it is there and its own), and the agent forgets them."""
    async with one_at_a_time(hass):
        await _remove_sentences(hass)


async def _remove_sentences(hass: HomeAssistant) -> None:
    try:
        if await hass.async_add_executor_job(_remove, _path(hass)) and hass.services.has_service("conversation", "reload"):
            await hass.services.async_call("conversation", "reload", {}, blocking=True)
    except Exception:  # noqa: BLE001 - removal must always finish
        _LOGGER.warning("could not remove HomePower's voice sentences", exc_info=True)


async def async_apply(hass: HomeAssistant, coord: HomePowerCoordinator, on: bool) -> str | None:
    """Switch the voice commands on or off; a note in words when they could not be (else None)."""
    note = None
    try:
        if on:
            for kind in INTENTS:
                intent.async_register(hass, _Handler(coord, kind))
            if not await hass.async_add_executor_job(_write, _path(hass)):
                note = "custom_sentences/en/homepower.yaml is someone else's file: HomePower left it alone"
        else:
            forget_intents(hass)
            await hass.async_add_executor_job(_remove, _path(hass))
        if hass.services.has_service("conversation", "reload"):
            await hass.services.async_call("conversation", "reload", {}, blocking=True)
    except Exception as err:  # noqa: BLE001 - voice is an extra: it must never stop HomePower
        _LOGGER.warning("HomePower voice commands could not be %s", "set up" if on else "removed", exc_info=True)
        from .drivers.local_http import err_words
        note = f"voice commands could not be {'set up' if on else 'removed'}: {err_words(err)}"     # (what went wrong, #550)
    return note
