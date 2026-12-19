"""Entity behaviour: actions, values and toy variants."""

from __future__ import annotations

from datetime import datetime
from unittest.mock import MagicMock

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import ATTR_ENTITY_ID, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from petnetizen_feeder import (
    FaultFlags,
    FeederNotConnectedError,
    FeederWriteError,
    FeedOutcome,
    FeedRecord,
    FeedResult,
)
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    mock_restore_cache,
    mock_restore_cache_with_extra_data,
)

from .conftest import ADDRESS


async def setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def eid(hass: HomeAssistant, domain: str, key: str) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(domain, "petnetizen_ble", f"{ADDRESS}_{key}")
    assert entity_id, f"{domain}.{key} not created"
    return entity_id


async def call(hass: HomeAssistant, domain: str, service: str, entity_id: str, **data) -> None:
    await hass.services.async_call(
        domain, service, {ATTR_ENTITY_ID: entity_id, **data}, blocking=True
    )


# --- Switches ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("key", "setter"),
    [
        ("child_lock", "set_child_lock"),
        ("prompt_sound", "set_prompt_sound"),
        ("led", "set_led"),
    ],
)
async def test_switches(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_ble_device: MagicMock,
    mock_device: MagicMock,
    key: str,
    setter: str,
) -> None:
    await setup(hass, config_entry)
    entity_id = eid(hass, "switch", key)
    await call(hass, "switch", "turn_on", entity_id)
    getattr(mock_device, setter).assert_awaited_with(True)
    await call(hass, "switch", "turn_off", entity_id)
    getattr(mock_device, setter).assert_awaited_with(False)


@pytest.mark.parametrize(
    ("key", "setter"),
    [
        ("auto_lock", "set_auto_lock"),
        ("atmosphere_light", "set_atmosphere_light"),
        ("long_ring", "set_long_ring"),
    ],
)
async def test_switches_unknown_model(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_ble_device: MagicMock,
    mock_device: MagicMock,
    key: str,
    setter: str,
) -> None:
    """Unknown models get every switch."""
    mock_device.supports.side_effect = lambda key: True
    await setup(hass, config_entry)
    await call(hass, "switch", "turn_on", eid(hass, "switch", key))
    getattr(mock_device, setter).assert_awaited_with(True)


async def test_do_not_disturb_switch_and_times(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_ble_device: MagicMock,
    mock_device: MagicMock,
) -> None:
    mock_device.supports.side_effect = lambda key: True
    mock_device.snapshot.return_value |= {
        "dnd_enabled": True,
        "dnd_start": "22:00",
        "dnd_end": "07:00",
    }
    await setup(hass, config_entry)

    switch = eid(hass, "switch", "do_not_disturb")
    assert hass.states.get(switch).state == "on"
    await call(hass, "switch", "turn_off", switch)
    mock_device.set_do_not_disturb.assert_awaited_with(False, start_time="22:00", end_time="07:00")

    start, end = eid(hass, "time", "dnd_start"), eid(hass, "time", "dnd_end")
    assert hass.states.get(start).state == "22:00:00"
    await call(hass, "time", "set_value", start, time="21:30")
    mock_device.set_do_not_disturb.assert_awaited_with(
        enabled=True, start_time="21:30", end_time="07:00"
    )
    await call(hass, "time", "set_value", end, time="06:45")
    mock_device.set_do_not_disturb.assert_awaited_with(
        enabled=True, start_time="22:00", end_time="06:45"
    )


async def test_time_entity_bad_value(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_ble_device: MagicMock,
    mock_device: MagicMock,
) -> None:
    mock_device.supports.side_effect = lambda key: True
    mock_device.snapshot.return_value |= {"dnd_start": "garbage"}
    await setup(hass, config_entry)
    assert hass.states.get(eid(hass, "time", "dnd_start")).state == STATE_UNKNOWN
    assert hass.states.get(eid(hass, "time", "dnd_end")).state == STATE_UNKNOWN


