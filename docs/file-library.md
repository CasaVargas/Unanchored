# File library

The dashboard lists the G-code files kept on this computer in
`data/uploads/`. Files get there in two ways: a slicer uploads them (see
[slicer setup](slicer-setup.md)), or you copy a `.gcode` file into the folder.

The library never contacts a printer. It cannot send or start a file yet.

## What each row shows

- The file name and size.
- Print time, filament length and weight, and layer count. These come from
  the comments the slicer wrote into the file. They are the slicer's
  estimates. A value the slicer did not write is left out.
- The slicer's preview picture, when the file has one. Cura files have none.
- The result of `tools/gcode_check.py`, with the first note or error.
- Whether the file sends `M4899 T3`. Without it the printer keeps its
  legacy 250 mm/s limits. See [print quality](print-quality.md).
- "The slicer asked to print. Not started." when the upload asked to print.

**Open** shows the toolpath in the viewer. **Delete** asks first, then
removes the file and its notes from this computer. Nothing on the printer
changes. There is no undo.

## Which comments are read

| Slicer | Time | Filament | Layers | Picture |
|---|---|---|---|---|
| OrcaSlicer | `total estimated time:` | `total filament length [mm] :`, `total filament weight [g] :` | `total layer number:` | `thumbnail begin` blocks |
| PrusaSlicer | `estimated printing time (normal mode) =` | `filament used [mm] =`, `filament used [g] =` | counted `;LAYER_CHANGE` lines | `thumbnail begin`, `thumbnail_JPG begin` |
| Cura | `;TIME:` | `;Filament used:` in metres | `;LAYER_COUNT:` | none |

Only comment lines are read. PNG and JPEG pictures up to about 150 KB are
shown. Other formats, such as QOI, are skipped. A picture that is not valid
PNG or JPEG data is dropped.

The facts and the check result are saved beside each file as
`<name>.gcode.json`. A file copied in by hand is checked the first time the
list is shown. File names follow the upload rules: `.gcode`, plain
characters, no folders. Other files in the folder are ignored.

## What is verified

The parsers are tested against sample comment blocks written in each
slicer's documented format. They have not been run on files exported from a
real OrcaSlicer, PrusaSlicer or Cura on this project yet. The list, the
picture, Open and Delete were checked in a browser against the lab server.

## Manual checks

No printer is needed.

1. Upload or copy in one file each from OrcaSlicer, PrusaSlicer and Cura.
   Press **Refresh**.
2. Compare time, filament and layers on each row with what the slicer
   showed. Note any row with a missing value.
3. Check the Orca and Prusa rows show a picture. Turn on G-code thumbnails
   in the printer settings if they do not.
4. Check the `M4899 T3` text matches the start G-code of each file.
5. Press **Open** on each. Expect the toolpath.
6. Press **Delete** on one, then Cancel. Expect it to stay. Delete again
   and accept. Expect the file and its `.json` gone from `data/uploads/`.
