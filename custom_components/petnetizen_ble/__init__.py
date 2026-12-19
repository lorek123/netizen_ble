"""Pet Netizen BLE integration (feeders and toys via the petnetizen_feeder library)."""

from __future__ import annotations

import logging

from homeassistant.components import bluetooth
from homeassistant.const import CONF_ADDRESS, EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import Event, HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryError, ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.typing import ConfigType

from .connection import create_device
from .const import (
    CONF_DEVICE_TYPE,
    CONF_VERIFICATION_CODE,
    DEFAULT_VERIFICATION_CODE,
    DOMAIN,
    UNSUPPORTED_DEVICE_TYPES,
)
from .coordinator import NetizenBLEConfigEntry, NetizenBLECoordinator
from .device import FeederUnsupportedError
from .services import async_setup_services

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CALENDAR,
    Platform.EVENT,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.TIME,
]

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register actions once for the integration."""
    async_setup_services(hass)
    return True


def normalize_address(address: str) -> str:
    """AA:BB:CC:DD:EE:FF from any common spelling of a MAC address."""
    address = address.upper().replace("-", ":")
    if len(address) == 12 and ":" not in address:
        address = ":".join(address[i : i + 2] for i in range(0, 12, 2))
    return address


def _remove_orphaned_entities(hass: HomeAssistant, entry: NetizenBLEConfigEntry) -> None:
    """Drop registry entries that no entity of this setup claims.

    Covers features this model lacks and entities removed in earlier versions.
    Call after platform setup, when every entity has registered its unique ID.
    Only platforms that set up without error are touched: Home Assistant can
    load the entry with a failed platform, which would then claim nothing.
    """
    claimed = entry.runtime_data.entity_unique_ids
    set_up = entry.runtime_data.platforms_set_up
    ent_reg = er.async_get(hass)
    for ent in er.async_entries_for_config_entry(ent_reg, entry.entry_id):
        if ent.domain in set_up and (ent.domain, ent.unique_id) not in claimed:
            _LOGGER.debug("Removing orphaned entity %s", ent.entity_id)
            ent_reg.async_remove(ent.entity_id)


def _unsupported(hass: HomeAssistant, entry: NetizenBLEConfigEntry) -> ConfigEntryError:
    """Raise a repair issue for a model this integration cannot drive."""
    ir.async_create_issue(
        hass,
        DOMAIN,
        f"unsupported_model_{entry.entry_id}",
        is_fixable=False,
        severity=ir.IssueSeverity.ERROR,
        translation_key="unsupported_model",
        translation_placeholders={"name": entry.title},
    )
    return ConfigEntryError(
        translation_domain=DOMAIN,
        translation_key="unsupported_model",
        translation_placeholders={"name": entry.title},
    )


async def async_setup_entry(hass: HomeAssistant, entry: NetizenBLEConfigEntry) -> bool:
    """Set up a feeder or toy from a config entry."""
    address = normalize_address(entry.data[CONF_ADDRESS])
    device_type = entry.data.get(CONF_DEVICE_TYPE)
    if device_type in UNSUPPORTED_DEVICE_TYPES:
        raise _unsupported(hass, entry)

    ble_device = bluetooth.async_ble_device_from_address(hass, address, True)
    if ble_device is None:
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="not_found",
            translation_placeholders={"name": entry.title, "address": address},
        )

    device = create_device(
        hass,
        address,
        name=entry.title,
        verification_code=entry.data.get(CONF_VERIFICATION_CODE) or DEFAULT_VERIFICATION_CODE,
        device_type=device_type,
        ble_name=ble_device.name or entry.title,
    )

    # The library retries failed connection attempts itself; HA retries setup on top.
    try:
        connected = await device.connect()
    except FeederUnsupportedError as err:
        raise _unsupported(hass, entry) from err
    if not connected:
        # Release a half-open link so a proxy does not leak the slot.
        await device.disconnect()
        if device.verification_rejected:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN,
                translation_key="verification_rejected",
                translation_placeholders={"name": entry.title},
            )
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="cannot_connect",
            translation_placeholders={"name": entry.title, "reason": device.last_error or "?"},
        )

    coordinator = NetizenBLECoordinator(hass, entry, device)
    entry.runtime_data = coordinator
    try:
        await coordinator.async_config_entry_first_refresh()
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except BaseException:
        # Setup is retried; do not hold the feeder's only connection meanwhile.
        await coordinator.async_unload()
        raise

    async def _async_stop(_: Event) -> None:
        await device.disconnect()

    entry.async_on_unload(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _async_stop))
    _remove_orphaned_entities(hass, entry)
    # A model refused earlier may have been supported since (or re-added).
    ir.async_delete_issue(hass, DOMAIN, f"unsupported_model_{entry.entry_id}")
    return True


async def async_unload_entry(hass: HomeAssistant, entry: NetizenBLEConfigEntry) -> bool:
    """Unload a config entry."""
    if unload_ok := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.async_unload()
    return unload_ok


async def async_remove_entry(hass: HomeAssistant, entry: NetizenBLEConfigEntry) -> None:
    """Clean up repair issues of a removed entry."""
    ir.async_delete_issue(hass, DOMAIN, f"unsupported_model_{entry.entry_id}")
