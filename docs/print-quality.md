# Print quality on a stock M5 or M5C

Slicer setup, calibration and fixes for common failures, for printers that no
longer have vendor support. Facts marked **firmware** come from the published
eufyMake Marlin source (`eufymake/eufyMake-Marlin` in `sources.lock.json` and
`eufymake/eufyMake-Marlin-M5C` in `extras.lock.json`). Shipped firmware may
differ from that source. Treat these as starting points and confirm on your
printer.

## Machine facts that slicers get wrong

| | M5 | M5C |
|---|---|---|
| Bed (firmware) | 235 × 235 mm, 250 mm tall | 220 × 220 mm, 250 mm tall |
| Highest nozzle target the firmware accepts | 260 °C | 310 °C |
| Highest bed target the firmware accepts | 100 °C | 115 °C |
| Linear advance (`M900 K`) | built in, default K 0.06 | built in |
| Input shaping (`M593`) | not built | not built |
| Arcs (`G2`/`G3`) | built in | built in |

Marlin refuses targets above `MAXTEMP` minus overshoot, so the hotend
and bed rows are hard limits, not recommendations. The stock M5 hotend may
not be rated that high. Keep the M5 at or below the filament maker's range.

**`M4899 T3` matters.** In the published M5 firmware this Anker command selects
S-curve acceleration, the newer pressure advance, and raises the motion limits
from 250 mm/s and 2500 mm/s² to 600 mm/s and 6000 mm/s². The setting is not
saved and resets to the legacy mode at every boot. OrcaSlicer's built-in Anker
profiles and the Ankermgmt PrusaSlicer community profiles send it at the start
of each print. Cura's built-in **AnkerMake M5/M5C** definitions, the Ankermgmt
Cura profile and eufyMake's own PrusaSlicer vendor bundle (0.1.1) do not. With those, add this as the first line of the
printer's start G-code:

    M4899 T3

## Pick a slicer and profile

1. **OrcaSlicer** (recommended). Add printer → **Anker** → M5, M5C or M5 All-Metal
   Hot End, with 0.2, 0.25, 0.4 or 0.6 mm nozzles. It includes process presets
   from 0.05 to 0.40 mm layers and filament presets for PLA, PLA+, Silk, PETG,
   ABS, ASA, TPU, PA, PC, PVA and CF blends.
   Then import a Unanchored preset from [profiles](../profiles/README.md) so the
   upload host is already set.
2. **PrusaSlicer / SuperSlicer / AnkerMake Studio.** Import
   `AMCE_config_bundle.ini` from the Ankermgmt community profiles (backed up in
   the Phase 0 snapshot). Add the Unanchored physical printer from
   [profiles](../profiles/README.md).
3. **Cura.** Use the built-in AnkerMake M5 or M5C definition or the Ankermgmt Cura
   profile, and add `M4899 T3` as described above.

