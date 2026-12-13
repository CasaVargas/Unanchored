# Filament spools and the print plan

Two small tools on the dashboard. The spool ledger tracks how much filament
is left. The print plan lines up the next files. Neither starts a print.

**Tested with simulated prints only.** No real print has been deducted from
a spool, and no planned file has been sent to a printer.

## Spool ledger

Add each spool with a name, a material and the weight of filament on it.
One spool is the active one.

- When [print history](history.md) sees a print end, the slicer's filament
  length for that file comes off the active spool. That needs Monitor on,
  and a file in the [file library](file-library.md) with the same name as
  the one printed.
- A finished print takes the whole length. A print that ended early takes
  the share given by its last progress. A print whose end was not seen
  takes nothing.
- These are the slicer's estimates. To correct the ledger, weigh the spool,
  subtract the empty reel, and press **Measure**.
- With no active spool, nothing is deducted.
- **Archive** hides a spool. It stays in `data/spools.json`.

Length and weight are converted with the filament's diameter and density.
Defaults are 1.75 mm and 1.24 g/cm³ for PLA, 1.27 for PETG, 1.04 for ABS,
1.07 for ASA, 1.21 for TPU. One kilogram of PLA is about 335 m.

The ledger is `data/spools.json`. Every deduction is also a line in
`data/spool-log.jsonl`.

Field names follow Spoolman's (`filament.name`, `filament.material`,
`filament.density`, `used_weight`, `remaining_length`, `use_length` and so
on), so a later step can sync with a self-hosted Spoolman. The names are
from memory of its API. **No Spoolman server has been compared or synced.**

## Print plan

The plan is an ordered list of files from the file library. Use **Add to
plan** on a file there.

Getting the next file onto the printer always takes these steps, by you:

1. Tick **The bed is clear and the last print is removed**. The tick lasts
   two minutes and works once.
2. Press **Stage the next file**. That makes it the current job, the same
   as slicing does. Nothing is sent.
3. Press **Connect**, then send and start with the usual confirmation.

Rules:

- Nothing in the plan starts on a timer, when a print ends, or twice.
- Staging is refused without a fresh tick, while a print is running, when
  the file is gone from the library, or when it did not pass the G-code
  check.
- If the active spool looks too short, staging is refused until you confirm
  it anyway. The check uses the slicer's length and the ledger's estimate.
- The tick is cleared when a print starts or ends, and by a restart.
- When Monitor sees a staged print finish, that line becomes "Printed". A
  print that ended early goes back to "Waiting".

The send and start path is the one Unanchored already uses for a sliced
file. **Sending a file that came from another slicer through it has not
been tried on a printer.**

## Not verified

- Deduction after a real print.
- Staging then sending a library file to a real M5.
- Spoolman compatibility.

## Manual checklist for an M5

1. Add your loaded spool. Weigh it if you can and use **Measure**.
2. Upload a small file from your slicer. Press **Add to plan** twice.
3. Press **Stage the next file** without the tick. Expect a refusal.
4. Tick the bed-clear box, wait over two minutes, and stage. Expect a
   refusal.
5. Tick again and stage. Expect "Staged" and the filament note. Check that
   the printer did nothing.
6. Connect, send and start with the usual confirmation. Note whether the
   printer accepts the file.
7. With Monitor on, let it finish. Check the line shows "Printed", the
   second line is next, and nothing started by itself.
8. Check the spool dropped by about the slicer's filament figure.
