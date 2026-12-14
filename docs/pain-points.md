# 3D printing pain points and Unanchored coverage

A survey from December 2026 of the problems M5 and M5C owners hit, what open
source projects offer for each, and what Unanchored covers. Rows are ordered by
how often the problem comes up in vendor support articles, reviews and
community troubleshooting guides.

**Status:** ✅ covered · 🟡 partial · ❌ open · ⛔ [out of scope](#out-of-scope)

## Owner and vendor-lifecycle problems

| Pain point | Open source answer | Unanchored | Status |
|---|---|---|---|
| Vendor abandoned the line (sales paused 2025, AnkerMake → eufyMake), downloads may disappear | Mirrors of Ankermgmt, eufyMake firmware and profile repos | Phase 0 snapshot. `extras.lock.json` adds M5C firmware, the eufyMake PrusaSlicer vendor bundle, AnkerMake Studio source and OrcaSlicer's Anker profiles. `slicers.lock.json` pins the OrcaSlicer 2.5.3 installers | ✅ |
| Cloud account needed for setup, monitoring and printing | ankerctl (Ankermgmt, Django1982 forks), ankerctl-ng, Go remake | LAN discovery and registry, read-only local telemetry and a direct LAN client. Print execution is still disabled | 🟡 |
| New printer Wi-Fi needs the vendor app over Bluetooth | OpenPolyPrint decoded most of the protocol on an M5C. The session key derivation is still unknown, so no working tool exists | [Research summary](firmware-and-wifi.md#wi-fi-setup-for-a-new-or-reset-printer) and a warning [not to factory reset](firmware-and-wifi.md#do-not-factory-reset). USB-drive printing documented as a fallback that needs no network | 🟡 |
| Sending prints from any slicer | ankerctl's OctoPrint-compatible API | [slicer setup](slicer-setup.md) and ready-made host presets in [profiles](../profiles/README.md) | ✅ |
| Firmware updates offline | eufyMake Marlin release archives (motion controller only). M5-Open describes the full update package and its signature check | Archives preserved. [Research](firmware-and-wifi.md#firmware) and a planned [update package capture](ota-capture.md). No confirmed offline install path | 🟡 |
| Replacement parts scarce, especially M5C hotends | `Ankermgmt/ankermake-m5-hardware` documentation | Hardware repository preserved. Clog and hotend steps in [print quality](print-quality.md) | 🟡 |
| AI failure detection depends on the vendor app and misses low-contrast failures | Obico (AGPL) ML API | [Local failure detection](failure-detection.md): pinned Obico model in Docker scores Unanchored's own camera frames. `tools/watch.py` alerts and can pause or stop through local MQTT. Tested with the real model and recorded frames, not yet on an M5 | ✅ |
| No local way to heat, move, level or tune without the vendor app | ankerctl sends G-code through MQTT. OctoPrint, Mainsail and Fluidd show the control patterns | [Research and roadmap](research-printer-management.md): feature matrix, firmware command support, risks and 21 slices. Built so far: the [safety table](safety.md) and a [read-only console](console.md) and [temperature and fan control](control.md). Reads, heating and Cooldown ran on one real M5 from a script. Home, a Z jog and motors off ran on one real M5 from a script. [Live tuning](tuning.md) is built. One babystep with read-back ran on one real M5. [Bed levelling](levelling.md) is built and untested on hardware. The dashboard panels are simulator-tested | 🟡 |
| No emergency stop from a computer | None. The published M5 firmware ignores `M112` and `M410` | Documented in the [research](research-printer-management.md#risks). Use the power switch | ❌ |
| Klipper conversion | Community attempts only, no maintained M5 config | — | ⛔ |
| Firmware modification | Marlin source published under GPL | Source preserved only | ⛔ |

## Print-quality problems

| Pain point | Open source answer | Unanchored | Status |
|---|---|---|---|
| Wrong or missing slicer profile, M5 file on an M5C | OrcaSlicer built-in Anker presets, Ankermgmt PrusaSlicer and Cura profiles, Cura built-in definitions | [print quality](print-quality.md) slicer guide. `tools/gcode_check.py` rejects bed and model mismatches | ✅ |
| Printer stays in slow legacy mode (no `M4899 T3`) | Orca and AMCE PrusaSlicer profiles send it. Cura (built-in and AMCE) and the eufyMake PrusaSlicer bundle do not | Documented. The G-code check warns | ✅ |
| First layer adhesion, Z offset | Auto leveling in firmware. Slicer first-layer tests | Step-by-step procedure with vendor limits | ✅ |
| Stringing, wet filament | Orca retraction and temperature tests | Calibration order and symptom table | ✅ |
| Clogs, heat creep, under-extrusion | Vendor guides, Orca max volumetric speed test | Clog procedure captured from the vendor guide in case it disappears | ✅ |
| Warping, curled corners, open frame | Brim, draft shields, enclosures | Symptom table | ✅ |
| Pressure advance | Firmware `LIN_ADVANCE`, Orca PA test | Documented with the caveat that `M4899 T3` changes the algorithm | ✅ |
| Ringing, ghosting at speed | Input shaping in newer Marlin and Klipper | Published firmware lacks input shaping. The guide says to skip Orca's test, and the check warns on `M593` | ✅ |
| Temperatures the firmware refuses | — | G-code check uses the firmware limits | ✅ |
| Tuned per-filament profiles | Orca and AMCE presets | `tools/filament_preset.py` turns your calibration results into Orca and PrusaSlicer presets. No pre-tuned values shipped | ✅ |
| Print queue and upload without printing | ankerctl v1.13.0 upload endpoint | Documented in slicer setup. No queue | 🟡 |
| Bed mesh view, Z offset and firmware settings | ankerctl reads the mesh with `M420 V`. EEPROM Marlin Editor and Bed Level Visualizer for OctoPrint | Planned as slices 5, 6 and 12 of the [roadmap](research-printer-management.md#roadmap). On one real M5 a reply is cut to 32 bytes, so the mesh, Z offset and settings cannot be read. Only setting them remains possible | ❌ |
| Comparing and editing slicer profiles across slicers | Each slicer's own editor. No cross-slicer tool found | Planned as slices 13 to 16: lint, resolve, compare, edit, export, calibration kit | ❌ |
| Generated presets may not import | — | `tools/filament_preset.py` now writes the `version` key that OrcaSlicer source requires, and can build a complete PrusaSlicer preset from your own AMCE config bundle. `tools/preset_lint.py` checks presets before import. Import into each slicer is still untested | 🟡 |

## Left for later, in priority order

1. **Hardware runs.** Test the presets in each slicer's import dialog, the G-code
   check on real slicer output, and the watcher with the M5 camera.
2. **Update package capture.** Record one real reply from the hub update check
   on an M5, then build the [capture tool](ota-capture.md). Needs a printer
   and the vendor servers, so it cannot wait.
3. **Bluetooth Wi-Fi provisioning.** Blocked on the session key derivation. See
   [how to close this gap](firmware-and-wifi.md#how-to-close-this-gap).
4. **Auto-pause on hardware.** The watcher can pause a failing print through
   local MQTT. Confirm on an M5 that the camera view triggers the model, that
   progress notices arrive every minute and that the pause is obeyed.

5. **Local printer management.** Run the manual checklist in the
   [research](research-printer-management.md#manual-test-checklist-for-slice-2)
   once slice 2 exists. It settles whether G-code passthrough works through the
   local broker and how much of each reply arrives.

## Sources

- [Hackster: Anker abandons 3D printing](https://www.hackster.io/news/anker-abandons-3d-printing-to-focus-on-the-eufymake-e1-uv-printer-8edd4cfcf6fa)
- [GoodPrints3D: M5 worth buying used in 2026?](https://www.goodprints3d.com/blogs/3d/ankermake-m5-review)
- [eufyMake M5 troubleshooting](https://service.eufymake.com/article-description/Troubleshooting),
  [AI detection failures](https://service.eufymake.com/article-description/How-to-Fix-an-AI-Recognition-Failure-of-M5),
  [common M5C issues](https://service.eufymake.com/article-description/Collective-Solutions-to-Solve-Common-M5C-Printer-Issues)
- [eufyMake: 3D printing problems](https://www.eufymake.com/blogs/maintenance-guides/3d-printing-problems),
  [QIDI troubleshooting guide](https://qidi3d.com/blogs/news/3d-printing-troubleshooting-guide)
- [Obico failure detection](https://www.obico.io/blog/how-obico-ai-failure-detection-works/),
  [Klipper forum: Anker M5 on Klipper](https://klipper.discourse.group/t/anker-m5-on-klipper-help/4797)
- Upstream repositories read for this survey: SoftFever/OrcaSlicer, Ultimaker/Cura,
  Ankermgmt profile repositories, eufymake/eufyMake-Marlin, eufymake/eufyMake-Marlin-M5C,
  eufymake/eufyMakePrusaSlicer-settings. See [print quality](print-quality.md#sources).

## Out of scope

- No firmware flashing or modification. The GPL firmware source is preserved
  and nothing more.
- No Klipper conversion.
- No bypassing or cracking vendor authentication.
