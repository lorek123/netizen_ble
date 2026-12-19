# Pet Netizen BLE – Home Assistant integration

Home Assistant integration for **Pet Netizen / CloudPets / Du** smart pet feeders (and the
Du-TC02 laser cat teaser) over Bluetooth. It works **fully locally: no cloud, no app login,
no account**. Feed on demand, edit the feeding schedule, get an event for every feed (with
the portions actually dispensed), see faults such as an empty hopper, and change the feeder's
settings. Built on the [petnetizen-feeder](https://github.com/lorek123/petnetizen_feeder) library.

## Supported devices

| Model | Kind | Status |
|---|---|---|
| **Du-W10B**, **Du-W11B**, **Du-W12B**, **Du-W15B** | Feeder | Supported (tested on a Du-W11B) |
| **Du-F03B**, **Du-F06**, **Du-F08B**, **Du-F09B**, **Du-F16B** | Feeder | Supported (same protocol, untested) |
| **DU-PD01** | Treat dispenser | Feeding and schedule; treat-training mode is not supported |
| **Du-TC02** | Laser cat teaser | Toy controls (untested on hardware) |
| **DU-F14B**, **DU-CP01B** | Feeder, ball toy | **Not supported**: they use a different protocol. They are not offered during setup, and existing entries show a repair issue |

Which entities a feeder gets follows the Pet Netizen app's own per-model feature list (child
lock, LED, do not disturb, …), matched by the Bluetooth name.

## Installation

### HACS (recommended)

1. In HACS, search for **Pet Netizen BLE** and install it. (Until it is listed in the default
   store: **HACS → ⋮ → Custom repositories**, add `https://github.com/lorek123/netizen_ble`
   with type **Integration**.)
2. Restart Home Assistant.

### Manual

Copy `custom_components/petnetizen_ble/` into your Home Assistant `custom_components/` folder
and restart.

Requires Home Assistant 2026.10 or newer with a Bluetooth adapter or an ESPHome Bluetooth proxy
in range of the feeder.

## Setup

Feeders in range of a Home Assistant Bluetooth adapter or proxy are discovered automatically
and show up under **Settings → Devices & services**: click **Add**. You can also add one with
**Add integration → Pet Netizen BLE** and pick it from the list.

| Field | Description |
|---|---|
| Verification code | Leave `00000000` unless you set a custom code in the Pet Netizen app. If the feeder later rejects the code, Home Assistant asks for it again (**Re-authenticate**). You can change it with **⋮ → Reconfigure**. |

### Options

**Settings → Devices & services → Pet Netizen BLE → Configure**

| Option | Default | Description |
|---|---|---|
| Stay connected | On | Keep the Bluetooth link open, so feeds and changes made on the feeder show up at once. Turn off to free the connection between polls, for example to use the Pet Netizen app (the feeder accepts one connection at a time). Actions then connect on demand, and feed events arrive at the next poll. |
| Poll interval | 60 s | How often the settings and schedule are read (30–3600 s). |

## Entities

| Platform | Entity | Notes |
|---|---|---|
| `button` | Feed now | Dispenses the **Portions** value and reports failures (out of food, food stuck, no answer) |
| `number` | Portions | 1–15, used by Feed now; kept across restarts |
| `event` | Feeding | `fed` or `feeding_failed` for every scheduled and manual feed, with `trigger` (scheduled/manual), `portions` dispensed, `requested`, `out_of_food`, `food_stuck`, `outlet_blocked` |
| `calendar` | Feeding schedule | Scheduled feedings as calendar events |
| `sensor` | Next feeding | Time of the next scheduled feed, with its portions |
| `sensor` | Last feeding / Last feeding portions | Newest feed the feeder reported |
| `sensor` | Portions today | Portions dispensed today (scheduled and manual) |
| `sensor` | Feeding status | Idle / Feeding / Done / Failed |
| `sensor` | Scheduled feedings | Number of feedings; the schedule is in the `slots` attribute (diagnostic) |
| `sensor` | Power source | Mains / Battery / Mains with backup batteries (diagnostic) |
| `binary_sensor` | Fault | Any problem below. As in the app, low battery counts only on battery power |
| `binary_sensor` | Out of food / Food stuck / Food outlet blocked | Fault bits (outlet blocked on Du-F03B only) |
| `binary_sensor` | Low battery | Only meaningful on battery power (diagnostic) |
| `switch` | Child lock, Prompt sound, LED indicator, Atmosphere light, Auto lock, Do not disturb | Models with the feature (configuration) |
| `time` | Do not disturb start / end | Models with do not disturb |
| `button` | Set clock | The clock is also set automatically when the feeder asks, daily, and after DST changes |

