"""NetizenBLEDevice: the HA-side wrapper around petnetizen_feeder.FeederDevice."""

from __future__ import annotations

import asyncio
from collections.abc import Generator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from custom_components.petnetizen_ble.device import NetizenBLEDevice
from petnetizen_feeder import (
    DndSettings,
    FaultFlags,
    FeederNotConnectedError,
    FeederState,
    FeederUnsupportedError,
    FeederWriteError,
    FeedingStatus,
    FeedOutcome,
    FeedResult,
    PowerSource,
    ScheduleSlot,
)

from .conftest import ADDRESS, NAME


@pytest.fixture
def lib() -> Generator[MagicMock]:
    """The library FeederDevice, stubbed."""
    lib = MagicMock()
    lib.is_connected = True
    lib.device_type = "standard"
    lib.last_error = None
    lib.get_last_feed_result.return_value = {"timestamp": "2026-11-09 22:25:42", "portions": 1}
    lib.refresh = AsyncMock(return_value=FeederState())
    for name in (
        "connect",
        "disconnect",
        "ensure_connected",
        "sync_time",
        "feed",
        "set_schedule",
        "set_child_lock",
        "set_sound",
        "set_led",
        "set_auto_lock",
        "set_atmosphere_light",
        "set_long_ring",
        "set_do_not_disturb",
        "set_tc02_volume",
        "set_tc02_color_rgb",
    ):
        setattr(lib, name, AsyncMock(return_value=True))
    with patch("custom_components.petnetizen_ble.device.LibraryFeederDevice", return_value=lib):
        yield lib


def make(ble_name: str | None = NAME, address: str = ADDRESS) -> NetizenBLEDevice:
    return NetizenBLEDevice(address, ble_name=ble_name)


def pushed(lib: MagicMock):
    (listener,) = lib.add_state_listener.call_args.args
    return listener


def test_basics(lib: MagicMock) -> None:
    device = make(address="e6c00709a3d3")
    assert device.address == ADDRESS
    assert device.name == ADDRESS  # until the feeder reports its name
    assert device.is_connected is True
    assert device.device_type == "standard"
    device.disconnected_callback("client")
    lib.disconnected_callback.assert_called_once_with("client")
    lib.verification_rejected = True
    assert device.verification_rejected is True


def test_model_and_kind(lib: MagicMock) -> None:
    feeder = make()
    assert feeder.model == "Du-W11B"
    assert feeder.dispenses_food
    assert feeder.supports("child_lock") and not feeder.supports("do_not_disturb")
    assert not feeder.supports("long_ring")  # no known model has it
    assert not feeder.supports("food_blocked")  # Du-F03B only

    toy = make(ble_name="Du-TC02_AABBCCDDEEFF")
    assert not toy.dispenses_food

    unknown = make(ble_name="Mystery")
    assert unknown.features is None
    assert unknown.supports("long_ring") and unknown.dispenses_food
    lib.device_type = "tc02"
    assert not unknown.dispenses_food


def test_subscribe_and_unsubscribe(lib: MagicMock) -> None:
    device = make()
    seen: list[dict] = []
    unsubscribe = device.subscribe(seen.append)
    device.subscribe(MagicMock(side_effect=RuntimeError))  # a broken listener is isolated
    pushed(lib)({"led": True})
    assert seen == [{"led": True}]
    unsubscribe()
    unsubscribe()  # idempotent
    pushed(lib)({"led": False})
    assert len(seen) == 1


