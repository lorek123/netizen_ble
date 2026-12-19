"""Netizen BLE time entities (Do Not Disturb start/end)."""

from __future__ import annotations

from datetime import time

from homeassistant.components.time import TimeEntity, TimeEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import NetizenBLEConfigEntry, NetizenBLECoordinator
from .entity import NetizenBLEEntity, is_hhmm

TIME_ENTITIES: list[TimeEntityDescription] = [
    TimeEntityDescription(
        key="dnd_start",
        translation_key="dnd_start",
        entity_category=EntityCategory.CONFIG,
        icon="mdi:bell-sleep-outline",
    ),
    TimeEntityDescription(
        key="dnd_end",
        translation_key="dnd_end",
        entity_category=EntityCategory.CONFIG,
        icon="mdi:bell-outline",
    ),
]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NetizenBLEConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Netizen BLE time entities."""
    coordinator = entry.runtime_data
    device = coordinator.device
    async_add_entities(
        [NetizenBLETime(coordinator, desc) for desc in TIME_ENTITIES if device.supports(desc.key)]
    )


class NetizenBLETime(NetizenBLEEntity, TimeEntity):
    """Netizen BLE time entity for DND start/end time."""

    def __init__(
        self,
        coordinator: NetizenBLECoordinator,
        description: TimeEntityDescription,
    ) -> None:
        super().__init__(coordinator, description)

    @property
    def native_value(self) -> time | None:
        data = self.coordinator.data or {}
        time_str = data.get(self.entity_description.key)
        if not time_str:
            return None
        try:
            hour, minute = (int(x) for x in time_str.split(":"))
            return time(hour, minute)
        except (ValueError, AttributeError):
            return None

    async def async_set_value(self, value: time) -> None:
        new_time = f"{value.hour:02d}:{value.minute:02d}"
        is_start = self.entity_description.key == "dnd_start"
        # Start, end and on/off go to the feeder in one frame: keep the others as reported.
        await self._async_write(
            self._device.set_do_not_disturb(
                enabled=self._reported("dnd_enabled", lambda v: isinstance(v, bool)),
                start_time=new_time if is_start else self._reported("dnd_start", is_hhmm),
                end_time=self._reported("dnd_end", is_hhmm) if is_start else new_time,
            )
        )
