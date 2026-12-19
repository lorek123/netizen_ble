"""Pet Netizen BLE calendar: the feeding schedule as events."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import homeassistant.util.dt as dt_util
from homeassistant.components.calendar import (
    CalendarEntity,
    CalendarEntityDescription,
    CalendarEvent,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import NetizenBLEConfigEntry
from .device import WEEKDAY_ORDER
from .entity import NetizenBLEEntity, platform_setup
from .sensor import next_feeding

PARALLEL_UPDATES = 0

FEEDING_CALENDAR = CalendarEntityDescription(
    key="feeding_schedule", translation_key="feeding_schedule"
)
_EVENT_LENGTH = timedelta(minutes=1)


def _event(start: datetime, slot: dict[str, Any]) -> CalendarEvent:
    portions = slot["portions"]
    return CalendarEvent(
        start=start,
        end=start + _EVENT_LENGTH,
        summary=f"Feeding: {portions} portion{'s' if portions != 1 else ''}",
        uid=f"{slot['time']}-{start.date().isoformat()}",
    )


def feedings_between(
    slots: list[dict[str, Any]], start: datetime, end: datetime
) -> list[CalendarEvent]:
    """Every enabled scheduled feeding that starts in [start, end), in order."""
    events: list[CalendarEvent] = []
    local_start = dt_util.as_local(start)
    day = local_start.replace(hour=0, minute=0, second=0, microsecond=0)
    while day < end:
        weekday = WEEKDAY_ORDER[day.weekday()]
        for slot in slots:
            if not slot.get("enabled") or weekday not in slot["weekdays"]:
                continue
            hour, minute = (int(part) for part in slot["time"].split(":"))
            when = day.replace(hour=hour, minute=minute)
            if start <= when < end:
                events.append(_event(when, slot))
        day += timedelta(days=1)  # wall-clock arithmetic: midnight stays midnight across DST
    return sorted(events, key=lambda event: event.start)


@platform_setup
async def async_setup_entry(
    hass: HomeAssistant,
    entry: NetizenBLEConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the feeding schedule calendar (feeders only)."""
    coordinator = entry.runtime_data
    if coordinator.device.dispenses_food:
        async_add_entities([NetizenBLEScheduleCalendar(coordinator, FEEDING_CALENDAR)])


class NetizenBLEScheduleCalendar(NetizenBLEEntity, CalendarEntity):
    """Scheduled feedings, read from the feeder (edit them with the actions)."""

    @property
    def _slots(self) -> list[dict[str, Any]]:
        return (self.coordinator.data or {}).get("feed_plan_slots") or []

    @property
    def event(self) -> CalendarEvent | None:
        when, slot = next_feeding(self._slots)
        return _event(when, slot) if when and slot else None

    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        return feedings_between(self._slots, start_date, end_date)
