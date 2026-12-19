"""Base entity for Pet Netizen BLE."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import NetizenBLECoordinator


def is_hhmm(value: Any) -> bool:
    """True for an "HH:MM" string as the feeder reports times."""
    try:
        datetime.strptime(value, "%H:%M")
    except (TypeError, ValueError):
        return False
    return True


class NetizenBLEEntity(CoordinatorEntity[NetizenBLECoordinator]):
    """Entity bound to one feeder, keyed by address and description key."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: NetizenBLECoordinator, description: EntityDescription) -> None:
        super().__init__(coordinator)
        self._device = coordinator.device
        self.entity_description = description
        self._attr_unique_id = f"{self._device.address}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._device.address)},
            name=coordinator.config_entry.title or self._device.name,
            manufacturer="Pet Netizen",
            model=self._device.get_state("device_name") or "Feeder",
            sw_version=self._device.get_state("device_version"),
        )

    @property
    def available(self) -> bool:
        """Stay available through short outages; see coordinator.reachable."""
        return self.coordinator.reachable

    @property
    def _feeder_name(self) -> str:
        return self.coordinator.config_entry.title or self._device.name

    def _reported(self, key: str, valid: Callable[[Any], bool] = lambda v: v is not None) -> Any:
        """A value the feeder reported, needed to write a setting it shares a frame with.

        Raises instead of guessing, so a missing read never overwrites the feeder's
        real setting with a default.
        """
        value = (self.coordinator.data or {}).get(key)
        if not valid(value):
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="state_unknown",
                translation_placeholders={"name": self._feeder_name},
            )
        return value

    async def _async_write(self, result: Awaitable[bool]) -> None:
        """Await a write to the feeder; raise when it was not accepted, then refresh."""
        if not await result:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="write_failed",
                translation_placeholders={"name": self._feeder_name},
            )
        self.coordinator.hass.async_create_task(self.coordinator.async_request_refresh())