async def test_refresh_merges_what_was_read(lib: MagicMock) -> None:
    lib.refresh.return_value = FeederState(
        device_name="Du-W11B",
        firmware="110",
        schedule=[ScheduleSlot(("mon",), "08:00", 2, True)],
        child_lock=True,
        led=False,
        fault=FaultFlags.from_code(0x04),
        feeding_status=FeedingStatus.IDLE,
        power_source=PowerSource.DC_AND_BATTERY,
        do_not_disturb=DndSettings(True, "22:00", "07:00"),
    )
    device = make()
    data = await device.refresh()
    lib.refresh.assert_awaited_once_with(device.features)
    assert data == {
        "device_name": "Du-W11B",
        "device_version": "110",
        "feed_plan_slots": [{"weekdays": ["mon"], "time": "08:00", "portions": 2, "enabled": True}],
        "child_lock": True,
        "led": False,
        "fault_code": 4,
        "feeding_status": "idle",
        "power_source": "dc_and_battery",
        "dnd_enabled": True,
        "dnd_start": "22:00",
        "dnd_end": "07:00",
        "last_feed_result": {"timestamp": "2026-11-09 22:25:42", "portions": 1},
    }
    assert device.name == "Du-W11B"

    # A value the feeder did not answer this time keeps the last one read.
    lib.refresh.return_value = FeederState(child_lock=False)
    data = await device.refresh()
    assert data["child_lock"] is False
    assert data["feed_plan_slots"][0]["portions"] == 2


async def test_refresh_without_link_raises(lib: MagicMock) -> None:
    lib.is_connected = False
    lib.connect.return_value = False
    lib.last_error = "not found"
    with pytest.raises(FeederNotConnectedError, match="not found"):
        await make().refresh()
    lib.refresh.assert_not_called()


async def test_connect_and_reconnect(lib: MagicMock) -> None:
    device = make()
    lib.is_connected = False
    # Before a session exists (or after disconnect()), a full connect is needed.
    assert await device.async_ensure_connected()
    lib.connect.assert_awaited_once()
    lib.ensure_connected.assert_not_called()
    # After a drop, the library reconnects its session.
    assert await device.async_ensure_connected()
    lib.ensure_connected.assert_awaited_once()

    await device.disconnect()
    lib.connect.reset_mock()
    await device.async_ensure_connected()
    lib.connect.assert_awaited_once()


async def test_connect_errors(lib: MagicMock) -> None:
    lib.connect.side_effect = RuntimeError("BlueZ")
    assert await make().connect() is False
    lib.connect.side_effect = FeederUnsupportedError("F14B")
    with pytest.raises(FeederUnsupportedError):
        await make().connect()
    lib.disconnect.side_effect = RuntimeError("gone")
    await make().disconnect()  # never raises


def test_pushed_frames(lib: MagicMock) -> None:
    device = make()
    device._optimistic["child_lock"] = False
    pushed(lib)(
        {
            "child_lock": True,
            "power_source": PowerSource.BATTERY,
            "power_mode": "Battery",
            "feeding_status": 1,
            "feeding_status_text": "FEEDING",
            "do_not_disturb": False,
            "tc02_volume": 12,
            "feed_records": [{}],
            "data_hex": "eb...",
        }
    )
    assert device.snapshot() == {
        "child_lock": True,  # the feeder's word beats the optimistic value
        "power_source": "battery",
        "feeding_status": "feeding",
        "dnd_enabled": False,
        "tc02_volume": 12,
        "last_feed_result": {"timestamp": "2026-11-09 22:25:42", "portions": 1},
    }
    seen: list = []
    device.subscribe(seen.append)
    pushed(lib)({"data_hex": "eb..."})  # nothing for HA
    assert seen == []


@pytest.mark.parametrize(
    ("method", "args", "lib_setter", "state"),
    [
        ("set_child_lock", (True,), "set_child_lock", {"child_lock": True}),
        ("set_prompt_sound", (False,), "set_sound", {"prompt_sound": False}),
        ("set_led", (True,), "set_led", {"led": True}),
        ("set_auto_lock", (True,), "set_auto_lock", {"auto_lock": True}),
        ("set_atmosphere_light", (True,), "set_atmosphere_light", {"atmosphere_light": True}),
        ("set_long_ring", (True,), "set_long_ring", {"long_ring": True}),
        (
            "set_do_not_disturb",
            (True, "21:00", "06:00"),
            "set_do_not_disturb",
            {"dnd_enabled": True, "dnd_start": "21:00", "dnd_end": "06:00"},
        ),
        ("set_toy_value", ("tc02_volume", 20), "set_tc02_volume", {"tc02_volume": 20}),
        (
            "set_toy_color",
            (1, 2, 3),
            "set_tc02_color_rgb",
            {"tc02_color_r": 1, "tc02_color_g": 2, "tc02_color_b": 3},
        ),
    ],
)
async def test_writes(
    lib: MagicMock, method: str, args: tuple, lib_setter: str, state: dict
) -> None:
    device = make()
    assert await getattr(device, method)(*args) is True
    getattr(lib, lib_setter).assert_awaited_once()
    assert device.snapshot() == state  # shown right away

    # Refused: nothing is assumed.
    device = make()
    getattr(lib, lib_setter).return_value = False
    assert await getattr(device, method)(*args) is False
    assert device.snapshot() == {}

    # Not sent: the library's error reaches the caller.
    getattr(lib, lib_setter).side_effect = FeederWriteError("GATT")
    with pytest.raises(FeederWriteError):
        await getattr(device, method)(*args)


