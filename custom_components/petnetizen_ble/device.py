"""Home Assistant side of a Pet Netizen device, wrapping petnetizen_feeder.FeederDevice."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import datetime
from typing import Any

from homeassistant.util import dt as dt_util
from petnetizen_feeder import (
    WEEKDAY_ORDER,
    FeederError,
    FeederNotConnectedError,
    FeederState,
    FeederUnsupportedError,
    FeedOutcome,
    FeedRecord,
    FeedResult,
    FeedSchedule,
    ModelFeatures,
    model_features,
)
from petnetizen_feeder import FeederDevice as LibraryFeederDevice

from .const import DEFAULT_VERIFICATION_CODE

_LOGGER = logging.getLogger(__name__)

__all__ = [
    "WEEKDAY_ORDER",
    "FeederError",
    "FeederUnsupportedError",
    "FeedOutcome",
    "FeedRecord",
    "FeedResult",
    "NetizenBLEDevice",
]

# Entity/state key -> ModelFeatures field. Keys not listed are always supported.
_FEATURE_FIELDS = {
    "child_lock": "child_lock",
    "prompt_sound": "prompt_sound",
    "led": "indicator_light",
    "auto_lock": "auto_lock",
    "do_not_disturb": "do_not_disturb",
    "dnd_start": "do_not_disturb",
    "dnd_end": "do_not_disturb",
    "atmosphere_light": "atmosphere_light",
    "power_source": "power_source",
    "low_battery": "power_source",
    "food_blocked": "blocked_detect",  # the app shows this fault bit on these models only
}
# The app never exposes these for any known model.
_NEVER_ON_KNOWN_MODELS = {"long_ring"}

# On/off settings, under the same name in library frames, FeederState and HA state.
_SETTINGS = ("child_lock", "prompt_sound", "led", "auto_lock", "atmosphere_light", "long_ring")
_TOY_PREFIX = "tc02_"

# TC02 state key -> library setter name.
_TOY_SETTERS = {
    "tc02_operation_mode": "set_tc02_operation_mode",
    "tc02_rotation_mode": "set_tc02_rotation_mode",
    "tc02_mood_light_mode": "set_tc02_mood_light_mode",
    "tc02_led_color": "set_tc02_led_color",
    "tc02_sound_effect": "set_tc02_sound_effect",
    "tc02_playback_frequency": "set_tc02_playback_frequency",
    "tc02_volume": "set_tc02_volume",
    "tc02_auto_countdown_total": "set_tc02_auto_mode_countdown",
}


def _plan(slots: list[dict[str, Any]]) -> list[FeedSchedule]:
    """Slot dicts -> library schedules; raises ValueError for an invalid slot."""
    return [
        FeedSchedule(
            weekdays=list(slot["weekdays"]),
            time=slot["time"],
            portions=slot["portions"],
            enabled=slot["enabled"],
        )
        for slot in slots
    ]


class NetizenBLEDevice:
    """One feeder or toy, its last known state and its listeners."""

    def __init__(
        self,
        address: str,
        verification_code: str = DEFAULT_VERIFICATION_CODE,
        device_type: str | None = None,
        connection_factory: Callable[[], Awaitable[Any]] | None = None,
        ble_name: str | None = None,
    ) -> None:
        address = address.upper()
        self._address = (
            address
            if ":" in address
            else ":".join(address[i : i + 2] for i in range(0, min(12, len(address)), 2))
        )
        self._device = LibraryFeederDevice(
            self._address,
            verification_code or DEFAULT_VERIFICATION_CODE,
            device_type=device_type,
            connection_factory=connection_factory,
            clock=dt_util.now,  # HA's time zone, even if the process runs in UTC
        )
        self._ble_name = ble_name
        self._session = False  # connect() succeeded and disconnect() was not called since
        self._state: dict[str, Any] = {}
        self._optimistic: dict[str, Any] = {}
        self._listeners: list[Callable[[dict[str, Any]], None]] = []
        self._lock = asyncio.Lock()
        # Held across a schedule read-modify-write, so two edits cannot drop each other.
        self.schedule_lock = asyncio.Lock()
        self._busy = 0  # feeds and writes in flight; disconnect_if_idle() waits for none
        # Apply what the feeder pushes right away (e.g. the child lock re-locking
        # itself), instead of waiting for the next poll.
        self._device.add_state_listener(self._on_feeder_state)

    # --- Identity and model ------------------------------------------------------

    @property
    def address(self) -> str:
        return self._address

    @property
    def name(self) -> str:
        return self._state.get("device_name") or self._address

    @property
    def device_type(self) -> str:
        """Protocol variant: standard, jk, ali or tc02."""
        return self._device.device_type

    @property
    def features(self) -> ModelFeatures | None:
        """Model features from the advertised name, else the reported name; None if unknown."""
        return model_features(self._ble_name) or model_features(self._state.get("device_name"))

    @property
    def model(self) -> str | None:
        """Model as the app names it (e.g. Du-W11B), if known."""
        features = self.features
        return features.model if features else self._state.get("device_name")

    @property
    def dispenses_food(self) -> bool:
        """False for toys: they get no feeding entities or actions."""
        features = self.features
        if features is not None:
            return features.dispenses_food
        return self.device_type != "tc02"

    def supports(self, key: str) -> bool:
        """Whether this model has the feature behind an entity/state key (unknown model: all)."""
        features = self.features
        if features is None:
            return True
        if key in _NEVER_ON_KNOWN_MODELS:
            return False
        field = _FEATURE_FIELDS.get(key)
        return field is None or bool(getattr(features, field))

    # --- Connection --------------------------------------------------------------

    @property
    def is_connected(self) -> bool:
        return self._device.is_connected

    @property
    def verification_rejected(self) -> bool:
        """True if the feeder rejected the verification code on the last connect."""
        return self._device.verification_rejected

    @property
    def last_error(self) -> str | None:
        return self._device.last_error

    @property
    def last_time_sync(self) -> datetime | None:
        return self._device.last_time_sync

    async def connect(self) -> bool:
        """Open a session. Raises FeederUnsupportedError for models the library refuses."""
        try:
            self._session = await self._device.connect()
        except FeederUnsupportedError:
            raise
        except Exception as err:  # noqa: BLE001 - any BLE stack error means "not connected"
            _LOGGER.debug("Connecting to %s failed: %s", self._address, err)
            self._session = False
        return self._session

    def disconnected_callback(self, client: Any) -> None:
        """Bleak disconnected_callback; logs when the feeder drops the link."""
        self._device.disconnected_callback(client)

    async def async_ensure_connected(self) -> bool:
        """Reconnect after a drop, or open a new session after disconnect()."""
        if self.is_connected:
            return True
        if not self._session:
            return await self.connect()
        return await self._device.ensure_connected()

    async def disconnect_if_idle(self) -> None:
        """Close the session unless a feed or write is still using it."""
        if self._busy:
            _LOGGER.debug("Keeping the link to %s open for a running action", self._address)
            return
        await self.disconnect()

    @contextlib.asynccontextmanager
    async def _in_use(self) -> AsyncIterator[None]:
        self._busy += 1
        try:
            await self._require_link()
            yield
        finally:
            self._busy -= 1

    async def disconnect(self) -> None:
        """Close the session (the state stays, for the next poll to refresh)."""
        self._session = False
        try:
            await self._device.disconnect()
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Disconnecting from %s failed: %s", self._address, err)

    async def _require_link(self) -> None:
        if not await self.async_ensure_connected():
            raise FeederNotConnectedError(self.last_error or "not connected")

    # --- State -------------------------------------------------------------------

    def get_state(self, key: str, default: Any = None) -> Any:
        if key in self._optimistic:
            return self._optimistic[key]
        return self._state.get(key, default)

    def snapshot(self) -> dict[str, Any]:
        """Current state with just-written values applied."""
        return {**self._state, **self._optimistic}

    @property
    def feed_records(self) -> list[FeedRecord]:
        """Feeds the feeder reported since Home Assistant started, newest first."""
        return self._device.get_feed_records()

    def subscribe(self, callback: Callable[[dict[str, Any]], None]) -> Callable[[], None]:
        """Call ``callback`` with a snapshot whenever the state changes."""
        self._listeners.append(callback)

        def unsubscribe() -> None:
            if callback in self._listeners:
                self._listeners.remove(callback)

        return unsubscribe

    def subscribe_feed_records(
        self, callback: Callable[[list[FeedRecord]], None]
    ) -> Callable[[], None]:
        """Call ``callback`` with feed records not seen before, oldest first."""
        return self._device.add_feed_record_listener(callback)

    def subscribe_connection(self, callback: Callable[[bool], None]) -> Callable[[], None]:
        """Call ``callback(True/False)`` when the session comes up or the link drops."""
        return self._device.add_connection_listener(callback)

    def _notify_listeners(self) -> None:
        state = self.snapshot()
        for callback in list(self._listeners):
            try:
                callback(state.copy())
            except Exception:
                _LOGGER.exception("Error in state listener")

    def _apply(self, changed: dict[str, Any]) -> None:
        if not changed:
            return
        self._state.update(changed)
        for key in changed:
            self._optimistic.pop(key, None)  # the feeder's word beats our guess
        self._notify_listeners()

    def _on_feeder_state(self, fields: dict[str, Any]) -> None:
        """Merge a frame the feeder sent into HA state."""
        changed: dict[str, Any] = {key: fields[key] for key in _SETTINGS if key in fields}
        changed.update({k: v for k, v in fields.items() if k.startswith(_TOY_PREFIX)})
        if "fault_code" in fields:
            changed["fault_code"] = fields["fault_code"]
        if "power_source" in fields:
            changed["power_source"] = fields["power_source"].value
        if "feeding_status_text" in fields:
            changed["feeding_status"] = fields["feeding_status_text"].lower()
        if "do_not_disturb" in fields:
            changed["dnd_enabled"] = fields["do_not_disturb"]
            for key in ("dnd_start", "dnd_end"):
                if key in fields:
                    changed[key] = fields[key]
        if "feed_plan_slots" in fields:
            changed["feed_plan_slots"] = fields["feed_plan_slots"]
        # The library hands listeners "feed_records"; it keeps "records" for itself.
        if "feed_records" in fields and (last := self._device.get_last_feed_result()):
            changed["last_feed_result"] = last
        self._apply(changed)

    def _from_state(self, state: FeederState) -> dict[str, Any]:
        """A library FeederState -> HA state keys; unknown values are left out."""
        changed: dict[str, Any] = {}
        if state.device_name:
            changed["device_name"] = state.device_name
        if state.firmware:
            changed["device_version"] = state.firmware
        if state.schedule is not None:
            changed["feed_plan_slots"] = [slot.as_dict() for slot in state.schedule]
        for key in _SETTINGS:
            if (value := getattr(state, key)) is not None:
                changed[key] = value
        if state.fault is not None:
            changed["fault_code"] = state.fault.raw
        if state.feeding_status is not None:
            changed["feeding_status"] = state.feeding_status.value
        if state.power_source is not None:
            changed["power_source"] = state.power_source.value
        if (dnd := state.do_not_disturb) is not None:
            changed["dnd_enabled"] = dnd.enabled
            if dnd.start_time and dnd.end_time:
                changed["dnd_start"], changed["dnd_end"] = dnd.start_time, dnd.end_time
        if state.toy:
            changed.update(state.toy)
        if (last := self._device.get_last_feed_result()) is not None:
            changed["last_feed_result"] = last
        return changed

    async def refresh(self) -> dict[str, Any]:
        """Read everything this model supports; raises FeederError without a link."""
        async with self._lock:
            await self._require_link()
            state = await self._device.refresh(self.features)
            self._apply(self._from_state(state))
            return self.snapshot()

    # --- Writes ------------------------------------------------------------------
    # Each raises FeederError when the command could not be sent and returns False
    # when the feeder refused it.

    async def _write(self, write: Callable[[], Awaitable[bool]], **optimistic: Any) -> bool:
        async with self._in_use():
            ok = await write()
        if ok and optimistic:
            self._optimistic.update(optimistic)
            self._notify_listeners()
        return ok

    async def feed(self, portions: int) -> FeedResult:
        """Dispense now and report what the feeder did."""
        async with self._in_use():
            return await self._device.feed(portions)

    async def sync_time(self) -> datetime:
        """Set the feeder clock to Home Assistant's local time."""
        async with self._in_use():
            return await self._device.sync_time()

    async def read_feed_plan(self) -> list[dict[str, Any]] | None:
        """Read the schedule from the feeder now; None if it did not answer.

        Edits start from this, not from the last poll: the schedule may have
        changed in the app since then.
        """
        async with self._in_use():
            slots = await self._device.query_schedule()
        if slots is not None:
            self._apply({"feed_plan_slots": slots})
        return slots

    async def set_child_lock(self, locked: bool) -> bool:
        return await self._write(lambda: self._device.set_child_lock(locked), child_lock=locked)

    async def set_prompt_sound(self, on: bool) -> bool:
        return await self._write(lambda: self._device.set_sound(on), prompt_sound=on)

    async def set_led(self, on: bool) -> bool:
        return await self._write(lambda: self._device.set_led(on), led=on)

    async def set_auto_lock(self, on: bool) -> bool:
        return await self._write(lambda: self._device.set_auto_lock(on), auto_lock=on)

    async def set_atmosphere_light(self, on: bool) -> bool:
        return await self._write(lambda: self._device.set_atmosphere_light(on), atmosphere_light=on)

    async def set_long_ring(self, on: bool) -> bool:
        return await self._write(lambda: self._device.set_long_ring(on), long_ring=on)

    async def set_do_not_disturb(self, enabled: bool, start_time: str, end_time: str) -> bool:
        return await self._write(
            lambda: self._device.set_do_not_disturb(enabled, start_time, end_time),
            dnd_enabled=enabled,
            dnd_start=start_time,
            dnd_end=end_time,
        )

    async def set_feed_plan(self, slots: list[dict[str, Any]]) -> bool:
        """Replace the schedule; slots are {weekdays, time, portions, enabled} dicts."""
        schedules = _plan(slots)  # validate before touching the link
        ok = await self._write(lambda: self._device.set_schedule(schedules))
        if ok:
            # Show the written plan right away; the next poll reads it back.
            self._apply(
                {
                    "feed_plan_slots": [
                        {
                            "weekdays": list(s.weekdays),
                            "time": s.time,
                            "portions": s.portions,
                            "enabled": s.enabled,
                        }
                        for s in schedules
                    ]
                }
            )
        return ok

    async def set_toy_value(self, key: str, value: int) -> bool:
        """Write one TC02 value, by state key (e.g. ``tc02_volume``)."""
        setter = getattr(self._device, _TOY_SETTERS[key])
        return await self._write(lambda: setter(value), **{key: value})

    async def set_toy_color(self, red: int, green: int, blue: int) -> bool:
        return await self._write(
            lambda: self._device.set_tc02_color_rgb(red, green, blue),
            tc02_color_r=red,
            tc02_color_g=green,
            tc02_color_b=blue,
        )
