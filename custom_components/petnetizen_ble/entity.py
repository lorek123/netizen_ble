"""Base entity for Pet Netizen BLE."""

from __future__ import annotations

import functools
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import NetizenBLECoordinator
from .device import FeederError, FeedOutcome, FeedResult

_SetupEntry = Callable[[HomeAssistant, Any, Any], Awaitable[None]]


def is_hhmm(value: Any) -> bool:
    """True for an "HH:MM" string as the feeder reports times."""
    try:
        datetime.strptime(value, "%H:%M")
    except (TypeError, ValueError):
        return False
    return True


def _platform_domain(cls: type) -> str:
    """'switch' for an entity class defined in this integration's switch.py.

    Every entity class lives in the platform module named after its domain.
    Home Assistant's own base-class modules are not used: their layout changes
    between releases (2026.12 broke an earlier version of this check).
    """
    return cls.__module__.rsplit(".", 1)[-1]


def platform_setup(func: _SetupEntry) -> _SetupEntry:
    """Mark the platform as set up once its async_setup_entry finished without error.

    The orphan cleanup only touches platforms marked here, so a platform that
    fails to set up keeps its registry entries (names, areas, disabled flags).
    """
    domain = func.__module__.rsplit(".", 1)[-1]

    @functools.wraps(func)
    async def wrapper(hass: HomeAssistant, entry: Any, async_add_entities: Any) -> None:
        await func(hass, entry, async_add_entities)
        entry.runtime_data.platforms_set_up.add(domain)

    return wrapper


def device_info(coordinator: NetizenBLECoordinator) -> DeviceInfo:
    """The device registry entry for the feeder behind ``coordinator``."""
    device = coordinator.device
    model = device.model
    return DeviceInfo(
        identifiers={(DOMAIN, device.address)},
        connections={(CONNECTION_BLUETOOTH, device.address)},
        name=coordinator.config_entry.title or device.name,
        manufacturer="Pet Netizen",
        model=model.split("-", 1)[-1].upper() if model else None,
        model_id=model,
        sw_version=device.get_state("device_version"),
    )


class NetizenBLEEntity(CoordinatorEntity[NetizenBLECoordinator]):
    """Entity bound to one feeder, keyed by address and description key."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: NetizenBLECoordinator, description: EntityDescription) -> None:
        super().__init__(coordinator)
        self._device = coordinator.device
        self.entity_description = description
        self._attr_unique_id = f"{self._device.address}_{description.key}"
        self._attr_device_info = device_info(coordinator)
        coordinator.entity_unique_ids.add((_platform_domain(type(self)), self._attr_unique_id))

    @property
    def available(self) -> bool:
        """Stay available through short outages; see coordinator.reachable."""
        return self.coordinator.reachable

    @property
    def _feeder_name(self) -> str:
        return self.coordinator.name_for_messages

    def _error(self, key: str, **placeholders: str) -> HomeAssistantError:
        return HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key=key,
            translation_placeholders={"name": self._feeder_name, **placeholders},
        )

    def _reported(self, key: str, valid: Callable[[Any], bool] = lambda v: v is not None) -> Any:
        """A value the feeder reported, needed to write a setting it shares a frame with.

        Raises instead of guessing, so a missing read never overwrites the feeder's
        real setting with a default.
        """
        value = (self.coordinator.data or {}).get(key)
        if not valid(value):
            raise self._error("state_unknown")
        return value

    async def _async_write(self, write: Awaitable[bool]) -> None:
        """Await a write; raise when it failed or the feeder refused it, then refresh."""
        try:
            accepted = await write
        except FeederError as err:
            raise self._error("write_failed", reason=str(err)) from err
        if not accepted:
            raise self._error("write_refused")
        self.coordinator.async_update_listeners()


def _feed_error(coordinator: NetizenBLECoordinator, key: str, **placeholders: str):
    return HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders={"name": coordinator.name_for_messages, **placeholders},
    )


async def async_feed(coordinator: NetizenBLECoordinator, portions: int) -> FeedResult:
    """Dispense now; raise a readable error unless the feeder accepted and did not fail."""
    try:
        result = await coordinator.device.feed(portions)
    except FeederError as err:
        raise _feed_error(coordinator, "write_failed", reason=str(err)) from err
    if result.outcome is FeedOutcome.REJECTED:
        raise _feed_error(coordinator, "feed_rejected")
    if result.outcome is FeedOutcome.NO_RESPONSE:
        raise _feed_error(coordinator, "feed_no_response")
    if result.outcome is FeedOutcome.FAILED:
        record = result.record
        fault = record.fault if record else None
        key = "feed_failed"
        if fault is not None:
            if fault.out_of_food:
                key = "feed_failed_out_of_food"
            elif fault.stuck_grain or fault.food_blocked:
                key = "feed_failed_jammed"
        raise _feed_error(
            coordinator,
            key,
            dispensed=str(record.dispensed if record else 0),
            requested=str(portions),
        )
    return result
