"""Pet Netizen BLE binary sensors (feeder problems)."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from petnetizen_feeder import FaultFlags, PowerSource

from .coordinator import NetizenBLEConfigEntry
from .entity import NetizenBLEEntity, platform_setup

PARALLEL_UPDATES = 0

BINARY_SENSORS: list[BinarySensorEntityDescription] = [
    BinarySensorEntityDescription(
        key="fault", translation_key="fault", device_class=BinarySensorDeviceClass.PROBLEM
    ),
    BinarySensorEntityDescription(
        key="low_battery",
        translation_key="low_battery",
        device_class=BinarySensorDeviceClass.BATTERY,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    BinarySensorEntityDescription(
        key="stuck_grain",
        translation_key="stuck_grain",
        device_class=BinarySensorDeviceClass.PROBLEM,
    ),
    BinarySensorEntityDescription(
        key="food_blocked",
        translation_key="food_blocked",
        device_class=BinarySensorDeviceClass.PROBLEM,
    ),
    BinarySensorEntityDescription(
        key="out_of_food",
        translation_key="out_of_food",
        device_class=BinarySensorDeviceClass.PROBLEM,
    ),
]


@platform_setup
async def async_setup_entry(
    hass: HomeAssistant,
    entry: NetizenBLEConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up binary sensors (the fault report is a feeder feature)."""
    coordinator = entry.runtime_data
    device = coordinator.device
    if not device.dispenses_food:
        return
    async_add_entities(
        NetizenBLEBinarySensor(coordinator, desc)
        for desc in BINARY_SENSORS
        if device.supports(desc.key)
    )


class NetizenBLEBinarySensor(NetizenBLEEntity, BinarySensorEntity):
    """One problem the feeder reports in its fault frame."""

    @property
    def is_on(self) -> bool | None:
        data = self.coordinator.data or {}
        code = data.get("fault_code")
        if code is None:
            return None
        flags = FaultFlags.from_code(code)
        power = PowerSource(data["power_source"]) if data.get("power_source") else None
        key = self.entity_description.key
        if key == "fault":
            # As in the app: the low-battery bit is not a problem on mains power.
            return flags.problem(power)
        if key == "low_battery":
            if power is None:
                return None
            return flags.low_battery and power is PowerSource.BATTERY
        return getattr(flags, key)
