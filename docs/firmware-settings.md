# Firmware settings

The **Firmware settings** panel changes one printer setting at a time from
a short list, and can save. It appears after **Monitor** is subscribed.

**None of this has run on a real M5 from this panel.** It is tested against
the simulator only.

## There is no reading

A real M5 cuts its replies to 32 bytes over the local broker. `M503` and
`M851` end before the values. So the panel cannot show the printer's
current settings, and it does not try.

On a printer the owner rooted, the **Read from printer** panel next to this
one reads the whole reply over SSH instead. See [Rooted M5](rooted-host.md).

Every value sent is one you typed. No value is ever taken from a printer
reply. The panel shows only what was sent and answered in this session.

## What can be changed

| Setting | Command | Range |
|---|---|---|
| Probe Z offset | `M851 Z` | -2 to 2 mm |
| Linear advance K | `M900 K` | 0 to 2 |
| Max speed X, Y | `M203 X`, `M203 Y` | 10 to 250 mm/s |
| Max acceleration X, Y | `M201 X`, `M201 Y` | 100 to 2500 mm/s² |

The speed and acceleration ranges are the legacy ceilings from the
published firmware. The 600 mm/s mode (`M4899 T3`) has higher ceilings.
This panel does not go above the legacy ones.

Anything else stays where the [safety table](safety.md) puts it. `M502`
(factory defaults), steps per mm, PID and driver currents are not offered
here.

## How a change is sent

1. Pick a setting, type a value, press **Set…**.
2. Unanchored checks the range and shows the exact command and a warning.
3. After you confirm, the command is sent once.
4. The panel says the printer answered, or that no reply came. It is never
   sent again by itself.

A change is refused, with nothing sent, unless the printer reported that it
is idle. Unknown counts as not idle. It is also refused while levelling runs.

**Probe Z offset replaces the current value.** The current value cannot be
read, and earlier babysteps are overwritten. A wrong value can press the
nozzle into the bed. For small corrections use babystep in
[live tuning](tuning.md) instead. Watch the first layer after any change.

## Save

A change lasts until the printer restarts. **Save to printer…** sends
`M500` after a confirmation. It stores every setting now in the printer's
memory, including the bed mesh, not only the values changed here.

## Backup

Each confirmed write is appended to `data/settings-log.jsonl` on this
computer: the time, the model, the command, whether the printer answered,
and the start of its reply. The log has no serial number or key. It is the
only record of earlier values, so note the old value yourself when you know
it from the printer's screen.

## Manual checks on an M5

Clear the bed. Do these with the printer idle.

1. Start **Monitor**. Open **Firmware settings**.
2. Set Linear advance K to the value you already use (0.06 is the M5
   default). Confirm. Note the panel text and the printer's reply in the log.
3. Try Max speed X 400. Expect a refusal and nothing sent.
4. Set Max speed X to 250. Confirm. Note the reply.
5. Start a print from the printer's screen. Try any change. Expect "Not
   sent". Stop the print.
6. Only if you know your probe Z offset from the printer's screen: set
   Probe Z offset to that same value. Confirm. Check the printer's screen
   still shows it.
7. Do not press **Save to printer…** unless you want the current mesh and
   settings stored. If you do, note the reply.
8. Restart the printer. Check on its screen that unsaved changes are gone.