async def test_write_needs_a_link(lib: MagicMock) -> None:
    lib.is_connected = False
    lib.connect.return_value = False
    with pytest.raises(FeederNotConnectedError):
        await make().set_led(True)
    lib.set_led.assert_not_called()


async def test_set_feed_plan(lib: MagicMock) -> None:
    device = make()
    slots = [{"weekdays": ["fri", "mon"], "time": "07:00", "portions": 2, "enabled": True}]
    assert await device.set_feed_plan(slots)
    (schedules,) = lib.set_schedule.await_args.args
    assert schedules[0].weekdays == ["mon", "fri"]
    assert device.snapshot()["feed_plan_slots"] == [
        {"weekdays": ["mon", "fri"], "time": "07:00", "portions": 2, "enabled": True}
    ]

    lib.set_schedule.reset_mock()
    with pytest.raises(ValueError):
        await device.set_feed_plan([{**slots[0], "portions": 16}])
    lib.set_schedule.assert_not_called()


async def test_feed_and_clock(lib: MagicMock) -> None:
    device = make()
    await device.feed(3)
    lib.feed.assert_awaited_once_with(3)
    await device.sync_time()
    lib.sync_time.assert_awaited_once()


def test_pushed_feed_record_updates_last_feed(lib: MagicMock) -> None:
    """A feed report the feeder pushes, as the real library hands it to listeners."""
    from petnetizen_feeder.protocol import FeederBLEProtocol

    protocol = FeederBLEProtocol(ADDRESS)
    seen: list[dict] = []
    protocol._state_listeners.append(seen.append)
    # Scheduled feed at 2026-12-19 21:15:05, 3 of 3 portions, no faults.
    frame = bytes([0xEB, 0x0B, 9, 26, 12, 19, 21, 15, 5, 3, 3, 0, 0x00, 0xAE])
    protocol._handle_frame(frame, 0.0)
    (fields,) = seen

    device = make()
    lib.get_last_feed_result.return_value = protocol.last_feed_result
    pushed(lib)(fields)
    last = device.snapshot()["last_feed_result"]
    assert last["timestamp"] == "2026-12-19 21:15:05"
    assert last["portions"] == 3


async def test_disconnect_waits_for_running_actions(lib: MagicMock) -> None:
    """With Stay connected off, a poll must not cut the link under a running feed."""
    device = make()
    assert await device.connect()
    release = asyncio.Event()

    async def slow_feed(portions: int) -> FeedResult:
        await release.wait()
        return FeedResult(FeedOutcome.DISPENSED, portions)

    lib.feed.side_effect = slow_feed
    feeding = asyncio.create_task(device.feed(1))
    await asyncio.sleep(0)
    await device.disconnect_if_idle()
    lib.disconnect.assert_not_awaited()
    release.set()
    assert await feeding
    await device.disconnect_if_idle()
    lib.disconnect.assert_awaited_once()


async def test_read_feed_plan_reads_the_feeder_now(lib: MagicMock) -> None:
    device = make()
    assert await device.connect()
    slots = [{"weekdays": ["mon"], "time": "08:00", "portions": 1, "enabled": True}]
    lib.query_schedule = AsyncMock(return_value=slots)
    assert await device.read_feed_plan() == slots
    assert device.snapshot()["feed_plan_slots"] == slots
    lib.query_schedule.return_value = None
    assert await device.read_feed_plan() is None
    assert device.snapshot()["feed_plan_slots"] == slots  # an unanswered read keeps the last
