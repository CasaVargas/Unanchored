# Home and jog

The dashboard served by `Slice.command` has a **Move** panel. It appears after
**Monitor** connects.

**No motion command has been sent to a real M5.** The panel was tested against
a simulated printer that answers the way one real M5 answered read commands.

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
nothing. Before a move, Liberator sends one status query (MQTT 1027, a read)
and waits up to 1.5 seconds for the answer. Seen on one real M5: the query
is answered on the `query/reply` path with the state, among other values.
No answer means unknown, and motion is refused.

## How the position is known

A real M5 cuts G-code replies to 32 bytes, so the reply to `G28` cannot show
that homing finished. `M114` does come back whole. So:

1. Homed means a `G28` was acknowledged in this session. `M84`, a lost
   reply, a new monitor session or a restart clears it.
2. After every move Liberator asks for the position with `M114` until two
   reads in a row agree, up to 45 reads after a home and 8 after a jog.
3. Jog stays disabled until that steady position exists.

Not known: whether an M5 answers `M114` while it is still homing, and what
it reports then. If it reports the final position early, Liberator would
show a position before the move ends. The firmware source has its own
must-home check and travel limits, which do not depend on Liberator.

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
3. **Home all**. Read the confirmation. Confirm. Expect the printer to home
   once. Note how long it takes and when the position appears in the panel.
   It must not appear before the printer stops moving.
4. Expect a position near X -1, Y 248.
5. **Enable jog**, confirm. Step 10 mm. Press **Z + up**. Expect the head to
   rise 10 mm and Z to read about 10.
6. Press **X +**. Expect 10 mm to the right and X to read about 9.
7. Press **X −** twice. Expect the first to move back and the second to be
   refused with "outside".
8. **Motors off**, confirm. Expect the motors to release and the panel to
   show "Position unknown". Jog buttons are disabled again.
9. Start a print from the printer's screen, then press **Home all**. Expect a
   refusal and no movement. Cancel the print at the printer.

If the printer moves when the panel says it did not send, or keeps moving
into an end stop, switch it off and report the step.
