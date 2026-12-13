# Profile studio

The **Profile studio** section of the dashboard answers two questions about
slicer presets:

- Where does each setting in this preset come from?
- What differs between these two presets?

It is read-only. It never writes a preset and never contacts a printer.
Editing and export are a later step.

## Where presets are read from

Only places on this computer, and only the ones that exist:

| Source | What is read |
|---|---|
| Installed OrcaSlicer | The Anker profiles inside the app, and your presets under `~/Library/Application Support/OrcaSlicer/user` |
| Installed PrusaSlicer or SuperSlicer | The Anker vendor bundle and your `print`, `filament` and `printer` preset files |
| Sealed snapshot | Profile exports under `data/<name>/exports/*.tar`, read without unpacking |
| `data/profiles` | Any `.json` presets, `.ini` bundles or folders you copy in |

`data/` is not in git. No profile text is copied into the repository.

## Show values

Pick a source, a type (filament, process or printer) and a preset, then
**Show values**. Each row is a setting, its value, and the preset that set
it. The note above the table shows the chain of parents.

A setting that no preset in the chain sets is not listed. The slicer uses
its built-in default for it. Liberator does not know those defaults.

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
