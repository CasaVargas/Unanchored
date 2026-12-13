# Console and macros

The dashboard served by `Slice.command` has a **Console** panel. It appears
after **Monitor** connects. It sends G-code lines to the M5 over MQTT and
shows the replies.

Five buttons send reads:

| Button | Command | Reports |
|---|---|---|
| Firmware | `M115` | Firmware version and capabilities |
| Position | `M114` | Current position |
| Temperatures | `M105` | Nozzle and bed temperatures |
| Z offset | `M851` | Probe Z offset |
| Endstops | `M119` | Endstop states |

You can type any other line. Each line is checked against the table in
[safety.md](safety.md) before anything is sent:

| What the line does | What happens |
|---|---|
| Reads, fan, plain mode changes | Sent |
| Heats, moves, saves (`M104`, `G28`, `G1`, `M500`, ...) | Asks you to confirm that exact line, every time |
| Calibration, drivers, probing, resets (`M502`, `M303`, `G29`, `M92`, ...) | Locked. "Not sent" |
| Over a limit, or not safe now (too hot, outside travel, printing) | Refused |
| Firmware bugs, factory mode, reboot (`M2030`, `M3031`, `M997`, ...) | Never sent |

Each line is sent once. A real M5 returns only the start of each reply. The
log marks replies that look cut. "No reply" means check the printer. Nothing
is sent again.

While bed levelling runs, the console sends only the five reads.

## Unlock

**Unlock…** asks you to type `UNLOCK`. For 15 minutes the locked lines can
be sent. Each one still asks for its own confirmation. **Lock** ends it
early. A restart of the dashboard or a change of printer also ends it.

Unlock does not change the "never sent" list, the limits, or the rule that
motion is refused during a print. It never applies to macros.

## Macros

A macro is a saved list of up to 20 lines, kept in `data/macros.json` on
this computer. Two come built in: one reads position and temperatures, one
preheats the nozzle to a temperature you enter.

- **New…** takes a name, the lines, an optional message and whether to
  always ask before running.
- Saving refuses locked and never-sent lines. A home (`G28`) must be the
  last line, because Unanchored cannot tell when homing ends.
- **Run macro** checks every line first. If one is refused, nothing is
  sent. If any line heats, moves or saves, it asks once, showing all lines.
- Lines are sent one at a time. A lost reply stops the macro.
- Inputs are numbers with a minimum and maximum. Add them by editing
  `data/macros.json`: `"inputs": [{"name": "temp", "label": "Nozzle °C",
  "min": 150, "max": 230, "default": 200}]`, used in a line as `{temp}`.
- A macro with a move needs a known position, so home from the Move panel
  first.

## What has run on hardware

The five reads, heating, fan, home, a Z jog and a babystep were run on one
real M5 from scripts that use the same send path. See the results below and
in [control.md](control.md), [motion.md](motion.md) and
[tuning.md](tuning.md). The typed console, the unlock and macros have only
been run against a simulated printer.

## Seen on one real M5, local broker

- G-code passes through the local broker. All five reads got a reply.
- The reply arrives on the `command/reply` topic as one message, about 0.1
  seconds after sending.
- A reply is **not** the whole answer. It is a window of 32 bytes, or 64 for
  `M114`. The window includes the printer's queue status (`ok`, a blank line,
  `+ringbuf:1,328,0`), which takes 21 of the 32 bytes. Unanchored strips that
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

Unanchored waits for one second of quiet after the first reply message. It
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
4. Type `M104 S200` and press **Send**. Expect a confirmation. Cancel it.
   The nozzle target on the printer screen must stay at 0.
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
9. Type `M92 X100` and press **Send**. Expect "Not sent. Locked".
10. Type `M997`. Expect "Not sent".
11. Press **Unlock…** and type something other than `UNLOCK`. Expect a
    refusal. Do not unlock on hardware unless you mean to send a locked line.
12. Choose the macro **Report position and temperatures** and press **Run
    macro**. Expect two replies and no question.
13. Choose **Preheat nozzle**, enter 150, and cancel the confirmation.
    Expect nothing sent. Run it again and confirm. Expect the nozzle target
    to read 150. Then press **Cooldown** in the Temperature panel.
