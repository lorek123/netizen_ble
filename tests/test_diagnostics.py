"""Diagnostics."""

from __future__ import annotations

from unittest.mock import MagicMock

from custom_components.petnetizen_ble.diagnostics import async_get_config_entry_diagnostics
from homeassistant.core import HomeAssistant
from petnetizen_feeder import FaultFlags, FeedRecord
from pytest_homeassistant_custom_component.common import MockConfigEntry

from .conftest import ADDRESS


async def test_diagnostics_redact_the_code(
    hass: HomeAssistant, mock_ble_device: MagicMock, mock_device: MagicMock
) -> None:
    from datetime import datetime

    mock_device.feed_records = [
        FeedRecord(datetime(2026, 11, 9, 8, 0), True, 1, 1, FaultFlags.from_code(0))
    ]
    entry = MockConfigEntry(
        domain="petnetizen_ble",
        title="Feeder",
        unique_id=ADDRESS,
        data={"address": ADDRESS, "device_type": "standard", "verification_code": "12345678"},
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag["entry"]["data"]["verification_code"] == "**REDACTED**"
    assert diag["entry"]["data"]["address"] == "**REDACTED**"
    assert diag["device"]["model_features"]["model"] == "Du-W11B"
    assert diag["device"]["reachable"] is True
    assert diag["state"]["child_lock"] is True
    assert diag["feed_records"] == [
        {
            "timestamp": "2026-11-09 08:00:00",
            "portions": 1,
            "requested": 1,
            "feed_type": "Plan",
            "status": "Success",
            "fault_code": 0,
        }
    ]
