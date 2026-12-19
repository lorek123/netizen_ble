"""Netizen BLE switch entities (feeder settings)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import NetizenBLEConfigEntry
from .entity import NetizenBLEEntity, is_hhmm, platform_setup

PARALLEL_UPDATES = 1

SWITCHES: list[SwitchEntityDescription] = [
    SwitchEntityDescription(
        key="child_lock",
        translation_key="child_lock",
        entity_category=EntityCategory.CONFIG,
    ),
    SwitchEntityDescription(
        key="prompt_sound",
        translation_key="prompt_sound",
        entity_category=EntityCategory.CONFIG,
    ),
    SwitchEntityDescription(
        key="led",
        translation_key="led",
        entity_category=EntityCategory.CONFIG,
    ),
    SwitchEntityDescription(
        key="atmosphere_light",
        translation_key="atmosphere_light",
        entity_category=EntityCategory.CONFIG,
    ),
    SwitchEntityDescription(
        key="auto_lock",
        translation_key="auto_lock",
        entity_category=EntityCategory.CONFIG,
    ),
    SwitchEntityDescription(
        key="do_not_disturb",
        translation_key="do_not_disturb",
        entity_category=EntityCategory.CONFIG,
    ),
    SwitchEntityDescription(
        key="long_ring",
        translation_key="long_ring",
        entity_category=EntityCategory.CONFIG,
    ),
]


@platform_setup
async def async_setup_entry(
    hass: HomeAssistant,
    entry: NetizenBLEConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Netizen BLE switches."""
    coordinator = entry.runtime_data
    device = coordinator.device
    async_add_entities(
        NetizenBLESwitch(coordinator, desc) for desc in SWITCHES if device.supports(desc.key)
    )


class NetizenBLESwitch(NetizenBLEEntity, SwitchEntity):
    """A feeder on/off setting."""

    @property
    def is_on(self) -> bool | None:
        data = self.coordinator.data or {}
        key = self.entity_description.key
        if key == "do_not_disturb":
            return data.get("dnd_enabled")
        return data.get(key)

    async def _set_state(self, enabled: bool) -> None:
        key = self.entity_description.key
        if key == "do_not_disturb":
            write = self._device.set_do_not_disturb(
                enabled,
                start_time=self._reported("dnd_start", is_hhmm),
                end_time=self._reported("dnd_end", is_hhmm),
            )
        else:
            setter = {
                "child_lock": self._device.set_child_lock,
                "prompt_sound": self._device.set_prompt_sound,
                "led": self._device.set_led,
                "atmosphere_light": self._device.set_atmosphere_light,
                "auto_lock": self._device.set_auto_lock,
                "long_ring": self._device.set_long_ring,
            }[key]
            write = setter(enabled)
        await self._async_write(write)

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set_state(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set_state(False)
