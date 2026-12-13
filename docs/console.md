# Read-only console

The dashboard served by `Slice.command` has a **Console** panel. It appears
after **Monitor** connects. It sends five G-code reads to the M5 over MQTT
and shows the replies.

| Button | Command | Reports |
|---|---|---|
| Firmware | `M115` | Firmware version and capabilities |
| Position | `M114` | Current position |
| Temperatures | `M105` | Nozzle and bed temperatures |
| Z offset | `M851` | Probe Z offset |
| Endstops | `M119` | Endstop states |

You can also type one of those five. Anything else is shown as "Not sent".
Nothing here moves, heats, saves or changes a setting.

**Untested on a real M5.** The console is built from the published protocol
and firmware source and tested against a simulated printer. The probe below
is how you find out what your printer does.

## What is not known yet

- Whether an M5 answers G-code at all through the **local** broker.
- Which topic the reply arrives on. Liberator listens on the notice topic and
  on two reply topics.
- Whether a reply ends with `ok`, and whether long replies arrive whole.
  Liberator waits for one second of quiet, then marks a reply without a final
  `ok` as possibly cut.
- How long a reply takes. Liberator waits 10 seconds, then reports "No reply".
  It never sends a command twice.

## The probe

**Run probe and save report** sends the five reads once each, after you
confirm, and writes the result to `data/reports/console-probe-<time>-<broker>.json`.

The report holds the broker used, each command, whether a reply came, whether
it looked complete, the time taken and the reply text. It holds no serial
number, address, key or account detail. Fields that look like a serial or
UUID in the reply text are removed. Read the file before you share it.
`data/` is not committed to git.

## Local broker

A broker set up before this console existed only allowed the notice and
command topics. **Broker setup → Start broker** now adds the reply topics for
your one printer and restarts the broker once.

## Try it without a printer

    python3 experiments/console_lab.py

This serves the dashboard on `127.0.0.1:4473` with a simulated M5. Choose
**Monitor**, then use the console. Reports go to a temporary folder.

## Manual checks on a real M5

Run on an idle, cold M5 with a clear bed and a hand near the power switch.
The five reads do not move or heat anything per the firmware source, but the
shipped firmware is unverified.

1. Choose **Vendor MQTT · Internet**, then **Monitor**. Wait for "Subscribed".
2. Press **Firmware**. Expect a `FIRMWARE_NAME` line. Note whether it ends with `ok`.
3. Press **Position**, **Temperatures**, **Z offset**, **Endstops**. Expect one
   short reply each. Temperatures should match the printer screen.
4. Type `M104 S200` and press **Send**. Expect "Not sent". The nozzle target
   on the printer screen must stay at 0.
5. Press **Run probe and save report**. Expect "5 of 5 answered".
6. Watch the printer during all of this. Nothing should move, heat or beep.
   The print state in **Printer status** should not change.
7. **Disconnect monitor**. If you use the local broker: **Broker setup →
   Start broker**, choose **Local MQTT**, **Monitor**, and run the probe
   again. "0 of 5 answered" here means G-code does not pass through the local
   broker. That is a useful result.
8. Open both files in `data/reports/`. Check that no serial number or address
   appears. Keep them. Later slices depend on what they show.

If any step moves or heats the printer, switch it off and report the step.
