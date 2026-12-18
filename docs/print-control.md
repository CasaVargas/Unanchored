# Pause, resume and stop

The **Printer status** panel in the dashboard has **Pause**, **Resume** and
**Stop print**. They appear after **Monitor** connects.

**None of the three has been sent to a real M5 from this version.** They
were tested against a simulated printer.

## What they send

One MQTT command (type 1008) each, once, after a confirmation:

| Button | Value | Allowed when the printer reports |
|---|---|---|
| Pause | 2 | printing |
| Resume | 3 | paused |
| Stop print | 4 | printing or paused |

- Value 5, and on some firmware value 0, starts the last job again.
  Unanchored never sends either. One analysis of the printer program says 0
  does nothing and 5 restarts. An earlier report saw 0 restart a print. Both
  stay blocked until a real M5 settles it.
- The printer must have reported its print state in the last minute. If it
  has not, Unanchored asks it once and waits up to 1.5 seconds. No answer
  means nothing is sent.
- The printer sends no answer to this command. The panel says "sent once".
  Watch the printer and the print state to see whether it acted.
- Nothing is sent again. Press the button again yourself if nothing happened.

## There is no emergency stop

Stop is a request to the firmware. It can take a while, because the printer
finishes what it has queued. In the firmware source the usual emergency
codes (`M112`, `M410`) do nothing on an M5. **The power switch is the only
fast stop.**

## Cooldown after Stop

With **Send Cooldown after Stop** ticked, Stop is followed by `M104 S0`,
`M140 S0` and `M106 S0`. If one gets no reply, the rest are not sent and the
panel says so. Check the temperatures on the printer.

## Print state stays current

An M5 reports its print state only when it changes. Unanchored now asks for
it again when it is older than a minute, at most once every 20 seconds while
a dashboard page is open. This is a read. Without it the buttons went grey a
minute into a print.

A state Unanchored does not recognise shows as "unknown" and all three
buttons stay disabled. The heat-up phase before a print may be such a state.
One M5 reported 8 (print heating) for the whole heat-up of a LAN-started
print. Unanchored shows it as "heating". The buttons stay disabled until it
reaches 1 (printing), and no new print is sent while it lasts.

## Command form

Two forms of this command are known:

- nested: `{"commandType": 1008, "data": {"value": 4}}`
- flat: `{"commandType": 1008, "value": 4}`

Other tools send both every time, so which one an M5 obeys is not known.
M5-Open's static analysis of one printer program says the printer parses the
flat form, and that `userId` is optional. That is a lead, not a hardware
result. Unanchored sends one. Nested is the default and is what earlier versions
sent. **Testing → Command form** in the panel switches to flat for one page
session, to find out.

## The failure watcher

`tools/watch.py --on-failing pause` uses a separate path with its own rules.
It is not changed here, except that it can no longer send any value other
than 2, 3 or 4.

## Try it without a printer

    python3 experiments/console_lab.py --printing

Open `http://127.0.0.1:4473/` and choose **Monitor**. The simulated printer
starts with a job running.

## Manual checks on a real M5

Use a print you do not mind losing. Stay at the printer.

1. Start a print. **Monitor**. Expect print state "printing" within a few
   seconds, and still "printing" after two minutes.
2. **Pause**, confirm. Note how long the printer takes to pause, and whether
   the state changes to "paused". If nothing happens in 60 seconds, set
   **Testing → Command form** to flat and press **Pause** again. Note which
   form worked.
3. **Resume**, confirm. Expect printing to continue.
4. During heat-up of a new print, note what print state shows and whether
   **Stop print** is enabled.
5. **Stop print** with Cooldown ticked, confirm. Note how long the printer
   takes to stop. Expect the state "ended" and both temperature targets at 0.
6. Watch for one minute. The job must not start again.
7. With the printer idle, check that all three buttons are disabled.
