# Pet Netizen BLE vs the Pet Netizen app

What the app (2.3.6, `assets/json/ble-device-type.json` and its codecs) can do over Bluetooth,
and what this integration (3.3) and the `petnetizen-feeder` library (0.13) cover. Only the
Du-W11B has been tested on hardware; the other models are implemented from the app.

## Summary

| Models | App protocol | Status here |
|---|---|---|
| Du-W10B, Du-W11B, Du-W12B, Du-W15B, Du-F03B, Du-F06, Du-F08B, Du-F09B, Du-F16B | Standard tags 00–19 | **Supported**: everything below except the items marked "not implemented" |
| DU-PD01 (treat dispenser) | Standard tags + 40, 41 | Feeding, schedule and settings as a feeder; **training (40/41) not implemented** |
| Du-TC02 (laser cat teaser) | Standard tags + 50–59 | **Supported**, except the joystick (58) |
| DU-F14B (feeder) | Different tag table (37, 27, 28, 02, 04, …) and frame codecs | **Not supported**: refused at setup with a repair issue |
| DU-CP01B (ball toy) | Different tag table (37, 27, 28, 2F–3E, …) | **Not supported**: refused at setup with a repair issue |
| JK / ALI name prefixes | Same framing, other service UUIDs | Library support; not discovered automatically, untested |

Per-model features (child lock, LED, do not disturb, atmosphere light, auto lock, power source,
blocked-outlet detection) follow the `params` of each model in the app's device list, so a
feeder only gets the entities the app would show for it.

## Standard feeders (tags 00–19)

| Tag | App name | Here |
|---|---|---|
| 00 | name_and_version | Device model and firmware in the device info |
| 02 | up_reset_signal (factory reset) | Library only (`factory_reset()`); no entity, on purpose |
| 03 | heartbeat | Answered by the library |
| 04 | query_mac | Not needed (the address is known) |
| 05 | sync_time | Answered when the feeder asks; also daily, after DST changes, and the **Set clock** button |
| 06 | set_family_id (verification) | Setup, reauthentication and reconfiguration flows |
| 07 | set_feed_plan | `set_feeding`, `remove_feeding`, `set_feeding_schedule` actions |
| 08 | manual_feed | **Feed now** button and `feed` action, with the outcome |
| 09 | feed_state | **Feeding status** sensor |
| 0A | fault | **Fault**, **Out of food**, **Food stuck**, **Food outlet blocked**, **Low battery** |
| 0B / 0C | plan / manual feed report | **Feeding** event, **Last feeding**, **Portions today** |
| 0D | child_lock | **Child lock** switch |
| 0E | power_mode (0 battery, 1 mains, 2 mains + batteries) | **Power source** sensor |
| 0F | led_ctrl | **LED indicator** switch |
| 10 | auto_lock_enable | **Auto lock** switch |
| 11 | query_feed_plan | **Feeding schedule** calendar, **Next feeding**, `get_feeding_schedule` |
| 12 | prompt_sound | **Prompt sound** switch |
| 13 | mood_light | **Atmosphere light** switch |
| 17 / 18 | do_not_disturb status / setting | **Do not disturb** switch and start/end times |
| 19 | long_ring | Switch for unknown models only (no known model's app screen shows it) |
| 60 | set_manufacturer_id | Not implemented (factory use) |

## DU-PD01 extras

| Tag | App name | Here |
|---|---|---|
| 40 | train_count | Not implemented |
| 41 | train | Not implemented |

## Du-TC02 extras

| Tag | App name | Here |
|---|---|---|
| 50 | operation_mode (manual, auto, fun) | **Mode** select |
| 51 | rotation_mode (standard, mild) | **Rotation** select |
| 52 | color_rgb | **Custom color** numbers (disabled by default) |
| 53 | mood_light_mode (single color, color cycle) | **Mood light** select |
| 54 | led_color (7 colors, custom) | **Light color** select |
| 55 | sound_effect (7 sounds) | **Sound** select |
| 56 | playback_frequency (fast, moderate, slow) | **Sound frequency** select |
| 57 | volume (0–30 in the app) | **Volume** number |
| 58 | joystick | Not implemented |
| 59 | auto_mode_countdown (total, remaining) | **Auto mode duration** number, **Auto mode remaining** sensor |

## Not available over Bluetooth

- Battery percentage: no supported model reports one (only the low-battery fault bit).
- Anything the app does through the cloud (accounts, sharing, feeding statistics beyond the
  feeder's own recent history).
