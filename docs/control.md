# Temperature and fan

The dashboard served by `Slice.command` has a **Temperature and fan** panel.
It appears after **Monitor** connects.

The dashboard panel has only been run against a simulated printer. The same
control code was run from a script on one real M5 through the local broker,
on 2026-12-13, with the owner at the printer. Results are below.

## Seen on one real M5, local broker

- `M140 S40`: the target showed in the notices within three seconds. The bed
  went from 22 °C to 40 °C in about 70 seconds.
- `M104 S60`: the target showed within three seconds. The nozzle reached
  60 °C in about 20 seconds and held it.
- A 300 °C nozzle request was refused before sending.
- Cooldown: both targets returned to 0 and both temperatures began to fall.
- `M106 S128` and `M106 S0` were acknowledged. Whether the fan spun is the
  owner's observation, not something Liberator can read.
- Every line was acknowledged with the printer's queue status. `M104` also
  answers `Deal M104`. No line answers with the value it set.

Not run on hardware: the dashboard panel itself, presets, heating during a
print, and vendor MQTT.

## What it sends

| Control | Sends | Confirmation |
|---|---|---|
| Set nozzle | `M104 S<target>` | Yes, unless the target is 0 |
| Set bed | `M140 S<target>` | Yes, unless the target is 0 |
| Heat preset | `M140`, then `M104` | Yes, once, showing both lines |
| Set fan | `M106 S<0 to 255>` | No |
| Cooldown | `M104 S0`, `M140 S0`, `M106 S0` | No |

- A typed value is sent only when you press its **Set** button.
- The confirmation names the printer and shows the exact lines. The server
  sends only those lines. A changed value needs a new confirmation.
- Targets above the model limit are refused before anything is sent: 260 °C
  nozzle and 100 °C bed on an M5.
- Each line is sent once. If no reply comes, the rest of the action is not
  sent, and the panel says so. Nothing is retried.
- Heating works during a print. The firmware runs `M104` and `M140` at once.

## Checking that it worked

A G-code reply from a real M5 is too short to prove anything. After a command,
look at **Printer status**. `21 °C → 200 °C` means the printer reports a
target of 200 °C. If no arrow appears within a few seconds, the printer did
not take the command.

No fan speed was seen in the printer's notices while idle, so the fan cannot
be checked from the dashboard. Listen to it.

## Presets

Presets are stored in `data/heat-presets.json` on this computer. PLA (200/60)
and PETG (240/80) are there until you save your own. **Save as…** stores the
values in the nozzle and bed fields. A preset above the model limit is refused
when saved and again when used.

## Try it without a printer

    python3 experiments/console_lab.py

Open `http://127.0.0.1:4473/` and choose **Monitor**. The simulated printer
heats five times faster than real time.

## Manual checks on a real M5

Idle printer, clear bed, nothing touching the nozzle. Stay at the printer. Keep
a hand near the power switch. Start small.

1. **Monitor** on the broker your printer uses. Wait for temperatures.
2. Set fan to 50 %, **Set fan**. Expect the part fan to spin. Set 0 %. Expect it to stop.
3. Type 40 in Bed, press **Set bed**. Expect a confirmation naming your printer
   and `M140 S40`. Cancel it. Expect no arrow in Printer status.
4. **Set bed** again and confirm. Expect `→ 40 °C` within a few seconds and the
   bed temperature rising.
5. Type 60 in Nozzle, **Set nozzle**, confirm. Expect `→ 60 °C` and a rising nozzle.
6. Type 300 in Nozzle, **Set nozzle**. Expect a refusal and no change on the printer.
7. Press **Cooldown**. Expect both arrows to go and both temperatures to fall.
8. Check the printer's own screen agrees at steps 4, 5 and 7.

If a target appears that you did not set, or Cooldown does not clear the
targets, switch the printer off and report the step.
