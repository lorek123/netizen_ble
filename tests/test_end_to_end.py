"""Real feeder frames through the real library into NetizenBLEDevice (no mocks in between).

The other tests stub the library, so they cannot catch a key the integration
reads under another name than the library hands over.  These run the actual
petnetizen_feeder code against a fake Bluetooth link.
"""

from __future__ import annotations

import asyncio

import pytest
from custom_components.petnetizen_ble.device import NetizenBLEDevice
from petnetizen_feeder import feeder as feeder_mod
from petnetizen_feeder.protocol import FEEDER_NOTIFY_UUID, FEEDER_WRITE_UUID

from .conftest import ADDRESS, NAME


def frame(cmd: int, *data: int) -> bytes:
    return bytes([0xEB, cmd, len(data), *data, 0x00, 0xAE])


# What a Du-W11B answers to each query (command byte -> reply).
REPLIES = {
    0x00: frame(0x00, *b"Du-W11B\x00\x00\x00\x00\x00", *b"110"),
    0x09: frame(0x09, 0x00),  # idle
    0x0A: frame(0x0A, 0x00),  # no fault
    0x0D: frame(0x0D, 0x01),  # child lock on
    0x0E: frame(0x0E, 0x01),  # mains
    0x0F: frame(0x0F, 0x00),  # LED off
    0x11: frame(0x11, 0x7F, 9, 15, 1, 1, 0x41, 18, 30, 2, 1),  # daily 09:15, sat+sun 18:30
    0x12: frame(0x12, 0x00),  # prompt sound off
}


class _Char:
    def __init__(self, uuid: str, properties: list[str]) -> None:
        self.uuid = uuid
        self.properties = properties


class _Service:
    def get_characteristic(self, uuid: str) -> _Char | None:
        if uuid == FEEDER_WRITE_UUID:
            return _Char(uuid, ["write-without-response"])
        if uuid == FEEDER_NOTIFY_UUID:
            return _Char(uuid, ["notify"])
        return None


class _Services:
    def get_service(self, uuid: str) -> _Service:
        return _Service()


class FakeFeeder:
    """A connected Bleak client that answers like the feeder."""

    def __init__(self) -> None:
        self.connected = True
        self.services = _Services()
        self.mtu_size = 23
        self.writes: list[bytes] = []
        self._handler = None

    @property
    def is_connected(self) -> bool:
        return self.connected

    def push(self, data: bytes) -> None:
        self._handler(None, bytearray(data))

    async def start_notify(self, char: object, handler: object) -> None:
        self._handler = handler

    async def stop_notify(self, char: object) -> None:
        pass

    async def write_gatt_char(self, uuid: str, data: bytes, response: bool = False) -> None:
        data = bytes(data)
        self.writes.append(data)
        cmd, payload = data[1], data[3:-2]
        loop = asyncio.get_running_loop()
        if cmd == 0x06:
            reply = frame(0x06, 0x01)  # code accepted
        elif cmd == 0x08:
            reply = None  # a feed: the test sends the acknowledgement and report
        elif payload:
            reply = frame(cmd, *payload)  # a setting: echoed back
        else:
            reply = REPLIES.get(cmd)
        if reply is not None:
            loop.call_soon(self.push, reply)

    async def disconnect(self) -> None:
        self.connected = False


@pytest.fixture(autouse=True)
def quick_session(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(feeder_mod, "LINK_SETTLE_S", 0.0)


async def connected() -> tuple[NetizenBLEDevice, FakeFeeder]:
    client = FakeFeeder()

    async def factory() -> FakeFeeder:
        return client

    device = NetizenBLEDevice(ADDRESS, connection_factory=factory, ble_name=NAME)
    assert await device.connect()
    return device, client


async def test_refresh_reads_what_the_feeder_reports() -> None:
    device, _ = await connected()
    state = await device.refresh()
    assert state["child_lock"] is True
    assert state["prompt_sound"] is False
    assert state["led"] is False
    assert state["power_source"] == "dc"
    assert state["feeding_status"] == "idle"
    assert state["fault_code"] == 0
    assert state["feed_plan_slots"] == [
        {
            "weekdays": ["mon", "tue", "wed", "thu", "fri", "sat", "sun"],
            "time": "09:15",
            "portions": 1,
            "enabled": True,
        },
        {"weekdays": ["sat", "sun"], "time": "18:30", "portions": 2, "enabled": True},
    ]
    assert await device.read_feed_plan() == state["feed_plan_slots"]
    await device.disconnect()


async def test_pushed_frames_update_the_state() -> None:
    device, client = await connected()
    await device.refresh()
    client.push(frame(0x0D, 0x00))  # unlocked on the feeder
    client.push(frame(0x09, 0x02))  # done
    client.push(frame(0x0C, 26, 12, 19, 21, 15, 5, 3, 3, 0))  # manual feed, 3 of 3
    state = device.snapshot()
    assert state["child_lock"] is False
    assert state["feeding_status"] == "done"
    assert state["last_feed_result"]["timestamp"] == "2026-12-19 21:15:05"
    assert state["last_feed_result"]["portions"] == 3
    await device.disconnect()


async def test_writes_and_feed_round_trip() -> None:
    device, client = await connected()
    await device.refresh()
    assert await device.set_led(True) is True
    assert device.snapshot()["led"] is True

    async def feed_report() -> None:
        await asyncio.sleep(0.01)
        client.push(frame(0x08, 0x01))
        client.push(frame(0x0C, 26, 12, 19, 21, 20, 0, 2, 2, 0x10))  # low battery bit only

    task = asyncio.create_task(feed_report())
    result = await device.feed(2)
    await task
    assert result and result.record is not None and result.record.dispensed == 2
    await device.disconnect()