@pytest.mark.parametrize(
    ("known", "domain", "service", "key", "data"),
    [
        ({"dnd_enabled": True, "dnd_end": "07:00"}, "switch", "turn_on", "do_not_disturb", {}),
        ({"dnd_enabled": True, "dnd_start": "22:00"}, "switch", "turn_off", "do_not_disturb", {}),
        (
            {"dnd_start": "22:00", "dnd_end": "07:00"},
            "time",
            "set_value",
            "dnd_start",
            {"time": "21:00"},
        ),
        (
            {"dnd_enabled": True, "dnd_end": "07:00"},
            "time",
            "set_value",
            "dnd_end",
            {"time": "06:00"},
        ),
        (
            {"dnd_enabled": True, "dnd_start": "garbage", "dnd_end": "07:00"},
            "time",
            "set_value",
            "dnd_end",
            {"time": "06:00"},
        ),
    ],
)
async def test_do_not_disturb_needs_reported_values(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_ble_device: MagicMock,
    mock_device: MagicMock,
    known: dict,
    domain: str,
    service: str,
    key: str,
    data: dict,
) -> None:
    """On/off, start and end share one frame: never fill a missing one with a default."""
    mock_device.supports.side_effect = lambda key: True
    mock_device.snapshot.return_value |= known
    await setup(hass, config_entry)
    with pytest.raises(HomeAssistantError) as err:
        await call(hass, domain, service, eid(hass, domain, key), **data)
    assert err.value.translation_key == "state_unknown"
    mock_device.set_do_not_disturb.assert_not_called()


@pytest.mark.parametrize(
    ("domain", "service", "key", "setter", "data"),
    [
        ("switch", "turn_on", "child_lock", "set_child_lock", {}),
        ("switch", "turn_off", "do_not_disturb", "set_do_not_disturb", {}),
        ("time", "set_value", "dnd_start", "set_do_not_disturb", {"time": "21:00"}),
    ],
)
@pytest.mark.parametrize(
    ("failure", "translation_key"),
    [
        ({"return_value": False}, "write_refused"),
        ({"side_effect": FeederWriteError("x")}, "write_failed"),
    ],
)
async def test_failed_write_raises(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_ble_device: MagicMock,
    mock_device: MagicMock,
    domain: str,
    service: str,
    key: str,
    setter: str,
    data: dict,
    failure: dict,
    translation_key: str,
) -> None:
    """A write that failed or that the feeder refused is an error, not silence."""
    mock_device.supports.side_effect = lambda key: True
    mock_device.snapshot.return_value |= {
        "dnd_enabled": True,
        "dnd_start": "22:00",
        "dnd_end": "07:00",
    }
    getattr(mock_device, setter).configure_mock(**failure)
    await setup(hass, config_entry)
    with pytest.raises(HomeAssistantError) as err:
        await call(hass, domain, service, eid(hass, domain, key), **data)
    assert err.value.translation_key == translation_key
    getattr(mock_device, setter).assert_awaited_once()


# --- Buttons and portions --------------------------------------------------------------


async def test_feed_now_uses_portions(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_ble_device: MagicMock,
    mock_device: MagicMock,
) -> None:
    await setup(hass, config_entry)
    portions = eid(hass, "number", "portions")
    assert hass.states.get(portions).state == "1.0"
    assert er.async_get(hass).async_get(portions).entity_category is None  # a control
    await call(hass, "number", "set_value", portions, value=3)
    assert hass.states.get(portions).state == "3.0"

    await call(hass, "button", "press", eid(hass, "button", "feed_now"))
    mock_device.feed.assert_awaited_once_with(3)

    mock_device.sync_time.reset_mock()  # the first poll set the clock
    await call(hass, "button", "press", eid(hass, "button", "sync_time"))
    mock_device.sync_time.assert_awaited_once()
    mock_device.sync_time.side_effect = FeederNotConnectedError("gone")
    with pytest.raises(HomeAssistantError, match="gone"):
        await call(hass, "button", "press", eid(hass, "button", "sync_time"))


async def test_portions_survive_a_restart(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_ble_device: MagicMock,
    mock_device: MagicMock,
) -> None:
    mock_restore_cache_with_extra_data(
        hass,
        [
            (
                State("number.du_w11b_e6c00709a3d3_portions", "4.0"),
                {
                    "native_value": 4.0,
                    "native_min_value": 1,
                    "native_max_value": 15,
                    "native_step": 1,
                    "native_unit_of_measurement": None,
                },
            )
        ],
    )
    await setup(hass, config_entry)
    assert hass.states.get(eid(hass, "number", "portions")).state == "4.0"
    assert config_entry.runtime_data.feed_portions == 4


def _record(minute: int, dispensed: int = 2, fault: int = 0, scheduled: bool = False):
    return FeedRecord(
        time=datetime(2026, 11, 9, 20, minute),
        scheduled=scheduled,
        dispensed=dispensed,
        requested=2,
        fault=FaultFlags.from_code(fault),
    )


