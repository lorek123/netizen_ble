"""Actions (services) for Pet Netizen BLE: feeding now and editing the schedule.

The feeder has no per-slot commands: SET_FEEDER_PLAN always replaces the whole
plan. Single-slot actions therefore read the current plan from the
coordinator, change one slot and write all of them back.
"""

from __future__ import annotations

import logging
from datetime import time
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import issue_registry as ir
from petnetizen_feeder import MAX_PORTIONS, MAX_SCHEDULE_SLOTS

from .const import DOMAIN
from .coordinator import NetizenBLEConfigEntry
from .device import WEEKDAY_ORDER as WEEKDAYS
from .device import FeederError
from .entity import async_feed

_LOGGER = logging.getLogger(__name__)

SERVICE_FEED = "feed"
SERVICE_SET_FEEDING = "set_feeding"
SERVICE_REMOVE_FEEDING = "remove_feeding"
SERVICE_SET_FEEDING_SCHEDULE = "set_feeding_schedule"
SERVICE_GET_FEEDING_SCHEDULE = "get_feeding_schedule"
SERVICE_SET_FEED_PLAN = "set_feed_plan"  # deprecated alias of set_feeding_schedule

ATTR_TIME = "time"
ATTR_WEEKDAYS = "weekdays"
ATTR_PORTIONS = "portions"
ATTR_ENABLED = "enabled"
ATTR_SCHEDULE = "schedule"

_WEEKDAYS_SCHEMA = vol.All(
    cv.ensure_list, [vol.All(cv.string, vol.Lower, vol.In(WEEKDAYS))], vol.Length(min=1)
)
_PORTIONS_SCHEMA = vol.All(vol.Coerce(int), vol.Range(min=1, max=MAX_PORTIONS))

# Defaults for a new feeding; an existing one keeps its values for omitted fields.
SLOT_DEFAULTS = {ATTR_WEEKDAYS: list(WEEKDAYS), ATTR_PORTIONS: 1, ATTR_ENABLED: True}

SLOT_FIELDS = {
    vol.Required(ATTR_TIME): cv.time,
    vol.Optional(ATTR_WEEKDAYS): _WEEKDAYS_SCHEMA,
    vol.Optional(ATTR_PORTIONS): _PORTIONS_SCHEMA,
    vol.Optional(ATTR_ENABLED): cv.boolean,
}

DEVICE_SCHEMA = vol.Schema({vol.Required(CONF_DEVICE_ID): cv.string})
FEED_SCHEMA = DEVICE_SCHEMA.extend({vol.Optional(ATTR_PORTIONS, default=1): _PORTIONS_SCHEMA})
SET_FEEDING_SCHEMA = DEVICE_SCHEMA.extend(SLOT_FIELDS)
REMOVE_FEEDING_SCHEMA = DEVICE_SCHEMA.extend({vol.Required(ATTR_TIME): cv.time})
SET_FEEDING_SCHEDULE_SCHEMA = DEVICE_SCHEMA.extend(
    {vol.Required(ATTR_SCHEDULE): vol.All(cv.ensure_list, [vol.Schema(SLOT_FIELDS)])}
)


def _hhmm(value: time) -> str:
    return f"{value.hour:02d}:{value.minute:02d}"


def _slot(data: dict[str, Any], base: dict[str, Any] | None = None) -> dict[str, Any]:
    """Validated action data -> slot as the feeder reports it; omitted fields from ``base``."""
    merged = {**SLOT_DEFAULTS, **(base or {}), **data}
    return {
        ATTR_WEEKDAYS: [day for day in WEEKDAYS if day in merged[ATTR_WEEKDAYS]],
        ATTR_TIME: _hhmm(data[ATTR_TIME]),
        ATTR_PORTIONS: merged[ATTR_PORTIONS],
        ATTR_ENABLED: merged[ATTR_ENABLED],
    }


def _entry_for_device(hass: HomeAssistant, device_id: str) -> NetizenBLEConfigEntry:
    """Return the loaded config entry of a feeder (not a toy) by device ID."""
    device_entry = dr.async_get(hass).async_get(device_id)
    if device_entry is None:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="device_not_found",
            translation_placeholders={"device_id": device_id},
        )
    # Devices belong to one entry since HA 2026.10 (config_entries is deprecated there).
    single = getattr(device_entry, "config_entry_id", None)
    for entry_id in [single] if single else device_entry.config_entries:
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is None or entry.domain != DOMAIN:
            continue
        if entry.state is not ConfigEntryState.LOADED:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="entry_not_loaded",
                translation_placeholders={"name": entry.title},
            )
        if not entry.runtime_data.device.dispenses_food:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="not_a_feeder",
                translation_placeholders={"name": entry.title},
            )
        return entry
    raise ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key="device_not_found",
        translation_placeholders={"device_id": device_id},
    )


