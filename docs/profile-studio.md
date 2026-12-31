# Profile studio

The **Profile studio** section of the dashboard answers two questions about
slicer presets:

- Where does each setting in this preset come from?
- What differs between these two presets?

It can also make your own preset from an existing one, and export it for
the slicer. It never contacts a printer and never changes a slicer's own
files.

## Where presets are read from

Only places on this computer, and only the ones that exist:

| Source | What is read |
|---|---|
| Installed OrcaSlicer | The Anker profiles inside the app, and your presets under `~/Library/Application Support/OrcaSlicer/user` |
| Installed PrusaSlicer or SuperSlicer | The Anker vendor bundle and your `print`, `filament` and `printer` preset files |
| Flatpak OrcaSlicer or PrusaSlicer (Linux) | The same files, in the Flatpak's own folder under `~/.var/app` |
| Sealed snapshot | Profile exports under `data/<name>/exports/*.tar`, read without unpacking |
| `data/profiles` | Any `.json` presets, `.ini` bundles or folders you copy in |

On Linux the slicers keep their files under `~/.config` (or `XDG_CONFIG_HOME`).
The Anker profiles are the ones OrcaSlicer copied to `OrcaSlicer/system`, so add
an Anker printer in OrcaSlicer first.

`data/` is not in git. No profile text is copied into the repository.

## Show values

Pick a source, a type (filament, process or printer) and a preset, then
**Show values**. Each row is a setting, its value, and the preset that set
it. The note above the table shows the chain of parents.

A setting that no preset in the chain sets is not listed. The slicer uses
its built-in default for it. Unanchored does not know those defaults.

Problems are reported, not hidden:

- **A parent that is missing** from the source. The values it would give are
  missing from the table.
- **A loop** in the parents.

## Compare

Pick two presets of the same type and press **Compare**. Only settings that
differ are shown, grouped by category. `0.20` and `0.2` count as equal, and
so do a one-item list and its item. A setting one side does not set shows
as "slicer default".

Comparing an OrcaSlicer preset with a PrusaSlicer one works but is rarely
useful: the two slicers name their settings differently.

## Make and edit your own preset

Press **Show values** on a preset. The **Edit as my preset** form appears.

1. Give your preset a name. The default is the old name with "(mine)".
2. Pick a setting, type the new value, press **Change**. Repeat as needed.
   **Back to parent** drops your value so the parent's applies again.
3. Pick M5 or M5C limits and press **Save my preset**.

Your preset inherits from the one you started with and stores only the
settings you changed. It is saved under `data/profiles/mine`. Unanchored
writes nowhere else.

- A save is refused when a nozzle or bed temperature is above the firmware
  limit for the chosen model, or when `tools/preset_lint.py` finds another
  problem. Only temperatures are checked against the firmware.
- Saving again keeps every key already in the file, including ones the
  studio does not know. The old file is copied to `data/profile-backups`
  first. The new file is written beside it, checked, then moved into place.
- A name that already exists in the source is refused.
- Settings with several values, and values over 400 characters such as
  start G-code, cannot be edited here. Edit those in the slicer.

## Export

Exports are written to `data/exports`. Import them from the slicer's own
menu. **No slicer has imported one of these files yet.**

| Button | File | Contains |
|---|---|---|
| Export for OrcaSlicer, on your filament preset | `NAME.orca_filament` | That preset |
| Export for OrcaSlicer, on your printer preset | `NAME.orca_printer` | That preset and all your OrcaSlicer filament and process presets |
| Export PrusaSlicer bundle | `Unanchored presets.ini` | All your PrusaSlicer presets |

The OrcaSlicer files follow the layout OrcaSlicer's own export writes, read
from its source. Your preset still inherits from its parent, so the parent
must exist in the slicer you import into.

The PrusaSlicer bundle is flattened: each preset carries every value from
its parents and no `inherits` line. PrusaSlicer cannot inherit from an
imported bundle. A preset with a missing parent is refused.

## Command line

    python3 tools/profiles.py SOURCE... --kind filament                 # list names
    python3 tools/profiles.py SOURCE... --kind filament --show NAME
    python3 tools/profiles.py SOURCE... --kind process --diff A B

`SOURCE` is a folder, a `.tar` export, a `.json` preset or an `.ini` bundle.
Give several to combine them, for example system profiles and your own.

## How parents are followed

- OrcaSlicer: one parent, named in `inherits`, looked up by name among
  presets of the same type.
- PrusaSlicer: `inherits` can name several parents separated by `;`. They
  apply in order, so a later parent overrides an earlier one. The preset's
  own values come last.

These rules come from reading each slicer's source. No slicer was run to
confirm them. OrcaSlicer and PrusaSlicer are not installed on the build
machine, so this has only seen small made-up presets in tests.

## Manual checks

No printer is needed.

1. Open the dashboard with OrcaSlicer or PrusaSlicer installed, or copy
   some preset files into `data/profiles`. Reload.
2. Pick a filament preset you know. **Show values**. Check the nozzle
   temperature and its "Set by" preset against what the slicer shows.
3. In the slicer, look at a setting with the "changed from parent" mark.
   Check the studio names your preset as its source.
4. **Compare** a preset with a copy where you changed two settings. Expect
   exactly those two rows.
5. Report any preset that shows a missing parent while the slicer opens it
   fine. That means a source folder is not being read.
6. **Show values** on a filament preset. Change the nozzle temperature to
   300 with M5 limits. **Save my preset**. Expect a refusal.
7. Change it to a sane value and save. Expect your preset in the list, with
   "Set by" naming it for that setting.
8. **Export for OrcaSlicer**. In OrcaSlicer use File → Import → Import
   Configs and pick the `.orca_filament` from `data/exports`. Note whether
   it imports, and whether the preset shows your value.
9. Make a printer preset and export it. Import the `.orca_printer` the same
   way. Note the result.
10. With PrusaSlicer presets: **Export PrusaSlicer bundle**, then File →
    Import → Import Config Bundle. Note the result.