@pytest.mark.parametrize(
    ("result", "translation_key"),
    [
        (FeedResult(FeedOutcome.REJECTED, 2), "feed_rejected"),
        (FeedResult(FeedOutcome.NO_RESPONSE, 2), "feed_no_response"),
        (FeedResult(FeedOutcome.FAILED, 2, _record(0, 0, 0x04)), "feed_failed_out_of_food"),
        (FeedResult(FeedOutcome.FAILED, 2, _record(0, 1, 0x01)), "feed_failed_jammed"),
        (FeedResult(FeedOutcome.FAILED, 2, None), "feed_failed"),
    ],
)
async def test_feed_now_reports_what_went_wrong(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_ble_device: MagicMock,
    mock_device: MagicMock,
    result: FeedResult,
    translation_key: str,
) -> None:
    mock_device.feed.return_value = result
    await setup(hass, config_entry)
    with pytest.raises(HomeAssistantError) as err:
        await call(hass, "button", "press", eid(hass, "button", "feed_now"))
    assert err.value.translation_key == translation_key


# --- Sensors -------------------------------------------------------------------


async def test_sensor_values(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_ble_device: MagicMock,
    mock_device: MagicMock,
    freezer: FrozenDateTimeFactory,
) -> None:
    await hass.config.async_set_time_zone("Europe/Warsaw")
    freezer.move_to(datetime(2026, 11, 9, 21, 0, tzinfo=dt_util.get_default_time_zone()))  # Mon
    mock_device.feed_records = [_record(15, 1), _record(10, 2, scheduled=True)]
    mock_device.snapshot.return_value |= {
        "power_source": "battery",
        "fault_code": 0x10 | 0x04,  # out of food + low battery
        "feeding_status": "weird",
        "feed_plan_slots": [
            {"weekdays": ["mon"], "time": "08:00", "portions": 1, "enabled": True},  # past
            {"weekdays": ["tue"], "time": "07:30", "portions": 2, "enabled": True},  # next
            {"weekdays": ["mon"], "time": "23:00", "portions": 1, "enabled": False},
        ],
        "last_feed_result": {
            "timestamp": "2026-11-09 20:15:00",
            "portions": 1,
            "status": "Success",
        },
    }
    await setup(hass, config_entry)

    assert hass.states.get(eid(hass, "sensor", "power_source")).state == "battery"
    assert hass.states.get(eid(hass, "sensor", "feeding_status")).state == STATE_UNKNOWN
    plan = hass.states.get(eid(hass, "sensor", "feed_plan"))
    assert plan.state == "3"
    assert len(plan.attributes["slots"]) == 3

    nxt = hass.states.get(eid(hass, "sensor", "next_feeding"))
    assert nxt.state == "2026-11-10T06:30:00+00:00"  # Tue 07:30 local
    assert nxt.attributes["portions"] == 2

    last = hass.states.get(eid(hass, "sensor", "last_feed_time"))
    assert last.state == "2026-11-09T19:15:00+00:00"  # feeder time is local, not UTC
    assert last.attributes["status"] == "Success"
    assert hass.states.get(eid(hass, "sensor", "last_feed_portions")).state == "1"
    today = hass.states.get(eid(hass, "sensor", "portions_today"))
    assert today.state == "3"
    assert today.attributes["state_class"] == "total"
    assert today.attributes["last_reset"] == dt_util.start_of_local_day().isoformat()
    assert today.attributes["unit_of_measurement"] == "portions"  # translated unit

    assert hass.states.get(eid(hass, "binary_sensor", "fault")).state == "on"
    assert hass.states.get(eid(hass, "binary_sensor", "out_of_food")).state == "on"
    assert hass.states.get(eid(hass, "binary_sensor", "stuck_grain")).state == "off"
    assert hass.states.get(eid(hass, "binary_sensor", "low_battery")).state == "on"


@pytest.mark.parametrize("power", ["dc", "dc_and_battery"])
async def test_low_battery_bit_on_mains_is_not_a_fault(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_ble_device: MagicMock,
    mock_device: MagicMock,
    power: str,
) -> None:
    mock_device.snapshot.return_value |= {"power_source": power, "fault_code": 0x10}
    await setup(hass, config_entry)
    assert hass.states.get(eid(hass, "binary_sensor", "fault")).state == "off"
    assert hass.states.get(eid(hass, "binary_sensor", "low_battery")).state == "off"
    expected = "mains" if power == "dc" else "mains_and_battery"
    assert hass.states.get(eid(hass, "sensor", "power_source")).state == expected


async def test_sensor_values_missing(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_ble_device: MagicMock,
    mock_device: MagicMock,
) -> None:
    mock_device.snapshot.return_value = {"last_feed_result": {"timestamp": "not a time"}}
    await setup(hass, config_entry)
    for key in ("power_source", "feeding_status", "next_feeding", "last_feed_time", "feed_plan"):
        assert hass.states.get(eid(hass, "sensor", key)).state == STATE_UNKNOWN, key
    assert hass.states.get(eid(hass, "binary_sensor", "fault")).state == STATE_UNKNOWN
    assert hass.states.get(eid(hass, "binary_sensor", "low_battery")).state == STATE_UNKNOWN


