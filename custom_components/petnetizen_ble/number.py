"""Pet Netizen BLE numbers (portions for Feed now, TC02 settings)."""

from __future__ import annotations

from homeassistant.components.number import (
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
    RestoreNumber,
)
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from petnetizen_feeder import MAX_PORTIONS

from .coordinator import NetizenBLEConfigEntry, NetizenBLECoordinator
from .entity import NetizenBLEEntity, platform_setup

PARALLEL_UPDATES = 1

PORTIONS_DESC = NumberEntityDescription(
    key="portions",
    translation_key="portions",
    native_min_value=1,
    native_max_value=MAX_PORTIONS,
    native_step=1,
    mode=NumberMode.BOX,
)

# Ranges as in the Pet Netizen app (Du-TC02 volume 0-30).
TC02_NUMBERS: list[NumberEntityDescription] = [
    NumberEntityDescription(
        key="tc02_volume",
        translation_key="tc02_volume",
        native_min_value=0,
        native_max_value=30,
        native_step=1,
        entity_category=EntityCategory.CONFIG,
    ),
    NumberEntityDescription(
        key="tc02_auto_countdown_total",
        translation_key="tc02_auto_mode_countdown",
        native_min_value=0,
        native_max_value=60,
        native_step=1,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        entity_category=EntityCategory.CONFIG,
    ),
    *(
        NumberEntityDescription(
            key=f"tc02_color_{channel}",
            translation_key=f"tc02_color_{channel}",
            native_min_value=0,
            native_max_value=255,
            native_step=1,
            mode=NumberMode.BOX,
            entity_category=EntityCategory.CONFIG,
            entity_registry_enabled_default=False,
        )
        for channel in ("r", "g", "b")
    ),
]

_COLOR_KEYS = ("tc02_color_r", "tc02_color_g", "tc02_color_b")


@platform_setup
async def async_setup_entry(
    hass: HomeAssistant,
    entry: NetizenBLEConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up numbers."""
    coordinator = entry.runtime_data
    device = coordinator.device
    entities: list[NumberEntity] = []
    if device.dispenses_food:
        entities.append(NetizenBLEPortions(coordinator, PORTIONS_DESC))
    if device.device_type == "tc02":
        entities += [NetizenBLEToyNumber(coordinator, desc) for desc in TC02_NUMBERS]
    async_add_entities(entities)


class NetizenBLEPortions(NetizenBLEEntity, RestoreNumber):
    """Portions the Feed now button dispenses; kept across restarts."""

    def __init__(
        self, coordinator: NetizenBLECoordinator, description: NumberEntityDescription
    ) -> None:
        super().__init__(coordinator, description)
        self._attr_native_value = float(coordinator.feed_portions)

    @property
    def available(self) -> bool:
        return True  # a local setting, not read from the feeder

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (last := await self.async_get_last_number_data()) and last.native_value is not None:
            await self.async_set_native_value(last.native_value)

    async def async_set_native_value(self, value: float) -> None:
        portions = int(min(MAX_PORTIONS, max(1, round(value))))
        self.coordinator.feed_portions = portions
        self._attr_native_value = float(portions)
        self.async_write_ha_state()


class NetizenBLEToyNumber(NetizenBLEEntity, NumberEntity):
    """A TC02 value the toy reports and accepts."""

    @property
    def native_value(self) -> float | None:
        value = (self.coordinator.data or {}).get(self.entity_description.key)
        return float(value) if value is not None else None

    async def async_set_native_value(self, value: float) -> None:
        key = self.entity_description.key
        int_value = int(round(value))
        if key in _COLOR_KEYS:
            # The colour is written as one RGB frame: keep the other channels as reported.
            red, green, blue = (
                int_value if channel == key else int(self._reported(channel))
                for channel in _COLOR_KEYS
            )
            await self._async_write(self._device.set_toy_color(red, green, blue))
        else:
            await self._async_write(self._device.set_toy_value(key, int_value))
