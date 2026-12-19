"""Pet Netizen BLE event entity: one event per feed the feeder reports."""

from __future__ import annotations

from datetime import datetime, timedelta

import homeassistant.util.dt as dt_util
from homeassistant.components.event import EventEntity, EventEntityDescription
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import NetizenBLEConfigEntry
from .device import FeedRecord
from .entity import NetizenBLEEntity, platform_setup
from .sensor import feeder_time

PARALLEL_UPDATES = 0

EVENT_FED = "fed"
EVENT_FAILED = "feeding_failed"
ATTR_FEED_TIME = "feed_time"

# On a first setup, feeds the feeder reports from before this are history, not news.
_FIRST_SETUP_LOOKBACK = timedelta(minutes=10)

FEEDING_EVENT = EventEntityDescription(
    key="feeding",
    translation_key="feeding",
    event_types=[EVENT_FED, EVENT_FAILED],
)


@platform_setup
async def async_setup_entry(
    hass: HomeAssistant,
    entry: NetizenBLEConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the feeding event (feeders only)."""
    coordinator = entry.runtime_data
    if coordinator.device.dispenses_food:
        async_add_entities([NetizenBLEFeedingEvent(coordinator, FEEDING_EVENT)])


class NetizenBLEFeedingEvent(NetizenBLEEntity, EventEntity):
    """Fires ``fed`` or ``feeding_failed`` for scheduled and manual feeds.

    The feeder re-sends its recent history on every connection; the time of the
    newest feed already fired is restored across restarts, so each feed fires once.
    """

    _newest: datetime | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and (restored := last.attributes.get(ATTR_FEED_TIME)):
            self._newest = dt_util.parse_datetime(str(restored))
        if self._newest is None:
            self._newest = dt_util.now() - _FIRST_SETUP_LOOKBACK
        # Records that arrived while connecting, before this entity existed.
        self._on_records(list(reversed(self._device.feed_records)))
        self.async_on_remove(self._device.subscribe_feed_records(self._on_records))

    @callback
    def _on_records(self, records: list[FeedRecord]) -> None:
        for record in sorted(records, key=lambda r: r.time):
            when = feeder_time(record.time)
            if self._newest is not None and when <= self._newest:
                continue
            self._newest = when
            self._trigger_event(
                EVENT_FED if record.success else EVENT_FAILED,
                {
                    ATTR_FEED_TIME: when.isoformat(),
                    "trigger": "scheduled" if record.scheduled else "manual",
                    "portions": record.dispensed,
                    "requested": record.requested,
                    "out_of_food": record.fault.out_of_food,
                    "food_stuck": record.fault.stuck_grain,
                    "outlet_blocked": record.fault.food_blocked,
                },
            )
            self.async_write_ha_state()  # one state per event, so none is lost
