# Live tuning

The dashboard served by `Slice.command` has a **Live tuning** panel. It
appears after **Monitor** connects.

**None of these commands has been sent to a real M5.** The panel was tested
against a simulated printer.

## What it sends

| Control | Sends | Needs |
|---|---|---|
| Set speed | `M220 S<percent>` | 10 to 300 % |
| Set flow | `M221 S<percent>` | 50 to 150 % |
| Enable babystep | nothing | A confirmation. Lasts 5 minutes |
| Nozzle closer, Nozzle further | `M290 Z<step>` | Babystep enabled |
| Save to printer | `M500` | A confirmation every time. Refused during a print |
| Reset total | nothing | |

- The firmware source does not limit speed or flow. Liberator does, before
  sending.
- Babysteps are 0.005, 0.01, 0.02 or 0.05 mm. The firmware source allows
  2 mm in one command. Liberator sends at most 0.05.
- Speed, flow and babystep work during a print. That is what they are for.
- Each line is sent once. A lost reply is reported and nothing is sent again.

## What the numbers mean

**Z babystep this session** is the sum of the steps Liberator sent and the
printer answered. It is not read from the printer. It starts at 0 when the
dashboard server starts. A step with no reply is not counted, and the panel
says the total may be off by one step.

**Not saved** shows after any step until **Save to printer** succeeds. In
the firmware source a babystep also changes the probe Z offset in memory, so
it is lost at power-off unless saved. That link is not confirmed on hardware.

**Printer reports** shows three raw numbers from the printer's own status
reply: a Z value, a speed and a fan value. One real M5 sent them when idle
(Z value 0). Their units and meaning are not confirmed. Liberator asks for
them again after each command it sends. Whether the Z value follows a
babystep is the main thing to check on hardware.

`M851` cannot be read on a real M5. Its reply is cut after 10 characters. So
there is no Z offset read-out.

## Saving

**Save to printer** sends `M500`. It stores every setting now in the
printer's memory. That includes the bed mesh and probe calibration, not only
the Z change. The confirmation says so. Nothing else in Liberator sends
`M500`.

## Try it without a printer

    python3 experiments/console_lab.py

Open `http://127.0.0.1:4473/` and choose **Monitor**.

## Manual checks on a real M5

Idle printer first. Stay at the printer.

1. **Monitor**. Note the "Printer reports" line.
2. **Set speed** to 100. Expect "Sent M220 S100" and no change.
3. Type 400 in Speed. Expect a refusal and nothing sent.
4. Home the printer from the Move panel.
5. **Enable babystep**, confirm. Step 0.05. Press **Nozzle further +** four
   times. Expect the total to read +0.2 mm and "not saved". Check whether
   the Z value in "Printer reports" changed, and by how much.
6. Press **Nozzle closer −** four times. Expect the total to read 0.
7. Do not press **Save to printer** unless you want to keep the change.
   Press it once and cancel. Expect the warning about the mesh.

During a print of something you do not mind losing:

8. **Set speed** to 50. Expect the print to slow within a few seconds. Set
   it back to 100.
9. **Set flow** to 95, then back to 100.
10. During the first layer, one **Nozzle further +** of 0.02. Expect a
    slightly thinner line.
11. Press **Save to printer**. Expect a refusal while printing.

Power the printer off and on afterwards to drop any unsaved change.
