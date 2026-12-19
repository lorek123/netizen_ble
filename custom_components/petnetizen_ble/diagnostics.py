"""Diagnostics for Pet Netizen BLE."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant

from .const import CONF_VERIFICATION_CODE
from .coordinator import NetizenBLEConfigEntry

TO_REDACT = {CONF_ADDRESS, CONF_VERIFICATION_CODE}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: NetizenBLEConfigEntry
) -> dict[str, Any]:
    """What the integration knows about the feeder (address and code redacted)."""
    coordinator = entry.runtime_data
    device = coordinator.device
    features = device.features
    return {
        "entry": {
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": dict(entry.options),
        },
        "device": {
            "device_type": device.device_type,
            "model_features": asdict(features) if features else None,
            "connected": device.is_connected,
            "reachable": coordinator.reachable,
            "last_error": device.last_error,
            "last_time_sync": device.last_time_sync.isoformat() if device.last_time_sync else None,
        },
        "state": coordinator.data,
        "feed_records": [record.as_dict() for record in device.feed_records[:30]],
    }
