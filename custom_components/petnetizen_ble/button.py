"""Pet Netizen BLE buttons (feed now, set clock)."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import NetizenBLEConfigEntry
from .device import FeederError
from .entity import NetizenBLEEntity, async_feed, platform_setup

PARALLEL_UPDATES = 1

FEED_NOW = ButtonEntityDescription(key="feed_now", translation_key="feed_now")
SYNC_TIME = ButtonEntityDescription(
    key="sync_time", translation_key="sync_time", entity_category=EntityCategory.CONFIG
)


@platform_setup
async def async_setup_entry(
    hass: HomeAssistant,
    entry: NetizenBLEConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up buttons."""
    coordinator = entry.runtime_data
    descriptions = [FEED_NOW, SYNC_TIME] if coordinator.device.dispenses_food else [SYNC_TIME]
    async_add_entities(NetizenBLEButton(coordinator, desc) for desc in descriptions)


class NetizenBLEButton(NetizenBLEEntity, ButtonEntity):
    """Feed now (with the Portions number's value) or set the feeder clock."""

    async def async_press(self) -> None:
        if self.entity_description.key == "feed_now":
            await async_feed(self.coordinator, self.coordinator.feed_portions)
            return
        try:
            await self._device.sync_time()
        except FeederError as err:
            raise self._error("write_failed", reason=str(err)) from err
