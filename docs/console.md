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

The dashboard panel itself has only been run against a simulated printer.
The same console code was run once from a script against one real M5 through
the local broker, on 2026-12-13. Results from that run are below.

## Seen on one real M5, local broker

- G-code passes through the local broker. All five reads got a reply.
- The reply arrives on the `command/reply` topic as one message, about 0.1
  seconds after sending.
- A reply is **not** the whole answer. It is a window of 32 bytes, or 64 for
  `M114`. The window includes the printer's queue status (`ok`, a blank line,
  `+ringbuf:1,328,0`), which takes 21 of the 32 bytes. Liberator strips that
  status before showing the reply and keeps the raw text in the report.
- `M114` returned the full position line, every time.
- `M105` returned `ok T:21.99` and nothing more. `M851` returned `echo:M851-O`
  and nothing more, so the Z offset value cannot be read this way.
- Sending `M114` afterwards does not return the rest of an earlier reply. Each
  reply was a fresh window, the same on every repeat.
- Waiting five seconds brought no second message.
- One `M503` was sent from a script as a test. It returned `echo:  G21` in the
  same 32-byte window and nothing more. Four `M114` reads after it returned
  only the position. Long output does not arrive in a larger window, so
  settings and the bed mesh cannot be read over MQTT on this printer.
- `M115` and `M119` each returned text starting `Unknown com`. The shipped
  firmware seems to reject them, unlike the published source. The firmware
  version is therefore still unknown.
- Nozzle and bed temperatures in the monitor did not change during the run.

## Still not known

- Anything about vendor MQTT. That printer's DNS points at the local broker,
  so the vendor run reached nothing.
- Why one other tool reports larger windows for long output. It may depend on
  the firmware version, or on the vendor broker.
- Whether other M5 firmware versions behave the same.

Liberator waits for one second of quiet after the first reply message. It
strips the queue status, then marks a reply whose last line is not `ok` as
probably cut. It waits 10 seconds
for a first reply, then reports "No reply". It never sends a command twice.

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
command topics, and its rules did not apply to the printer at all. The M5
logs in with a user name. Mosquitto applies plain `topic` rules to anonymous
clients only, so the broker dropped every message the printer sent and
delivered none to it. Local monitoring showed "Waiting for M5 notices"
forever. The printer rules are now `pattern` rules, which apply to any login.

**Broker setup → Start broker** rewrites the two rule files for your one
printer and restarts the broker once. That rewrite path has no test. On the
one M5 above the files were edited by hand and reloaded instead.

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
