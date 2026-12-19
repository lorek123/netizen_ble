"""Pet Netizen BLE sensors."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import homeassistant.util.dt as dt_util
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import NetizenBLEConfigEntry
from .device import WEEKDAY_ORDER, NetizenBLEDevice
from .entity import NetizenBLEEntity, platform_setup

PARALLEL_UPDATES = 0

# Library power source -> sensor state.
_POWER_STATES = {"battery": "battery", "dc": "mains", "dc_and_battery": "mains_and_battery"}
_FEEDING_STATES = ["idle", "feeding", "done", "failed"]


def feeder_time(value: datetime) -> datetime:
    """A naive feeder timestamp (the feeder clock runs on HA's local time) -> aware."""
    return value.replace(tzinfo=dt_util.get_default_time_zone())


def next_feeding(
    slots: list[dict[str, Any]], now: datetime | None = None
) -> tuple[datetime | None, dict[str, Any] | None]:
    """The earliest upcoming enabled feeding within a week, and its slot."""
    now = now or dt_util.now()
    best: tuple[datetime, dict[str, Any]] | None = None
    for slot in slots:
        if not slot.get("enabled"):
            continue
        hour, minute = (int(part) for part in slot["time"].split(":"))
        for day_offset in range(8):  # today + 7 days ahead
            day = now + timedelta(days=day_offset)
            if WEEKDAY_ORDER[day.weekday()] not in slot["weekdays"]:
                continue
            candidate = day.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if candidate > now:
                if best is None or candidate < best[0]:
                    best = (candidate, slot)
                break
    return best if best else (None, None)


def _last_feed(data: dict[str, Any]) -> dict[str, Any] | None:
    result = data.get("last_feed_result")
    return result if isinstance(result, dict) and result.get("timestamp") else None


def _last_feed_time(data: dict[str, Any], _: NetizenBLEDevice) -> datetime | None:
    if (result := _last_feed(data)) is None:
        return None
    try:
        return feeder_time(datetime.strptime(result["timestamp"], "%Y-%m-%d %H:%M:%S"))
    except ValueError:
        return None


def _portions_today(_: dict[str, Any], device: NetizenBLEDevice) -> int:
    today = dt_util.now().date()
    return sum(r.dispensed for r in device.feed_records if r.time.date() == today)


def _plan_size(data: dict[str, Any], _: NetizenBLEDevice) -> int | None:
    slots = data.get("feed_plan_slots")
    return None if slots is None else len(slots)


def _plan_attrs(data: dict[str, Any]) -> dict[str, Any]:
    slots = data.get("feed_plan_slots")
    return {} if slots is None else {"slots": slots}


def _next(data: dict[str, Any], _: NetizenBLEDevice) -> datetime | None:
    return next_feeding(data.get("feed_plan_slots") or [])[0]


def _next_attrs(data: dict[str, Any]) -> dict[str, Any]:
    _, slot = next_feeding(data.get("feed_plan_slots") or [])
    if slot is None:
        return {}
    return {"portions": slot["portions"], "weekdays": slot["weekdays"], "time": slot["time"]}


def _last_feed_attrs(data: dict[str, Any]) -> dict[str, Any]:
    result = _last_feed(data) or {}
    return {k: v for k, v in result.items() if k != "timestamp"}


@dataclass(frozen=True, kw_only=True)
class NetizenSensorDescription(SensorEntityDescription):
    """A sensor computed from coordinator data (and the device's feed records)."""

    value: Callable[[dict[str, Any], NetizenBLEDevice], Any]
    attrs: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    feeding_only: bool = False
    resets_daily: bool = False  # a daily total: last_reset is local midnight


SENSORS: list[NetizenSensorDescription] = [
    NetizenSensorDescription(
        key="power_source",
        translation_key="power_source",
        device_class=SensorDeviceClass.ENUM,
        options=list(dict.fromkeys(_POWER_STATES.values())),
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda data, _: _POWER_STATES.get(data.get("power_source")),
    ),
    NetizenSensorDescription(
        key="feeding_status",
        translation_key="feeding_status",
        device_class=SensorDeviceClass.ENUM,
        options=_FEEDING_STATES,
        feeding_only=True,
        value=lambda data, _: s if (s := data.get("feeding_status")) in _FEEDING_STATES else None,
    ),
    NetizenSensorDescription(
        key="next_feeding",
        translation_key="next_feeding",
        device_class=SensorDeviceClass.TIMESTAMP,
        feeding_only=True,
        value=_next,
        attrs=_next_attrs,
    ),
    NetizenSensorDescription(
        key="last_feed_time",
        translation_key="last_feed_time",
        device_class=SensorDeviceClass.TIMESTAMP,
        feeding_only=True,
        value=_last_feed_time,
        attrs=_last_feed_attrs,
    ),
    NetizenSensorDescription(
        key="last_feed_portions",
        translation_key="last_feed_portions",
        feeding_only=True,
        value=lambda data, _: (_last_feed(data) or {}).get("portions"),
    ),
    NetizenSensorDescription(
        key="portions_today",
        translation_key="portions_today",
        # TOTAL with a daily last_reset: a restart that loses the day's records
        # must not read as a reset (TOTAL_INCREASING would count them twice).
        state_class=SensorStateClass.TOTAL,
        resets_daily=True,
        feeding_only=True,
        value=_portions_today,
    ),
    NetizenSensorDescription(
        key="feed_plan",
        translation_key="feed_plan",
        entity_category=EntityCategory.DIAGNOSTIC,
        feeding_only=True,
        value=_plan_size,
        attrs=_plan_attrs,
    ),
]

TC02_SENSORS: list[NetizenSensorDescription] = [
    NetizenSensorDescription(
        key="tc02_auto_countdown_remaining",
        translation_key="tc02_auto_countdown_remaining",
        native_unit_of_measurement=UnitOfTime.MINUTES,
        device_class=SensorDeviceClass.DURATION,
        value=lambda data, _: data.get("tc02_auto_countdown_remaining"),
    ),
]


@platform_setup
async def async_setup_entry(
    hass: HomeAssistant,
    entry: NetizenBLEConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up sensors."""
    coordinator = entry.runtime_data
    device = coordinator.device
    active = [
        desc
        for desc in SENSORS
        if (device.dispenses_food or not desc.feeding_only) and device.supports(desc.key)
    ]
    if device.device_type == "tc02":
        active += TC02_SENSORS
    async_add_entities(NetizenBLESensor(coordinator, desc) for desc in active)


class NetizenBLESensor(NetizenBLEEntity, SensorEntity):
    """A value read from (or computed from what was read from) the feeder."""

    entity_description: NetizenSensorDescription

    @property
    def native_value(self) -> Any:
        return self.entity_description.value(self.coordinator.data or {}, self._device)

    @property
    def last_reset(self) -> datetime | None:
        if self.entity_description.resets_daily:
            return dt_util.start_of_local_day()
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.entity_description.attrs is None:
            return None
        return self.entity_description.attrs(self.coordinator.data or {})