async def _current_schedule(entry: NetizenBLEConfigEntry) -> list[dict[str, Any]]:
    """The feeder's current plan; refreshed first if it has not been read yet."""
    coordinator = entry.runtime_data
    if "feed_plan_slots" not in (coordinator.data or {}):
        await coordinator.async_refresh()
    slots = (coordinator.data or {}).get("feed_plan_slots")
    if slots is None:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="schedule_unknown",
            translation_placeholders={"name": entry.title},
        )
    return [dict(slot) for slot in slots]


def _check_schedule(slots: list[dict[str, Any]]) -> None:
    if len(slots) > MAX_SCHEDULE_SLOTS:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="too_many_feedings",
            translation_placeholders={"max": str(MAX_SCHEDULE_SLOTS)},
        )
    times = [slot[ATTR_TIME] for slot in slots]
    if duplicates := sorted({t for t in times if times.count(t) > 1}):
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="duplicate_feeding_time",
            translation_placeholders={"time": ", ".join(duplicates)},
        )


async def _write_schedule(entry: NetizenBLEConfigEntry, slots: list[dict[str, Any]]) -> None:
    _check_schedule(slots)
    device = entry.runtime_data.device
    try:
        accepted = await device.set_feed_plan(sorted(slots, key=lambda s: s[ATTR_TIME]))
    except ValueError as err:
        raise ServiceValidationError(str(err)) from err
    except FeederError as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="set_feed_plan_failed",
            translation_placeholders={"name": entry.title, "reason": str(err)},
        ) from err
    if not accepted:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="set_feed_plan_refused",
            translation_placeholders={"name": entry.title},
        )


async def _async_feed(call: ServiceCall) -> ServiceResponse:
    """Dispense now; respond with what the feeder reported."""
    entry = _entry_for_device(call.hass, call.data[CONF_DEVICE_ID])
    result = await async_feed(entry.runtime_data, call.data[ATTR_PORTIONS])
    response: dict[str, Any] = {"outcome": result.outcome.value, "requested": result.portions}
    if result.record is not None:
        response["dispensed"] = result.record.dispensed
    return response if call.return_response else None


async def _async_set_feeding(call: ServiceCall) -> None:
    """Add a feeding, or update the one at the same time (keeping omitted fields)."""
    entry = _entry_for_device(call.hass, call.data[CONF_DEVICE_ID])
    when = _hhmm(call.data[ATTR_TIME])
    slots = await _current_schedule(entry)
    existing = next((s for s in slots if s[ATTR_TIME] == when), None)
    new = _slot(call.data, existing)
    await _write_schedule(entry, [*(s for s in slots if s[ATTR_TIME] != when), new])


async def _async_remove_feeding(call: ServiceCall) -> None:
    """Remove the feeding at the given time."""
    entry = _entry_for_device(call.hass, call.data[CONF_DEVICE_ID])
    when = _hhmm(call.data[ATTR_TIME])
    slots = await _current_schedule(entry)
    remaining = [s for s in slots if s[ATTR_TIME] != when]
    if len(remaining) == len(slots):
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="feeding_not_found",
            translation_placeholders={"time": when, "name": entry.title},
        )
    await _write_schedule(entry, remaining)


async def _async_set_feeding_schedule(call: ServiceCall) -> None:
    """Replace the whole schedule."""
    if call.service == SERVICE_SET_FEED_PLAN:
        ir.async_create_issue(
            call.hass,
            DOMAIN,
            "deprecated_set_feed_plan",
            breaks_in_ha_version=None,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="deprecated_set_feed_plan",
        )
    entry = _entry_for_device(call.hass, call.data[CONF_DEVICE_ID])
    await _write_schedule(entry, [_slot(slot) for slot in call.data[ATTR_SCHEDULE]])


async def _async_get_feeding_schedule(call: ServiceCall) -> ServiceResponse:
    """Respond with the schedule as the feeder reported it."""
    entry = _entry_for_device(call.hass, call.data[CONF_DEVICE_ID])
    return {ATTR_SCHEDULE: await _current_schedule(entry)}


def async_setup_services(hass: HomeAssistant) -> None:
    """Register the integration's actions (once, not per config entry)."""
    hass.services.async_register(
        DOMAIN,
        SERVICE_FEED,
        _async_feed,
        schema=FEED_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_SET_FEEDING, _async_set_feeding, schema=SET_FEEDING_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_REMOVE_FEEDING, _async_remove_feeding, schema=REMOVE_FEEDING_SCHEMA
    )
    for service in (SERVICE_SET_FEEDING_SCHEDULE, SERVICE_SET_FEED_PLAN):
        hass.services.async_register(
            DOMAIN, service, _async_set_feeding_schedule, schema=SET_FEEDING_SCHEDULE_SCHEMA
        )
    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_FEEDING_SCHEDULE,
        _async_get_feeding_schedule,
        schema=DEVICE_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
