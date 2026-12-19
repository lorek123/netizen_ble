# Feeder BLE protocol

This is a description, in our own words, of the Bluetooth protocol that the
[`petnetizen-feeder`](https://github.com/lorek123/petnetizen_feeder) library speaks.
It was worked out from the vendor's Android app and checked against the traffic of a
real Du-W11B. The library is the reference implementation: where this page and the
code disagree, the code wins.

## Devices and GATT layout

A device is recognised by its advertised name. The name prefix selects the GATT
service; every variant has one characteristic to write commands to and one that
sends notifications.

| Name prefix | Service | Write | Notify |
|---|---|---|---|
| `Du-` / `DU-` (most models) | `0000ae30-…` | `0000ae01-…` | `0000ae02-…` |
| `JK` | `0000fff0-…` | `0000fff2-…` | `0000fff1-…` |
| `ALI` | `0000ffff-…` | `0000ff01-…` | `0000ff02-…` |

All UUIDs use the Bluetooth base `-0000-1000-8000-00805f9b34fb`.

The Du-TC02 laser toy uses the standard service and the same frames as the
feeders, with its own commands (see below). The DU-F14B and DU-CP01B use a
different frame format and command table and are not supported.

## Frames

```
command (host → device):       EA  cmd  len  data[len]  00   AE
notification (device → host):  EB  cmd  len  data[len]  chk  AE
```

- `cmd` is one byte; `len` is the number of data bytes.
- Commands carry `00` in the check-byte position, and the devices accept that.
  The check byte of a notification is not verified.
- After a setting is written, the device answers with the same command and the value
  it now holds (measured on the Du-W11B: `EB 0F 01 01` after turning the LED on). An
  answer with another value means the write did not take.
- A notification may be split over several BLE packets. The library joins them
  until the frame is complete (fragments more than 1 s apart are dropped).
- A frame whose length byte does not match its size, or whose header or footer
  is wrong, is rejected, and reading resumes at the next `EB`. Every frame captured
  from the Du-W11B was consistent.

## Session

1. Connect and enable notifications on the notify characteristic.
2. Send the verification code: command `06` with 4 bytes, the 8 hex digits of
   the code (`00000000` unless the device was paired with another code in the
   app). Example: `EA 06 04 00 00 00 00 00 AE`.
3. The device answers `EB 06 01 xx 00 AE`: `01` accepted, anything else refused.
   It then pushes its state on its own (feed history, schedule, settings).
4. Heartbeat `03` (no data) checks that the link is alive; the device answers
   `EB 03 00 00 AE`. A heartbeat the device sends unasked is echoed.
5. When the device sends `05` (for example after a power cut), it wants the
   time; answer with a time sync.

## Commands

Values are one byte unless stated. "Query" means sending the command with no
data; the reply has the same command byte.

| Cmd | Meaning | Data |
|---|---|---|
| `00` | Name and version (query) | reply: 12-byte name, then the firmware version as text |
| `03` | Heartbeat | none |
| `05` | Set clock | `YY MM DD hh mm ss` (year − 2000), local time |
| `06` | Verification code | 4 bytes; reply `01` = accepted |
| `07` | Replace schedule | up to 10 slots of 5 bytes (see below); reply `01` = stored |
| `08` | Feed now | portions (1–15); reply `01` = accepted |
| `09` | Feeding status | `0` idle, `1` feeding, `2` done, `3` failed |
| `0A` | Fault flags | bit field (see below) |
| `0B` | Scheduled feed records | records of 9 bytes, newest first |
| `0C` | Manual feed records | records of 9 bytes, newest first |
| `0D` | Child lock | `0` off, `1` on |
| `0E` | Power source | `0` battery, `1` mains, `2` mains with backup batteries |
| `0F` | Indicator light | `0` off, `1` on |
| `10` | Auto lock | `0` off, `1` on |
| `11` | Schedule (query) | the current slots, 5 bytes each, no count byte |
| `12` | Reminder tone | `0` off, `1` on |
| `17` | Do not disturb, on/off | `0` off, `1` on |
| `18` | Do not disturb, setting | `on start_h start_m end_h end_m` |

### Schedule slot (5 bytes)

```
days  hour  minute  portions  enabled
```

`days` is a bit field: Sunday `0x01`, Monday `0x02`, Tuesday `0x04`,
Wednesday `0x08`, Thursday `0x10`, Friday `0x20`, Saturday `0x40`.
`enabled` is `1` or `0`. Writing `07` replaces the whole schedule, so a change
to one slot means sending all of them.

### Feed record (9 bytes)

```
YY MM DD hh mm ss  dispensed  requested  faults
```

The device keeps a history and pushes it after verification; a new record is
pushed when a feeding finishes. `faults` uses the same bits as command `0A`.

### Fault flags

| Bit | Meaning |
|---|---|
| `0x01` | food stuck in the dispenser |
| `0x02` | food outlet blocked |
| `0x04` | out of food |
| `0x10` | low battery (only meaningful while running on battery) |

## Du-TC02 laser toy

| Cmd | Meaning | Values |
|---|---|---|
| `50` | Operation mode | `0` manual, `1` auto, `2` fun |
| `51` | Rotation | `0` standard, `1` mild |
| `52` | Custom colour | 3 bytes `R G B` |
| `53` | Mood light | `0` single colour, `1` colour cycle |
| `54` | Light colour | `0` white, `1` red, `2` green, `3` blue, `4` yellow, `5` purple, `6` cyan, `7` custom |
| `55` | Sound effect | `1` all, `2` mouse, `3` cat 1, `4` cat 2, `5` plastic bag, `6` kitten, `7` bird |
| `56` | Sound frequency | `1` fast, `2` moderate, `3` slow |
| `57` | Volume | 0–30 |
| `59` | Auto-mode timer | 2 bytes: total minutes, remaining minutes |

## Not covered

- DU-F14B and DU-CP01B: other frame format, not implemented.
- DU-PD01 treat training and the TC02 joystick: not implemented, because the
  commands could not be confirmed on a real device.