async def test_last_feed_without_timestamp(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_ble_device: MagicMock,
    mock_device: MagicMock,
) -> None:
    mock_device.snapshot.return_value = {"last_feed_result": {"portions": 1}}
    await setup(hass, config_entry)
    assert hass.states.get(eid(hass, "sensor", "last_feed_time")).state == STATE_UNKNOWN
    assert hass.states.get(eid(hass, "sensor", "last_feed_portions")).state == STATE_UNKNOWN


# --- Feeding event and schedule calendar -------------------------------------------


async def test_feeding_events_fire_once(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_ble_device: MagicMock,
    mock_device: MagicMock,
    freezer: FrozenDateTimeFactory,
) -> None:
    freezer.move_to(datetime(2026, 11, 9, 20, 30, tzinfo=dt_util.get_default_time_zone()))
    # History sent on connect: older than 10 minutes before setup, so not news.
    mock_device.feed_records = [_record(5)]
    await setup(hass, config_entry)
    entity_id = eid(hass, "event", "feeding")
    assert hass.states.get(entity_id).state == STATE_UNKNOWN

    (on_records,) = mock_device.subscribe_feed_records.call_args.args
    seen: list[str] = []
    hass.bus.async_listen(
        "state_changed",
        lambda e: seen.append(e.data["new_state"].attributes.get("event_type"))
        if e.data["entity_id"] == entity_id
        else None,
    )
    on_records([_record(25, 2), _record(26, 0, 0x04, scheduled=True)])
    await hass.async_block_till_done()
    assert seen == ["fed", "feeding_failed"]
    state = hass.states.get(entity_id)
    assert state.attributes["trigger"] == "scheduled"
    assert state.attributes["out_of_food"] is True
    assert state.attributes["portions"] == 0

    on_records([_record(25, 2)])  # re-sent history
    await hass.async_block_till_done()
    assert len(seen) == 2


async def test_feeding_event_does_not_refire_after_restart(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_ble_device: MagicMock,
    mock_device: MagicMock,
) -> None:
    newest = datetime(2026, 11, 9, 20, 26, tzinfo=dt_util.get_default_time_zone())
    mock_restore_cache(
        hass,
        [
            State(
                "event.du_w11b_e6c00709a3d3_feeding",
                "2026-11-09T19:26:05+00:00",
                {"event_type": "fed", "feed_time": newest.isoformat()},
            )
        ],
    )
    mock_device.feed_records = [_record(27), _record(26), _record(25)]
    await setup(hass, config_entry)
    state = hass.states.get(eid(hass, "event", "feeding"))
    assert state.attributes["feed_time"].startswith("2026-11-09T20:27")  # only the new one


async def test_schedule_calendar(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_ble_device: MagicMock,
    mock_device: MagicMock,
    freezer: FrozenDateTimeFactory,
) -> None:
    await hass.config.async_set_time_zone("Europe/Warsaw")
    freezer.move_to(datetime(2026, 11, 9, 9, 0, tzinfo=dt_util.get_default_time_zone()))  # Mon
    mock_device.snapshot.return_value |= {
        "feed_plan_slots": [
            {"weekdays": ["mon", "tue"], "time": "08:00", "portions": 1, "enabled": True},
            {"weekdays": ["mon"], "time": "18:30", "portions": 2, "enabled": True},
            {"weekdays": ["mon"], "time": "12:00", "portions": 2, "enabled": False},
        ]
    }
    await setup(hass, config_entry)
    entity_id = eid(hass, "calendar", "feeding_schedule")
    state = hass.states.get(entity_id)
    assert state.attributes["message"] == "Feeding: 2 portions"
    assert state.attributes["start_time"] == "2026-11-09 18:30:00"

    response = await hass.services.async_call(
        "calendar",
        "get_events",
        {
            ATTR_ENTITY_ID: entity_id,
            "start_date_time": "2026-11-09T00:00:00",
            "duration": {"days": 2},
        },
        blocking=True,
        return_response=True,
    )
    events = response[entity_id]["events"]
    assert [(e["start"], e["summary"]) for e in events] == [
        ("2026-11-09T08:00:00+01:00", "Feeding: 1 portion"),
        ("2026-11-09T18:30:00+01:00", "Feeding: 2 portions"),
        ("2026-11-10T08:00:00+01:00", "Feeding: 1 portion"),
    ]