**Child lock re-locks itself.** On feeders like the Du-W11B, turning child lock off unlocks the
buttons for a few seconds only; the feeder then locks them again by itself. The Pet Netizen app
behaves the same way. The switch shows the feeder's real state, including when it re-locks.

### Du-TC02 (laser cat teaser)

| Platform | Entity | Values |
|---|---|---|
| `select` | Mode | Manual, Auto, Fun |
| `select` | Rotation | Standard, Mild |
| `select` | Mood light | Single color, Color cycle |
| `select` | Light color | White, Red, Green, Blue, Yellow, Purple, Cyan, Custom |
| `select` | Sound | All in a loop, Mouse, Cat 1, Cat 2, Plastic bag, Kitten, Bird |
| `select` | Sound frequency | Fast, Moderate, Slow |
| `number` | Volume | 0–30 |
| `number` | Auto mode duration | 0–60 min |
| `number` | Custom color red / green / blue | 0–255 (disabled by default; used with Light color → Custom) |
| `sensor` | Auto mode remaining | minutes |

## Actions

The feeder stores up to **10** scheduled feedings (time, days, 1–15 portions, on/off) and
always replaces the whole schedule at once. The single-feeding actions read the current
schedule, change one feeding and write it back.

| Action | What it does |
|---|---|
| `petnetizen_ble.feed` | Feeds now; can respond with `outcome` (`dispensed`, `acknowledged`) and `dispensed` portions. Fails with a clear message if the feeder refuses, does not answer, or reports a failed feed |
| `petnetizen_ble.set_feeding` | Adds a feeding, or changes the one at the same time. Fields you leave out keep their current value (new feeding: every day, 1 portion, enabled) |
| `petnetizen_ble.remove_feeding` | Removes the feeding at a given time |
| `petnetizen_ble.set_feeding_schedule` | Replaces the whole schedule |
| `petnetizen_ble.get_feeding_schedule` | Responds with the schedule |

```yaml
# Feed 2 portions at 07:30 on weekdays
action: petnetizen_ble.set_feeding
data:
  device_id: YOUR_FEEDER_DEVICE_ID
  time: "07:30"
  weekdays: [mon, tue, wed, thu, fri]
  portions: 2

# Pause that feeding, keeping its days and portions
action: petnetizen_ble.set_feeding
data:
  device_id: YOUR_FEEDER_DEVICE_ID
  time: "07:30"
  enabled: false

# Replace everything
action: petnetizen_ble.set_feeding_schedule
data:
  device_id: YOUR_FEEDER_DEVICE_ID
  schedule:
    - time: "08:00"
    - time: "18:30"
      weekdays: [sat, sun]
      portions: 2
```

## Automation examples

Notify when a feed fails (for example, an empty hopper). The trigger has no `to:` and no
`attribute:`: the event entity's state is the time it fired, so this runs on every failure,
also on a second one in a row.

```yaml
triggers:
  - trigger: state
    entity_id: event.du_w11b_a3d3_feeding
    not_from: [unavailable, unknown]  # not when it comes back after an outage
conditions:
  - condition: template
    value_template: "{{ trigger.to_state.attributes.event_type == 'feeding_failed' }}"
actions:
  - action: notify.mobile_app_phone
    data:
      message: >
        The feeder dispensed only {{ trigger.to_state.attributes.portions }}
        of {{ trigger.to_state.attributes.requested }} portions.
```

Feed a snack when you come home, and tell me if it didn't work:

```yaml
triggers:
  - trigger: state
    entity_id: person.me
    to: home
actions:
  - action: petnetizen_ble.feed
    data:
      device_id: YOUR_FEEDER_DEVICE_ID
      portions: 1
    response_variable: fed
  - action: notify.mobile_app_phone
    data:
      message: "Feeder: {{ fed.outcome }}"
```

Remind me when the hopper is empty:

```yaml
triggers:
  - trigger: state
    entity_id: binary_sensor.du_w11b_a3d3_out_of_food
    to: "on"
actions:
  - action: notify.mobile_app_phone
    data:
      message: The feeder is out of food.
```

