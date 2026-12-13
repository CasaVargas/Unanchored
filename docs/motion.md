# Home and jog

The dashboard served by `Slice.command` has a **Move** panel. It appears after
**Monitor** connects.

The dashboard panel has only been run against a simulated printer. The same
motion code was run from a script on one real M5 through the local broker,
on 2026-12-13, with the owner at the printer. Results are below.

## Seen on one real M5, local broker

- `G28` homed the printer. A home took about 54 seconds and ran its sequence
  twice: X, Y, then Z at the bed centre, then all of it again.
- The printer parked at X 117, Y 117, Z 2. Not at the X and Y end stops.
- The reply to `G28` came after about 3 seconds, while the printer was still
  moving. It was long, was not cut to 32 bytes, and did not start with the
  usual queue status.
- `M114` was answered during homing, every time, with the position at that
  moment. The position alone repeated between reads while the stepper counts
  still changed. The whole line, counts included, stayed identical only once
  the printer had stopped.
- Unanchored reported the position 60 seconds after sending, about 6 seconds
  after the printer stopped.
- `G90` then `G1 Z12 F600`: `M114` showed Z 12 on the next read, and the
  owner saw the head rise about 10 mm.
- `M84` was accepted and the owner saw the motors release. Unanchored then
  showed the position as unknown.
- Before each step the status query reported the printer idle.

Two mistakes in the first version showed up in the first home and were
fixed before the second: the `G28` reply was not counted as an answer, and
two reads with the same position were trusted while the printer still moved.

Not run on hardware: the dashboard panel itself, X and Y jogs, a move at a
travel limit, a home with a hot nozzle, and the refusal during a print.

## What it sends

| Control | Sends | Needs |
|---|---|---|
| Home all | `G28`, then `M114` reads | A confirmation every time |
| Enable jog | nothing | A confirmation. Lasts 5 minutes |
| Jog buttons | `G90`, one `G1` to an absolute position, then `M114` reads | Jog enabled and a known position |
| Motors off | `M84` | A confirmation every time |

- Steps are 0.1, 1, 10 and 50 mm. X and Y move at 50 mm/s, Z at 10 mm/s.
- A jog is sent as an absolute target worked out from the last known
  position. The target is checked against the model's travel before sending:
  X -1 to 235, Y -5 to 248, Z 0 to 250 mm on an M5.
- All motion is refused while a print runs, is paused, or the print state is
  unknown. The server answers 409 and sends nothing.
- Each line is sent once. A lost reply means: check the printer. Nothing is
  sent again, and the position becomes unknown until you home.
- One move at a time.

## How the print state is known

An M5 reports its print state only when it changes, so an idle printer says
nothing. Before a move, Unanchored sends one status query (MQTT 1027, a read)
and waits up to 1.5 seconds for the answer. Seen on one real M5: the query
is answered on the `query/reply` path with the state, among other values.
No answer means unknown, and motion is refused.

## How the position is known

The reply to `G28` arrives while the printer is still moving, so it cannot
show that homing finished. `M114` comes back whole and is answered during a
move. So:

1. Homed means the printer answered a `G28` in this session. `M84`, a lost
   reply, a new monitor session or a restart clears it.
2. After every move Unanchored reads `M114` about every 3 seconds until three
   reads in a row are identical, stepper counts included. It tries up to 55
   times after a home and 12 after a jog.
3. Jog stays disabled until that steady position exists.

A pause of more than 6 seconds in the middle of a home would look steady too
early. None was seen in two homes. A move sent early would wait in the
printer's queue behind the home. The firmware source has its own must-home
check and travel limits, which do not depend on Unanchored.

## Hot nozzle

With the nozzle at 165 °C or more, the firmware source purges 15 mm of
filament at the bed edge during `G28`. The confirmation says so when the
nozzle is hot or its temperature is unknown.

## Try it without a printer

    python3 experiments/console_lab.py

Open `http://127.0.0.1:4473/` and choose **Monitor**.

## Manual checks on a real M5

Idle, cold printer. Clear bed. Nothing in the path of the head or the bed.
Stay at the printer with a hand on the power switch.

1. **Monitor**. Wait for temperatures. The Move panel shows "Position unknown".
2. Press a jog button. Expect nothing: they are disabled.
3. **Home all**. Read the confirmation. Confirm. Expect the printer to run
   its home sequence twice, about a minute in all. The position must not
   appear in the panel before the printer stops moving.
4. Expect a position near X 117, Y 117, Z 2.
5. **Enable jog**, confirm. Step 10 mm. Press **Z + up**. Expect the head to
   rise 10 mm and Z to read about 12.
6. Press **X +**. Expect 10 mm to the right and X to read about 127.
7. Step 50 mm. Press **X +** until one is refused with "outside". Expect two
   moves and then the refusal, with no movement on the third.
8. **Motors off**, confirm. Expect the motors to release and the panel to
   show "Position unknown". Jog buttons are disabled again.
9. Start a print from the printer's screen, then press **Home all**. Expect a
   refusal and no movement. Cancel the print at the printer.

If the printer moves when the panel says it did not send, or keeps moving
into an end stop, switch it off and report the step.
