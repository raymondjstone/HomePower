"""Voice (Assist) for HomePower (Settings > Voice, #292): ask the battery level and how long the batteries would last,
switch backup mode on or off, pause or resume HomePower.

Home Assistant reads extra sentences from `<config>/custom_sentences/<language>/`. With the setting on, HomePower writes its
own English sentences there (a file marked as HomePower's: one that is not is never touched), registers the intents
they lead to and reloads the conversation agent; switched off, both go again. The replies' wording is in reply()."""
from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant.helpers import intent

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
          - "what is the [home] battery level"
          - "how (full|charged) (is|are) the [home] batter(y|ies)"
          - "how much (charge|energy) is (in|left in) the [home] batter(y|ies)"
  HomePowerRuntime:
    data:
      - sentences:
          - "how long (would|will|could|can) the [home] batter(y|ies) last"
          - "how long would the [home] batter(y|ies) last (if the (grid|power) went down|in a power cut)"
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


def reply(kind: str, coord: HomePowerCoordinator, state: str | None = None) -> str:
    """What HomePower says back."""
    if kind == LEVEL:
        c = coord._combined(coord.shown_actuals())
        if c.get("soc") is None:
            return "HomePower cannot read the batteries right now."
        return f"The batteries are at {round(c['soc'])} percent, {c['stored_kwh']:.1f} kilowatt hours."
    if kind == RUNTIME:
        r = coord.readiness()
        if not r or r.get("hours") is None:
            return "HomePower does not know yet how long the batteries would last."
        more = "more than " if r.get("capped") else ""
        return (f"If the grid went down now, the batteries would last about {more}{r['hours']:g} hours at {r['basis']}, "
                f"from {r['usable_kwh']:g} kilowatt hours, ignoring solar.")
    if kind == BACKUP:
        if state == "on":
            return "Backup mode is on."
        # a storm warning or a planned power cut keeps it on whatever the switch says (as the panel says, #293)
        why = {"storm": "a storm warning", "outage": "a planned power cut"}.get(str(coord.backup_by()))
        return f"Backup mode stays on for {why}." if why else "Backup mode is off."
    return "HomePower is paused." if state == "on" else "HomePower is running again."


class _Handler(intent.IntentHandler):
    def __init__(self, coord: HomePowerCoordinator, kind: str) -> None:
        self.coord, self.intent_type = coord, kind

    @property
    def slot_schema(self) -> dict[Any, Any] | None:      # (a property in Home Assistant's own handlers)
        return {vol.Required("state"): vol.In(["on", "off"])} if self.intent_type in (BACKUP, PAUSE) else None

    async def async_handle(self, intent_obj: intent.Intent) -> intent.IntentResponse:
        state = str(((intent_obj.slots or {}).get("state") or {}).get("value") or "") or None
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


async def remove_sentences(hass: HomeAssistant) -> None:
    """HomePower deleted: its sentences file goes (if it is there and its own), and the agent forgets them."""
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
        note = f"voice commands could not be {'set up' if on else 'removed'} ({type(err).__name__})"
    return note