Before sending, run the [G-code check](#check-a-file-before-sending). It catches
the most common wrong-profile mistakes: an M5 file on an M5C, temperatures the
firmware refuses, and a missing `M4899 T3`.

## Calibrate in this order

Calibrate per filament and save the result in a filament preset. OrcaSlicer's
**Calibration** menu generates each test. Unanchored's own
[calibration kit](calibration.md) generates steps 2, 4 and 6 without a
slicer. Its prints are untested on hardware.

1. **First layer.** Clean the PEI plate (dish soap and water, then isopropyl
   alcohol for touch-ups), run **Auto Level** on the printer and print a single
   layer square. If lines are transparent or rough, the nozzle is too close.
   If lines are round and do not touch, it is too far. Adjust Z offset on the
   printer in 0.05 mm steps. Stay within ±0.3 mm of the auto-calibrated value.
2. **Temperature tower.** Choose the coolest temperature with good layer
   bonding and bridges.
3. **Flow rate** (coarse, then fine).
4. **Pressure advance.** Use OrcaSlicer's PA line or tower test. It emits
   `M900 K` for the Marlin flavor. Calibrate after `M4899 T3` has run, which the
   Orca start G-code does, because the firmware uses a different advance
   algorithm in that mode. **Inferred from the source:** K values from generic
   Marlin guides may not transfer.
5. **Retraction** (stringing). Profiles start at 1.5 mm (M5), 0.8 mm (M5C) and
   0.5 mm (All-Metal). Test in 0.2 mm steps. Dry the filament before tuning.
6. **Max volumetric speed.** Orca presets start at 12 mm³/s for PLA and 8 for PETG.
   Lower it if walls go matte or under-extrude at speed.

### Save the results as presets

    python3 tools/filament_preset.py "Brand PLA Black (M5)" --material pla \
      --nozzle-temp 215 --bed-temp 60 --flow-ratio 0.97 \
      --pressure-advance 0.035 --retraction-length 1.2 --max-volumetric-speed 14

This writes an OrcaSlicer preset (JSON) and, where an Ankermgmt base exists, a
PrusaSlicer preset (INI) to `data/presets/`. Each one inherits the stock filament
profile and changes only the values you give. Use `--printer m5c` or
`m5-allmetal` for other machines. Values outside the firmware limits are
refused. Import the JSON in Orca with **File → Import → Import Configs**. Copy
the INI into PrusaSlicer's `filament` configuration folder.

PrusaSlicer only inherits from an installed vendor bundle. If you imported
`AMCE_config_bundle.ini`, add `--prusa-bundle` with the path to that file. The
tool then writes a complete preset built from the matching filament in your
own bundle. Check any preset before importing it:

    python3 tools/preset_lint.py data/presets/*.json data/presets/*.ini

Import into OrcaSlicer and PrusaSlicer has not been tested.

Skip Orca's **input shaping** test. The firmware ignores `M593`. For ringing,
lower outer wall acceleration or speed instead.

## Symptoms and fixes

| Symptom | Likely cause | Fix |
|---|---|---|
| First layer won't stick | Dirty plate, Z too high, cold bed | Clean as above, re-level, lower Z offset by 0.05 mm, PLA bed 60–65 °C, first layer ≤ 50 mm/s, add a brim |
| First layer rough or transparent | Nozzle too close | Raise Z offset by 0.05 mm steps |
| Corners curl or warp | Cooling, drafts, open frame | Brim, bed +5 °C, less fan for the first layers. ABS/ASA: no fan, draft shield or enclosure |
| Stringing, blobs | Wet filament, high temperature, retraction | Dry the spool, lower temperature by 5 °C, retraction test, enable wipe |
| Under-extrusion, clicking extruder | Partial clog, heat creep, too fast | Cold pull or needle at 180 °C, lower volumetric speed, cut ground filament and reload |
| Extrusion stops at the same height every time | Bad G-code | Re-slice with a stock profile and run the G-code check |
| Ghosting or ringing | Speed and acceleration with no input shaping | Lower outer wall acceleration and speed |
| Layer shift | Collision with a curled part, loose belt | Z-hop 0.25 mm (the AMCE notes recommend it when the nozzle scrapes), check belt tension |
| Elephant's foot | First layer squish, bed too hot | Raise Z offset slightly, enable elephant foot compensation |
| Print exceeds bed or crashes on the M5C | M5 profile used | Use the M5C profile (220 mm). The G-code check reports this |
| AI camera misses failures | Low contrast filament, vendor-dependent | Run [local failure detection](failure-detection.md) |

### Clearing a clog (M5)

From the vendor's own guide: heat the nozzle to 180 °C, cut the filament end and
try **Control → Extrude**. If nothing comes out, push the cleaning needle through
the nozzle and extrude by hand until flow is smooth. To swap the nozzle, hold the
heater block at 180 °C with the M6 sleeve and turn the nozzle with the hex key.
If filament has swollen above the nozzle (heat creep), power off and let the
extruder motor cool. A persistent problem points to the throat or the hotend fan.

The M5C has the most reported hotend failures and replacement parts are scarce.
Keep a spare hotend if you can source one.

## Check a file before sending

    python3 tools/gcode_check.py part.gcode              # stock M5
    python3 tools/gcode_check.py part.gcode --model m5c  # M5C
    python3 tools/gcode_check.py part.gcode --json       # full report

The check reads the file locally and never contacts the printer. It exits with 1
when the printer would refuse or crash on the file, for example extrusion
outside the bed, a Z move above 250 mm, a slicer bed size that doesn't match the
model, or a temperature above the firmware limit. Warnings cover a missing
`M4899 T3`, `M593`, a non-Marlin flavor and extrusion before heating. Arcs are
checked at their end points only.

## Sources

- eufyMake support: [first layer not sticking](https://service.eufymake.com/article-description/How-to-Fix-the-Initial-Layer-Is-Not-Sticky-Issue),
  [clogged extruder](https://service.eufymake.com/article-description/How-to-Fix-a-Clogged-Extruder),
  [common M5C issues](https://service.eufymake.com/article-description/Collective-Solutions-to-Solve-Common-M5C-Printer-Issues)
- [OrcaSlicer Anker profiles](https://github.com/SoftFever/OrcaSlicer/tree/main/resources/profiles/Anker) (AGPL-3.0), read at `44305b1`
- [Ankermgmt PrusaSlicer community profiles](https://github.com/Ankermgmt/prusaslicer-ankermake-ce-profiles) (AGPL-3.0), including their z-lift note
- Cura `resources/definitions/ankermake_m5*.def.json` (LGPL-3.0), read at `a1f991b`, and
  [Ankermgmt Cura community profile](https://github.com/Ankermgmt/cura-ankermake-ce-profiles) (LGPL-3.0)
- eufyMake Marlin source: `Configuration.h`, `Configuration_adv.h`, `gcode/anker_gcode/M4200_M4900.cpp`, `module/planner.cpp`
