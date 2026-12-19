"""Data coordinator for Pet Netizen BLE."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .const import (
    CONF_KEEP_CONNECTED,
    CONF_POLL_INTERVAL,
    DEFAULT_KEEP_CONNECTED,
    DEFAULT_POLL_INTERVAL,
    DOMAIN,
    TIME_SYNC_INTERVAL,
    UNAVAILABLE_AFTER_FAILURES,
)
from .device import FeederError, NetizenBLEDevice

_LOGGER = logging.getLogger(__name__)

type NetizenBLEConfigEntry = ConfigEntry[NetizenBLECoordinator]


class NetizenBLECoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Polls one feeder and merges what it pushes in between."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: NetizenBLEConfigEntry,
        device: NetizenBLEDevice,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(
                seconds=entry.options.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL)
            ),
        )
        self._device = device
        self.keep_connected: bool = entry.options.get(CONF_KEEP_CONNECTED, DEFAULT_KEEP_CONNECTED)
        self._failures = 0
        self._synced_offset: timedelta | None = None
        self._unsub: CALLBACK_TYPE | None = device.subscribe(self._on_device_state)
        # Portions the "Feed now" button dispenses (set by the Portions number).
        self.feed_portions = 1
        # (platform, unique ID) of the entities set up for this entry (for orphan cleanup).
        self.entity_unique_ids: set[tuple[str, str]] = set()
        self.platforms_set_up: set[str] = set()  # see entity.platform_setup

    @property
    def device(self) -> NetizenBLEDevice:
        return self._device

    @property
    def reachable(self) -> bool:
        """False once the feeder missed several polls in a row (short drops are ridden out)."""
        return self._device.is_connected or self._failures < UNAVAILABLE_AFTER_FAILURES

    @property
    def name_for_messages(self) -> str:
        return self.config_entry.title if self.config_entry else self._device.name

    @callback
    def _on_device_state(self, state: dict[str, Any]) -> None:
        self.async_set_updated_data(state)

    async def _async_update_data(self) -> dict[str, Any]:
        """Read the feeder; keep the last values (and availability) through short outages."""
        try:
            data = await self._device.refresh()
        except FeederError as err:
            if self._device.verification_rejected:
                raise ConfigEntryAuthFailed(
                    translation_domain=DOMAIN,
                    translation_key="verification_rejected",
                    translation_placeholders={"name": self.name_for_messages},
                ) from err
            self._failures += 1
            if self._failures == UNAVAILABLE_AFTER_FAILURES:
                _LOGGER.info("%s is unavailable: %s", self.name_for_messages, err)
            return self._device.snapshot()

        if self._failures >= UNAVAILABLE_AFTER_FAILURES:
            _LOGGER.info("%s is available again", self.name_for_messages)
        self._failures = 0
        await self._async_sync_clock_if_due()
        if not self.keep_connected:
            # Frees the Bluetooth slot (e.g. for the app); writes reconnect on demand.
            await self._device.disconnect_if_idle()
        return data

    async def _async_sync_clock_if_due(self) -> None:
        """Set the feeder clock daily and whenever the UTC offset changed (DST)."""
        now = dt_util.now()
        last = self._device.last_time_sync  # also set when the feeder asked for the time
        if last is not None and last.tzinfo is not None:
            if self._synced_offset is None:
                self._synced_offset = last.utcoffset()
            if now.utcoffset() == self._synced_offset and now - last < TIME_SYNC_INTERVAL:
                return
        offset = now.utcoffset()
        try:
            await self._device.sync_time()
        except FeederError as err:
            _LOGGER.debug("Setting the clock of %s failed: %s", self.name_for_messages, err)
            return
        self._synced_offset = offset

    async def async_unload(self) -> None:
        if self._unsub:
            self._unsub()
            self._unsub = None
        await self._device.disconnect()
