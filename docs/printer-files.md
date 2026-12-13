# Files on the printer

The dashboard can ask the printer which G-code files it holds, and start
one of them. This is the **Files on the printer** panel. It appears after
**Monitor** is subscribed.

**None of this has run on a real M5.** The message shapes come from
community notes that did not say which printer model they were seen on. It
is tested against the simulator only. Treat the first real use as an
experiment and stand next to the printer.

## List

**List onboard** and **List USB** each send one request (MQTT 1009, value 1
for onboard, 0 for USB). It is a read and is allowed during a print.

- The panel shows each file's name and date as the printer reports them.
- If no answer comes within six seconds, the panel says so. The request is
  not sent again. An empty or missing storage may give no answer.
- Only the first reply is read. Whether a long list comes in pages is
  unknown.
- Entries without a usable path are dropped. At most 200 are kept.

## Print a stored file

Press **Print…** on a file, type `PRINT`, then **Start print**. Unanchored:

1. Checks the file is in a list this printer sent in the last ten minutes.
2. Checks the printer reported that it is idle. Unknown counts as not idle.
3. Sends the file request (MQTT 1010) once.
4. Waits up to six seconds for the printer's own notice (MQTT 1044) naming
   the same file.
5. Only then sends start (MQTT 1008 value 1, with the file path) once.

If the notice does not come, or names another file, start is not sent. The
panel says the file request was sent once. Check the printer's screen.

The printer does not answer the start command. The panel says "Start sent
once" and nothing more. Watch the printer. Pause and Stop are in the print
controls. There is no emergency stop: use the power switch.

Start is refused, with nothing sent, when:

- the word is not `PRINT`,
- the file is not in a recent list from this printer,
- the printer is printing, paused, or its state is unknown,
- bed levelling is running.

Nothing is retried. A second press sends a second request, so check the
printer before pressing again.

## What is not here

- No delete. A delete command (MQTT 1032) is known by name only.
- No upload from the file library to the printer yet.
- No preview picture or print time for printer files.

## Unknown

- Whether a real M5 answers 1009 at all through the local broker, and in
  what shape.
- Whether 1010 alone makes the printer move or heat.
- Whether the 1044 notice names the same path that was asked for. If it
  names a staging copy, Unanchored will refuse to start. That is the safe
  failure.
- Which form of the start command a real M5 obeys. Unanchored sends the flat
  form with `printMode` 1 and the file path.
- Where a file sent with "upload without start" lands, and whether the list
  shows it.

## Manual checks on an M5

Clear the bed. Stay at the printer. Know where the power switch is.

1. Start **Monitor**. Wait for temperatures.
2. Press **List onboard**. Note whether files appear, or the "did not
   answer" text. Compare with the printer's own screen.
3. Put a USB stick with one small G-code file in the printer. Press **List
   USB**. Note the result.
4. During a print started from the printer's screen, press **List onboard**.
   The print must not be disturbed.
5. With the printer idle, press **Print…** on a small file. Type `print` in
   lower case. **Start print** must stay disabled.
6. Type `PRINT` and press **Start print**. Note the panel text. Note what
   the printer does and how long it takes.
7. If it started, press **Print…** on another file and confirm. Expect
   "Not sent" because the printer is no longer idle.
8. Use **Stop** in the print controls, or the printer's screen, to end the
   test print.
9. If the panel said "did not confirm the file", check the printer's screen
   for a selected file or a prompt. Report what it shows.
