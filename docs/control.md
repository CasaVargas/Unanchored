# Temperature and fan

The dashboard served by `Slice.command` has a **Temperature and fan** panel.
It appears after **Monitor** connects.

**Heating has not been run on a real M5.** The panel was tested against a
simulated printer. The parts it relies on were seen on one real M5: G-code
passes through the local broker, and the printer's notices carry both the
current and the target temperature.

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

There is no fan speed in the printer's notices, so the fan cannot be checked
from the dashboard. Listen to it.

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
