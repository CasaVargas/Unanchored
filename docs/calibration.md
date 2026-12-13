# Calibration kit

The calibration kit makes calibration prints as G-code files. It can then
write the result you read off the print into one of your filament presets.

**None of these prints has been run on a real printer.** The start sequence,
the geometry and the speeds are all untested. Watch the first layer with a
hand on the power switch.

Nothing here contacts a printer. Files go to the
[file library](file-library.md), `data/uploads`. You send them yourself.

## The tests

| Test | What it prints | What you read |
|---|---|---|
| Pressure advance: lines | One line per K value. Each line is slow, fast, slow | The line whose width stays even through the fast part |
| Pressure advance: corners | A row of sharp corners, four layers high, one group per K | The group with a sharp corner, no bulge and no gap |
| Max flow tube | A 60 mm round tube, one wall. Every 2 mm of height it prints faster | The height where the wall turns rough, matte or thin |
| Temperature tower | Your own sliced tower, with a temperature change per band | The coolest band with good bonding and bridges |

The first three are Unanchored's own geometry. The temperature tower needs a
tower model you slice yourself and upload to the file library. Unanchored
then writes a new file with one `M104` per band. Your file is not changed.

## What every generated file does

- Sends `M4899 T3` before the first `M900`. The firmware uses a different
  pressure advance in that mode, so K from one mode does not carry over.
- Heats to the temperatures you gave. They are refused above the firmware
  limit for the chosen model.
- Homes, then sends `M420 S1` to use the saved bed mesh. **Not checked on
  hardware.** Run Auto Level first.
- Prints a prime line at the front, then the test.
- Sets K back to the firmware default at the end (0.06 on an M5, 0.05 on an
  M5C, from the published source), turns the heaters off, and lifts.
- Is run through `tools/gcode_check.py`. A file with any finding is not
  written.

Lines are 0.5 mm wide and 0.25 mm high, for the stock 0.4 mm nozzle and
1.75 mm filament. The tests stay at least 10 mm from the bed edge.

`M900 K` from a test is not saved. A restart brings back the saved value.
If you had set your own K with [firmware settings](firmware-settings.md),
restart the printer after a pressure advance test.

## Limits

| Setting | Range |
|---|---|
| Nozzle | 180 °C to the model limit (260 M5, 310 M5C) |
| Bed | 0 to the model limit (100 M5, 115 M5C) |
| K | 0 to 2. Up to 30 lines, or 12 corner groups |
| Line speeds | fast 40 to 250 mm/s, slow 10 to 40 mm/s |
| Flow | 2 to 30 mm³/s, up to 20 steps |
| Tower temperatures | 170 °C to the model limit, 2 to 15 bands |

At 0.5 × 0.25 mm, 24 mm³/s is 192 mm/s.

## Use it

1. Open the dashboard. Find **Calibration kit**.
2. Pick the test and the model. Set the range. Press **Generate**.
3. The file appears in the file library. Send it to the printer the way you
   send any file.
4. Read the print as the note says.
5. Type the line number, group number, band number or height. Pick one of
   your own filament presets. Press **Write to my preset**.

Step 5 needs a preset you made in the [profile studio](profile-studio.md).
It writes:

| Test | OrcaSlicer | PrusaSlicer |
|---|---|---|
| Pressure advance | `enable_pressure_advance`, `pressure_advance` | Refused. Put `M900 K…` in the filament start G-code yourself |
| Max flow | `filament_max_volumetric_speed` | `filament_max_volumetric_speed` |
| Temperature | `nozzle_temperature` | `temperature` |

For the flow tube, the height you type is where the wall fails. Unanchored
stores the step below it. First layer temperature is not changed.

## Command line

    python3 tools/calibration.py pa-line --start 0 --end 0.1 --step 0.005
    python3 tools/calibration.py pa-pattern --model m5c --nozzle 220
    python3 tools/calibration.py flow --start 6 --end 24 --step 2
    python3 tools/calibration.py temp-tower --tower "Tower.gcode" --start 220 --end 190 --step 5

## Not verified

- No generated file has been printed.
- Whether the prime line and start sequence suit the M5 or M5C.
- Whether `M420 S1` is needed or accepted.
- Whether the tube stays on the bed at the higher speeds.
- Layer detection for the temperature tower has only seen synthetic files
  shaped like OrcaSlicer, PrusaSlicer and Cura output.

## Manual checklist for an M5

Use PLA you know prints well. Stay at the printer.

1. Run Auto Level. Clean the plate.
2. Generate **Pressure advance: lines** with the defaults. Open the file in
   the G-code viewer. Check that the lines sit inside the bed.
3. Print it. Watch the prime line and the first test line. Stop if the
   nozzle drags or prints in the air.
4. Note whether the lines differ, and which is best.
5. Generate and print **Pressure advance: corners** around that value.
6. Generate and print **Max flow tube**. Note the height where it fails.
7. Slice a temperature tower model, upload it, generate the tower file and
   print it. Check on the printer screen that the target changes per band.
8. Write one result into your preset. Check the value in the profile studio.
9. Restart the printer after the pressure advance tests.
