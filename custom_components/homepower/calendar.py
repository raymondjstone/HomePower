"""HomePower's plan as a calendar (Settings > Advice and extras, #290): the cheap-rate periods, what each battery is planned
to do and grid events, over the next two days. It is there while the setting is on."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .coordinator import HomePowerCoordinator
from .core.plan_calendar import PlanEvent, between, current
from .entity import HomePowerEntity, follow_setting

PARALLEL_UPDATES = 0    # read-only: the coordinator works the plan out
_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    coord: HomePowerCoordinator = entry.runtime_data.coordinator
    follow_setting(hass, entry, coord, add, "plan_calendar", lambda: [PlanCalendar(coord, entry)])


def _event(e: PlanEvent) -> CalendarEvent:
    """Home Assistant goes by an event's local clock times, and refuses one that ends "before" it starts: 01:30 to 02:00 as the
    clocks go back ends at 01:00, and every event asked for with it was lost (#1236). Such a one ends just before they do."""
    start, end = dt_util.as_local(e.start), dt_util.as_local(e.end)
    if end.replace(tzinfo=None) < start.replace(tzinfo=None):
        last = e.start
        while dt_util.as_local(last + timedelta(minutes=1)).utcoffset() == start.utcoffset():
            last += timedelta(minutes=1)
        end = dt_util.as_local(last + timedelta(seconds=59))
    return CalendarEvent(start=start, end=end, summary=e.summary, description=e.description, uid=e.uid)


class PlanCalendar(HomePowerEntity, CalendarEntity):
    _attr_translation_key = "plan"

    def __init__(self, coord: HomePowerCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coord, entry)
        self._attr_unique_id = f"{entry.entry_id}_plan_calendar"

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.settings.plan_calendar

    @property
    def event(self) -> CalendarEvent | None:
        if not self.coordinator.settings.plan_calendar:
            return None
        e = current(self.coordinator.plan_calendar(), dt_util.now())
        return None if e is None else _event(e)

    async def async_get_events(self, hass: HomeAssistant, start_date: datetime, end_date: datetime) -> list[CalendarEvent]:
        if not self.coordinator.settings.plan_calendar:
            return []
        return [_event(e) for e in between(self.coordinator.plan_calendar(), start_date, end_date)]
