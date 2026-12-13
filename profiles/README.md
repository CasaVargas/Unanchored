# Slicer presets

These presets only add the Liberator upload host, `127.0.0.1:4470` (ankerctl's
OctoPrint-compatible API), on top of each slicer's own M5 profiles. They
contain no tuned print settings. To make filament presets from your own
calibration, use `tools/filament_preset.py`. See [print quality](../docs/print-quality.md)
for calibration. They have not been tested in each slicer's import dialog yet.
Report any import problems.

## Two upload hosts

Presets with **direct** in the name point at Liberator's own upload host,
`127.0.0.1:4472`. It keeps the file on this computer and never prints. Paste
the API key from the dashboard into the preset's API key field. The other
presets point at ankerctl on `127.0.0.1:4470`, which sends to the printer.

## OrcaSlicer

`orcaslicer/Liberator M5 0.4 nozzle.json` and `orcaslicer/Liberator M5C 0.4 nozzle.json`
inherit Orca's built-in **Anker M5 0.4 nozzle** and **Anker M5C 0.4 nozzle**.
Add the matching Anker printer once so the system preset exists, then use
**File → Import → Import Configs** and pick the JSON. You can also copy it into
`user/<id>/machine/` in Orca's configuration folder and restart. Select
**Liberator M5 0.4 nozzle** and use **Test** in the connection dialog.
For other nozzle sizes, duplicate the preset and change `inherits`.

## PrusaSlicer, SuperSlicer, AnkerMake Studio

First import the Ankermgmt `AMCE_config_bundle.ini` (see
[slicer setup](../docs/slicer-setup.md)). Then copy
`prusaslicer/Liberator M5 (ankerctl).ini` into the `physical_printer` folder of
the configuration directory (**Help → Show Configuration Folder**) and restart.
If the preset names differ after import, open the physical printer and pick
the M5 preset again.

## Cura

Cura stores the host in the OctoPrint Connection plugin, not in a file. Follow
[slicer setup](../docs/slicer-setup.md#cura-needs-a-plugin) and add `M4899 T3`
to the start G-code.

## Upstream profile sources

| Slicer | Source | License | Backed up |
|---|---|---|---|
| OrcaSlicer | `resources/profiles/Anker` (built in) | AGPL-3.0 | `extras.lock.json` (path-limited export). `slicers.lock.json` adds the 2.5.3 installers and their profiles |
| PrusaSlicer family | `Ankermgmt/prusaslicer-ankermake-ce-profiles` | AGPL-3.0 | Phase 0 snapshot |
| PrusaSlicer (vendor) | `eufymake/eufyMakePrusaSlicer-settings` | AGPL-3.0 | `extras.lock.json` |
| AnkerMake Studio source | `eufymake/eufyMake-PrusaSlicer-Release` | AGPL-3.0 | `extras.lock.json` |
| Cura | `Ankermgmt/cura-ankermake-ce-profiles`, built-in `ankermake_m5*` | LGPL-3.0 (Cura) | Community profile in the Phase 0 snapshot |
