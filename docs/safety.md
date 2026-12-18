# Command safety

Unanchored decides whether a command may be sent before anything reaches the
printer. `tools/safety.py` holds the one table. Buttons, macros and the console
all use it, so there is no second path around it.

**None of this has run on a printer.** The rules follow the published firmware
source, listed in [the research](research-printer-management.md). Shipped
firmware may differ. Tests run against the simulator in
`experiments/printer_sim.py`, which proves Unanchored's logic only.

## The five answers

| Answer | Meaning |
|---|---|
| allow | Sent |
| confirm | Sent only after you confirm this exact command |
| unlock | Denied until you unlock the console for the session. Macros can never use the unlock |
| refuse | Not now: over a limit, wrong printer state, or a malformed line |
| never | Not sent under any setting |

## What falls where

| Class | Examples | Why |
|---|---|---|
| allow | `M105`, `M114`, `M115`, `M119`, `M503`, bare `M851`, `M106`, `M107`, `M220`, `M221`, `M104 S0`, `M140 S0` | Reads, the fan, clamped overrides and cooling |
| confirm | `M104`, `M140`, `G28`, `G0`, `G1`, `M290`, `M84`, `M500`, `M501`, `M420 V`, `M851 Z`, `M900 K`, `M4899 T3`, `M203` and `M201` for X and Y inside 10 to 250 mm/s and 100 to 2500 mm/s² | Heats, moves, saves, or may save |
| unlock | `M502`, `M303`, `M92`, `M906`, `M211 S0`, `M302`, `M421`, `G29`, `G36`, `M112` on an M5, `M201` and `M203` outside that range or for Z and E, `M204`, `M205`, any command not in the table | Changes calibration, disables a safety, or is unknown |
| never | `M112` on an M5C, `M2030`, `M3013`, `M3031`, `M2004`, `M997`, `M575`, `M4204`, every `M2000` to `M3999`, MQTT 1008 value 0 and 5, 1011, 1029, 1034 | Firmware bug, factory state, reboot, or restarts a job |

MQTT commands sit in the same table. The file list (1009) and the status
query (1027) are allowed. Levelling (1007), pause, resume and stop (1008
values 2, 3, 4), the stored file request (1010) and start (1008 value 1) need
a confirmation. The file request and start are refused unless the printer
reported that it is idle, and unless they name a file path. See
[files on the printer](printer-files.md).

Commands that save as a side effect say so in the confirmation: `G29` and
MQTT 1007 always save, and `M420 V` saves when the mesh is invalid.

## Limits enforced before sending

| | M5 | M5C |
|---|---|---|
| Nozzle target | 260 °C | 300 °C. The firmware accepts 310. The vendor app stops at 300 |
| Bed target | 100 °C | 115 °C |
| X travel | -1 to 235 mm | -15 to 225 mm |
| Y travel | -5 to 248 mm | -23 to 232.5 mm |
| Z travel | 0 to 250 mm | 0 to 250 mm |
| Extrude | nozzle at 165 °C or more | nozzle at 160 °C or more |

- Speed override `M220` stays between 10 and 300 %. Flow `M221` stays between
  50 and 150 %. The firmware has no limit of its own.
- Babystep `M290` is at most 0.05 mm per command. The firmware allows 2 mm.
  See [tuning.md](tuning.md).
- One extrude command moves at most 100 mm, in relative mode only.
- Feedrates stay inside the legacy limits: 250 mm/s for X and Y, 50 mm/s for Z.
- A move needs a known position. Unanchored knows the position only after a
  home in the same session, read back with `M114`. Motors off or a lost reply
  makes it unknown again. See [motion.md](motion.md).

## Line rules

The printer's reader has quirks that could hide a command inside another, so
these lines are refused:

- more than one line, or more than 63 characters
- anything not starting with `G` or `M`
- any line containing `^`, `#`, `@`, `*` or a comma

## Printer state

Unanchored keeps a believed state. Unknown counts as printing.

- While printing, or when the state is unknown, only reads and live tuning are
  sent: `M220`, `M221`, `M290`, `M104`, `M140`, `M106`, `M107`, `M900`.
- Per the firmware source, most commands sent during a print wait behind
  queued moves and give no reply until they run. Unanchored then reports
  "No reply. Check the printer" and does not send again.

## One command at a time, never resent

`tools/transport.py` sends one command at a time to one verified printer. A
second command while one is in flight is refused. When no complete reply
comes, the result is reported as unknown, because the printer may have acted.
Nothing is retried automatically.

A reply counts as complete only when the answer is followed by the firmware's
`ok` line, after the printer's queue status is stripped. On one real M5 a
reply was a 32 or 64 byte window, so only `M114` came back complete. See
[console.md](console.md).

## There is no emergency stop

In the published M5 firmware `M112` and `M410` do nothing. On an M5C `M112`
halts the printer until a power cycle, so Unanchored never sends it to an
M5C, even with the console unlocked. Unanchored offers no emergency stop
button. Use the power switch.

## The print plan never starts anything

The print plan (`tools/plan.py`) can make a file from the file library the
current job, the same as slicing does. That needs a bed-clear tick from the
user that lasts two minutes and works once, no running print, and a file
that passed the G-code check. It sends nothing. Sending and starting stay
the separate, confirmed steps they were. Nothing is staged or started when
a print ends.

## Where the server listens

The core binds to loopback only, in every mode, including the packaged core
from `tools/serve.py`. The one deliberate exception is `--lan`, used by the
Unraid container. It is off unless you pass the flag. It has only been tested
in unit tests, not on an Unraid server. [unraid.md](unraid.md) is the user
guide. The rules:

- LAN mode needs `UNANCHORED_HOSTS` and an access token of at least 32 characters.
- The token is generated into `<data>/access-token` (mode 0600) if absent.
  Logs say where, never the token.
- Every page and route needs a session, except `/health`, the sign-in page
  `/signin` and its `POST /signin`, and the two upload-host routes
  `/api/version` and `POST /api/files/local`. Sign-in trades the token for an
  HttpOnly, SameSite=Strict cookie.
- The upload-host routes need their API key instead and never need the cookie.
- The Host header must be a listed name or `127.0.0.1`. Other names get 403.
- Dashboard routes keep their Origin and X-Liberator checks.
- Sign-in failures are limited per client address. There is no permanent lockout.
- `X-Forwarded-For` is never trusted.
- Vendor sign-in is off, so a vendor password never crosses the network.
  Camera keys can only be imported. The vendor MQTT source in Monitor, if
  chosen, still connects to the vendor's server.
- Nothing starts, pauses or stops a print without a confirmed user action, as
  everywhere else.

## The simulator

`experiments/printer_sim.py` models an M5 or M5C in memory: limits, homing
rules, the 7 × 7 mesh in both print formats, babystepping, settings in memory
versus saved settings, hidden saves, cut and lost replies, and print control.

    python3 experiments/printer_sim.py
    python3 -m unittest tests.test_safety -v

## Manual checks for a real M5

The table itself sends nothing. The first hardware checklist is in
[console.md](console.md#manual-checks-on-a-real-m5).