## How data is updated

The integration keeps a Bluetooth connection to the feeder (see **Options**) and applies what
the feeder pushes as soon as it arrives: feed reports, feeding status, faults, child lock and
power changes. The schedule and settings are also read every poll interval (default 60 s).
After a few missed polls in a row, the entities become unavailable, and they come back when
the feeder answers again. Both are logged once.

## Known limitations

- **DU-F14B** and **DU-CP01B** use a different protocol, which is not implemented.
- DU-PD01's treat-training mode is not supported.
- No model reports a battery percentage over Bluetooth, only "low battery".
- The feeder accepts one Bluetooth connection at a time: while Home Assistant is connected,
  the Pet Netizen app cannot connect (turn off **Stay connected** if you need both).
- The **Feeding** event only covers feeds the feeder reported while Home Assistant could reach
  it; its history holds the last ~10 manual and ~20 scheduled feeds, which are caught up on the
  next connection.
- **Do not disturb** is written as one setting (on/off, start, end). Until the feeder has
  reported all three, the switch and both times refuse changes ("state unknown") rather than
  guess the missing values. Only the Du-W11B has been tested, and it has no do not disturb.
- The **Feeding schedule** calendar names its events in English ("Feeding: 2 portions").
- Schedule actions read the schedule from the feeder right before changing it, so a feeding
  added in the Pet Netizen app since the last poll is kept. If the feeder does not answer, the
  action fails and nothing is written.

## Troubleshooting

- **No feeder found during setup**: check that the feeder is powered and in range, and that
  it appears under **Settings → System → Hardware → Bluetooth**. Close the Pet Netizen app: the
  feeder stops advertising while the app is connected.
- **"Rejected the verification code"**: use the code set in the Pet Netizen app, or
  `00000000` if you never set one.
- **ESPHome Bluetooth proxy**: use ESPHome 2026.10 or newer (older versions failed while
  enabling notifications, `Unknown error (19)` in `start_notify`). The proxy must be active:

  ```yaml
  bluetooth_proxy:
    active: true
  ```

- **Debug logs**: **Settings → Devices & services → Pet Netizen BLE → ⋮ → Enable debug
  logging** covers both the integration and the `petnetizen_feeder` library. Attach the log and
  the **Download diagnostics** file (the address and verification code are redacted) to an issue.

## Removal

1. **Settings → Devices & services → Pet Netizen BLE**, open the feeder, **⋮ → Delete**.
2. To remove the integration completely, uninstall it in HACS (or delete
   `custom_components/petnetizen_ble`) and restart Home Assistant.

The feeder keeps its schedule and settings; it keeps feeding on schedule without Home Assistant.

## Upgrading to 3.4

- The deprecated `petnetizen_ble.set_feed_plan` action is gone: use
  `petnetizen_ble.set_feeding_schedule`, which takes the same fields.
- Home Assistant 2026.10 or newer is required.
- **Portions today** is now a daily total (state class `total`, reset at midnight); its long-term
  statistics start over. **Low battery** moved to the diagnostic entities.

## Upgrading from 2.x to 3.x

3.0 renamed the integration from `netizen_ble` to **`petnetizen_ble`**. Home Assistant cannot
move a device between integrations, so the feeder has to be added again:

1. **Settings → Devices & services → Pet Netizen BLE**: delete the feeder entry.
2. Update **Pet Netizen BLE** in HACS and restart Home Assistant. If a
   `custom_components/netizen_ble` folder is left behind, delete it and restart again.
3. The feeder is discovered again: click **Add**.
4. Update automations: `netizen_ble.set_feed_plan` → `petnetizen_ble.set_feeding_schedule`;
   the manual feed switch → **Feed now** button or `petnetizen_ble.feed`.

## Protocol

EA/AE framing over BLE (service `0000ae30`). [docs/PROTOCOL.md](docs/PROTOCOL.md) describes
the frames and commands. See [PARITY.md](PARITY.md) for what the app can do and what this
integration covers.

## Development

```bash
uv sync --dev          # Python 3.14.2+, pulls Home Assistant's test harness
uv run pytest          # tests in tests/
uv run ruff check custom_components/ tests/
uv run ruff format custom_components/ tests/
```

## License

MIT
