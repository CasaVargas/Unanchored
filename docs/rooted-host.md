# Rooted M5: reading the printer directly

Status: **Phase 1 is built** (`tools/rooted.py`, the **Read from printer**
panel on the Settings page). It has been run by hand on one M5, see
[What was tried](#what-was-tried). Phase 2 is research only.

This is an optional mode for owners who have already rooted their M5 with
[M5-Open](https://gitlab.com/M5-Open/m5-open)'s USB factory-mode package.
Unanchored does not root printers, does not ship M5-Open, and does not flash
or change firmware. The [out of scope](pain-points.md#out-of-scope) list
still holds. A stock printer keeps working exactly as it does today.

## Why

Over the local broker, a real M5 cuts every G-code reply to 32 bytes. That
one limit causes several gaps elsewhere in these docs:

- [Firmware settings](firmware-settings.md#there-is-no-reading) cannot show
  the current values, because `M503` and `M851` end before the numbers.
- [Bed levelling](levelling.md) has no mesh view.
- The [console](console.md) marks most replies as cut.

On a rooted printer the Linux board talks to the Marlin motion board over a
plain serial line, `/dev/ttyS5`. Reading there gives the whole reply.

## How the M5 is wired

```
Touchscreen, MQTT, camera, jobs   Linux board (Ingenic X2000), maker_app_sample
        |  G-code over /dev/ttyS5, 1 Mbaud
Motion                             STM32F407 board, Anker Marlin (V8111_V3.2.2 on the test printer)
        |  vendor protocol
Hotend                             small nozzle MCU
```

`maker_app_sample` opens `/dev/ttyS5` at boot and keeps it. Anything else
that reads the port competes with it for the replies.

## What was tried

On 16 December 2026, on one M5 (firmware V3.3.20, M5-Open v0.3.0 Path B),
over Wi-Fi adb, with the printer idle:

1. Reading the port while `maker_app_sample` ran: the app took the replies.
   Only a periodic `echo: DEBUG:…` line came through.
2. `kill -STOP` on `maker_app_sample`, write the lines, read for 3 to 4
   seconds with a `dd bs=512 count=1` loop, then `kill -CONT`. Every reply
   came through whole.

Findings:

| Command | Result |
|---|---|
| `M503` | Full settings: 7×7 mesh (`G29 W I.. J.. Z..`), PID, `M851`, `M906`, `M900`, `M913`, `M914`, and an Anker block (`; anker anlign: z1 z2`) |
| `M114` | Position and step counts |
| `M105` | Nozzle and bed temperatures |
| `M115` | `Unknown command: "M115"`. Anker removed it |

- Each command is answered with `+ringbuf:<n>,328,0` and then `ok`.
- Reads from the port never block. `cat` returns at once, so a reader has to
  poll.
- The screen froze for the few seconds the app was stopped, then carried on.
  The app's state afterwards was `S (sleeping)`, the same as before.
- Later the same day the camera and Connect failed: nothing listened on UDP
  32108. A printer reboot brought the service back. Repeating the paused read
  twice after the reboot did not stop it again, so the cause is unknown. If it
  recurs, check `/proc/net/udp` for port `7D6C`.

## Phase 1: read-only snapshot

The first thing to build. It reads and changes nothing.

**One button, "Read from printer".** It appears only when the printer is
marked as rooted in Printer setup. It sends a fixed list of reads and shows the
results:

- the settings panel filled with the real values (probe Z offset, linear
  advance, speeds, accelerations, PID, currents);
- a mesh view of the 7×7 grid;
- the raw reply, saved on this computer as
  `rooted/settings-<UTC date and time>.txt` in Unanchored's data folder.

**Commands sent:** `M503`, `M114`, `M105`, `M420 V`. Nothing else. The list is
fixed in code, not typed by the user.

**When it is allowed:** only when Monitor reports the printer idle (`ended` or
`idle`), no print is staged, both heater targets are 0, and nothing has moved in the
last 30 seconds.
Otherwise the button is disabled and says why.

**How a read runs**, as one script on the printer:

1. Find the `maker_app_sample` PID. Stop if there is none, or more than one.
2. Start a failsafe in the background: after 6 seconds, `kill -CONT` that PID
   whatever happens.
3. `kill -STOP` the PID.
4. Write the commands, read for at most 4 seconds, and stop reading early
   after the last `ok`.
5. `kill -CONT` the PID, then confirm its state is no longer `T (stopped)`.
6. Print the reply and nothing else.

Never `stty`, `microcom` or anything that changes the port settings: the app
relies on them.

**Transport:** SSH with a key kept in Unanchored's data folder, as
`rooted/id_ed25519` and `rooted/known_hosts`. `ssh` runs with `BatchMode` and
`StrictHostKeyChecking=yes`, so an unknown or changed host key is refused.
Wi-Fi adb on port 5555 has no authentication, so Unanchored never uses it.
The panel appears only when both files exist and `known_hosts` has the
printer's address.

### Setting up a printer

The stock root file system has **no SSH server** (no Dropbear, no `sshd`,
not even `nc`). The owner supplies one. What was done on the test printer:

1. Build a static Dropbear for MIPS32r2 little-endian soft-float with the
   same musl cross compiler M5-Open uses, with password login compiled out
   (`DROPBEAR_SVR_PASSWORD_AUTH 0`). Pass `AR` and `RANLIB` for the cross
   compiler, or the link fails to find `libtomcrypt.a`. Version 2025.88, 525 KB.
2. Over adb, copy it to `/usr/data/m5open/dropbearmulti`, make a host key with
   `dropbearmulti dropbearkey -t ed25519`, and put the public half of
   `rooted/id_ed25519` in `/usr/data/m5open/keys/authorized_keys`.
3. Start it from `/usr/data/m5open/autorun.sh`, which M5-Open's init hook runs
   at boot: `dropbearmulti dropbear -r <host key> -D /usr/data/m5open/keys -j -k -p 22`.
4. Connect once by hand so `known_hosts` records the host key.
5. After a reboot shows SSH comes back, create `/usr/data/m5open/disable_wifi_adb`
   to close port 5555. Not before: without either, the only way back in is the
   USB factory path, which would write the stock slot.

Unanchored does not do these steps for the owner.

**What Phase 1 does not do:** send moves, heat, saves or any typed line;
replace the MQTT path for anything; run during a print.

## Phase 2: a proxy, research only

To send any line at any time, including during a print, the port would have to
be shared rather than paused. The idea:

- A small program on the printer opens `/dev/ttyS5` and gives
  `maker_app_sample` a pseudo-terminal in its place, bind-mounted at boot by an
  M5-Open `autorun.sh` hook.
- It passes the app's traffic through and slips Unanchored's lines in between,
  then routes each reply back by its `+ringbuf` sequence number.

Unknowns before any code:

- Whether `+ringbuf` numbers are unique enough to route replies.
- How the app reacts to a reply it did not ask for, or to a late `ok`.
- Whether the app checks that the device is a real UART (`stty` on
  `/dev/ttyS5` already answered "Inappropriate ioctl").
- Timing during a print at 1 Mbaud.

Phase 2 waits until Phase 1 has been used on real printers.

## Open questions

- Does `M420 V` print the mesh in a better form than `M503`?
- Is the `maker_app_sample` name stable across firmware versions?
- Is a stop of a few seconds ever unsafe while idle, for example with a
  heater on? Phase 1 refuses when either target temperature is above 0.

## Sources

- M5-Open v0.3.0, `docs/project-history.md` (board layout, `/dev/ttyS5`) and
  `docs/solder-free-usb-root.md`. Code GPL-3.0, documents CC-BY-SA-4.0.
  Cited, not copied.
- The test above, on the maintainer's printer.
