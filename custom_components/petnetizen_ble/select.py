"""Pet Netizen BLE selects (TC02 laser cat teaser modes)."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import NetizenBLEConfigEntry
from .entity import NetizenBLEEntity, platform_setup

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class ToySelectDescription(SelectEntityDescription):
    """A TC02 value with named options; ``codes`` maps option -> value on the wire."""

    codes: dict[str, int]


def _toy_select(key: str, codes: dict[str, int], config: bool = True) -> ToySelectDescription:
    return ToySelectDescription(
        key=key,
        translation_key=key,
        options=list(codes),
        codes=codes,
        entity_category=EntityCategory.CONFIG if config else None,
    )


# Values as the Pet Netizen app offers them for the Du-TC02.
TC02_SELECTS: list[ToySelectDescription] = [
    _toy_select("tc02_operation_mode", {"manual": 0, "auto": 1, "fun": 2}, config=False),
    _toy_select("tc02_rotation_mode", {"standard": 0, "mild": 1}),
    _toy_select("tc02_mood_light_mode", {"single_color": 0, "color_cycle": 1}),
    _toy_select(
        "tc02_led_color",
        {
            "white": 0,
            "red": 1,
            "green": 2,
            "blue": 3,
            "yellow": 4,
            "purple": 5,
            "cyan": 6,
            "custom": 7,
        },
    ),
    _toy_select(
        "tc02_sound_effect",
        {
            "all": 1,
            "mouse": 2,
            "cat_1": 3,
            "cat_2": 4,
            "plastic_bag": 5,
            "kitten": 6,
            "bird": 7,
        },
    ),
    _toy_select("tc02_playback_frequency", {"fast": 1, "moderate": 2, "slow": 3}),
]


@platform_setup
async def async_setup_entry(
    hass: HomeAssistant,
    entry: NetizenBLEConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up selects."""
    coordinator = entry.runtime_data
    if coordinator.device.device_type == "tc02":
        async_add_entities(NetizenBLEToySelect(coordinator, desc) for desc in TC02_SELECTS)


class NetizenBLEToySelect(NetizenBLEEntity, SelectEntity):
    """A TC02 mode."""

    entity_description: ToySelectDescription

    @property
    def current_option(self) -> str | None:
        value = (self.coordinator.data or {}).get(self.entity_description.key)
        for option, code in self.entity_description.codes.items():
            if code == value:
                return option
        return None

    async def async_select_option(self, option: str) -> None:
        code = self.entity_description.codes[option]
        await self._async_write(self._device.set_toy_value(self.entity_description.key, code))
