"""Coordinator: polling, availability, clock sync and connection options."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import MagicMock

import pytest
from custom_components.petnetizen_ble.const import DOMAIN
from custom_components.petnetizen_ble.coordinator import NetizenBLECoordinator
from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from petnetizen_feeder import FeederNotConnectedError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from .conftest import ADDRESS


@pytest.fixture
async def coordinator(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_ble_device: MagicMock,
    mock_device: MagicMock,
) -> NetizenBLECoordinator:
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    return config_entry.runtime_data


async def test_poll_reads_the_feeder(
    coordinator: NetizenBLECoordinator, mock_device: MagicMock
) -> None:
    mock_device.refresh.reset_mock()
    await coordinator.async_refresh()
    mock_device.refresh.assert_awaited_once()
    assert coordinator.data == mock_device.snapshot.return_value
    assert coordinator.update_interval == timedelta(seconds=60)
    mock_device.disconnect.assert_not_called()  # stays connected by default


async def test_outage_keeps_values_then_goes_unavailable_once(
    hass: HomeAssistant,
    coordinator: NetizenBLECoordinator,
    mock_device: MagicMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    entity_id = "switch.du_w11b_e6c00709a3d3_child_lock"
    mock_device.is_connected = False
    mock_device.refresh.side_effect = FeederNotConnectedError("out of range")

    await coordinator.async_refresh()
    await coordinator.async_refresh()
    assert coordinator.reachable  # short outages are ridden out
    assert hass.states.get(entity_id).state == "on"

    for _ in range(3):
        await coordinator.async_refresh()
    assert not coordinator.reachable
    assert hass.states.get(entity_id).state == "unavailable"
    assert caplog.text.count("is unavailable: out of range") == 1  # logged once

    mock_device.refresh.side_effect = lambda: mock_device.snapshot.return_value
    await coordinator.async_refresh()
    assert coordinator.reachable
    assert caplog.text.count("is available again") == 1


async def test_rejected_code_during_poll_starts_reauth(
    hass: HomeAssistant, coordinator: NetizenBLECoordinator, mock_device: MagicMock
) -> None:
    mock_device.refresh.side_effect = FeederNotConnectedError("rejected")
    mock_device.verification_rejected = True
    await coordinator.async_refresh()
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]


async def test_clock_is_set_daily_and_when_dst_changes(
    coordinator: NetizenBLECoordinator, mock_device: MagicMock
) -> None:
    mock_device.sync_time.reset_mock()
    mock_device.last_time_sync = dt_util.now()  # e.g. the feeder asked on connect
    await coordinator.async_refresh()
    mock_device.sync_time.assert_not_called()

    mock_device.last_time_sync = dt_util.now() - timedelta(hours=25)
    await coordinator.async_refresh()
    mock_device.sync_time.assert_awaited_once()

    # The UTC offset changed since the last sync (a DST switch): set it again.
    mock_device.sync_time.reset_mock()
    mock_device.last_time_sync = dt_util.now()
    coordinator._synced_offset = timedelta(hours=-12)
    await coordinator.async_refresh()
    mock_device.sync_time.assert_awaited_once()


async def test_clock_sync_failure_is_not_a_poll_failure(
    coordinator: NetizenBLECoordinator, mock_device: MagicMock
) -> None:
    mock_device.sync_time.side_effect = FeederNotConnectedError("gone")
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert coordinator.reachable


async def test_free_the_connection_between_polls(
    hass: HomeAssistant, mock_ble_device: MagicMock, mock_device: MagicMock
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Feeder",
        unique_id=ADDRESS,
        data={"address": ADDRESS, "device_type": "standard"},
        options={"keep_connected": False, "poll_interval": 600},
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data
    assert coordinator.update_interval == timedelta(seconds=600)
    mock_device.disconnect_if_idle.assert_awaited()  # after the first poll


async def test_push_updates_and_unload(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    coordinator: NetizenBLECoordinator,
    mock_device: MagicMock,
) -> None:
    (listener,) = mock_device.subscribe.call_args.args
    listener({"led": True})
    assert coordinator.data == {"led": True}

    unsubscribe = MagicMock()
    coordinator._unsub = unsubscribe
    await hass.config_entries.async_unload(config_entry.entry_id)
    unsubscribe.assert_called_once()
    await coordinator.async_unload()  # second unload is a no-op for the listener
