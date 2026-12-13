# Bed levelling

The dashboard served by `Slice.command` has a **Bed levelling** panel. It
appears after **Monitor** connects.

**Levelling has not been started on a real M5 from Unanchored.** The panel
was tested against a simulated printer.

## What it does

**Level bed…** asks for a confirmation, then sends one MQTT command (type
1007) to the printer. Raw `G29` is never sent.

Per the firmware source, the printer then heats, homes and probes 49 points.
It always saves the new mesh over the old one. The old mesh cannot be
brought back. Unanchored has no stop for it. Use the printer's screen or the
power switch.

- Refused while a print runs, is paused, or the print state is unknown.
- Sent once. The printer sends no reply to this command, so a missing reply
  cannot be told apart from a lost command. Nothing is sent again.
- While levelling runs, the Move, Temperature and Live tuning panels refuse
  to send. Reads in the Console still work.

## Progress

Progress comes from the printer's own notices: a point count out of 50, one
centre probe plus the 7 × 7 grid. This follows another project's protocol
notes. It has not been seen on this printer.

- No count after 90 seconds: the panel says to check the printer.
- **Levelling is over** clears Unanchored's own state after you have checked
  the printer. It sends nothing. Without it, a silent run blocks the other
  panels for 30 minutes.
- "Finished" means the last point was reported. The printer may still be
  moving or cooling for a short time.

When idle, the panel shows the printer's own "levelled" flag from its status
reply. One real M5 reported it as levelled.

## No mesh view

A real M5 cuts G-code replies to 32 bytes, so the mesh (`M420 V`) cannot be
read. There is no heat map, history or comparison. See
[console.md](console.md).

## Try it without a printer

    python3 experiments/console_lab.py

Open `http://127.0.0.1:4473/` and choose **Monitor**. The simulated run
takes about 13 seconds.

## Manual checks on a real M5

This replaces the saved mesh. Do it when you would level anyway. Clear,
clean bed. Idle printer. Stay at the printer.

1. **Monitor**. Expect "Printer reports: levelled" or "not levelled".
2. **Level bed…** and cancel. Expect nothing to happen.
3. **Level bed…** and confirm. Expect the printer to start within a few
   seconds. Note whether it heats first and to what temperatures.
4. Watch the panel. Note whether "Point N of 50" appears, whether it keeps
   pace with the probing, and the highest number shown.
5. While it runs, press **Home all**. Expect "Levelling is running" and no
   change at the printer.
6. Note the total time and whether the panel says "finished" when the
   printer stops.
7. If no progress ever appears, wait for the printer to finish, then press
   **Levelling is over**.
8. Print a first layer to judge the new mesh.