# --- Toys ------------------------------------------------------------------------


@pytest.fixture
def toy(mock_device: MagicMock) -> MagicMock:
    from custom_components.petnetizen_ble.device import NetizenBLEDevice

    real = NetizenBLEDevice(ADDRESS, device_type="tc02", ble_name="Du-TC02_E6C00709A3D3")
    mock_device.device_type = "tc02"
    mock_device.features = real.features
    mock_device.model = real.model
    mock_device.dispenses_food = False
    mock_device.supports.side_effect = real.supports
    return mock_device


@pytest.mark.usefixtures("entity_registry_enabled_by_default")
async def test_tc02_entities(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_ble_device: MagicMock,
    toy: MagicMock,
) -> None:
    toy.snapshot.return_value = {
        "tc02_volume": 20,
        "tc02_color_r": 10,
        "tc02_color_g": 20,
        "tc02_color_b": 30,
        "tc02_auto_countdown_remaining": 5,
        "tc02_sound_effect": 6,
        "tc02_led_color": 9,  # not a known colour
    }
    await setup(hass, config_entry)
    assert hass.states.get(eid(hass, "sensor", "tc02_auto_countdown_remaining")).state == "5"

    volume = eid(hass, "number", "tc02_volume")
    assert hass.states.get(volume).state == "20.0"
    assert hass.states.get(volume).attributes["max"] == 30  # as in the app
    await call(hass, "number", "set_value", volume, value=25)
    toy.set_toy_value.assert_awaited_once_with("tc02_volume", 25)

    sound = eid(hass, "select", "tc02_sound_effect")
    assert hass.states.get(sound).state == "kitten"
    assert hass.states.get(eid(hass, "select", "tc02_led_color")).state == STATE_UNKNOWN
    await hass.services.async_call(
        "select", "select_option", {ATTR_ENTITY_ID: sound, "option": "bird"}, blocking=True
    )
    toy.set_toy_value.assert_awaited_with("tc02_sound_effect", 7)

    # Colour channels are written together.
    await call(hass, "number", "set_value", eid(hass, "number", "tc02_color_g"), value=99)
    toy.set_toy_color.assert_awaited_once_with(10, 99, 30)
    await call(hass, "number", "set_value", eid(hass, "number", "tc02_color_b"), value=2)
    toy.set_toy_color.assert_awaited_with(10, 20, 2)

    toy.set_toy_value.return_value = False
    with pytest.raises(HomeAssistantError) as err:
        await call(hass, "number", "set_value", volume, value=10)
    assert err.value.translation_key == "write_refused"


async def test_tc02_custom_color_numbers_are_disabled_by_default(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_ble_device: MagicMock,
    toy: MagicMock,
) -> None:
    await setup(hass, config_entry)
    entry = er.async_get(hass).async_get(eid(hass, "number", "tc02_color_r"))
    assert entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION


@pytest.mark.usefixtures("entity_registry_enabled_by_default")
async def test_tc02_colour_needs_reported_channels(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_ble_device: MagicMock,
    toy: MagicMock,
) -> None:
    """Without the other two channels, changing one would zero them on the toy."""
    toy.snapshot.return_value = {"tc02_color_r": 10, "tc02_color_g": 20}
    await setup(hass, config_entry)
    with pytest.raises(HomeAssistantError) as err:
        await call(hass, "number", "set_value", eid(hass, "number", "tc02_color_r"), value=1)
    assert err.value.translation_key == "state_unknown"
    toy.set_toy_color.assert_not_called()


def test_every_entity_class_is_in_its_platform_module() -> None:
    """The orphan cleanup keys entities by the platform module they live in."""
    import importlib
    import inspect

    from custom_components.petnetizen_ble import PLATFORMS
    from custom_components.petnetizen_ble.entity import NetizenBLEEntity, _platform_domain
    from homeassistant.helpers.entity import Entity

    found = 0
    for platform in PLATFORMS:
        module = importlib.import_module(f"custom_components.petnetizen_ble.{platform.value}")
        base = importlib.import_module(f"homeassistant.components.{platform.value}")
        for _, cls in inspect.getmembers(module, inspect.isclass):
            if cls.__module__ != module.__name__ or not issubclass(cls, NetizenBLEEntity):
                continue
            assert issubclass(cls, Entity)
            assert _platform_domain(cls) == platform.value
            # The class really is an entity of that platform.
            assert any(b.__module__.startswith(base.__name__) for b in cls.__mro__), cls.__name__
            found += 1
    assert found >= len(PLATFORMS)
